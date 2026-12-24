"""History in base and master models (D214): old versions of a row stay in the table, and every reader gets the latest ones."""

from __future__ import annotations

import random
from datetime import date, datetime, timedelta, timezone

import pyarrow as pa
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import (assistant, catalog, changed_check, day_check_models, job_bundle, lineage, model_history, modelling, query,
                        request_agent)
from prism.core.model_spec import ModelSpec
from prism.core.modelling import ModelError
from prism.core.repo_link import DomainRepo
from tests.test_model_inputs_engines import spark_ok  # noqa: F401 - a fixture

D = "finance_accounting"
SRC, CARD = "card_source", "payment_card"
ENGINES = ["local", pytest.param("spark", marks=pytest.mark.spark)]
UTC = timezone.utc
FROM, TO, LATEST = "record_effective_date", "record_expiration_date", "latest_row_indicator"
OPEN = datetime(9999, 12, 31, tzinfo=UTC)
SQL = "SELECT s.card_id, s.country, s.limit_amount, s.changed_on FROM s"
SCHEMA = pa.schema([("card_id", pa.int64()), ("country", pa.string()), ("limit_amount", pa.int64()), ("changed_on", pa.date32())])


def source_model(name=SRC) -> dict:
    """A base model whose table each test writes itself, so that a test says exactly which rows a run sees."""
    return {"domain": D, "model": name, "layer": "base", "key": ["card_id"], "inputs": [{"ref": "paninfo", "alias": "p"}],
            "build": {"mode": "sql", "sql": "SELECT p.pan_id AS card_id, p.issuer_country AS country, 1::BIGINT AS limit_amount, "
                                            "DATE '2026-01-01' AS changed_on FROM p WHERE FALSE"}}


def card(sql=SQL, **over) -> dict:
    load = {"pattern": "merge", "delete_missing": True, "when_no_rows": "succeed_empty", **(over.pop("load", None) or {})}
    return {"domain": D, "model": CARD, "layer": "master", "master_type": "component", "history": "scd2", "key": ["card_id"],
            "inputs": [{"ref": SRC, "alias": "s", "kind": "model"}], "build": {"mode": "sql", "sql": sql}, "load": load, **over}


class World:
    def __init__(self, settings, engine="local"):
        self.settings, self.engine = settings, engine
        modelling.save_model(settings, D, source_model())

    def put(self, *rows, name=SRC) -> None:
        """The rows of the source: (card, country, limit, date)."""
        data = pa.Table.from_pylist([dict(zip(SCHEMA.names, (*r, *(None, 1, None)[len(r) - 1:]))) for r in rows], schema=SCHEMA)
        n, ts = data.num_rows, pa.timestamp("us", tz="UTC")
        data = data.append_column("key_hash", pa.array([f"k{r[0]}" for r in rows], pa.string()))
        for c in ("created_ts", "updated_ts"):
            data = data.append_column(c, pa.array([datetime(2026, 1, 1, tzinfo=UTC)] * n, ts))
        with catalog.engine_session(self.settings, self.engine) as eng:
            eng.replace_table("base", name, data)

    def run(self, data=None, ok=True, **kw) -> dict:
        if data is not None:
            modelling.save_model(self.settings, D, data, keep_versions=True)
        done = modelling.run_model(self.settings, D, (data or {}).get("model", CARD), engine=self.engine, **kw)
        assert (done["status"] == "passed") is ok, done["message"]
        return done

    def all(self, name=CARD, layer="master") -> list[dict]:
        with catalog.engine_session(self.settings, self.engine) as eng:
            return eng.load_arrow(layer, name, versions=True).to_pylist()

    def versions(self, *columns, name=CARD) -> list[tuple]:
        """Key, the columns, and Y or N, in the order of the versions."""
        rows = sorted(self.all(name), key=lambda r: (r["card_id"], r[FROM], r[TO]))
        return [(r["card_id"], *(r[c] for c in columns or ["country"]), r[LATEST]) for r in rows]

    def latest(self, name=CARD, layer="master") -> list[dict]:
        with catalog.engine_session(self.settings, self.engine) as eng:
            return eng.load_arrow(layer, name).to_pylist()

    def in_order(self) -> None:
        """One latest version for each key, no overlap, and each version ends after it starts."""
        by_key: dict[int, list[dict]] = {}
        for r in self.all():
            by_key.setdefault(r["card_id"], []).append(r)
        for key, rows in by_key.items():
            rows.sort(key=lambda r: r[FROM])
            assert sum(r[LATEST] == "Y" for r in rows) <= 1, (key, rows)
            assert all(r[FROM] < r[TO] for r in rows), (key, rows)
            assert all(a[TO] <= b[FROM] for a, b in zip(rows, rows[1:])), (key, rows)
            assert all((r[TO] == OPEN) == (r[LATEST] == "Y") for r in rows), (key, rows)


@pytest.fixture(params=ENGINES)
def world(request, settings):
    if request.param == "spark":
        request.getfixturevalue("spark_ok")
    return World(settings, request.param)


@pytest.fixture
def local(settings):
    return World(settings)


# A1, A21: the settings --------------------------------------------------------------------------------------------

def test_specs_that_do_not_use_it_stay_as_they_are(settings):
    """A1"""
    for name in modelling.model_names(settings, D):
        spec, _ = modelling.load_model(settings, D, name)
        for text in (modelling.dump_model(spec), spec.model_dump_json()):
            assert "master_type" not in text and "versions" not in text
        assert spec.history == "scd1"


def test_the_settings_are_written_short_and_read_back(settings):
    spec = ModelSpec.model_validate(card(versions={"not_for": ["changed_on"]}))
    out = yaml.safe_load(modelling.dump_model(spec))
    assert out["master_type"] == "component" and out["history"] == "scd2" and out["versions"] == {"not_for": ["changed_on"]}
    assert ModelSpec.model_validate(out) == spec
    assert "versions" not in yaml.safe_load(modelling.dump_model(ModelSpec.model_validate(card(versions={}))))


@pytest.mark.parametrize("over, message", [
    ({"master_type": "gold"}, "gold master keeps only the latest row"),
    ({"master_type": None}, "Choose the type of this master first"),
    ({"layer": "mart", "master_type": None}, "mart keeps no history"),
    ({"layer": "base"}, "Only a master has a type"),
    ({"master_type": "transaction", "history": "scd1"}, "transaction master always keeps history"),
    ({"load": {"pattern": "append"}}, "pattern: merge"),
    ({"load": {"pattern": "full"}}, "pattern: merge"),
    ({"load": {"change_detection": "none"}}, "record_hash"),
    ({"history": "scd1", "versions": {"not_for": ["country"]}}, "keeps no history"),
    ({"versions": {"not_for": ["card_id"]}}, "card_id is a key column"),
])
def test_what_cannot_work_is_refused(over, message):
    """A21"""
    data = card(load=over.get("load"))
    with pytest.raises(ValidationError, match=message):
        ModelSpec.model_validate({**data, **{k: v for k, v in over.items() if k != "load"}})


@pytest.mark.parametrize("over", [
    {"master_type": "transaction"}, {"master_type": "component"}, {"layer": "base", "master_type": None},
    {"master_type": "gold", "history": "scd1"}, {"master_type": "component", "history": "scd1"}, {"master_type": None, "history": "scd1"}])
def test_what_each_type_allows(over):
    """A21"""
    assert ModelSpec.model_validate({**card(), **over})


def test_a_model_without_a_load_block_cannot_keep_history():
    with pytest.raises(ValidationError, match="pattern: merge"):
        ModelSpec.model_validate({**card(), "load": None})


# A2 to A6: which versions a run writes ----------------------------------------------------------------------------

def test_new_changed_same_gone_and_returned_keys(world):
    """A2, A3"""
    world.put((1, "IN"), (2, "IN"), (3, "IN"))
    first = world.run(card())
    assert first["counts"] == {"inserted": 3, "updated": 0, "unchanged": 0, "deleted": 0}
    assert world.versions() == [(1, "IN", "Y"), (2, "IN", "Y"), (3, "IN", "Y")]
    created = {r["card_id"]: r["created_ts"] for r in world.all()}

    world.put((1, "US"), (2, "IN"), (4, "DE"))
    done = world.run()
    assert done["counts"] == {"inserted": 1, "updated": 1, "unchanged": 1, "deleted": 1}
    assert world.versions() == [(1, "IN", "N"), (1, "US", "Y"), (2, "IN", "Y"), (3, "IN", "N"), (4, "DE", "Y")]
    one = sorted((r for r in world.all() if r["card_id"] == 1), key=lambda r: r[FROM])
    assert one[0][TO] == one[1][FROM] and one[1][TO] == OPEN and {r["created_ts"] for r in one} == {created[1]}
    assert "2 old versions" in done["message"] and "3 latest rows" in done["message"]
    world.in_order()

    before = world.all()
    assert world.run()["counts"] == {"inserted": 0, "updated": 0, "unchanged": 3, "deleted": 0}
    assert sorted(map(str, world.all())) == sorted(map(str, before))  # A3: nothing is written

    world.put((1, "US"), (2, "IN"), (3, "FR"), (4, "DE"))
    assert world.run()["counts"]["inserted"] == 1
    assert [v for v in world.versions() if v[0] == 3] == [(3, "IN", "N"), (3, "FR", "Y")]
    world.in_order()

    world.put()
    assert world.run()["counts"]["deleted"] == 4
    assert {v[-1] for v in world.versions()} == {"N"} and world.latest() == []
    world.put((1, "US"))
    world.run()
    assert [v for v in world.versions() if v[0] == 1] == [(1, "IN", "N"), (1, "US", "N"), (1, "US", "Y")]
    world.in_order()


def test_a_missing_key_stays_when_the_model_does_not_remove_it(world):
    world.put((1, "IN"), (2, "IN"))
    world.run(card(load={"delete_missing": False}))
    world.put((1, "US"))
    world.run()
    assert world.versions() == [(1, "IN", "N"), (1, "US", "Y"), (2, "IN", "Y")]


def test_a_blank_and_an_empty_text_are_the_same_value(world):
    world.put((1, None), (2, ""))
    world.run(card())
    world.put((1, ""), (2, None))
    assert world.run()["counts"]["unchanged"] == 2
    assert len(world.versions()) == 2


def test_a_change_of_only_the_left_out_columns_starts_no_version(world):
    """A4: the business date, and any other column that the engineer names."""
    data = card(SQL.replace("s.changed_on", "s.changed_on, CAST(:business_date AS DATE) AS etl_business_date"),
                versions={"not_for": ["etl_business_date", "limit_amount"]})
    world.put((1, "IN", 5), (2, "IN", 5))
    world.run(data, params={"business_date": "2026-12-01"})
    world.put((1, "IN", 9), (2, "US", 9))
    done = world.run(params={"business_date": "2026-12-02"})
    assert done["counts"]["updated"] == 2 and "1 corrected" in done["message"]
    day1, day2 = date(2026, 12, 1), date(2026, 12, 2)
    assert world.versions("country", "limit_amount", "etl_business_date") == [
        (1, "IN", 9, day2, "Y"), (2, "IN", 5, day1, "N"), (2, "US", 9, day2, "Y")]
    world.in_order()


def test_a_left_out_column_must_be_a_column(local):
    local.put((1, "IN"))
    assert "no column wrong_name" in local.run(card(versions={"not_for": ["wrong_name"]}), ok=False)["message"]
    assert "no column wrong_name" in local.run(card(versions={"starts": "wrong_name"}), ok=False)["message"]
    assert "a date or a time" in local.run(card(versions={"starts": "country"}), ok=False)["message"]


def test_a_version_starts_at_a_date_of_the_model(world):
    """A5: a date that is blank, early or in the future gives the time of the run, so versions never overlap."""
    day = lambda n: date(2026, 3, n)  # noqa: E731
    at = lambda n: datetime(2026, 3, n, tzinfo=UTC)  # noqa: E731
    world.put((1, "a", 1, day(1)), (2, "a", 1, day(5)), (3, "a", 1, None), (4, "a", 1, date(2099, 1, 1)))
    begun = datetime.now(UTC) - timedelta(seconds=1)
    world.run(card(versions={"starts": "changed_on", "not_for": ["changed_on"]}))
    world.put((1, "b", 1, day(10)), (2, "b", 1, day(3)), (3, "a", 1, None), (4, "a", 1, date(2099, 1, 1)))
    world.run()
    rows = sorted(((r["card_id"], r["country"], r[FROM], r[TO]) for r in world.all()), key=lambda r: (r[0], r[2]))
    assert rows[:2] == [(1, "a", at(1), at(10)), (1, "b", at(10), OPEN)]
    assert rows[2][:3] == (2, "a", at(5)) and rows[2][3] == rows[3][2] > begun  # the earlier date is not used
    assert all(r[2] > begun for r in rows[3:]) and len(rows) == 6
    world.in_order()


def test_a_returned_key_never_starts_before_its_last_end(world):
    world.put((1, "a", 1, date(2026, 3, 1)))
    world.run(card(versions={"starts": "changed_on"}))
    world.put()
    world.run()
    world.put((1, "b", 1, date(2026, 3, 9)))  # before the end that the last run gave
    world.run()
    assert world.versions() == [(1, "a", "N"), (1, "b", "Y")]
    world.in_order()


@pytest.mark.parametrize("policy", ["correct", "new_version"])
def test_new_logic_corrects_or_starts_versions(world, policy):
    """A6"""
    world.put((1, "IN"), (2, "US"))
    world.run(card(versions={"new_logic": policy}))
    data = card(SQL.replace("s.country", "lower(s.country) AS country"), versions={"new_logic": policy})
    done = world.run(data)
    assert done["counts"]["updated"] == 2
    if policy == "correct":
        assert world.versions() == [(1, "in", "Y"), (2, "us", "Y")]
        assert "logic" in done["message"]
    else:
        assert world.versions() == [(1, "IN", "N"), (1, "in", "Y"), (2, "US", "N"), (2, "us", "Y")]
    world.put((1, "de"), (2, "US"))  # with the logic unchanged, a real change is a version again
    world.run()
    assert (1, "de", "Y") in world.versions() and (1, "in", "N") in world.versions()
    world.in_order()


def test_new_logic_that_changes_no_row_is_noted_too(world):
    """Else the first real change after it would count as a correction."""
    world.put((1, "IN"))
    world.run(card())
    assert world.run(card(SQL + " WHERE TRUE"))["counts"]["unchanged"] == 1
    world.put((1, "US"))
    world.run()
    assert world.versions() == [(1, "IN", "N"), (1, "US", "Y")]


def test_a_new_description_is_no_new_logic(world):
    world.put((1, "IN"))
    world.run(card())
    world.put((1, "US"))
    world.run(card(description="Cards of customers", owner="payments lead"))
    assert world.versions() == [(1, "IN", "N"), (1, "US", "Y")]


def test_columns_that_come_and_go(world):
    """A new column is blank in old versions. One that the model no longer gives keeps its old values."""
    world.put((1, "IN", 5), (2, "IN", 5))
    world.run(card())
    world.put((1, "US", 5), (2, "IN", 5))
    world.run()
    world.run(card("SELECT s.card_id, s.country, s.changed_on, 'x' AS note FROM s"))
    assert world.versions("country", "limit_amount", "note") == [
        (1, "IN", 5, None, "N"), (1, "US", None, "x", "Y"), (2, "IN", None, "x", "Y")]
    before = world.all()
    assert world.run()["counts"]["unchanged"] == 2  # the kept column is no change
    assert sorted(map(str, world.all())) == sorted(map(str, before))
    world.put((1, "FR"), (2, "IN"))
    world.run()
    assert [v for v in world.versions("country", "limit_amount") if v[0] == 1] == [
        (1, "IN", 5, "N"), (1, "US", None, "N"), (1, "FR", None, "Y")]
    world.in_order()


def test_a_corrected_row_keeps_its_start_when_the_table_is_written_again(world):
    """A new column makes PRISM write the whole table again. That starts no version."""
    world.put((1, "IN"), (2, "IN"))
    world.run(card())
    world.put((1, "US"), (2, "IN"))
    world.run()
    starts = {(r["card_id"], r["country"]): (r[FROM], r["created_ts"]) for r in world.all()}
    world.run(card("SELECT s.card_id, s.country, s.limit_amount, s.changed_on, 'x' AS note FROM s"))
    assert {(r["card_id"], r["country"]): (r[FROM], r["created_ts"]) for r in world.all()} == starts


def test_a_column_that_goes_and_comes_back_is_read_only_while_the_model_has_it(world):
    world.put((1, "IN", 5), (2, "IN", 5))
    world.run(card())
    world.put((1, "US", 5), (2, "IN", 5))
    world.run()
    without = "SELECT s.card_id, s.country, s.changed_on FROM s"
    for sql, there in ((without, False), (SQL, True), (without.replace(" FROM", ", 'x' AS note FROM"), False), (SQL, True)):
        world.run(card(sql))
        for r in world.latest():
            assert ("limit_amount" in r) is there and r.get("limit_amount", 5) == 5, (sql, r)
        assert world.versions("country", "limit_amount")[0] == (1, "IN", 5, "N")


def test_a_type_that_old_versions_do_not_fit_is_refused(world):
    world.put((1, "IN"))
    world.run(card())
    world.put((1, "US"))
    world.run()
    before = sorted(map(str, world.all()))
    done = world.run(card("SELECT s.card_id, CAST(1 AS BIGINT) AS country, s.limit_amount, s.changed_on FROM s"), ok=False)
    assert "country" in done["message"] and "does not fit" in done["message"]
    assert sorted(map(str, world.all())) == before


def test_a_type_that_old_versions_fit_is_changed(world):
    world.put((1, "IN", 5))
    world.run(card())
    world.put((1, "US", 6))
    world.run()
    world.run(card(SQL.replace("s.limit_amount", "CAST(s.limit_amount AS DECIMAL(18,2)) AS limit_amount")))
    assert [str(v[1]) for v in world.versions("limit_amount")] == ["5.00", "6.00"]
    world.in_order()


@pytest.mark.parametrize("was, now, kept", [
    ("CAST(5.1234 AS DECIMAL(18,4))", "CAST(5 AS DECIMAL(18,2))", "5.1234"), ("CAST(5.129 AS DOUBLE)", "CAST(5 AS DECIMAL(18,2))", "5.129"),
    ("TIMESTAMP '2026-01-05 05:00:00'", "DATE '2026-01-05'", "2026-01-05 05:00:00"), ("'5.1234'", "CAST(5 AS DECIMAL(18,2))", "5.1234")])
def test_an_old_version_is_never_rounded_or_cut(world, was, now, kept):
    exact, short = (SQL.replace("s.limit_amount", f"{v} AS limit_amount") for v in (was, now))
    world.put((1, "IN"))
    world.run(card(exact))
    world.put((1, "US"))
    world.run()
    assert "does not fit" in world.run(card(short), ok=False)["message"]
    assert {str(v[1])[:19] for v in world.versions("limit_amount")} == {kept}


def test_a_text_that_is_a_number_fits(world):
    world.put((1, "IN"))
    world.run(card(SQL.replace("s.limit_amount", "'5' AS limit_amount")))
    world.put((1, "US"))
    world.run()
    world.run(card(SQL.replace("s.limit_amount", "CAST(5 AS INTEGER) AS limit_amount")))
    assert [str(v[1]) for v in world.versions("limit_amount")] == ["5", "5"]


# A table that exists already --------------------------------------------------------------------------------------

@pytest.mark.parametrize("load", [None, {"pattern": "merge", "delete_missing": True}])
def test_history_is_turned_on_for_a_table_with_rows(world, load):
    """A9: each row becomes a latest version, which starts when it was last written."""
    world.put((1, "IN"), (2, "IN"))
    plain = {**card(), "history": "scd1", "load": load}
    world.run(plain)
    was = {r["card_id"]: r["updated_ts"] for r in world.latest()}
    world.put((1, "US"), (2, "IN"))
    world.run(card())
    assert world.versions() == [(1, "IN", "N"), (1, "US", "Y"), (2, "IN", "Y")]
    starts = {(r["card_id"], r["country"]): r[FROM] for r in world.all()}
    assert starts[1, "IN"] == was[1] and starts[2, "IN"] == was[2]
    world.in_order()


def test_a_left_out_column_keeps_the_start_when_history_is_turned_on(world):
    world.put((1, "IN", 5))
    world.run({**card(), "history": "scd1"})
    was = world.latest()[0]["updated_ts"]
    world.put((1, "IN", 6))
    world.run(card(versions={"not_for": ["limit_amount"]}))
    assert world.versions("limit_amount") == [(1, 6, "Y")] and world.all()[0][FROM] == was


def test_a_run_that_changes_no_row_still_turns_history_on(world):
    world.put((1, "IN"))
    world.run({**card(), "history": "scd1"})
    world.run(card())
    assert world.versions() == [(1, "IN", "Y")]


def test_turning_it_on_must_be_confirmed(local):
    """A9: the save says who reads the table, and that readers outside PRISM will see old versions."""
    local.put((1, "IN"))
    modelling.save_model(local.settings, D, card(history="scd1"))
    local.run()
    modelling.save_model(local.settings, D, {**source_model("reader"), "inputs": [{"ref": CARD, "alias": "p", "kind": "model"}],
                                             "build": {"mode": "sql", "sql": "SELECT p.card_id FROM p"}})
    with pytest.raises(ModelError, match="reader.*outside PRISM") as exc:
        modelling.save_model(local.settings, D, card())
    assert "1 row" in str(exc.value)
    modelling.save_model(local.settings, D, card(), keep_versions=True)
    modelling.save_model(local.settings, D, card(description="again"))  # asked once
    client = TestClient(create_app(local.settings, web_dist=local.settings.root / "no-dist"))
    about = client.get(f"/api/domains/{D}/models/{CARD}/history").json()
    assert about["readers"] == ["reader"] and about["rows"] == 1 and about["keeps"] is False


def test_history_is_not_turned_off_while_the_table_has_it(local):
    local.put((1, "IN"))
    local.run(card())
    for over in ({"history": "scd1"}, {"history": "scd1", "master_type": "gold"}):
        with pytest.raises(ModelError, match="old versions would be lost"):
            modelling.save_model(local.settings, D, {**card(), **over})


def test_a_model_without_history_does_not_write_over_a_table_that_has_it(world):
    """The model was deleted and made again, or its draft was discarded: the table is still there."""
    world.put((1, "IN"))
    world.run(card())
    path = modelling._paths(world.settings, D, CARD)["draft"]  # noqa: SLF001
    path.write_text(modelling.dump_model(ModelSpec.model_validate({**card(), "history": "scd1"})), encoding="utf-8")
    before = world.all()
    for load in ("merge", None):
        if load is None:
            path.write_text(modelling.dump_model(ModelSpec.model_validate({**card(), "history": "scd1", "load": None})))
        assert "keeps old versions" in world.run(ok=False)["message"]
    assert world.all() == before


# A7: every reader gets the latest rows ----------------------------------------------------------------------------

def two_versions(world) -> None:
    world.put((1, "IN", 5), (2, "IN", 7))
    world.run(card())
    world.put((1, "US", 6), (2, "IN", 7))
    world.run()


def reader(sql="SELECT c.* FROM c", read="current", **over) -> dict:
    return {"domain": D, "model": "reader", "layer": "mart", "key": ["card_id"],
            "inputs": [{"ref": CARD, "alias": "c", "kind": "model", "read": read}], "build": {"mode": "sql", "sql": sql}, **over}


def test_a_model_reads_the_latest_rows_with_the_same_columns(world):
    two_versions(world)
    world.run(reader("SELECT c.card_id, c.country, c.limit_amount, c.updated_ts AS seen FROM c"))
    assert sorted((r["card_id"], r["country"]) for r in world.latest("reader", "mart")) == [(1, "US"), (2, "IN")]
    with catalog.engine_session(world.settings, world.engine) as eng:
        assert not {FROM, TO, LATEST} & set(eng.load_arrow("master", CARD).schema.names)


def test_a_model_can_read_every_version(world):
    two_versions(world)
    data = reader(f"SELECT c.card_id, c.country, c.{FROM} AS since, c.{LATEST} AS latest FROM c", "history", key=["card_id", "since"])
    world.run(data)
    assert sorted((r["card_id"], r["country"], r["latest"]) for r in world.latest("reader", "mart")) == [
        (1, "IN", "N"), (1, "US", "Y"), (2, "IN", "Y")]


def test_every_version_needs_a_table_that_keeps_them(local):
    local.put((1, "IN"))
    modelling.save_model(local.settings, D, card(history="scd1"))
    with pytest.raises(ModelError, match="keeps no history"):
        modelling.save_model(local.settings, D, reader(read="history"))


def test_the_latest_rows_when_every_key_is_gone(world):
    world.put((1, "IN"))
    world.run(card())
    world.put()
    world.run()
    done = world.run(reader("SELECT c.card_id, c.country FROM c", load={"pattern": "merge", "when_no_rows": "succeed_empty"}))
    assert done["rows_out"] == 0


def test_a_live_mart_and_the_day_check_use_the_latest_rows(world, monkeypatch):
    monkeypatch.setattr(day_check_models, "_loaded_for", lambda *a, **k: date.today().isoformat())
    two_versions(world)
    line = {"name": "limit", "input": "s", "input_value": "SUM(limit_amount)", "table_value": "SUM(limit_amount)"}
    world.run(card(day_check={"lines": [line]}))
    spec = modelling.load_model(world.settings, D, CARD)[0]
    found = day_check_models.check_model(world.settings, spec, date.today(), engine=world.engine)
    assert found["word"] == "same" and found["lines"][0]["target"] == "13", found
    modelling.publish_model(world.settings, D, CARD)
    live = reader("SELECT c.card_id, c.limit_amount FROM c", "live",
                  load={"pattern": "merge", "delete_missing": True, "when_no_rows": "succeed_empty"},
                  day_check={"lines": [{**line, "input": "c"}]})
    modelling.publish_model(world.settings, D, SRC)
    assert modelling.save_model(world.settings, D, live)["build_error"] is None


def test_the_day_check_still_compares_a_model_that_uses_the_clock(local, monkeypatch):
    monkeypatch.setattr(day_check_models, "_loaded_for", lambda *a, **k: date.today().isoformat())
    local.put((1, "IN", 5, date(2026, 1, 1)), (2, "IN", 7, date(2026, 1, 1)))
    line = {"name": "limit", "input": "s", "input_value": "SUM(limit_amount)", "table_value": "SUM(limit_amount)"}
    local.run(card(SQL + " WHERE s.changed_on <= CURRENT_DATE", load={"delete_missing": False}, day_check={"lines": [line]}))
    spec = modelling.load_model(local.settings, D, CARD)[0]
    assert day_check_models.check_model(local.settings, spec, date.today())["word"] == "same"


def test_the_data_page_shows_latest_rows_and_the_versions_of_one_key(world):
    two_versions(world)
    data = modelling.model_data(world.settings, D, CARD, engine=world.engine)
    assert data["total"] == 2 and data["old_versions"] == 1 and LATEST not in data["columns"]
    key = next(r["key_hash"] for r in data["rows"] if r["card_id"] == 1)
    client = TestClient(create_app(world.settings, web_dist=world.settings.root / "no-dist"))
    got = client.get(f"/api/domains/{D}/models/{CARD}/versions-of-row", params={"key_hash": key, "engine": world.engine}).json()
    assert [(r["country"], r[LATEST]) for r in got["rows"]] == [("US", "Y"), ("IN", "N")]  # the latest first
    assert got["columns"][:2] == ["card_id", "country"]
    assert modelling.model_data(world.settings, D, SRC, engine=world.engine)["old_versions"] is None


def test_the_query_page_starts_with_the_latest_rows(local):
    two_versions(local)
    text = query.starter(local.settings, D, model=CARD)["sql"]
    assert f"WHERE {LATEST} = 'Y'" in text


def test_the_query_page_says_which_tables_have_old_versions(local):
    """The page shows a table as it is, as a tool outside PRISM does."""
    two_versions(local)
    found = {t["name"]: t.get("latest_only") for t in query.list_tables(local.settings, D)["tables"]}
    assert found[f"master.{CARD}"] == f"{LATEST} = 'Y'" and found[f"base.{SRC}"] is None
    told = {x["name"]: x.get("latest_only") for x in assistant._Session(local.settings).t_list_query_tables(D)["tables"]}
    assert told[f"master.{CARD}"] == f"{LATEST} = 'Y'"


def test_the_lineage_shows_the_history_columns(local):
    local.put((1, "IN"))
    local.run(card())
    graph = lineage.graph(local.settings, D)
    table = next(t for t in graph.tables.values() if t["layer"] == "master" and t["name"] == CARD)
    assert {FROM, TO, LATEST} <= {c["name"] for c in table["columns"]}


def test_a_new_name_of_the_history_columns_is_used(world):
    """Settings > Standards can rename them. The table gets the new names in its next run."""
    two_versions(world)
    world.settings.scd2_columns = {**world.settings.scd2_columns, "is_current": "is_latest"}
    world.settings.earlier_columns = {"is_current": [LATEST]}
    assert len(world.latest()) == 2
    world.put((1, "FR", 6), (2, "IN", 7))
    world.run()
    rows = world.all()
    assert LATEST not in rows[0] and sorted((r["card_id"], r["is_latest"]) for r in rows) == [
        (1, "N"), (1, "N"), (1, "Y"), (2, "Y")]


# A8: only the changed rows ----------------------------------------------------------------------------------------

def test_only_the_changed_rows_gives_the_same_versions(world, monkeypatch):
    """A8: random changes, with a twin that builds all rows."""
    monkeypatch.setattr(modelling, "changed_check_passed", lambda *a: True)
    rounds, rnd = (20 if world.engine == "local" else 4), random.Random(8)
    s = {**source_model(), "load": {"pattern": "merge", "delete_missing": True, "rebuild": "changed",
                                    "when_no_rows": "succeed_empty"}}
    modelling.save_model(world.settings, D, s)
    twin = {**card(), "model": "twin"}
    few = card(load={"rebuild": "changed"})
    few["inputs"][0]["touches"] = {"card_id": "card_id"}
    rows = {n: (n, "IN", 1, None) for n in range(1, 9)}
    built = []
    for i in range(rounds):
        for _ in range(rnd.randint(0, 3)):
            n = rnd.randint(1, 10)
            if rnd.random() < 0.3:
                rows.pop(n, None)
            else:
                rows[n] = (n, rnd.choice(["IN", "US", "DE"]), rnd.randint(1, 2), None)
        _write_listed(world, list(rows.values()))
        if i == 0:
            modelling.save_model(world.settings, D, twin), modelling.save_model(world.settings, D, few)
        world.run({**twin}) if i == 0 else modelling.run_model(world.settings, D, "twin", engine=world.engine)
        built.append(world.run().get("built", {}).get("mode"))
        mine, other = world.versions("country", "limit_amount"), world.versions("country", "limit_amount", name="twin")
        assert mine == other, i
    assert "changed" in built
    world.in_order()


def _write_listed(world, rows) -> None:
    """The source with a change list, written by a run of its model over given rows."""
    values = ", ".join(f"({r[0]}, '{r[1]}', {r[2]})" for r in rows)
    data = modelling.load_model(world.settings, D, SRC)[0].model_dump(mode="json", exclude_none=True)
    data["build"] = {"mode": "sql", "sql": "SELECT v.card_id::BIGINT AS card_id, v.country, v.lim::BIGINT AS limit_amount, "
                                           f"CAST(NULL AS DATE) AS changed_on FROM (VALUES {values}) AS v(card_id, country, lim) "
                                           "WHERE (SELECT COUNT(*) FROM p) >= 0"}
    data["load"] = {"pattern": "merge", "delete_missing": True, "when_no_rows": "succeed_empty"}
    data["load"]["rebuild"] = "changed"
    data["inputs"][0].pop("touches", None)
    modelling.save_model(world.settings, D, data)
    done = modelling.run_model(world.settings, D, SRC, engine=world.engine)
    assert done["status"] == "passed", done["message"]


def test_check_changed_rows_works_with_history(local):
    local.put(*((n, "IN") for n in range(1, 9)))
    data = card(load={"rebuild": "changed"})
    data["inputs"][0]["touches"] = {"card_id": "card_id"}
    modelling.save_model(local.settings, D, data)
    assert changed_check.check(local.settings, D, CARD)["passed"]


# The rows PRISM proposes, and AWS ---------------------------------------------------------------------------------

def test_prism_proposes_the_columns_that_start_no_version(settings):
    data = card("SELECT s.card_id, CAST(:business_date AS DATE) AS etl_business_date, s.country, "
                "CASE WHEN s.changed_on < :business_date THEN 1 ELSE 0 END AS is_old FROM s")
    World(settings)
    # The first has another value each day. The second can also change because the source did, so a person decides
    assert model_history.proposed(settings, D, data) == {"not_for": ["etl_business_date"], "maybe": ["is_old"]}
    assert model_history.answered(settings, D, data, "Transaction master: every old version")["versions"] == {"not_for": ["etl_business_date"]}
    steps = modelling.load_model(settings, D, "merchant_activity")[0].model_dump(mode="json")
    assert model_history.proposed(settings, D, steps)["not_for"] == ["etl_business_date"]
    assert model_history.proposed(settings, D, card())["not_for"] == []


def test_a_column_that_cannot_be_followed_is_never_left_out_by_itself(settings):
    World(settings)
    data = card("SELECT s.card_id, s.country, wrong.changed_on < :business_date AS is_old FROM s")
    assert model_history.proposed(settings, D, data)["not_for"] == []


def test_prism_proposes_a_daily_column_that_comes_through_another_model(settings):
    World(settings)
    daily = source_model("daily") | {"build": {"mode": "sql", "sql": "SELECT p.pan_id AS card_id, p.issuer_country AS country, "
                                               "CAST(:business_date AS DATE) AS etl_business_date FROM p"}}
    modelling.save_model(settings, D, daily)
    data = card("SELECT s.card_id, s.country, s.etl_business_date AS loaded_for, s.etl_business_date > s.country AS late FROM s", inputs=[{"ref": "daily", "alias": "s", "kind": "model"}])
    assert model_history.proposed(settings, D, data) == {"not_for": ["loaded_for"], "maybe": ["late"]}
    itself = {**data, "model": "daily", "layer": "base", "master_type": None}
    assert model_history.proposed(settings, D, itself)["not_for"] == []  # a circle ends


@pytest.mark.parametrize("clock", ["CURRENT_DATE", "now()", "CURRENT_TIMESTAMP", "today()", "(DATE '2026-01-01' + age(DATE '2020-01-01'))"])
def test_prism_proposes_a_column_made_from_the_clock(settings, clock):
    World(settings)
    data = card(f"SELECT s.card_id, s.country, CAST({clock} AS DATE) AS seen_on FROM s")
    assert model_history.proposed(settings, D, data)["not_for"] == ["seen_on"]


def test_publish_to_aws_waits_for_lumen(settings):
    spec = ModelSpec.model_validate(card())
    why = job_bundle.model_reasons(settings, spec, "0.13.0", DomainRepo(repo="a/b"), "glue_spark")
    assert any("keeps history" in w and "0.14.0" in w for w in why)
    assert not any("keeps history" in w for w in job_bundle.model_reasons(settings, spec, "0.14.0", DomainRepo(repo="a/b"), "glue_spark"))
    assert "spec_field:model_history" in job_bundle.model_requires(spec, "glue_spark")


# A request --------------------------------------------------------------------------------------------------------

def test_a_request_asks_what_the_layer_allows():
    def asked(layer):
        found = {"inputs": [1], "catalog": [], "answered": set(), "answers": {}, "layer": layer}
        return next((q["options"] for q in request_agent._questions(found, [{"topic": "grain"}]) if q["topic"] == "history"), None)  # noqa: SLF001

    assert asked("mart") is None
    words = {"inputs": [1], "catalog": [], "answered": {"history"}, "answers": {}, "layer": "master"}  # "keep the full history"
    assert "history" in {q["topic"] for q in request_agent._questions(words, [])}  # noqa: SLF001 - words do not give the type
    assert asked("base") == ["Keep every old version", "Only the latest row"]
    assert [o.split(":")[0] for o in asked("master")] == ["Gold master", "Transaction master", "Component master", "Component master"]


def test_the_answer_on_a_request_sets_the_model(settings):
    World(settings)
    sql = SQL.replace("s.changed_on", "CAST(:business_date AS DATE) AS etl_business_date")
    draft = {k: v for k, v in card(sql).items() if k not in ("master_type", "history", "load")}
    spec = ModelSpec.model_validate(model_history.answered(settings, D, draft, "Transaction master: every old version"))
    assert (spec.master_type, spec.keeps_history, spec.load.delete_missing) == ("transaction", True, True)
    assert spec.versions.not_for == ["etl_business_date"]
    gold = ModelSpec.model_validate(model_history.answered(settings, D, draft, "Gold master: only the latest row"))
    assert (gold.master_type, gold.keeps_history, gold.load) == ("gold", False, None)
    assert model_history.answered(settings, D, draft, "As the finance team wants") == draft


def test_a_new_base_table_keeps_history_as_standard(settings):
    World(settings)
    sql = SQL.replace("s.changed_on", "CAST(:business_date AS DATE) AS etl_business_date")
    draft = {k: v for k, v in card(sql).items() if k not in ("master_type", "history", "load")} | {"layer": "base"}

    def made(answer):
        return ModelSpec.model_validate(model_history.answered(settings, D, draft, answer))

    for spec in (made(None), made("Keep every old version")):
        assert (spec.keeps_history, spec.load.pattern, spec.versions.not_for) == (True, "merge", ["etl_business_date"])
    assert not made("Only the latest row").keeps_history
    assert not ModelSpec.model_validate({**draft, "domain": D}).keeps_history  # a table that is there already does not change
    assert model_history.answered(settings, D, {**draft, "layer": "mart"}, None) == {**draft, "layer": "mart"}


@pytest.mark.parametrize("words, latest", [
    ("Keep only the latest row of each payment", True), ("A payment list without history", True), ("The latest version only", True),
    ("Show how a card looked over time", False), ("The current process is manual", False)])
def test_the_words_of_a_request_can_give_the_answer(words, latest):
    assert (model_history.said("base", words) is not None) == latest
    assert model_history.said("master", words) is None


def test_two_latest_rows_of_a_key_stop_the_run(world):
    """Only a change from outside PRISM can make them."""
    world.put((1, "IN"))
    world.run(card())
    with catalog.engine_session(world.settings, world.engine) as eng:
        if world.engine == "local":
            table = eng.catalog.load_table(f"master.{CARD}")
            table.append(table.scan().to_arrow())
        else:
            ident = f"{eng.cat}.master.{CARD}"
            eng.spark.table(ident).writeTo(ident).append()
    world.put((1, "US"))
    assert "two latest versions" in world.run(ok=False)["message"]


def test_a_table_that_was_being_replaced_is_found_again(local, monkeypatch):
    """The computer stops after the old table is gone and before the new one has its name."""
    two_versions(local)
    from pyiceberg.catalog.sql import SqlCatalog

    def stop(*_):
        raise RuntimeError("stopped")

    with monkeypatch.context() as m:
        m.setattr(SqlCatalog, "rename_table", stop)
        with pytest.raises(RuntimeError):
            local.run(card(SQL.replace(" FROM", ", 'x' AS note FROM")))
    assert local.versions("country", "note") == [(1, "IN", None, "N"), (1, "US", "x", "Y"), (2, "IN", "x", "Y")]
    local.run()
