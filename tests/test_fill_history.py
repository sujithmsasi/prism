"""Fill the past of a table that keeps history, from the datalake (D217): the same versions as a run on each day."""

from __future__ import annotations

import random
import re
import shutil
import threading
import time
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pyarrow as pa
import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, code_lists, changed_check, fill_history, model_steps, modelling
from prism.core.modelling import ModelError
from tests import test_rebuild_changed as changed
from tests.conftest import REPO
from tests.test_model_inputs_engines import spark_ok  # noqa: F401 - a fixture

D, TXN, PAN = "finance_accounting", "onetimetransaction", "paninfo"
UTC = timezone.utc
FROM, TO, LATEST = "record_effective_date", "record_expiration_date", "latest_row_indicator"
SQL = ("SELECT t.transaction_id, t.status, t.amount, p.card_scheme, p.is_active FROM t "
       "LEFT JOIN p ON p.pan_id = t.pan_id")
TODAY = date(2026, 12, 24)
NO_BAD = {"generated": ["key_unique"], "business": [{"name": "no_bad", "rule": "status <> 'bad'", "status": "active"}]}


def paid(name: str = "card_payment", sql: str = SQL, **over) -> dict:
    return {"spec_version": 1, "model": name, "domain": D, "layer": "master", "description": "Card payments", "owner": "data team",
            "master_type": "component", "history": "scd2",
            "inputs": [{"kind": "object", "ref": TXN, "alias": "t"}, {"kind": "object", "ref": PAN, "alias": "p"}],
            "key": ["transaction_id"], "surrogate_key": "payment_sk", "build": {"mode": "sql", "sql": sql}, "tests": {"generated": ["key_unique"]},
            "load": {"pattern": "merge", "delete_missing": True, "when_no_rows": "succeed_empty"}, **over}


class World(changed.World):
    """Two objects that are loaded each day, and models over them."""

    def __init__(self, settings, engine: str = "local", rows: int = 6):
        super().__init__(settings, engine)
        self.rows = {TXN: self.rows[TXN][:rows], PAN: self.rows[PAN][:5]}
        self.gone: dict[str, list[dict]] = {TXN: [], PAN: []}

    def skip(self, days: int) -> None:
        self.day += days

    def drop(self, name: str, n: int = 0) -> None:
        self.gone[name].append(self.rows[name].pop(n))

    def back(self, name: str) -> None:
        self.rows[name].append(self.gone[name].pop())

    def run_at(self, model: str, day: date | None) -> str:
        """A run at the end of a day, with the datalake as it is now."""
        spec = modelling.load_model(self.settings, D, model)[0]
        at = datetime(day.year, day.month, day.day, 23, 59, 59, 999000, tzinfo=UTC) if day else datetime.now(UTC)
        params = model_steps.resolve_params(spec, {"business_date": at.date()}, run_id="r")
        with catalog.engine_session(self.settings, self.engine) as eng:
            if self.engine == "spark" and spec.load is not None:
                with modelling._build_in_spark(self.settings, eng, spec, params) as built:
                    return modelling._write_in_spark(eng, spec, spec.load, built, at)["status"]
            built = modelling._build(self.settings, eng, spec, params=params)
            if spec.load is None:
                return modelling._write_full_rebuild(eng, spec, built["output"], at)["status"]
            return modelling._write_declared(eng, spec, spec.load, built["output"], at)["status"]

    def versions(self, model: str = "card_payment", layer: str = "master") -> list[tuple]:
        """Every version without its number of the run: the values, the day of the start and the end, and Y or N."""
        with catalog.engine_session(self.settings, self.engine) as eng:
            found = eng.load_arrow(layer, model, versions=True)
        left = {FROM, TO, "created_ts", "updated_ts", "etl_business_date"}
        return sorted((*(str(v) for k, v in sorted(r.items()) if k not in left and not k.endswith("_version")), str(r[FROM])[:10],
                       str(r[TO])[:10]) for r in (found.to_pylist() if found is not None else []))

    def fill(self, model: str = "card_payment", ok: bool = True, **kw) -> dict:
        out = fill_history.fill(self.settings, D, model, engine=self.engine, **kw)
        assert (out["status"] == "passed") is ok, out["message"]
        return out

    def plan(self, model: str = "card_payment", **kw) -> dict:
        return fill_history.plan(self.settings, D, model, engine=self.engine, **kw)


@pytest.fixture(autouse=True)
def today(monkeypatch):
    """The day of a fill: 24 December."""
    monkeypatch.setattr(fill_history, "_today", lambda: TODAY)


@pytest.fixture
def make(tmp_path, settings, request):
    count = iter(range(1000))

    def world(engine: str = "local", **kw) -> World:
        if engine == "spark":
            request.getfixturevalue("spark_ok")
        root = tmp_path / f"w{next(count)}"
        shutil.copytree(REPO / "specs", root / "specs")
        return World(replace(settings, root=root, warehouse=root / "warehouse", landing=root / "landing", specs=root / "specs"), engine, **kw)

    return world


@pytest.fixture(params=changed.ENGINES)
def world(make, request):
    return make(request.param)


@pytest.fixture
def local(make):
    return make()


def day(n: int) -> date:
    return (changed.T0 + timedelta(days=n)).date()


def three_days(w: World) -> None:
    w.put(paid())
    w.load(TXN, PAN)
    w.set(TXN, 0, status="refunded")
    w.drop(TXN, 2)
    w.load(TXN, PAN)
    w.set(PAN, 1, is_active=not w.rows[PAN][1]["is_active"])
    w.back(TXN)
    w.load(TXN, PAN)


# A16 --------------------------------------------------------------------------------------------------------------

def random_history(w: World, seed: int, days: int, sql: str = SQL, runs=lambda n: True, also=("", 0), **over) -> None:
    """`runs`: the days on which by_day runs. `also`: another model that runs on one day."""
    rng = random.Random(seed)
    w.put(paid(sql=sql, **over))
    w.put(paid("by_day", sql=sql, **over))
    for _ in range(days):
        for name in (TXN, PAN):
            for _ in range(rng.randrange(3)):
                n = rng.randrange(len(w.rows[name]))
                w.set(name, n, **({"status": rng.choice(["ok", "sent", "back"])} if name == TXN else
                                  {"card_scheme": rng.choice(["visa", "mc"]), "is_active": rng.random() < .5}))
            if len(w.rows[name]) > 2 and rng.random() < .3:
                w.drop(name, rng.randrange(len(w.rows[name])))
            if w.gone[name] and rng.random() < .3:
                w.back(name)
        names = (TXN, PAN) if w.day == 0 else [n for n in (TXN, PAN) if rng.random() < .8]
        if names:
            w.load(*names)
        else:
            w.skip(1)
        if runs(w.day):
            w.run_at("by_day", day(w.day))
        if also[1] == w.day:
            w.run_at(also[0], day(w.day))
    w.run_at("by_day", None)


@pytest.mark.parametrize("seed", range(40))
def test_the_same_versions_as_a_run_on_each_day(make, seed):
    """A16"""
    w = make()
    random_history(w, seed, days=5, load={**paid()["load"], "delete_missing": seed % 3 != 0})
    out = w.fill()
    assert w.versions() == w.versions("by_day")
    assert out["versions"]["old"] == sum(v[-1] != "9999-12-31" for v in w.versions())


@pytest.mark.spark
def test_the_same_versions_on_spark(make):
    w = make("spark")
    random_history(w, 7, days=4)
    w.fill()
    assert w.versions() == w.versions("by_day")
    assert w.run()["status"] == "passed"  # the next normal run goes on from there
    assert w.versions() == w.versions("by_day")


def test_the_versions_of_three_days(world):
    three_days(world)
    out = world.fill()
    assert out["filled"] == {"first": str(day(1)), "every": "day", "builds": 4, "left_out": []}
    rows = world.versions()
    assert len(rows) > len(world.rows[TXN]) and {r[-2] for r in rows} == {str(day(n)) for n in (1, 2, 3)}
    assert out["versions"] == {"latest": len(world.rows[TXN]), "old": len(rows) - len(world.rows[TXN])}
    assert f"from {day(1)} with 4 builds" in out["message"]


def test_the_table_may_have_a_first_run_already(world):
    three_days(world)
    world.run("card_payment")
    world.fill()
    before = world.versions()
    assert "no row" in world.run("card_payment")["message"].lower() or world.versions() == before


def test_the_last_day_of_each_month(local):
    local.put(paid())
    for status in ("a", "b", "c"):  # 2, 12 and 22 November
        local.set(TXN, 0, status=status)
        local.load(TXN, PAN)
        local.skip(9)
    local.set(TXN, 0, status="d")  # 2 December
    local.load(TXN, PAN)
    assert local.plan(every="month")["builds"] == 2  # 30 November, and now
    local.fill(every="month")
    assert {v[-2] for v in local.versions()} >= {"2026-11-30"} and not any("'b'" in str(v) for v in local.versions())


def test_from_a_later_day(local):
    three_days(local)
    local.fill(first=day(3))
    assert {v[-2] for v in local.versions()} == {str(day(3))}


# What stands behind ------------------------------------------------------------------------------------------------

BEHIND = {"spec_version": 1, "model": "card_now", "domain": D, "layer": "base", "description": "Cards", "owner": "data team",
          "inputs": [{"kind": "object", "ref": PAN, "alias": "p"}], "key": ["pan_id"],
          "build": {"mode": "sql", "sql": "SELECT p.pan_id, p.card_scheme, p.is_active FROM p"},
          "load": {"pattern": "merge", "delete_missing": True}}


def over_a_model(w: World) -> dict:
    w.put(BEHIND)
    data = paid()
    data["inputs"][1] = {"kind": "model", "ref": "card_now", "alias": "p"}
    return data


def test_a_model_behind_is_worked_out_for_each_day(world):
    data = over_a_model(world)
    three_days(world)
    world.run("card_now")  # its table has only the rows of now
    world.put({**paid("direct")})
    world.put(data)
    world.fill()
    world.fill("direct")
    assert world.versions() == world.versions("direct")


def test_the_business_date_of_each_day_is_used(local):
    """A day without a change is built too, because the date goes into the rows."""
    local.put(paid(sql=SQL.replace("t.amount", "CAST(:business_date AS VARCHAR) AS on_day")))
    local.load(TXN, PAN)
    assert local.plan()["builds"] == (TODAY - day(1)).days + 1
    assert local.plan(every="month")["builds"] == 2
    local.fill(first=TODAY - timedelta(days=2))
    assert len(local.versions()) == 3 * len(local.rows[TXN])


def test_a_day_that_a_run_would_not_write_is_left_out(local):
    data = paid()
    data["tests"] = NO_BAD
    local.put(data)
    for status in ("a", "bad", "c"):
        local.set(TXN, 0, status=status)
        local.load(TXN, PAN)
    out = local.fill()
    assert out["filled"]["left_out"] == [str(day(2))] and f"1 day is left out, because the run of that day would have stopped: {day(2)}" in out["message"]
    assert not any("bad" in v for v in local.versions())


def test_rows_that_fail_now_change_nothing(local):
    data = paid()
    data["tests"] = NO_BAD
    local.put(data)
    local.load(TXN, PAN)
    local.run("card_payment")
    before = local.versions()
    local.set(TXN, 0, status="bad")
    local.load(TXN, PAN)
    out = local.fill(ok=False)
    assert "table is as it was before" in out["message"] and "no_bad" in out["message"]
    assert local.versions() == before
    with catalog.engine_session(local.settings, "local") as eng:
        assert eng.load_arrow("master", "card_payment__fill") is None


# What is refused ----------------------------------------------------------------------------------------------------

def refused(w: World, says: str, **kw) -> None:
    assert says in (w.plan(**kw)["why"] or ""), w.plan(**kw)["why"]
    with pytest.raises(ModelError, match=re.escape(says)):
        fill_history.fill(w.settings, D, "card_payment", engine=w.engine, **kw)


def test_a_table_with_old_versions_is_refused(world):
    three_days(world)
    world.fill()
    refused(world, "old versions already")


def test_what_has_no_past_is_refused(local):
    local.put(paid(history="scd1", surrogate_key=None))
    refused(local, "keeps no history")
    local.put(paid())
    refused(local, "The datalake has no rows of")
    local.load(TXN, PAN)
    refused(local, "since 2026-11-02", first=date(2026, 11, 1))


def test_a_draft_is_refused(local):
    three_days(local)
    modelling.save_model(local.settings, D, paid(description="Other words"))
    refused(local, "Publish the draft first")


@pytest.mark.parametrize("clock", ["current_date", "now()", "CURRENT_TIMESTAMP", "today()", "age(t.transaction_ts)", "random()"])
def test_the_clock_is_refused(local, clock):
    three_days(local)
    local.put(paid(sql=SQL.replace("t.amount", f"{clock} AS on_day")))
    refused(local, "gives another value")


def test_the_word_for_the_clock_in_a_comment_or_a_text_is_no_clock(local):
    three_days(local)
    local.put(paid(sql=SQL.replace("t.amount", "'now()' AS note -- current_date\n")))
    assert local.plan()["why"] is None


def test_an_object_without_history_is_refused(local):
    local.edit(PAN, datalake={"history": "append"})
    local.put(paid())
    local.load(TXN, PAN)
    refused(local, "keeps no history of")


@pytest.mark.parametrize("load, says", [({"pattern": "append"}, "adds rows on each run"),
                                        ({"pattern": "merge", "delete_missing": False}, "keeps rows of earlier runs")])
def test_a_model_behind_that_keeps_other_rows_is_refused(local, load, says):
    data = over_a_model(local)
    local.put({**BEHIND, "build": {"mode": "sql", "sql": BEHIND["build"]["sql"] + " WHERE :business_date > DATE '2020-01-01'"}, "load": load})
    local.put(data)
    local.load(TXN, PAN)
    refused(local, says)


def test_a_model_behind_that_keeps_old_keys_is_named(local):
    data = over_a_model(local)
    local.put({**BEHIND, "load": {"pattern": "merge", "delete_missing": False}})
    three_days(local)
    local.put(data)
    assert local.plan()["notes"] == ["The table of card_now keeps keys that its inputs do not give any more. The past is built without them."]


def test_a_draft_behind_changes_nothing(local):
    """The past is built with the published models."""
    data = over_a_model(local)
    three_days(local)
    local.put(paid("direct"))
    local.put(data)
    modelling.save_model(local.settings, D, {**BEHIND, "build": {"mode": "sql", "sql": BEHIND["build"]["sql"] + " WHERE p.pan_id < 0"}})
    local.fill()
    local.fill("direct")
    assert local.versions() == local.versions("direct")


def test_a_day_that_a_model_behind_would_not_write_is_left_out(world):
    data = over_a_model(world)
    world.put({**BEHIND, "tests": {"generated": ["key_unique"], "business": [{"name": "no_bad", "rule": "card_scheme <> 'bad'", "status": "active"}]}})
    world.put(data)
    for scheme in ("visa", "bad", "mc"):
        world.set(PAN, 0, card_scheme=scheme)
        world.load(TXN, PAN)
    assert world.fill()["filled"]["left_out"] == [str(day(2))]
    assert not any("bad" in v for v in world.versions())


def test_a_model_behind_that_gives_a_key_twice_is_named(local):
    data = over_a_model(local)
    local.put({**BEHIND, "tests": {"generated": []}, "build": {"mode": "sql", "sql": BEHIND["build"]["sql"] + " UNION ALL " + BEHIND["build"]["sql"]}})
    local.put(data)
    local.load(TXN, PAN)
    assert "card_now gives a key more than once" in local.fill(ok=False)["message"]


def test_an_old_table_of_a_model_behind_gives_no_false_change(local):
    data = over_a_model(local)
    local.put(data)
    local.set(PAN, 0, card_scheme="old")
    local.load(TXN, PAN)
    local.run("card_now")
    local.set(PAN, 0, card_scheme="new")
    local.load(TXN, PAN)
    local.fill()
    cards = [v for v in local.versions() if "new" in v or "old" in v]
    assert {v[-1] for v in cards if "new" in v} == {"9999-12-31"} and {v[-1] for v in cards if "old" in v} == {str(day(2))}


def test_the_business_date_of_a_model_behind_is_the_day(local):
    data = over_a_model(local)
    local.put({**BEHIND, "build": {"mode": "sql", "sql": "SELECT p.pan_id, CAST(:business_date AS VARCHAR) AS card_scheme, p.is_active FROM p"}})
    three_days(local)
    local.put(data)
    local.fill(first=TODAY - timedelta(days=1))
    assert any(str(TODAY - timedelta(days=1)) in v for v in local.versions())


def test_a_fill_loses_no_row_and_no_start(world):
    """The table ran on the first day. The past is filled from the third, when a key is gone."""
    w = world
    three_days(w)
    w.put(paid("by_day"))
    w.set(TXN, 3, status="new")
    gone = w.rows[TXN][0]["transaction_id"]
    w.drop(TXN)
    # both tables hold the rows of day 3, written on that day
    for name in ("card_payment", "by_day"):
        assert w.run_at(name, day(3)) == "passed"
    w.load(TXN, PAN)
    w.run_at("by_day", day(4))
    w.run_at("by_day", None)
    w.fill(first=day(4))
    assert w.versions() == w.versions("by_day")
    assert any(str(gone) in v and v[-1] == str(day(4)) for v in w.versions())


@pytest.mark.parametrize("missing", [True, False])
def test_a_key_that_only_the_table_has_is_kept(world, missing):
    world.put(paid(load={"pattern": "merge", "delete_missing": missing}))
    world.load(TXN, PAN)
    world.run("card_payment")
    world.drop(TXN)
    world.load(TXN, PAN)
    assert world.fill(first=day(2))["versions"] == {"latest": 5 + (not missing), "old": int(missing)}


@pytest.mark.parametrize("seed, engine", [*((n, "local") for n in range(20)), pytest.param(6, "spark", marks=pytest.mark.spark)])
def test_a_table_that_ran_once_before_the_first_day(make, seed, engine):
    """The same versions as in a table that ran on that day too, and then on each day of the fill."""
    w, rng = make(engine), random.Random(100 + seed)
    ran, first = sorted(rng.sample(range(1, 6), 2))
    load = {**paid()["load"], "delete_missing": seed % 3 != 0}
    random_history(w, seed, days=5, load=load, runs=lambda n: n == ran or n >= first, also=("card_payment", ran))
    w.fill(first=day(first))
    assert w.versions() == w.versions("by_day")


def today_table(w: World, before: dict, after: dict) -> None:
    """A payment came today, and the table ran today with the model `before`. Then the model `after` is published."""
    w.put(before)
    late = {**w.rows[TXN][0], "transaction_id": 990001}
    w.load(TXN, PAN)
    w.rows[TXN].append(late)
    w.day = (TODAY - changed.T0.date()).days - 1
    w.load(TXN, PAN)
    assert w.run_at("card_payment", None) == "passed"
    modelling.save_model(w.settings, D, after, keep_versions=True)
    modelling.publish_model(w.settings, D, "card_payment")


@pytest.mark.parametrize("before", [
    paid(history="scd1", surrogate_key=None), paid(sql=SQL.replace("t.amount", "t.amount * 2 AS amount")),
    paid(history="scd1", surrogate_key=None, load=None), paid(surrogate_key=None)], ids=["no history", "old logic", "no load", "no key"])
def test_a_key_of_today_gets_no_version_that_never_was(world, before):
    today_table(world, before, paid())
    out = world.fill()
    assert out["versions"] == {"latest": 7, "old": 0}, world.versions()


def test_a_value_that_only_the_table_has_is_kept(world):
    """The column fee is gone in the new logic, and so is the payment of today."""
    after = paid(sql=f"{SQL} WHERE t.transaction_id <> 990001")
    today_table(world, paid(sql=SQL.replace("t.amount", "t.amount, 7 AS fee")), after)
    assert world.fill()["versions"] == {"latest": 6, "old": 1}
    with catalog.engine_session(world.settings, world.engine) as eng:
        rows = eng.load_arrow("master", "card_payment", versions=True).to_pylist()
    assert [(r["transaction_id"], r["fee"], r[LATEST]) for r in rows if r["fee"] is not None] == [(990001, 7, "N")]
    assert world.run("card_payment")["versions"]["old"] == 1  # the next normal run goes on


def test_a_start_that_the_table_knows_better_is_used(local):
    """By month a change on 5 December is seen on 24 December. The table ran on that day, so it knows."""
    local.put(paid())
    local.load(TXN, PAN)
    local.day = 33
    local.set(TXN, 0, status="changed")
    local.load(TXN, PAN)
    assert local.run_at("card_payment", date(2026, 12, 5)) == "passed"
    local.fill(every="month")
    row = [v for v in local.versions() if "changed" in v]
    assert [v[-2] for v in row] == ["2026-12-05"]


def test_a_start_stays_when_a_left_out_column_changed_later(local):
    data = paid(sql=SQL.replace("t.amount", "t.amount, CAST(:business_date AS VARCHAR) AS on_day, CAST(NULL AS DATE) AS own"),
                versions={"starts": "own", "not_for": ["on_day"]})
    local.put(data)
    local.load(TXN, PAN)
    for n in (1, 11):
        assert local.run_at("card_payment", day(n)) == "passed"
    local.fill(first=day(4))
    assert {v[-2] for v in local.versions()} == {str(day(1))}


def test_a_link_of_a_model_behind_to_a_table_that_is_not_there_is_refused(local):
    local.put({**BEHIND, "layer": "master", "master_type": "component", "history": "scd2", "surrogate_key": "card_sk"})
    three_days(local)
    local.put(paid("behind", sql=SQL.replace("t.amount", "t.amount, t.pan_id, t.transaction_ts"),
                   links=[{"model": "card_now", "column": "card_sk", "on": {"pan_id": "pan_id"}, "as_of": "transaction_ts"}]))
    data = paid(sql="SELECT b.transaction_id, b.card_sk_version FROM b")
    data["inputs"] = [{"kind": "model", "ref": "behind", "alias": "b"}]
    local.put(data)
    refused(local, "behind links to a version in master.card_now, which has no table yet. Run card_now first")


def test_the_time_when_a_key_was_first_written_stays(world):
    """The table is older than the datalake, and history is turned on later."""
    first = date(2026, 7, 24)
    world.put(paid(history="scd1"))
    world.load(TXN, PAN)
    assert world.run_at("card_payment", first) == "passed"
    modelling.save_model(world.settings, D, paid(), keep_versions=True)
    modelling.publish_model(world.settings, D, "card_payment")
    world.set(TXN, 0, status="later")
    world.load(TXN, PAN)
    world.fill()
    with catalog.engine_session(world.settings, world.engine) as eng:
        rows = eng.load_arrow("master", "card_payment", versions=True).to_pylist()
    assert len(rows) == 7 and {r["created_ts"].date() for r in rows} == {first}
    assert {r[FROM].date() for r in rows} == {first, day(2)}  # the values were there before the datalake began


def test_a_changed_row_keeps_the_time_when_it_was_first_written(world):
    world.put(paid())
    world.load(TXN, PAN)
    assert world.run_at("card_payment", day(0)) == "passed"
    with catalog.engine_session(world.settings, world.engine) as eng:  # as when history is turned on after a change on day 9
        rows = eng.load_arrow("master", "card_payment", versions=True)
        later = [datetime(2026, 11, 10, tzinfo=UTC)] * rows.num_rows
        for c in (FROM, "updated_ts"):
            rows = rows.set_column(rows.column_names.index(c), rows.schema.field(c), pa.array(later, rows.schema.field(c).type))
        eng.replace_table("master", "card_payment", rows)
    world.fill()
    with catalog.engine_session(world.settings, world.engine) as eng:
        rows = eng.load_arrow("master", "card_payment", versions=True).to_pylist()
    assert {(r["created_ts"].date(), r[FROM].date()) for r in rows} == {(day(0), day(1))}


def test_a_link_to_a_table_that_is_not_there_is_refused(local):
    local.put({**BEHIND, "layer": "master", "master_type": "component", "history": "scd2", "surrogate_key": "card_sk"})
    three_days(local)
    local.put(paid(sql=SQL.replace("t.amount", "t.amount, t.pan_id, t.transaction_ts"),
                   links=[{"model": "card_now", "column": "card_sk", "on": {"pan_id": "pan_id"}, "as_of": "transaction_ts"}]))
    refused(local, "card_payment links to a version in master.card_now, which has no table yet. Run card_now first")


def test_the_name_of_the_second_table_is_not_taken(local):
    three_days(local)
    local.put(paid("card_payment__fill"))
    refused(local, "PRISM needs the name card_payment__fill")


def test_an_object_that_keeps_no_history_any_more_is_refused(local):
    three_days(local)
    local.edit(PAN, datalake={"history": "append"})
    refused(local, "keeps no history of")


# While it runs ------------------------------------------------------------------------------------------------------

def test_it_can_be_stopped_and_only_one_runs(local, monkeypatch):
    three_days(local)
    local.run("card_payment")
    before, go, first = local.versions(), threading.Event(), threading.Event()
    real = modelling._model_session

    def slow(*a):
        if threading.current_thread().name == "prism-fill-card_payment" and local_done():
            first.set()
            go.wait(20)
        return real(*a)

    def local_done() -> int:
        return fill_history.progress(local.settings, D, "card_payment")["done"]

    monkeypatch.setattr(modelling, "_model_session", slow)
    state = fill_history.start(local.settings, D, "card_payment", engine="local")
    assert state["builds"] == 4
    assert first.wait(20)
    assert fill_history.progress(local.settings, D, "card_payment")["day"] == str(day(2))
    with pytest.raises(ModelError, match="already"):
        fill_history.start(local.settings, D, "card_payment", engine="local")
    with pytest.raises(ModelError, match="PRISM fills the past of card_payment now"):
        local.run("card_payment")
    with pytest.raises(ModelError, match="PRISM fills the past of card_payment now"):
        modelling.delete_model(local.settings, D, "card_payment")
    local.put(paid("other"))
    other = local.run("other")  # other runs go on between two builds
    assert other["log"] and not any("card_payment" in line["text"] for line in other["log"])
    fill_history.stop(local.settings, D, "card_payment")
    go.set()
    for _ in range(200):
        if fill_history.progress(local.settings, D, "card_payment") is None:
            break
        time.sleep(.05)
    last = next(r for r in modelling._runs(local.settings, D, "card_payment") if "filled" in r)
    assert "Fill the past of" in last["log"][0]["text"] and not any("master.other" in line["text"] for line in last["log"])
    assert last["status"] == "skipped" and "Stopped after 2 of 4 builds" in last["message"]
    listed = next(m for m in modelling.list_models(local.settings, D) if m["model"] == "card_payment")
    assert listed["last_run"]["status"] == "passed"  # a fill that changed nothing says nothing about the table
    assert local.versions() == before


@pytest.mark.parametrize("change", [
    lambda w: w.put(paid(sql=SQL.replace("t.amount", "t.amount * 2 AS amount"))),
    lambda w: w.put(paid(versions={"not_for": ["amount"]})),
    lambda w: w.edit(PAN, load_mode="incremental_file")])
def test_a_change_in_the_meantime_stops_it(local, monkeypatch, change):
    three_days(local)
    real = fill_history._one

    def one(*a):
        out = real(*a)
        if a[4] == day(2):
            change(local)
        return out

    monkeypatch.setattr(fill_history, "_one", one)
    out = local.fill(ok=False)
    assert "was changed in the meantime" in out["message"]
    assert local.versions() == []


def test_every_day_gets_the_values_of_the_same_code_list(local, monkeypatch):
    """A list that is published during the fill is new logic for the next run (D218)."""
    def put_list(value):
        code_lists.save(local.settings, D, "status", {"values": [{"value": value, "meaning": "x", "codes": {"aps": ["refunded"]}}]})
        code_lists.publish(local.settings, D, "status")

    put_list("money_back")
    three_days(local)
    local.put(paid(codes=[{"column": "standard_status", "list": "status", "system": "aps", "from_column": "status"}]))
    real = fill_history._one

    def one(*a):
        if a[4] == day(2):
            put_list("returned")
        return real(*a)

    def values(versions):
        with catalog.engine_session(local.settings) as eng:
            return {r["standard_status"] for r in eng.load_arrow("master", "card_payment", versions=versions).to_pylist()}

    monkeypatch.setattr(fill_history, "_one", one)
    local.fill()
    assert values(True) == {"money_back", None}
    monkeypatch.setattr(fill_history, "_one", real)
    before = len(local.versions())
    modelling.run_model(local.settings, D, "card_payment", all_rows=True)
    assert values(False) == {"returned", None} and len(local.versions()) == before  # corrected, and no false version


def test_a_fill_that_goes_past_midnight_builds_the_day_that_ended(local, monkeypatch):
    local.put(paid(sql=SQL.replace("t.amount", "CAST(:business_date AS VARCHAR) AS on_day")))
    local.load(TXN, PAN)
    now, real = [TODAY], fill_history._one

    def one(*a):
        now[0] = TODAY + timedelta(days=2)
        return real(*a)

    monkeypatch.setattr(fill_history, "_today", lambda: now[0])
    monkeypatch.setattr(fill_history, "_one", one)
    out = local.fill(first=TODAY - timedelta(days=1))
    assert out["filled"]["builds"] == 4
    assert {v[-2] for v in local.versions()} >= {str(TODAY - timedelta(days=1)), str(TODAY), str(TODAY + timedelta(days=1))}


def test_a_model_that_cannot_be_read_does_not_stop_the_end(local):
    three_days(local)
    broken = modelling._paths(local.settings, D, "broken")["draft"]
    broken.parent.mkdir(parents=True, exist_ok=True)
    broken.write_text("model: [")
    local.fill()


def test_nothing_of_the_second_table_stays(local):
    three_days(local)
    local.fill()
    assert not list(local.settings.warehouse.rglob("*__fill*"))


# The page ------------------------------------------------------------------------------------------------------------

def test_the_page_gets_the_plan_and_starts_it(local):
    three_days(local)
    client = TestClient(create_app(local.settings))
    url = f"/api/domains/{D}/models/card_payment/fill-history"
    told = client.get(url, params={"every": "day"}).json()
    assert (told["why"], told["builds"], told["earliest"]) == (None, 4, str(day(1)))
    assert told["first_build"] == str(day(1)) and told["every_day"] is False
    assert client.get(url, params={"first": "2027-01-01"}).json()["why"] == "Choose a first day before today"
    assert client.post(url, json={"first": "2026-01-01", "every": "day"}).status_code == 409
    assert client.post(url, json={"every": "day"}).status_code == 202
    for _ in range(200):
        if client.get(f"{url}/progress").json()["running"] is None:
            break
        time.sleep(.05)
    assert "old versions already" in client.get(url).json()["why"]
    assert client.delete(url).json() == {"running": None}


def test_the_spec_file_is_not_changed(local):
    three_days(local)
    path = modelling._paths(local.settings, D, "card_payment")["published"]
    before = path.read_text()
    local.fill()
    assert path.read_text() == before
    assert modelling.model_names(local.settings, D).count("card_payment__fill") == 0


def test_a_model_that_builds_only_changed_rows_goes_on_after_a_fill(local):
    for name in (TXN, PAN):
        local.edit(name, load_mode="full_file", datalake={"history": "scd2", "change_list": True})
    three_days(local)
    data = paid(load={"pattern": "merge", "delete_missing": True, "rebuild": "changed"})
    data["inputs"][0]["touches"] = {"transaction_id": "transaction_id"}
    data["inputs"][1]["touches"] = "SELECT t.transaction_id FROM t JOIN p ON p.pan_id = t.pan_id"
    modelling.save_model(local.settings, D, data)
    checked = changed_check.check(local.settings, D, "card_payment", rounds=3)
    assert checked["passed"], checked
    modelling.publish_model(local.settings, D, "card_payment")
    local.fill()
    filled = local.versions()
    local.run("card_payment")
    assert local.versions() == filled
    local.set(TXN, 1, status="late")
    local.load(TXN, PAN)
    local.run("card_payment")
    assert len(local.versions()) == len(filled) + 1
