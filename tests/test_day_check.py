"""The end of day check (D204), part 1: the numbers of the source against the numbers of the datalake."""

from __future__ import annotations

import csv
import json
import re
import sqlite3
import threading
import time
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from data.synthetic import qlik_cdc, sample_db
from prism.api.app import create_app
from prism.cli import main
from prism.connectors.file_csv import land_file
from prism.connectors.jdbc.extract import Connection
from prism.core import catalog, day_check, jdbc_source, job_bundle, register, sensitive_data
from prism.core.pipeline import run_file
from prism.core.run_control import RunControl
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec, parse_object_spec
from tests.conftest import payment_term_spec
from tests.test_spark_engine import spark_ok  # noqa: F401 (a fixture)

D = "finance_accounting"
TXN = "onetimetransaction"
DAY = date(2026, 12, 23)
NEXT = DAY + timedelta(days=1)
T0 = datetime(2026, 12, 23, 18, tzinfo=timezone.utc)
NAMED = {"totals": ["amount"], "by": "currency_code"}


@pytest.fixture
def sample(settings, monkeypatch):
    monkeypatch.setenv("PRISM_APS_URL", "")  # put back after the test, so no other test sees the sample database
    jdbc_source.use_sample(settings, D, "aps")
    return settings.root / jdbc_source.SAMPLE_DIR


def with_check(spec: ObjectSpec, **over) -> ObjectSpec:
    data = {**spec.model_dump(mode="json"), "day_check": NAMED, **over}
    return ObjectSpec.model_validate(data)


def incremental(spec: ObjectSpec) -> ObjectSpec:
    source = {**spec.source.model_dump(mode="json"), "extract": "incremental", "watermark_column": "updated_at"}
    return with_check(spec, load_mode="incremental_file", source=source)


def txn(settings) -> ObjectSpec:
    return catalog.load_object(settings, D, TXN)


def checked(settings, spec, day=DAY, **kw):
    return day_check.check_object(settings, spec, day, **kw)


def lines(result, name):
    return {ln["group"]: ln for ln in result["lines"] if ln["line"] == name}


def sql(sample, text, *params):
    with sqlite3.connect(sample / "finance.aps.db") as conn:
        return conn.execute(text, params).fetchall()


# The setting ------------------------------------------------------------------------------------------------------

def test_specs_without_the_setting_stay_as_they_are(settings):
    for spec in catalog.live_specs(settings, D):
        assert spec.day_check is None and "day_check" not in dump_object_spec(spec)


def test_the_setting_is_written_and_read_back(settings):
    spec = with_check(txn(settings))
    text = dump_object_spec(spec)
    assert "day_check:" in text and parse_object_spec(text) == spec
    assert with_check(spec, day_check={"totals": []}).day_check is None  # nothing named: left out


@pytest.mark.parametrize("block, message", [
    ({"totals": ["nope"]}, "unknown column"),
    ({"totals": ["status"]}, "must be a number"),
    ({"totals": ["amount", "amount"]}, "more than once"),
    ({"totals": ["amount"], "by": "nope"}, "unknown column"),
    ({"by": "currency_code"}, "at least one total"),
    ({"totals": ["amount"], "by": "transaction_ts"}, "cannot be a time"),
])
def test_a_wrong_setting_is_refused(settings, block, message):
    with pytest.raises(ValidationError, match=message):
        with_check(txn(settings), day_check=block)


def test_a_column_that_stays_in_staging_cannot_be_checked(settings):
    data = txn(settings).model_dump(mode="json")
    next(c for c in data["columns"] if c["name"] == "amount")["staging_only"] = True
    with pytest.raises(ValidationError, match="must go to the datalake"):
        ObjectSpec.model_validate({**data, "day_check": {"totals": ["amount"]}})


def test_the_setting_is_a_small_change_and_publish_says_it_is_new(settings):
    old, new = txn(settings), with_check(txn(settings))
    change = catalog.classify_change(old, new)
    assert change["kind"] == "compatible" and change["compatible"] == ["end of day check changed"]
    assert "`day_check`" in job_bundle.speed_notes(new)[0] and job_bundle.speed_notes(old) == []


# A database source --------------------------------------------------------------------------------------------------

def test_a_loaded_table_is_the_same_as_its_source(settings, sample):
    """A2: one count, and one total for each currency."""
    spec = with_check(txn(settings))
    assert catalog.run_object(settings, spec, business_date=DAY)[0]["status"] == "succeeded"
    result = checked(settings, spec)
    assert result["word"] == "same", result
    assert lines(result, "rows")[None] == {"line": "rows", "group": None, "source": "40", "target": "40",
                                           "difference": "0", "word": "same"}
    found = lines(result, "amount")
    in_source = {c: str(Decimal(str(a)).quantize(Decimal("0.01"))) for c, a in
                 sql(sample, "SELECT currency_code, SUM(amount) FROM onetimetransaction GROUP BY 1")}
    assert {g: ln["source"] for g, ln in found.items()} == in_source and len(found) > 1
    assert all(ln["word"] == "same" and ln["target"] == ln["source"] for ln in found.values())


def test_a_row_deleted_at_the_source_is_found_with_its_key(settings, sample):
    """A3: an incremental load never sees a delete, so the datalake has one row too many."""
    spec = incremental(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    gone = sql(sample, "SELECT MIN(transaction_id) FROM onetimetransaction")[0][0]
    sql(sample, "DELETE FROM onetimetransaction WHERE transaction_id = ?", gone)
    catalog.run_object(settings, spec, business_date=DAY)
    result = checked(settings, spec)
    assert result["word"] == "different"
    assert lines(result, "rows")[None]["difference"] == "1"
    assert result["keys"] == {"only_source": [], "only_target": [str(gone)], "more_source": 0, "more_target": 0}
    assert "1 row is only in the datalake" in result["reason"]


def test_rows_changed_after_the_load_are_named_as_source_moved(settings, sample):
    """A4: two updated rows and two new ones, and nothing else differs."""
    spec = incremental(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    sql(sample, "UPDATE onetimetransaction SET amount = amount + 10, updated_at = '2099-01-01 00:00:00' "
                "WHERE transaction_id IN (SELECT transaction_id FROM onetimetransaction LIMIT 2)")
    result = checked(settings, spec)
    assert result["word"] == "source_moved" and result["moved"] == 2
    assert "2 rows" in result["reason"]
    assert any(ln["difference"] != "0.00" for ln in lines(result, "amount").values())


def test_moved_rows_do_not_hide_a_real_difference(settings, sample):
    spec = incremental(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    ids = [r[0] for r in sql(sample, "SELECT transaction_id FROM onetimetransaction ORDER BY 1 LIMIT 3")]
    sql(sample, "UPDATE onetimetransaction SET updated_at = '2099-01-01 00:00:00' WHERE transaction_id = ?", ids[0])
    sql(sample, "DELETE FROM onetimetransaction WHERE transaction_id = ?", ids[1])
    result = checked(settings, spec)
    assert result["word"] == "different" and result["keys"]["only_target"] == [str(ids[1])]


def test_a_wrong_amount_with_the_same_count_is_found(settings, sample):
    spec = with_check(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    sql(sample, "UPDATE onetimetransaction SET amount = amount + 5 WHERE transaction_id = "
                "(SELECT MIN(transaction_id) FROM onetimetransaction WHERE currency_code = 'EUR')")
    result = checked(settings, spec)
    assert result["word"] == "different" and lines(result, "rows")[None]["word"] == "same"
    bad = [ln for ln in lines(result, "amount").values() if ln["word"] == "different"]
    assert [(ln["group"], ln["difference"]) for ln in bad] == [("EUR", "-5.00")]


def test_one_total_when_there_are_too_many_values(settings, sample, monkeypatch):
    monkeypatch.setattr(day_check, "MAX_GROUPS", 1)
    spec = with_check(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    result = checked(settings, spec)
    assert result["word"] == "same" and list(lines(result, "amount")) == [None]
    assert "more than 1 value" in result["reason"]


# What cannot be checked says why -------------------------------------------------------------------------------------

def test_not_checked_always_says_why(settings, sample):
    """A6: never Same without a look at both sides."""
    spec = with_check(txn(settings))
    never = checked(settings, spec)
    assert never["word"] == "not_checked" and "no load yet" in never["reason"] and never["lines"] == []
    catalog.run_object(settings, spec, business_date=DAY)
    other = checked(settings, spec, NEXT)
    assert other["word"] == "not_checked" and "2026-12-24" in other["reason"] and "2026-12-23" in other["reason"]
    catalog.run_object(settings, spec, business_date=NEXT, force=True)
    past = checked(settings, spec, DAY)
    assert past["word"] == "not_checked" and "2026-12-24" in past["reason"]
    settings.day_check = {"skip_sources": ["aps"]}
    skipped = checked(settings, spec, NEXT)
    assert skipped["word"] == "not_checked" and "skip_sources" in skipped["reason"]
    settings.day_check = {}
    jdbc_source.save_connection(settings, D, "aps", "")
    lost = checked(settings, spec, NEXT)
    assert lost["word"] == "not_checked" and "Connection tab" in lost["reason"]


def test_a_source_that_does_not_answer_is_not_checked(settings, sample):
    spec = with_check(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    sql(sample, "ALTER TABLE onetimetransaction RENAME TO other")
    result = checked(settings, spec)
    assert result["word"] == "not_checked" and "did not answer" in result["reason"]


def test_a_source_prism_cannot_ask_is_not_checked(settings):
    result = checked(settings, catalog.load_object(settings, D, "customer"))
    assert result["word"] == "not_checked" and "cannot compare" in result["reason"]


# Files ---------------------------------------------------------------------------------------------------------------

def put(settings, engine, spec, name, rows, n, day=DAY, **kw):
    """Land a payment term file with {id: days_due} and load it."""
    src = settings.root / "made" / name
    src.parent.mkdir(exist_ok=True)
    with src.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        extra = kw.pop("extra", [])
        w.writerow(["payment_term_id", "term_code", "days_due", "updated_at", *extra])
        w.writerows([k, f"T{k}", v, "2026-12-20 10:00:00", *extra] for k, v in rows.items())
    return run_file(settings, spec, land_file(settings, spec, src), engine, now=T0 + timedelta(minutes=n),
                    business_date=day, **kw)


def terms(**over):
    source = {"system": "aps", "connector": "file_csv", "location": "landing/finance_accounting/aps/terms",
              "file_pattern": "terms_*.csv"}
    return payment_term_spec(**{"source": source, "load_mode": "incremental_file",
                                "day_check": {"totals": ["days_due"]}, **over})


@pytest.fixture
def engine(settings):
    e = catalog.make_engine(settings, "local")
    yield e
    e.close()


def test_files_count_the_last_row_of_each_key(settings, engine):
    spec = terms()
    assert put(settings, engine, spec, "terms_1.csv", {1: 10, 2: 20}, 0, day=DAY - timedelta(days=1)).ok
    assert put(settings, engine, spec, "terms_2.csv", {2: 25, 3: 30}, 1).ok
    assert put(settings, engine, spec, "terms_3.csv", {3: 35, 4: 40}, 2).ok
    result = checked(settings, spec)
    assert result["word"] == "same", result
    assert lines(result, "rows")[None]["source"] == "3"  # 2, 3 and 4 landed on the day; 1 did not
    assert lines(result, "days_due")[None]["source"] == lines(result, "days_due")[None]["target"] == "100"
    assert put(settings, engine, spec, "terms_4.csv", {3: 99}, 3, day=NEXT).ok
    assert checked(settings, spec)["word"] == "same"  # a later file has the later value of key 3
    assert lines(checked(settings, spec, NEXT), "rows")[None]["source"] == "1"


def test_a_file_that_did_not_load_is_a_difference(settings, engine):
    spec = terms()
    put(settings, engine, spec, "terms_1.csv", {1: 10}, 0)
    src = settings.root / "made" / "terms_2.csv"
    src.write_text("payment_term_id,term_code,days_due,updated_at,extra\n1,T1,10,2026-12-20 10:00:00,x\n")
    stopped = run_file(settings, spec, land_file(settings, spec, src), engine, now=T0 + timedelta(minutes=5),
                       business_date=DAY)
    assert stopped.status == "stopped_schema_change"
    result = checked(settings, spec)
    assert result["word"] == "different" and "terms_2.csv" in result["reason"]


def test_a_full_file_is_compared_with_all_current_rows(settings, engine):
    spec = terms(load_mode="full_file")
    put(settings, engine, spec, "terms_1.csv", {1: 10, 2: 20, 3: 30}, 0, day=DAY - timedelta(days=1))
    put(settings, engine, spec, "terms_2.csv", {1: 10, 3: 31}, 1)
    result = checked(settings, spec)
    assert result["word"] == "same" and lines(result, "rows")[None]["target"] == "2"
    earlier = checked(settings, spec, DAY - timedelta(days=1))
    assert earlier["word"] == "not_checked" and "2026-12-23" in earlier["reason"]


def test_an_append_only_table_counts_every_landed_row(settings, engine):
    spec = terms(datalake={"history": "append"})
    put(settings, engine, spec, "terms_1.csv", {1: 10, 2: 20}, 0)
    put(settings, engine, spec, "terms_2.csv", {1: 11}, 1)
    result = checked(settings, spec)
    assert result["word"] == "same" and lines(result, "rows")[None]["source"] == "3"


def test_a_file_that_left_landing_is_not_checked(settings, engine):
    spec = terms()
    put(settings, engine, spec, "terms_1.csv", {1: 10}, 0)
    for p in settings.landing.rglob("terms_1.csv"):
        p.unlink()
    result = checked(settings, spec)
    assert result["word"] == "not_checked" and "terms_1.csv" in result["reason"]


def test_too_many_landed_rows_are_not_read_again(settings, engine, monkeypatch):
    spec = terms()
    put(settings, engine, spec, "terms_1.csv", {1: 10, 2: 20}, 0)
    monkeypatch.setattr(day_check, "MAX_ROWS", 1)
    result = checked(settings, spec)
    assert result["word"] == "not_checked" and "too many" in result["reason"]


def cdc_loaded(settings, spec, engine_name="local"):
    files = qlik_cdc.write_files(settings.root / "qlik")
    with catalog.engine_session(settings, engine_name) as engine:
        for i, name in enumerate(["initial", "changes"]):
            landed = land_file(settings, spec, Path(files[name]))
            assert run_file(settings, spec, landed, engine, now=T0 + timedelta(minutes=i), business_date=DAY).ok


def test_change_files_leave_out_deleted_keys(settings):
    """A5: ten keys landed, one of them was deleted."""
    spec = with_check(catalog.load_object(settings, D, "payment_in_transit"))
    cdc_loaded(settings, spec)
    result = checked(settings, spec)
    assert result["word"] == "same", result
    assert lines(result, "rows")[None]["source"] == "9"


def test_older_changes_that_land_late_are_not_a_difference(settings):
    """The load leaves out a change that is older than the datalake row, so the check leaves it out too."""
    spec = with_check(catalog.load_object(settings, D, "payment_in_transit"))
    cdc_loaded(settings, spec)
    first = next(p for p in catalog.landed_files(settings, spec) if "20261129" in p.name)
    with catalog.engine_session(settings) as engine:
        gone = {r["payment_id"] for r in engine.read_table(spec, "datalake") if r["op_type"] == "D"}
        with first.open(encoding="utf-8", newline="") as fh:
            rows = [r for r in csv.DictReader(fh) if int(r["payment_id"]) not in gone]
        late = settings.root / "late" / "payment_in_transit__ct_20261129T090000.csv"
        late.parent.mkdir()
        with late.open("w", encoding="utf-8", newline="") as fh:
            w = csv.DictWriter(fh, list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        assert run_file(settings, spec, land_file(settings, spec, late), engine, now=T0 + timedelta(days=1),
                        business_date=NEXT).ok
    result = checked(settings, spec, NEXT)
    assert result["word"] == "same", result
    # Only the keys whose newest change is the one in this file say something about it
    assert 0 < int(lines(result, "rows")[None]["source"]) < len(rows)


def test_a_key_deleted_by_a_newer_change_must_stay_gone(settings):
    spec = with_check(catalog.load_object(settings, D, "payment_in_transit"))
    landed = day_check._Landed(settings, spec, day_check._Plan([], None))
    landed.add(Path(qlik_cdc.write_files(settings.root / "qlik")["initial"]), counts=True)
    keys = sorted(landed.current())
    landed.leave_out_older({keys[0]: ("9" * 35, True), keys[1]: ("9" * 35, False), keys[2]: ("0", True)})
    assert keys[0] in landed.keys() and keys[0] not in landed.current()  # deleted since: it must not be current
    assert keys[1] not in landed.keys() and keys[2] in landed.current()


# Things that must not raise a false alarm, or hide a real one ----------------------------------------------------------

def test_a_check_during_a_load_waits_for_it(settings, engine):
    spec = terms()
    put(settings, engine, spec, "terms_1.csv", {1: 10, 2: 20}, 0)
    out = {}
    with catalog._run_lock:  # as a load holds it
        waiting = threading.Thread(target=lambda: out.update(checked(settings, spec)))
        waiting.start()
        time.sleep(0.3)
        put(settings, engine, spec, "terms_2.csv", {1: 99}, 1)
    waiting.join()
    assert out["word"] == "same" and lines(out, "days_due")[None]["source"] == "119"


def test_a_corrected_file_with_the_same_name_clears_the_stop(settings, engine):
    spec = terms()
    assert put(settings, engine, spec, "terms_1.csv", {1: 10}, 0, extra=["new"]).status == "stopped_schema_change"
    assert checked(settings, spec)["word"] == "not_checked"  # nothing loaded yet
    assert put(settings, engine, spec, "terms_1.csv", {1: 10}, 5).ok
    assert checked(settings, spec)["word"] == "same"


def test_a_file_that_was_written_over_is_not_read_as_the_old_one(settings, engine):
    spec = terms(datalake={"history": "append"})
    put(settings, engine, spec, "terms_1.csv", {1: 10, 2: 20}, 0)
    put(settings, engine, spec, "terms_1.csv", {1: 11, 2: 20, 3: 30}, 1)
    result = checked(settings, spec)
    assert result["word"] == "not_checked" and "terms_1.csv" in result["reason"]


def test_capital_letters_do_not_split_a_total(settings, sample):
    """Some databases see eur and EUR as one value, and the datalake keeps both."""
    ddl = sql(sample, "SELECT sql FROM sqlite_master WHERE name = 'onetimetransaction'")[0][0]
    sql(sample, "ALTER TABLE onetimetransaction RENAME TO old")
    sql(sample, re.sub(r"(currency_code\s+\w+(\(\d+\))?)", r"\1 COLLATE NOCASE", ddl))
    sql(sample, "INSERT INTO onetimetransaction SELECT * FROM old")
    sql(sample, "UPDATE onetimetransaction SET currency_code = 'eur' WHERE transaction_id = "
                "(SELECT MIN(transaction_id) FROM onetimetransaction WHERE currency_code = 'EUR')")
    spec = with_check(txn(settings))
    assert catalog.run_object(settings, spec, business_date=DAY)[0]["status"] == "succeeded"
    assert checked(settings, spec)["word"] == "same"


def test_the_source_adds_exact_decimals():
    """Floating point columns add up to 250431225.0500003, so each value is made a decimal before it is added."""
    seen = []

    class Cursor:
        def execute(self, text, *params):
            seen.append((text, params))

        def fetchmany(self, n):
            return [("EUR", 2, Decimal("3.50"))]

        def close(self):
            pass

    class Driver:
        quote = staticmethod(lambda n: f'"{n}"')
        placeholder = staticmethod(lambda: "?")
        exact_cursor = staticmethod(lambda conn: Cursor())  # Oracle asks for decimals here

    rows = Connection(Driver(), None).numbers("aps", "txn", {"amount": 2}, by="ccy", upto=("changed", 5), limit=9)
    assert rows == [("EUR", 2, Decimal("3.50"))]
    assert seen == [('SELECT "ccy" AS "group_value", COUNT(*) AS "row_count", SUM(CAST("amount" AS DECIMAL(38, 2))) AS "total_1" FROM "aps"."txn" '
                     'WHERE ("changed" <= ? OR "changed" IS NULL) GROUP BY "ccy"', ((5,),))]


def test_a_bad_new_row_neither_hides_a_difference_nor_shows_its_value(settings, sample):
    data = incremental(txn(settings)).model_dump(mode="json")
    label = next(k for k, v in sensitive_data.load_scheme(settings).labels.items() if v == "hide")
    next(c for c in data["columns"] if c["name"] == "transaction_id")["classification"] = label
    spec = ObjectSpec.model_validate(data)
    sql(sample, "CREATE TABLE loose AS SELECT * FROM onetimetransaction")
    sql(sample, "DROP TABLE onetimetransaction")
    sql(sample, "ALTER TABLE loose RENAME TO onetimetransaction")
    catalog.run_object(settings, spec, business_date=DAY)
    sql(sample, "DELETE FROM onetimetransaction WHERE transaction_id IN (SELECT transaction_id FROM onetimetransaction LIMIT 3)")
    sql(sample, "INSERT INTO onetimetransaction (transaction_id, amount, currency_code, updated_at) "
                "VALUES ('SECRET-K1234567', 5, 'EUR', '2099-01-01 00:00:00')")
    result = checked(settings, spec)
    assert result["word"] == "different" and result["keys"]["only_target"] == ["hidden"] * 3
    assert "SECRET" not in json.dumps(result)


def test_a_key_list_that_fails_does_not_hide_the_difference(settings, sample, monkeypatch):
    spec = incremental(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    sql(sample, "DELETE FROM onetimetransaction WHERE transaction_id = (SELECT MIN(transaction_id) FROM onetimetransaction)")

    def broken(self, *a, **k):
        yield (1,)
        raise TimeoutError("server db01 closed the connection")

    monkeypatch.setattr(Connection, "keys", broken)
    result = checked(settings, spec)
    assert result["word"] == "different" and result["keys"] is None and "db01" not in result["reason"]


def test_errors_of_the_database_stay_in_the_log(settings, sample, caplog):
    spec = with_check(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    jdbc_source.save_connection(settings, D, "aps", "sqlite:///gone/finance.db")
    result = checked(settings, spec)
    assert result["word"] == "not_checked" and "gone" not in result["reason"] and "did not answer" in result["reason"]
    assert "gone" in caplog.text


def test_append_only_change_data_counts_every_landed_row(settings):
    """The datalake keeps the before-images of such a table too."""
    spec = with_check(catalog.load_object(settings, D, "payment_in_transit"), datalake={"history": "append"})
    cdc_loaded(settings, spec)
    assert checked(settings, spec)["word"] == "same"


def test_an_empty_full_file_is_a_difference(settings, engine):
    spec = terms(load_mode="full_file")
    put(settings, engine, spec, "terms_1.csv", {1: 10, 2: 20}, 0)
    assert put(settings, engine, spec, "terms_2.csv", {}, 1).status == "stopped_empty_file"
    result = checked(settings, spec)
    assert result["word"] == "different" and "terms_2.csv" in result["reason"]


def test_an_empty_file_of_changes_has_nothing_to_compare(settings, engine):
    spec = terms()
    put(settings, engine, spec, "terms_1.csv", {1: 10, 2: 20}, 0)
    put(settings, engine, spec, "terms_2.csv", {}, 1)
    assert checked(settings, spec)["word"] == "same"
    put(settings, engine, spec, "terms_3.csv", {}, 2, day=NEXT)
    result = checked(settings, spec, NEXT)
    assert result["word"] == "not_checked" and "no rows" in result["reason"]


def test_a_source_table_that_was_emptied_is_a_difference(settings, sample):
    spec = with_check(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    sql(sample, "DELETE FROM onetimetransaction")
    assert catalog.run_object(settings, spec, business_date=NEXT)[0]["status"] == "stopped_empty_file"
    result = checked(settings, spec, NEXT)
    assert result["word"] == "different" and "did not load" in result["reason"]
    assert (lines(result, "rows")[None]["source"], lines(result, "rows")[None]["target"]) == ("0", "40")


def test_rows_with_a_blank_flag_are_current(settings, engine):
    """A table that was append-only for a time has rows with no flag. The loads see them as current."""
    kept, now = terms(datalake={"history": "append"}), terms(load_mode="full_file")
    put(settings, engine, now, "terms_0.csv", {9: 1}, 0, day=DAY - timedelta(days=2))
    put(settings, engine, kept, "terms_1.csv", {1: 10, 2: 20}, 1, day=DAY - timedelta(days=1))
    put(settings, engine, now, "terms_2.csv", {1: 10, 2: 20, 3: 30}, 2)
    result = checked(settings, now)
    assert result["word"] == "same" and lines(result, "rows")[None]["target"] == str(engine.count_current(now)) == "3"


def test_a_table_that_was_append_only_until_now_can_be_checked(settings, engine):
    put(settings, engine, terms(datalake={"history": "append"}), "terms_1.csv", {1: 10, 2: 20}, 1)
    assert checked(settings, terms())["word"] == "same"


@pytest.mark.parametrize("action, shown", [("mask", ["rows", "amount"]), ("hide", ["rows"])])
def test_the_amounts_of_a_sensitive_column_are_not_split(settings, sample, action, shown):
    data = with_check(txn(settings), day_check={"totals": ["amount"], "by": "transaction_id"}).model_dump(mode="json")
    label = next(k for k, v in sensitive_data.load_scheme(settings).labels.items() if v == action)
    next(c for c in data["columns"] if c["name"] == "amount")["classification"] = label
    spec = ObjectSpec.model_validate(data)
    catalog.run_object(settings, spec, business_date=DAY)
    result = checked(settings, spec)
    assert [ln["line"] for ln in result["lines"]] == shown and "sensitive" in result["reason"]


def test_a_table_deleted_during_the_check_keeps_no_result(loaded, monkeypatch):
    real = day_check.check_object

    def deletes(settings, spec, *a):
        out = real(settings, spec, *a)
        monkeypatch.setattr(catalog, "load_object", lambda *a, **k: (_ for _ in ()).throw(catalog.NotFound("gone")))
        return out

    monkeypatch.setattr(day_check, "check_object", deletes)
    day_check.check(loaded, D, DAY, only=[TXN])
    assert RunControl(loaded.warehouse).day_checks(D) == []


# Keys ----------------------------------------------------------------------------------------------------------------

def test_a_labelled_key_is_masked(settings, sample):
    data = incremental(txn(settings)).model_dump(mode="json")
    label = next(k for k, v in sensitive_data.load_scheme(settings).labels.items() if v == "mask")
    next(c for c in data["columns"] if c["name"] == "transaction_id")["classification"] = label
    spec = ObjectSpec.model_validate(data)
    catalog.run_object(settings, spec, business_date=DAY)
    gone = sql(sample, "SELECT MIN(transaction_id) FROM onetimetransaction")[0][0]
    sql(sample, "DELETE FROM onetimetransaction WHERE transaction_id = ?", gone)
    result = checked(settings, spec)
    assert result["keys"]["only_target"] == ["9" * len(str(gone))]


def test_at_most_twenty_keys_are_kept(settings, sample):
    spec = incremental(txn(settings))
    catalog.run_object(settings, spec, business_date=DAY)
    sql(sample, "DELETE FROM onetimetransaction WHERE transaction_id IN "
                "(SELECT transaction_id FROM onetimetransaction LIMIT 25)")
    keys = checked(settings, spec)["keys"]
    assert len(keys["only_target"]) == 20 and keys["more_target"] == 5


# The whole domain, and what is kept ----------------------------------------------------------------------------------

@pytest.fixture
def loaded(settings, sample):
    catalog.run_object(settings, txn(settings), business_date=DAY)
    return settings


def test_a_second_check_of_the_day_replaces_the_first(loaded, sample):
    """A7."""
    first = day_check.check(loaded, D, DAY)
    row = next(t for t in first["tables"] if t["name"] == TXN)
    assert row["word"] == "same" and first["summary"]["same"] == 1
    assert first["summary"]["not_checked"] == len(first["tables"]) - 1
    sql(sample, "DELETE FROM onetimetransaction WHERE transaction_id = (SELECT MIN(transaction_id) FROM onetimetransaction)")
    day_check.check(loaded, D, DAY, only=[TXN])
    view = day_check.view(loaded, D, DAY)
    rows = [t for t in view["tables"] if t["name"] == TXN]
    assert [r["word"] for r in rows] == ["different"] and rows[0]["history"][-1] == {"date": "2026-12-23",
                                                                                      "word": "different"}
    kept = [r for r in RunControl(loaded.warehouse).table("day_check") if r["name"] == TXN]
    assert len(kept) == 1
    assert view["suggested_date"] == "2026-12-23"
    assert day_check.view(loaded, D, NEXT)["tables"][0]["word"] is None  # no check yet on that day


def test_an_unknown_table_is_refused(loaded):
    with pytest.raises(catalog.NotFound, match="nope"):
        day_check.check(loaded, D, DAY, only=["nope"])


def test_the_check_changes_no_table(loaded):
    """A14."""
    def saves():
        return {str(p): p.stat().st_mtime_ns for p in loaded.warehouse.rglob("*") if p.is_file()
                and "_prism" not in p.parts and p.suffix in (".parquet", ".json", ".avro")}

    before = saves()
    day_check.check(loaded, D, DAY)
    assert before and saves() == before


def test_the_results_follow_a_renamed_object_and_go_with_a_deleted_one(loaded):
    day_check.check(loaded, D, DAY, only=[TXN])
    rc = RunControl(loaded.warehouse)
    rc.rename_day_checks(D, TXN, "card_payment", "fin_aps_card_payment")
    assert [(r["name"], r["table_name"]) for r in rc.day_checks(D)] == [("card_payment", "fin_aps_card_payment")]
    rc.forget_day_checks(D, "card_payment")
    assert rc.day_checks(D) == []


def test_the_register_shows_the_last_word(loaded):
    assert all(t["day_check"] is None for t in register.register(loaded, D)["tables"])
    day_check.check(loaded, D, DAY, only=[TXN])
    rows = {(t["layer"], t["name"]): t for t in register.register(loaded, D)["tables"]}
    assert rows[("datalake", TXN)]["day_check"] == {"word": "same", "date": "2026-12-23"}
    assert rows[("base", TXN)]["day_check"] is None  # its base copy is not checked yet


def test_export(loaded):
    day_check.check(loaded, D, DAY, only=[TXN])
    data = json.loads(day_check.export(loaded, D, "json", DAY))
    assert data["contract"] == "prism-day-check/v1" and data["business_date"] == "2026-12-23"
    first = next(r for r in data["lines"] if r["name"] == TXN)
    assert (first["line"], first["source"], first["target"], first["word"]) == ("rows", "40", "40", "same")
    rows = list(csv.DictReader(day_check.export(loaded, D, "csv", DAY).splitlines()))
    assert [r["line"] for r in rows if r["name"] == TXN] == ["rows"]


def test_api(loaded, tmp_path):
    client = TestClient(create_app(loaded, web_dist=tmp_path / "no-dist"))
    path = f"/api/domains/{D}/day-check"
    done = client.post(path, json={"business_date": "2026-12-23", "tables": [TXN]})
    assert done.status_code == 200, done.text
    view = client.get(path, params={"date": "2026-12-23"}).json()
    assert next(t for t in view["tables"] if t["name"] == TXN)["word"] == "same"
    assert client.get(path).json()["business_date"] == "2026-12-23"  # the last day with a load
    assert client.post(path, json={"tables": ["nope"]}).status_code == 404
    assert client.get("/api/domains/nope/day-check").status_code == 404
    file = client.get(path + "/export", params={"format": "csv", "date": "2026-12-23"})
    assert file.status_code == 200 and "day-check" in file.headers["content-disposition"]


def test_cli_ends_with_1_when_a_line_is_different(loaded, sample, monkeypatch, capsys):
    """A9."""
    monkeypatch.setattr("prism.cli.load_settings", lambda *a, **k: loaded)
    args = ["day-check", D, "--date", "2026-12-23", "--table", TXN]
    assert main(args) == 0
    assert "Same" in capsys.readouterr().out
    sql(sample, "DELETE FROM onetimetransaction WHERE transaction_id = (SELECT MIN(transaction_id) FROM onetimetransaction)")
    assert main(args) == 1
    out = capsys.readouterr().out
    assert "Different" in out and TXN in out and "40" in out and "39" in out
    assert main(["day-check", D, "--table", "nope"]) == 2


# Spark ---------------------------------------------------------------------------------------------------------------

def test_both_engines_give_the_same_answer(spark_ok, settings, sample):  # noqa: F811
    """A13: the engine of the last load is used without a setting."""
    table, feed = with_check(txn(settings)), with_check(catalog.load_object(settings, D, "payment_in_transit"))
    found = {}
    for name in ("local", "spark"):
        catalog.run_object(settings, table, business_date=DAY, engine=name)
        cdc_loaded(settings, feed, name)
        found[name] = [checked(settings, s) for s in (table, feed)]
        assert [r["engine"] for r in found[name]] == [name, name]
    strip = [[{**r, "engine": ""} for r in found[n]] for n in found]
    assert strip[0] == strip[1]
    assert [r["word"] for r in found["spark"]] == ["same", "same"]
