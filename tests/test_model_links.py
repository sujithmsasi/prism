"""Surrogate keys and links between models (D216): one number to join by, also to the version of a given time."""

from __future__ import annotations

import hashlib
import re
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pyarrow as pa
import pytest
import yaml
from pydantic import ValidationError

from prism.core import catalog, changed_check, job_bundle, lineage, live_model, modelling, surrogate_keys
from prism.core.model_spec import ModelSpec
from prism.core.modelling import ModelError
from prism.core.repo_link import DomainRepo
from tests.test_model_history import CARD, D, ENGINES, FROM, LATEST, SRC, TO, World, card, source_model
from tests.test_model_inputs_engines import spark_ok  # noqa: F401 - a fixture

UTC = timezone.utc
PAY, PAID = "payment_source", "card_payment"
SK, VERSION = "payment_card_sk", "payment_card_sk_version"
DAY = datetime(2026, 12, 1, tzinfo=UTC)


def number(*parts) -> int:
    """What the key must be, worked out without PRISM's code."""
    text = "\x1f".join("" if p is None else str(p) for p in parts)
    return int(hashlib.sha256(text.encode()).hexdigest()[:16], 16) % 2**63


def pay_source(card_type="BIGINT") -> dict:
    sql = (f"SELECT p.pan_id AS payment_id, CAST(p.pan_id AS {card_type}) AS card, CAST(NULL AS TIMESTAMPTZ) AS paid_at "
           "FROM p WHERE FALSE")
    return {**source_model(PAY), "key": ["payment_id"], "build": {"mode": "sql", "sql": sql}}


def paid(link=None, sql="SELECT p.payment_id, p.card, p.paid_at FROM p", **over) -> dict:
    links = [{"model": CARD, "column": SK, "on": {"card_id": "card"}, **(link or {})}]
    return {"domain": D, "model": PAID, "layer": "base", "key": ["payment_id"], "links": links,
            "inputs": [{"ref": PAY, "alias": "p", "kind": "model"}], "build": {"mode": "sql", "sql": sql},
            "load": {"pattern": "merge", "delete_missing": True, "when_no_rows": "succeed_empty"}, **over}


class Linked(World):
    def __init__(self, settings, engine="local"):
        super().__init__(settings, engine)
        modelling.save_model(settings, D, pay_source())
        self.now = DAY

    def payments(self, *rows, card_type=None) -> None:
        """(payment, card, time)"""
        if card_type is not None:
            modelling.save_model(self.settings, D, pay_source("VARCHAR" if card_type == pa.string() else str(card_type).replace("128", "")))
        ts = pa.timestamp("us", tz="UTC")
        schema = pa.schema([("payment_id", pa.int64()), ("card", card_type or pa.int64()), ("paid_at", ts)])
        data = pa.Table.from_pylist([dict(zip(schema.names, r)) for r in rows], schema=schema)
        data = data.append_column("key_hash", pa.array([f"k{r[0]}" for r in rows], pa.string()))
        for c in ("created_ts", "updated_ts"):
            data = data.append_column(c, pa.array([DAY] * len(rows), ts))
        with catalog.engine_session(self.settings, self.engine) as eng:
            eng.replace_table("base", PAY, data)

    def links(self, *columns) -> dict[int, tuple]:
        return {r["payment_id"]: tuple(r[c] for c in columns or (SK,)) for r in self.latest(PAID, "base")}

    def check(self, done, name) -> dict:
        return next(t for t in done["tests"] if t["name"] == name)


@pytest.fixture(params=ENGINES)
def world(request, settings):
    if request.param == "spark":
        request.getfixturevalue("spark_ok")
    return Linked(settings, request.param)


@pytest.fixture
def local(settings):
    return Linked(settings)


def keyed(**over) -> dict:
    return card(**{"surrogate_key": SK, **over})


# The settings ------------------------------------------------------------------------------------------------------

def test_the_settings_are_written_short_and_read_back():
    spec = ModelSpec.model_validate(keyed())
    out = yaml.safe_load(modelling.dump_model(spec))
    assert out["surrogate_key"] == SK and "surrogate_key_type" not in out and "links" not in out
    assert ModelSpec.model_validate(out) == spec
    out = yaml.safe_load(modelling.dump_model(ModelSpec.model_validate(paid())))
    assert out["links"] == [{"model": CARD, "column": SK, "on": {"card_id": "card"}}] and "surrogate_key" not in out


def test_specs_that_do_not_use_it_stay_as_they_are(settings):
    for name in modelling.model_names(settings, D):
        text = modelling.dump_model(modelling.load_model(settings, D, name)[0])
        assert "surrogate_key" not in text and "links" not in text


def test_a_link_to_a_version_reads_every_version():
    """The input is added by itself, and a new version there starts no work here."""
    spec = ModelSpec.model_validate(paid({"as_of": "paid_at"}))
    added = spec.inputs[-1]
    assert (added.ref, added.alias, added.kind, added.read, added.on_change) == (CARD, f"{CARD}_history", "model", "history", "ignore")
    assert ModelSpec.model_validate(yaml.safe_load(modelling.dump_model(spec))) == spec


@pytest.mark.parametrize("data, message", [
    (keyed(surrogate_key="card_id"), "is a key column"),
    (keyed(surrogate_key="Card SK"), "snake_case"),
    (keyed(surrogate_key="updated_ts"), "PRISM adds"),
    (card(surrogate_key_type="text"), "Give the surrogate key a name"),
    (paid({"column": "payment_id"}), "is a key column"),
    (paid({"model": PAID}), "itself"),
    (paid({"on": {}}), "choose a column of this model"),
    ({**paid(), "links": paid()["links"] * 2}, "two columns"),
    ({**paid(), "surrogate_key": SK}, "two columns"),
])
def test_what_cannot_work_is_refused(data, message):
    with pytest.raises(ValidationError, match=message):
        ModelSpec.model_validate(data)


# A12: the number ---------------------------------------------------------------------------------------------------

def test_both_engines_and_python_make_the_same_number(world):
    """A12, one key column, with a blank."""
    world.put((1, "IN"), (2**40, "SE"), (None, "US"))
    world.run(keyed(history="scd1", tests={"generated": ["key_unique"]}))
    rows = world.latest()
    assert {r["card_id"]: r[SK] for r in rows} == {1: number(1), 2**40: number(2**40), None: number(None)}
    assert all(r[SK] == surrogate_keys.number(["" if r["card_id"] is None else str(r["card_id"])]) for r in rows)


def test_two_key_columns_with_blanks_and_other_types(world):
    """A12"""
    world.put((1, "IN", 5, date(2026, 1, 5)), (1, None, 5, date(2026, 1, 6)), (1, "Å", 7, None))
    sql = "SELECT s.country, s.changed_on, CAST(s.limit_amount AS DECIMAL(18,2)) AS amount, s.card_id FROM s"
    world.run(keyed(sql=sql, history="scd1", key=["country", "changed_on", "amount"]))
    assert {r[SK] for r in world.latest()} == {number("IN", "2026-01-05", "5.00"), number(None, "2026-01-06", "5.00"),
                                               number("Å", None, "7.00")}


def test_the_key_as_text(world):
    world.put((1, "IN"))
    world.run(keyed(history="scd1", surrogate_key_type="text"))
    world.payments((10, 1, DAY), (11, 9, DAY))
    world.run(paid())
    want = hashlib.sha256(b"1").hexdigest()
    assert [r[SK] for r in world.latest()] == [want] and world.links()[10] == (want,)


@pytest.mark.parametrize("expr, message", [
    ("CAST(s.card_id AS DOUBLE)", "card_id is double"),
    ("CAST(s.card_id AS DECIMAL(18,8))", r"decimal\(18,8\)"),
    ("CAST(s.changed_on AS TIMESTAMP)", "timestamp"),
    ("CAST(0.5 AS DECIMAL(2,2))", r"decimal\(2,2\)"),
])
def test_a_key_with_no_single_text_is_refused(local, expr, message):
    local.put((1, "IN"))
    data = keyed(sql=f"SELECT {expr} AS card_id, s.country FROM s", history="scd1")
    assert re.search(message, modelling.save_model(local.settings, D, data)["build_error"])
    assert re.search(message, local.run(ok=False)["message"])


def test_a_column_that_the_sql_already_gives_is_refused(local):
    local.put((1, "IN"))
    saved = modelling.save_model(local.settings, D, keyed(sql=f"SELECT s.card_id, 5 AS {SK} FROM s", history="scd1"))
    assert f"already gives the column {SK}" in saved["build_error"]


@pytest.mark.parametrize("mode", ["mapping", "steps"])
def test_every_way_to_build_a_model_gets_the_key(world, mode):
    world.put((1, "IN"), (2, "SE"))
    build = {"mapping": {"mode": "mapping", "mapping": {"primary": "s", "columns": [{"name": "card_id", "expr": "s.card_id"}]}},
             "steps": {"mode": "steps", "output": "picked", "steps": [
                 {"name": "picked", "type": "sql", "sql": "SELECT card_id, country FROM s WHERE card_id > 1"}]}}[mode]
    world.run(keyed(history="scd1", build=build))
    assert {r[SK] for r in world.latest()} == ({number(1), number(2)} if mode == "mapping" else {number(2)})


# History -----------------------------------------------------------------------------------------------------------

def test_a_table_with_history_has_a_number_for_each_version(world):
    world.put((1, "IN"), (2, "SE"))
    world.run(keyed())
    world.put((1, "US"), (2, "SE"))
    world.run()
    rows = world.all()
    assert {(r["card_id"], r[SK]) for r in rows} == {(1, number(1)), (2, number(2))}
    assert len({r[VERSION] for r in rows}) == len(rows) == 3
    for r in rows:
        assert r[VERSION] == surrogate_keys.version_number(r["key_hash"], r[FROM])
    assert VERSION not in world.latest()[0]
    world.in_order()


def test_a_surrogate_key_for_a_table_that_has_versions(world):
    """No new version starts, and the old versions get their numbers too."""
    world.put((1, "IN"))
    world.run(card())
    world.put((1, "US"))
    world.run()
    before = world.versions()
    world.run(keyed())
    assert world.versions() == before == [(1, "IN", "N"), (1, "US", "Y")]
    rows = sorted(world.all(), key=lambda r: r[FROM])
    assert rows[1][SK] == number(1) and len({r[VERSION] for r in rows}) == 2 and None not in {r[VERSION] for r in rows}
    assert rows[0][SK] == number(1)
    assert "0 inserted, 0 updated, 1 unchanged" in world.run()["message"]


# A13: a clash ------------------------------------------------------------------------------------------------------

@pytest.fixture
def few_numbers(monkeypatch):
    """Only three numbers, so that keys clash."""
    monkeypatch.setattr(surrogate_keys, "RANGE", 3)


def test_two_keys_with_one_number_stop_the_run(world, few_numbers):
    """A13"""
    first = {number(k) % 3: k for k in range(1, 30)}
    a = first[0]
    b = next(k for k in range(1, 30) if number(k) % 3 == 0 and k != a)
    world.put((a, "IN"))
    world.run(keyed(history="scd1"))
    world.put((a, "IN"), (b, "SE"))
    done = world.run(ok=False)
    message = world.check(done, f"{SK}_no_clash")["message"]
    assert str(a) in message and str(b) in message and "text" in message
    assert [r["card_id"] for r in world.latest()] == [a]


def test_a_clash_with_a_row_that_the_run_does_not_build_is_found(world, few_numbers):
    a, b = [k for k in range(1, 30) if number(k) % 3 == 1][:2]
    world.put((a, "IN"))
    world.run(keyed(load={"delete_missing": False}))
    world.put((b, "SE"))
    done = world.run(ok=False)
    message = world.check(done, f"{SK}_no_clash")["message"]
    assert str(a) in message and str(b) in message and [r["card_id"] for r in world.latest()] == [a]


# A14: links --------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("kind, values", [
    (pa.decimal128(18, 2), [Decimal("1.00"), Decimal("1.50"), Decimal("9.00"), None]),
    (pa.string(), ["1", "1.5", "nine", ""]),
])
def test_a_link_finds_its_row_from_another_type(world, kind, values):
    """A14. The value is changed to the type of the key there. 1.50 finds nothing."""
    world.put((1, "IN"), (2, "SE"))
    world.run(keyed())
    world.payments(*((n, v, DAY) for n, v in enumerate(values, 1)), card_type=kind)
    done = world.run(paid())
    links = world.links()
    assert links[1] == (number(1),) and links[2] == (None,) and links[4] == (None,)
    if kind != pa.string():
        assert links[3] == (number(9),)
    said = world.check(done, f"{SK}_match")
    assert said["status"] == "warned" and said["message"].startswith("2 rows have no match") and "1 row has no value" in said["message"]
    assert done["message"].endswith(f"1 check gives a warning: {SK}_match.")


def test_a_link_from_a_text_to_a_date(world):
    """A14"""
    world.put((1, "IN", 5, date(2026, 1, 5)))
    world.run(keyed(key=["changed_on"], history="scd1"))
    world.payments((1, "2026-01-05", DAY), (2, "2026-01-05 10:00:00", DAY), (3, "5 Jan", DAY), card_type=pa.string())
    world.run(paid({"on": {"changed_on": "card"}}))
    assert world.links() == {1: (number("2026-01-05"),), 2: (None,), 3: (None,)}


@pytest.mark.parametrize("sql_type, found", [("DATE", (number("2026-01-05"),)), ("TIMESTAMP", (None,))])
def test_a_link_from_a_date_or_a_time_to_a_date(world, sql_type, found):
    """A14. A time in the middle of a day is no date."""
    world.put((1, "IN", 5, date(2026, 1, 5)))
    world.run(keyed(key=["changed_on"], history="scd1"))
    world.payments((1, 1, datetime(2026, 1, 5, 10, tzinfo=UTC)))
    sql = f"SELECT p.payment_id, p.card, p.paid_at, CAST(p.paid_at AS {sql_type}) AS paid_on FROM p"
    world.run(paid({"on": {"changed_on": "paid_on"}}, sql=sql))
    assert world.links() == {1: found}


def test_a_link_does_not_need_the_other_table(world):
    """It can run first. The check says that it could not look."""
    modelling.save_model(world.settings, D, keyed())
    world.payments((1, 1, DAY))
    done = world.run(paid())
    assert world.links() == {1: (number(1),)}
    assert "no table yet" in world.check(done, f"{SK}_match")["message"]


def test_a_link_to_a_version_needs_the_other_table(world):
    """Versions that are only worked out for this run would get other numbers later."""
    modelling.save_model(world.settings, D, keyed())
    world.payments((1, 1, DAY))
    assert "Run payment_card first" in world.run(paid({"as_of": "paid_at"}), ok=False)["message"]


def test_a_link_can_stop_the_run_when_a_row_has_no_match(world):
    world.put((1, "IN"))
    world.run(keyed())
    world.payments((1, 1, DAY), (2, 7, DAY))
    done = world.run(paid({"no_match": "fail"}), ok=False)
    assert f"{SK}_match" in done["message"] and "1 row" in world.check(done, f"{SK}_match")["message"]


@pytest.mark.parametrize("change, message", [
    ({"model": "not_there"}, "not_there"),
    ({"on": {"country": "card"}}, "card_id"),
])
def test_a_link_that_cannot_work_says_why(local, change, message):
    local.put((1, "IN"))
    local.run(keyed())
    local.payments((1, 1, DAY))
    with pytest.raises(ModelError, match=message):
        modelling.save_model(local.settings, D, paid(change))


@pytest.mark.parametrize("change, message", [
    ({"on": {"card_id": "nothing"}}, "nothing, and this model has no such column"),
    ({"on": {"card_id": "paid_at"}}, "These do not fit"),
    ({"as_of": "card"}, "not a date or a time column"),
])
def test_a_link_from_a_column_that_does_not_fit(local, change, message):
    """The draft is saved, as any draft that does not build yet."""
    local.put((1, "IN"))
    local.run(keyed())
    local.payments((1, 1, DAY))
    assert message in modelling.save_model(local.settings, D, paid(change))["build_error"]
    assert message in local.run(paid(change), ok=False)["message"]


def test_what_the_form_proposes(local):
    local.put((1, "IN"))
    local.run(keyed())
    columns = [{"name": "payment_id", "type": "bigint"}, {"name": "payment_card", "type": "string"}, {"name": "paid_at", "type": "timestamp"}]
    found = modelling.link_options(local.settings, D, {**paid(), "columns": columns})
    assert found["surrogate_key"] == "card_payment_sk"
    models = {m["model"]: m for m in found["models"]}
    assert PAID not in models and models[SRC]["surrogate_key"] is None
    assert models[CARD] == {"model": CARD, "layer": "master", "surrogate_key": SK, "keeps_history": True,
                            "on": {"card_id": "payment_card"}, "fits": {"card_id": ["payment_id", "payment_card"]}}


def test_the_other_model_needs_a_surrogate_key(local):
    local.run(card())
    with pytest.raises(ModelError, match="Give payment_card a surrogate key first"):
        modelling.save_model(local.settings, D, paid())


def test_a_link_to_a_version_needs_history_there(local):
    local.put((1, "IN"))
    local.run(keyed(history="scd1", master_type="gold"))
    with pytest.raises(ModelError, match="keeps no history"):
        modelling.save_model(local.settings, D, paid({"as_of": "paid_at"}))


# A15: the version of that time -------------------------------------------------------------------------------------

def _two_versions(world):
    """Card 1 was in India and is now in the US. Returns the time at which it changed."""
    world.put((1, "IN", 5, date(2026, 2, 1)), (2, "SE", 5, date(2026, 2, 1)))
    world.run(keyed(versions={"starts": "changed_on"}))
    world.put((1, "US", 5, date(2026, 6, 1)), (2, "SE", 5, date(2026, 2, 1)))
    world.run()


def _country_then(world):
    by_version = {r[VERSION]: r["country"] for r in world.all()}
    return {k: by_version.get(v[0]) for k, v in world.links(VERSION).items()}


def test_a_link_as_of_a_time_finds_the_version_of_that_time(world):
    """A15"""
    _two_versions(world)
    at = [datetime(2026, 1, 1, tzinfo=UTC), datetime(2026, 3, 1, tzinfo=UTC), datetime(2026, 6, 1, tzinfo=UTC), DAY]
    world.payments(*((n, 1, t) for n, t in enumerate(at, 1)), (5, 2, DAY), (6, 9, DAY), (7, 1, None))
    done = world.run(paid({"as_of": "paid_at"}))
    assert _country_then(world) == {1: "IN", 2: "IN", 3: "US", 4: "US", 5: "SE", 6: None, 7: None}
    assert world.links()[4] == (number(1),) and world.links()[6] == (number(9),)
    said = world.check(done, f"{SK}_match")["message"]
    assert "1 row" in said and "before the first version" in said
    assert done["message"].startswith(("Audited", "Merge")) and world.latest(PAID, "base")[0].keys() >= {SK, VERSION}


def test_a_time_without_a_version_gives_none(world):
    """The card was gone for some months."""
    world.put((1, "IN", 5, date(2026, 2, 1)))
    world.run(keyed(versions={"starts": "changed_on"}))
    world.put()
    world.run()
    ended = next(r[TO] for r in world.all())
    world.put((1, "IN", 5, date(2026, 2, 1)))
    world.run()
    world.payments((1, 1, ended + timedelta(microseconds=1)), (2, 1, ended - timedelta(days=1)))
    start = max(r[FROM] for r in world.all())
    world.run(paid({"as_of": "paid_at"}))
    links = world.links(VERSION)
    assert links[2] != (None,) and (links[1] == (None,) or ended == start)


def test_two_links_to_one_model(world):
    _two_versions(world)
    world.payments((1, 1, DAY))
    data = paid({"as_of": "paid_at"})
    data["links"].append({"model": CARD, "column": "first_card_sk", "on": {"card_id": "payment_id"}, "as_of": "paid_at"})
    world.run(data)
    row = world.latest(PAID, "base")[0]
    assert row[SK] == row["first_card_sk"] and row[VERSION] == row["first_card_sk_version"] is not None


def test_a_new_version_there_builds_no_old_row_again(world):
    """Only the changed rows: the next build of all rows takes it."""
    _two_versions(world)
    world.payments((1, 1, DAY))
    data = paid({"as_of": "paid_at"})
    spec = ModelSpec.model_validate(data)
    options = modelling.changed_rows_options(world.settings, D, spec.model_dump(mode="json", exclude_none=True))
    assert options["possible"], options["reason"]


# The other parts of PRISM ------------------------------------------------------------------------------------------

def test_a_live_mart_has_the_same_key(world):
    world.put((1, "IN"))
    world.run(keyed())
    mart = {"domain": D, "model": "card_live", "layer": "mart", "key": [SK], "inputs": [{"ref": CARD, "alias": "c", "kind": "model",
            "read": "live"}], "build": {"mode": "sql", "sql": f"SELECT c.{SK}, c.country FROM c"}}
    modelling.save_model(world.settings, D, mart)
    assert "prism_number" in live_model.expanded(world.settings, modelling.load_model(world.settings, D, "card_live")[0]).build.sql
    with pytest.raises(ModelError, match="every version"):
        world.payments((1, 1, DAY))
        modelling.save_model(world.settings, D, paid({"as_of": "paid_at"}))
        modelling.save_model(world.settings, D, {**mart, "inputs": [{**mart["inputs"][0], "ref": PAID}]})


def test_the_page_gets_the_whole_number(local):
    """A browser would round it."""
    local.put((1, "IN"))
    local.run(keyed())
    row = modelling.model_data(local.settings, D, CARD)["rows"][0]
    assert row[SK] == str(number(1)) and row["card_id"] == 1
    versions = modelling.versions_of_row(local.settings, D, CARD, row["key_hash"])
    assert VERSION in versions["history"] and isinstance(versions["rows"][0][VERSION], str)


def test_the_sql_and_the_lineage_show_the_key(local):
    local.put((1, "IN"))
    local.run(keyed())
    detail = modelling.model_detail(local.settings, D, CARD)
    assert SK in detail["sql"] and {c["name"] for c in detail["spec"]["columns"]} >= {SK}
    table = next(t for t in lineage.graph(local.settings, D).tables.values() if t["name"] == CARD)
    assert SK in [c["name"] for c in table["columns"]]


def test_spark_sql_has_no_function_of_prism(local):
    local.put((1, "IN"))
    local.run(keyed())
    modelling.save_model(local.settings, D, paid({"as_of": "paid_at"}))
    for name in (CARD, PAID):
        text = modelling.spark_compiled(local.settings, modelling.load_model(local.settings, D, name)[0])["sql"]
        assert "prism_number" not in text.lower() and "conv(" in text.lower()


# Changes over time -------------------------------------------------------------------------------------------------

NEW_VERSION = {"new_logic": "new_version"}


def test_a_key_that_goes_and_comes_back_numbers_every_version(world):
    """The changes in between had no number."""
    world.put((1, "IN"))
    world.run(keyed())
    world.run(card())
    assert VERSION not in world.all()[0]
    for country in ("US", "SE"):
        world.put((1, country))
        world.run()
    world.run(keyed())
    rows = sorted(world.all(), key=lambda r: r[FROM])
    assert [r["country"] for r in rows] == ["IN", "US", "SE"] and {r[SK] for r in rows} == {number(1)}
    assert [r[VERSION] for r in rows] == [surrogate_keys.version_number(r["key_hash"], r[FROM]) for r in rows]
    world.payments((1, 1, rows[0][FROM]), (2, 1, rows[1][FROM]))
    world.run(paid({"as_of": "paid_at"}))
    assert _country_then(world) == {1: "IN", 2: "US"}


def test_a_change_of_the_surrogate_key_starts_no_version(world):
    world.put((1, "IN"))
    world.run(keyed(versions=NEW_VERSION))
    for data in (card(versions=NEW_VERSION), keyed(versions=NEW_VERSION), keyed(versions=NEW_VERSION, surrogate_key="other_sk"),
                 keyed(versions=NEW_VERSION, surrogate_key="other_sk", surrogate_key_type="text")):
        world.run(data)
        assert world.versions() == [(1, "IN", "Y")]
    assert world.all()[0]["other_sk"] == hashlib.sha256(b"1").hexdigest() and VERSION not in world.all()[0]


def test_history_and_the_key_in_one_save_start_no_version(world):
    world.put((1, "IN"), (2, "SE"))
    world.run(card(history="scd1"))
    world.put((1, "IN"), (2, "FI"))
    world.run(keyed())
    assert sorted(world.versions()) == [(1, "IN", "Y"), (2, "FI", "Y"), (2, "SE", "N")]


@pytest.mark.parametrize("load", [{"delete_missing": False}, {"pattern": "append"}])
def test_a_column_of_the_sql_with_the_name_of_the_key_is_no_number(world, load):
    world.put((1, "IN", 100), (2, "SE", 200))
    world.run(card(history="scd1", load=load, sql=f"SELECT s.card_id, s.country, s.limit_amount AS {SK} FROM s"))
    world.put((1, "IN", 100))
    world.run(keyed(history="scd1", load=load, sql="SELECT s.card_id, s.country FROM s"))
    assert {(r["card_id"], r[SK]) for r in world.latest()} == {(1, number(1)), (2, number(2))}


@pytest.mark.parametrize("load", [{"delete_missing": False}, {"pattern": "append"}])
def test_rows_that_the_run_does_not_build_get_their_number(world, load):
    """Also when the type of the key changes, as the message of a clash advises."""
    world.put((1, "IN"), (2, "SE"))
    world.run(card(history="scd1", load=load))
    world.put((1, "IN"))
    world.run(keyed(history="scd1", load=load))
    assert {(r["card_id"], r[SK]) for r in world.latest()} == {(1, number(1)), (2, number(2))}
    world.run(keyed(history="scd1", load=load, surrogate_key_type="text"))
    assert {(r["card_id"], r[SK]) for r in world.latest()} == {(n, hashlib.sha256(str(n).encode()).hexdigest()) for n in (1, 2)}


AS_DECIMAL = "SELECT CAST(s.card_id AS DECIMAL(10,2)) AS card_id, s.country FROM s"


@pytest.mark.parametrize("over", [{"load": {"delete_missing": False}}, {"load": {"pattern": "append"}}, {"history": "scd2"}])
def test_new_numbers_there_stop_a_run_that_keeps_old_links(world, over):
    """The links are whole numbers before and after, so the types do not show it."""
    world.put((1, "IN"), (2, "SE"))
    world.run(keyed(history="scd1"))
    world.payments((1, 1, DAY), (2, 2, DAY))
    world.run(paid(**over))
    world.run(keyed(history="scd1", sql=AS_DECIMAL))
    world.payments((1, 1, DAY))
    done = world.run(paid(**over), ok=False)
    assert f"{SK} that do not fit the surrogate key of {CARD} now. Nothing is written" in done["message"]
    assert world.links() == {1: (number(1),), 2: (number(2),)}


def test_a_link_that_goes_and_comes_back(world):
    """The old versions still have its numbers. They fit, or the run stops."""
    world.put((1, "IN"), (2, "SE"))
    world.run(keyed(history="scd1"))
    world.payments((1, 1, DAY))
    world.run(paid(history="scd2"))
    world.payments((1, 2, DAY))
    world.run(paid(history="scd2"))
    world.run(paid(history="scd2", links=[]))
    world.run(paid(history="scd2"))
    assert {(r["card"], r[SK]) for r in world.all(PAID, "base")} == {(1, number(1)), (2, number(2))}
    world.run(paid(history="scd2", links=[]))
    world.run(keyed(history="scd1", surrogate_key_type="text"))
    assert "Give the link another name" in world.run(paid(history="scd2"), ok=False)["message"]


def test_a_new_type_of_the_other_key_stops_a_run_that_keeps_old_links(world):
    world.put((1, "IN"))
    world.run(keyed(history="scd1"))
    world.payments((1, 1, DAY))
    world.run(paid(history="scd2"))
    world.run(keyed(history="scd1", surrogate_key_type="text"))
    assert "Give the link another name" in world.run(paid(history="scd2"), ok=False)["message"]
    world.run(paid({"column": "card_sk"}, history="scd2"))
    assert world.links("card_sk") == {1: (hashlib.sha256(b"1").hexdigest(),)}


def test_a_run_that_builds_all_rows_follows_the_other_key(world):
    world.put((1, "IN"))
    world.run(keyed(history="scd1"))
    world.payments((1, 1, DAY))
    world.run(paid())
    world.run(keyed(history="scd1", sql=AS_DECIMAL))
    world.run(paid())
    assert world.links() == {1: (number("1.00"),)}


def test_a_link_that_does_not_fit_any_more_can_be_corrected_on_its_page(local):
    local.put((1, "IN"))
    local.run(keyed(history="scd1"))
    local.payments((1, 1, DAY))
    data, _ = modelling.with_changed_rows(local.settings, D, paid())
    modelling.save_model(local.settings, D, data)
    assert changed_check.check(local.settings, D, PAID)["passed"]
    modelling.save_model(local.settings, D, keyed(history="scd1", key=["card_id", "country"]))
    assert not modelling.model_detail(local.settings, D, PAID)["changed_check"]["current"]
    assert "must give a column for each key column" in modelling.run_model(local.settings, D, PAID)["message"]
    assert not modelling.may_build_changed(local.settings, modelling.load_model(local.settings, D, PAID)[0])


def test_only_the_changed_rows_builds_all_after_a_change_of_the_other_key(local):
    """Else one card would have two numbers in one table."""
    local.put((1, "IN"), (2, "SE"))
    local.run(keyed(history="scd1"))
    modelling.save_model(local.settings, D, source_model("raw_payment"))
    local.put((10, "1"), (11, "2"), name="raw_payment")
    sql = "SELECT r.card_id AS payment_id, CAST(r.country AS BIGINT) AS card, r.changed_on AS paid_at FROM r"
    local.run({**pay_source(), "inputs": [{"ref": "raw_payment", "alias": "r", "kind": "model"}], "build": {"mode": "sql", "sql": sql},
               "load": {"pattern": "merge", "delete_missing": True, "rebuild": "changed"}})
    data, why = modelling.with_changed_rows(local.settings, D, paid())
    assert why is None
    modelling.save_model(local.settings, D, data)
    assert changed_check.check(local.settings, D, PAID)["passed"]
    local.run(data)
    assert modelling.may_build_changed(local.settings, modelling.load_model(local.settings, D, PAID)[0])
    local.run(keyed(history="scd1", sql=AS_DECIMAL))
    assert not modelling.may_build_changed(local.settings, modelling.load_model(local.settings, D, PAID)[0])
    local.run(data)
    assert local.links() == {10: (number("1.00"),), 11: (number("2.00"),)}


def test_a_draft_of_the_other_model_changes_no_link(local):
    _two_versions(local)
    modelling.publish_model(local.settings, D, CARD)
    local.payments((1, 1, DAY))
    local.run(paid({"as_of": "paid_at"}))
    before = local.links(SK, VERSION)
    for change in ({"surrogate_key_type": "text"}, {"surrogate_key": "c_sk"}):
        modelling.save_model(local.settings, D, keyed(versions={"starts": "changed_on"}, **change), keep_versions=True)
        local.run(paid({"as_of": "paid_at"}))
        assert local.links(SK, VERSION) == before


def test_history_that_is_turned_on_but_has_not_run(world):
    """The first run with history gives the same numbers."""
    world.put((1, "IN"))
    world.run(keyed(history="scd1"))
    modelling.save_model(world.settings, D, keyed(), keep_versions=True)
    world.payments((1, 1, DAY))
    world.run(paid({"as_of": "paid_at"}))
    world.run(keyed())
    assert world.links(VERSION) == {1: (world.all()[0][VERSION],)}


def test_a_link_does_not_use_an_input_with_a_filter(world):
    _two_versions(world)
    world.payments((1, 1, datetime(2026, 3, 1, tzinfo=UTC)))
    data = paid({"as_of": "paid_at"})
    data["inputs"].append({"ref": CARD, "alias": f"{CARD}_history", "kind": "model", "read": "history", "filter": "country = 'US'"})
    world.run(data)
    assert _country_then(world) == {1: "IN"}


def test_a_model_that_others_link_to_keeps_its_key(local):
    local.put((1, "IN"))
    local.run(keyed())
    modelling.save_model(local.settings, D, paid())
    assert modelling.model_users(local.settings, D, CARD) == [f"model {PAID}"]
    with pytest.raises(ModelError, match=f"still used by model {PAID}"):
        modelling.delete_model(local.settings, D, CARD)
    with pytest.raises(ModelError, match=f"{PAID} links to the surrogate key of {CARD}"):
        modelling.save_model(local.settings, D, card())


def test_an_older_draft_cannot_take_the_key_away(local):
    local.put((1, "IN"))
    local.run(keyed())
    modelling.publish_model(local.settings, D, CARD)
    modelling.save_model(local.settings, D, card())
    modelling.save_model(local.settings, D, paid())
    with pytest.raises(ModelError, match=f"{PAID} links to the surrogate key of {CARD}"):
        modelling.publish_model(local.settings, D, CARD)


def test_a_clash_with_a_key_that_is_gone_is_found(world, few_numbers):
    """Its old versions are still there, and a link to a version would find them."""
    a, b = [k for k in range(1, 30) if number(k) % 3 == 1][:2]
    world.put((a, "IN"))
    world.run(keyed())
    world.put()
    world.run()
    world.put((b, "SE"))
    assert f"{SK}_no_clash" in world.run(ok=False)["message"]


def test_an_expected_result_can_name_the_key(local):
    local.put((1, "IN"))
    example = {"name": "one", "inputs": {"s": [{"card_id": 1, "country": "IN"}]}, "expect": [{"card_id": 1, SK: number(1)}]}
    done = local.run(keyed(tests={"generated": ["key_unique"], "examples": [example]}))
    assert local.check(done, "one")["status"] == "passed"


# Texts that engines read in their own way --------------------------------------------------------------------------

ODD = ["1", "-1", "01", " 1", "1.0", "1.", "1_0", "1e3", "+1", "0x1", "-0", ".", "-", "1,000", "NaN", "9" * 30, "1\r", "1\n", "1\r\n", "\n1"]


def test_both_engines_read_a_text_as_the_same_number(world):
    world.put((1, "IN"))
    world.run(keyed())
    world.payments(*((n, v, DAY) for n, v in enumerate(ODD)), card_type=pa.string())
    world.run(paid())
    found = {ODD[k]: v[0] for k, v in world.links().items() if v[0] is not None}
    assert found == {"1": number(1), "01": number(1), "1.0": number(1), "1.": number(1), "-1": number(-1), "-0": number(0),
                     "9" * 30: number("9" * 30)}


def test_both_engines_read_a_text_as_the_same_date(world):
    odd = ["2026-01-05", "2026-1-5", "2026", "2026-02-30", "2026-01-05 00:00:00", "2026-01-05T00:00:00Z", "2026-01-05 00:00:00+05:30", "today", "2026-01-05\r", "2026-01-05\n"]
    world.put((1, "IN", 5, date(2026, 1, 5)))
    world.run(keyed(key=["changed_on"], history="scd1"))
    world.payments(*((n, v, DAY) for n, v in enumerate(odd)), card_type=pa.string())
    world.run(paid({"on": {"changed_on": "card"}}))
    assert {odd[k] for k, v in world.links().items() if v[0] is not None} == {odd[0], odd[4], odd[5]}
    assert {v[0] for v in world.links().values()} == {None, number("2026-01-05")}


def test_a_long_decimal_key(world):
    long = Decimal("123456789012345678901234567890.12")
    world.put((1, "IN"))
    world.run(keyed(sql=f"SELECT CAST('{long}' AS DECIMAL(38,2)) AS card_id, s.country FROM s", history="scd1"))
    world.payments((1, long, DAY), card_type=pa.decimal128(38, 2))
    world.run(paid())
    assert world.links() == {1: (number(long),)} and world.latest()[0][SK] == number(long)


def test_publish_to_aws_waits_for_lumen(settings):
    repo = DomainRepo(repo="a/b")
    for data in (keyed(history="scd1"), paid()):
        spec = ModelSpec.model_validate(data)
        assert "spec_field:model_history" in job_bundle.model_requires(spec, "glue_spark")
        reasons = job_bundle.model_reasons(settings, spec, "0.13.0", repo, "glue_spark")
        assert any("surrogate key" in r for r in reasons)
