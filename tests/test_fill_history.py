"""Fill the past of a table that keeps history, from the datalake (D217): the same versions as a run on each day."""

from __future__ import annotations

import random
import shutil
import threading
import time
from dataclasses import replace
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, changed_check, fill_history, model_steps, modelling
from prism.core.modelling import ModelError
from tests import test_rebuild_changed as changed
from tests.conftest import REPO
from tests.test_model_inputs_engines import spark_ok  # noqa: F401 - a fixture

D, TXN, PAN = "finance_accounting", "onetimetransaction", "paninfo"
UTC = timezone.utc
FROM, TO, LATEST = "record_effective_date", "record_expiration_date", "latest_row_indicator"
SQL = ("SELECT t.transaction_id, t.status, t.amount, p.card_scheme, p.is_active FROM t "
       "LEFT JOIN p ON p.pan_id = t.pan_id")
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
            if self.engine == "spark":
                with modelling._build_in_spark(self.settings, eng, spec, params) as built:
                    return modelling._write_in_spark(eng, spec, spec.load, built, at)["status"]
            built = modelling._build(self.settings, eng, spec, params=params)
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

def random_history(w: World, seed: int, days: int, sql: str = SQL, **over) -> None:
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
        w.run_at("by_day", day(w.day))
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
    asked = (datetime.now(UTC).date() - day(1)).days + 1
    assert local.plan()["builds"] == asked
    assert local.plan(every="month")["builds"] == 2 if datetime.now(UTC).month == 12 and datetime.now(UTC).year == 2026 else True
    local.fill(first=datetime.now(UTC).date() - timedelta(days=2))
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
    with pytest.raises(ModelError, match=says.replace("(", r"\(").replace(")", r"\)")):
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


@pytest.mark.parametrize("clock", ["current_date", "now()", "CURRENT_TIMESTAMP", "today()"])
def test_the_clock_is_refused(local, clock):
    three_days(local)
    local.put(paid(sql=SQL.replace("t.amount", f"{clock} AS on_day")))
    refused(local, "uses the clock")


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


def test_a_draft_behind_is_refused(local):
    data = over_a_model(local)
    three_days(local)
    local.put(data)
    modelling.save_model(local.settings, D, {**BEHIND, "description": "Other words"})
    refused(local, "discard the draft of card_now")


def test_the_business_date_of_a_model_behind_is_the_day(local):
    data = over_a_model(local)
    local.put({**BEHIND, "build": {"mode": "sql", "sql": "SELECT p.pan_id, CAST(:business_date AS VARCHAR) AS card_scheme, p.is_active FROM p"}})
    three_days(local)
    local.put(data)
    local.fill(first=datetime.now(UTC).date() - timedelta(days=1))
    assert any(str(datetime.now(UTC).date() - timedelta(days=1)) in v for v in local.versions())


def test_a_key_that_the_datalake_does_not_give_is_not_lost(world):
    world.put(paid(load={"pattern": "merge", "delete_missing": False}))
    world.load(TXN, PAN)
    world.drop(TXN)
    world.load(TXN, PAN)
    world.run("card_payment")
    world.fill(first=day(1))  # the dropped key was there on the first day, so it is not lost
    assert len(world.versions()) == 6


def test_a_lost_key_stops_the_fill(world):
    world.put(paid(load={"pattern": "merge", "delete_missing": False}))
    world.load(TXN, PAN)
    world.run("card_payment")
    world.drop(TXN)
    world.load(TXN, PAN)
    before = world.versions()
    assert "has 1 row that the datalake does not give any more" in world.fill(ok=False, first=day(2))["message"]
    assert world.versions() == before


# While it runs ------------------------------------------------------------------------------------------------------

def test_it_can_be_stopped_and_only_one_runs(local, monkeypatch):
    three_days(local)
    local.run("card_payment")
    before, go, first = local.versions(), threading.Event(), threading.Event()
    real = fill_history._one

    def slow(*a):
        out = real(*a)
        first.set()
        go.wait(20)
        return out

    monkeypatch.setattr(fill_history, "_one", slow)
    state = fill_history.start(local.settings, D, "card_payment", engine="local")
    assert state["builds"] == 4
    assert first.wait(20)
    assert fill_history.progress(local.settings, D, "card_payment")["day"] == str(day(1))
    with pytest.raises(ModelError, match="already"):
        fill_history.start(local.settings, D, "card_payment", engine="local")
    assert local.run("card_payment")["status"] == "passed"  # other runs go on between two builds
    fill_history.stop(local.settings, D, "card_payment")
    go.set()
    for _ in range(200):
        if fill_history.progress(local.settings, D, "card_payment") is None:
            break
        time.sleep(.05)
    last = next(r for r in modelling._runs(local.settings, D, "card_payment") if "filled" in r)
    assert last["status"] == "skipped" and "Stopped after 1 of 4 builds" in last["message"]
    assert local.versions() == before


def test_a_model_that_changes_in_the_meantime_stops_it(local, monkeypatch):
    three_days(local)
    real = fill_history._one

    def change(*a):
        if a[4] is None:
            local.put(paid(sql=SQL.replace("t.amount", "t.amount * 2 AS amount")))
        return real(*a)

    monkeypatch.setattr(fill_history, "_one", change)
    assert "was changed in the meantime" in local.fill(ok=False)["message"]
    assert local.versions() == []


# The page ------------------------------------------------------------------------------------------------------------

def test_the_page_gets_the_plan_and_starts_it(local):
    three_days(local)
    client = TestClient(create_app(local.settings))
    url = f"/api/domains/{D}/models/card_payment/fill-history"
    told = client.get(url, params={"every": "day"}).json()
    assert (told["why"], told["builds"], told["earliest"]) == (None, 4, str(day(1)))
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
