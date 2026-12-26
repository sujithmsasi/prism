"""Rows that wait in staging (D212): a load stops there, a live mart reads them, and the next load takes them along."""

from __future__ import annotations

import csv
import random
from datetime import date, datetime, timedelta, timezone

import duckdb
import pytest
from fastapi.testclient import TestClient

from data.synthetic import dms_cdc, qlik_cdc
from prism.api.app import create_app
from prism.cli import main
from prism.connectors.file_csv import land_file
from prism.core import (catalog, checks, day_check, jdbc_source, lifecycle, live_model, modelling, pipeline,
                        standard_columns, waiting)
from prism.core.pipeline import WAITING, run_file
from prism.core.run_control import RunControl
from tests.test_day_check import incremental, sample, sql  # noqa: F401 (sample is a fixture)
from tests.test_day_check_models import DAY, TXN, D, checked, small
from tests.test_live_mart import live, publish, run
from tests.test_register import publish_object
from tests.test_spark_engine import spark_ok  # noqa: F401 (a fixture)

CDC = "payment_in_transit"
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
COLUMNS = ("payment_id", "transit_status", "amount")


class Feed:
    """Change files for payments, each with a later time than the one before."""

    def __init__(self, settings, tmp_path, engine=None):
        self.settings, self.dir, self.engine, self.n = settings, tmp_path, engine, 0
        self.spec = catalog.load_object(settings, D, CDC)
        self.row = qlik_cdc.feeds()["initial"][0]

    def file(self, *changes):
        """`changes`: (operation, payment, status, amount), in this order."""
        self.n += 1
        at = T0 + timedelta(minutes=self.n)
        path = self.dir / f"{CDC}__ct_{at:%Y%m%dT%H%M%S}.csv"
        with path.open("w", newline="", encoding="utf-8") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(self.row))
            writer.writeheader()
            for i, (op, pay, status, amount) in enumerate(changes):
                writer.writerow({**self.row, "payment_id": pay, "payment_reference": f"P{pay}", "transit_status": status, "amount": amount,
                                 "header__change_oper": op, "header__change_seq": f"{at:%Y%m%d%H%M%S}00{i:019d}",
                                 "header__operation": {"I": "INSERT", "U": "UPDATE", "D": "DELETE", "B": "BEFOREIMAGE"}[op],
                                 "header__timestamp": f"{at:%Y-%m-%d %H:%M:%S}.000000"})
        return land_file(self.settings, self.spec, path)

    def load(self, *changes, to=None, **kw):
        path = self.file(*changes)
        with catalog.engine_session(self.settings, self.engine) as engine:
            return run_file(self.settings, self.spec, path, engine, business_date=DAY, staging_only=to == "staging", **kw)

    def lake(self):
        with catalog.engine_session(self.settings, self.engine) as engine:
            found = [r for r in engine.read_table(self.spec, "datalake") if engine.is_current(r)]
        return sorted(tuple(str(r[c]) for c in COLUMNS) for r in found)

    def live(self):
        return live_rows(self.settings, CDC, self.engine)


@pytest.fixture
def feed(settings, tmp_path):
    return Feed(settings, tmp_path)


def mart(name="transit_live", ref=CDC, columns=COLUMNS, key="payment_id", **over) -> dict:
    """A mart that reads an object live, without a model in between."""
    return {**live(name, f"SELECT {', '.join('m.' + c for c in columns)} FROM m", ref, key=(key,), **over),
            "inputs": [{"ref": ref, "alias": "m", "kind": "object", "read": "live"}]}


def live_rows(settings, ref, engine=None, columns=COLUMNS, key="payment_id"):
    found = modelling.preview(settings, D, mart(ref=ref, columns=columns, key=key), limit=10_000, engine=engine)
    assert found["ok"], found
    return sorted(tuple(str(r[c]) for c in columns) for r in found["rows"])


# A11: a load that stops at staging --------------------------------------------------------------------------------

def test_the_live_mart_has_the_waiting_rows_and_the_datalake_does_not(feed):
    feed.load(("I", 1, "initiated", 10), ("I", 2, "initiated", 20))
    result = feed.load(("U", 1, "settled", 11), ("I", 3, "initiated", 30), to="staging")
    assert result.status == WAITING and result.ok and result.rows["staging"] == 2 and "datalake" not in result.rows
    assert feed.lake() == [("1", "initiated", "10.00"), ("2", "initiated", "20.00")]
    assert feed.live() == [("1", "settled", "11.00"), ("2", "initiated", "20.00"), ("3", "initiated", "30.00")]
    about = catalog.waiting_batches(feed.settings, feed.spec)
    assert about["can_wait"] and about["rows"] == 2 and about["since"] and [b["rows"] for b in about["batches"]] == [2]


def test_the_first_load_of_an_object_can_wait_too(feed):
    feed.load(("I", 1, "initiated", 10), to="staging")
    assert feed.live() == [("1", "initiated", "10.00")]


def test_a_mart_that_reads_a_saved_or_a_current_input_does_not_see_them(feed):
    feed.load(("I", 1, "initiated", 10))
    feed.load(("U", 1, "settled", 11), to="staging")
    data = mart()
    data["inputs"][0]["read"] = "current"
    data["load"].pop("run_after_load", None)
    assert [r["transit_status"] for r in modelling.preview(feed.settings, D, data)["rows"]] == ["initiated"]


def test_a_live_mart_over_a_model_reads_them_too(feed):
    feed.load(("I", 1, "initiated", 10))
    publish(feed.settings, small("open_payments", "SELECT p.transit_status, SUM(p.amount) AS amount FROM p GROUP BY 1", ("transit_status",),
                                 layer="master", inputs=[{"ref": CDC, "alias": "p"}]))
    publish(feed.settings, live_model.make(feed.settings, D, "open_payments", values=["amount"])["spec"])
    feed.load(("U", 1, "settled", 11), ("I", 2, "settled", 5), to="staging")
    run(feed.settings, "open_payments_live")
    got = modelling.model_data(feed.settings, D, "open_payments_live")["rows"]
    assert [(r["transit_status"], str(r["amount"])) for r in got] == [("settled", "16.00")]


# A12: the same rows as the datalake after it took them ------------------------------------------------------------

@pytest.mark.parametrize("seed", range(10))
def test_random_changes_give_the_rows_that_the_datalake_will_have(feed, seed):
    """60 rounds of inserts, updates, deletes and old values; in each, one to three batches wait. The batch and the load time of
    each row are the same too."""
    rng, alive = random.Random(seed), {}
    every = (*COLUMNS, feed.settings.col("batch_id"), feed.settings.col("load_timestamp"))

    def changes():
        out = []
        for _ in range(rng.randint(1, 6)):
            pay = rng.randint(1, 12)
            if pay not in alive:
                alive[pay] = ("initiated", rng.randint(1, 99))
                out.append(("I", pay, *alive[pay]))
            elif rng.random() < 0.35:
                out.append(("D", pay, *alive.pop(pay)))
            else:
                if rng.random() < 0.5:
                    out.append(("B", pay, *alive[pay]))
                alive[pay] = (rng.choice(["in_transit", "settled", "returned"]), rng.randint(1, 99))
                out.append(("U", pay, *alive[pay]))
        return out

    for n in range(6):
        for _ in range(rng.randint(1, 3)):
            assert feed.load(*changes(), to="staging").status == WAITING
        seen, whole = feed.live(), live_rows(feed.settings, CDC, columns=every)
        assert seen == sorted((str(k), s, f"{a}.00") for k, (s, a) in alive.items()), n
        for done in catalog.load_waiting(feed.settings, feed.spec):
            assert done["status"] == "succeeded", done["message"]
        assert feed.lake() == seen and live_rows(feed.settings, CDC, columns=every) == whole, n


def test_files_and_extracts_use_the_row_that_arrived_last(settings, sample):  # noqa: F811
    """An incremental extract has no sequence: a later batch has the later value."""
    changed = incremental(catalog.load_object(settings, D, TXN)).model_dump(mode="json")
    publish_object(settings, TXN, source=changed["source"], load_mode=changed["load_mode"])
    spec = catalog.load_object(settings, D, TXN)
    columns, key = ("transaction_id", "amount"), "transaction_id"
    catalog.run_object(settings, spec, business_date=DAY)
    for amount in (111, 222):
        sql(sample, f"UPDATE onetimetransaction SET amount = {amount}, updated_at = '2026-12-2{amount // 111 + 4} 10:00:00' "
                    "WHERE transaction_id = (SELECT MIN(transaction_id) FROM onetimetransaction)")
        out = catalog.run_object(settings, spec, business_date=DAY, to="staging")
        assert [r["status"] for r in out] == [WAITING] and out[0]["rows"]["staging"] == 1  # the watermark moved on
    seen = live_rows(settings, TXN, columns=columns, key=key)
    assert "222.00" in {a for _, a in seen} and "111.00" not in {a for _, a in seen}
    catalog.load_waiting(settings, spec)
    assert live_rows(settings, TXN, columns=columns, key=key) == seen
    assert catalog.run_object(settings, spec, business_date=DAY)[0]["status"] == "skipped_already_loaded"
    assert jdbc_source.watermark(settings, spec) is not None


# A13: a batch that failed its tests -------------------------------------------------------------------------------

def test_a_batch_that_fails_its_staging_tests_is_never_read(feed):
    feed.load(("I", 1, "initiated", 10))
    bad = feed.load(("U", 1, "settled", "not a number"), to="staging")
    assert bad.status == "stopped_tests_failed"
    assert feed.live() == [("1", "initiated", "10.00")] and not catalog.waiting_batches(feed.settings, feed.spec)["batches"]
    good = feed.load(("U", 1, "in_transit", 12), to="staging")
    assert good.status == WAITING and feed.live() == [("1", "in_transit", "12.00")]


# A14: a load at the same moment -----------------------------------------------------------------------------------

@pytest.mark.parametrize("moment", ["before", "after"])
def test_a_load_between_the_two_reads_counts_nothing_twice(feed, monkeypatch, moment):
    """The datalake takes the waiting batch, and a newer file, while a live run reads."""
    feed.load(("I", 1, "initiated", 10), ("I", 2, "initiated", 20))
    feed.load(("U", 1, "in_transit", 11), to="staging")
    really, done = waiting.pinned, []

    def at_the_same_moment(*args):
        if moment == "after":
            got = really(*args)
        if not done:
            done.append(feed.load(("U", 1, "settled", 12), ("D", 2, "initiated", 20), ("I", 3, "initiated", 30)))
        return got if moment == "after" else really(*args)

    monkeypatch.setattr(waiting, "pinned", at_the_same_moment)
    assert feed.live() == [("1", "settled", "12.00"), ("3", "initiated", "30.00")]
    assert done[0].status == "succeeded"


# A15: the next load takes them ------------------------------------------------------------------------------------

def test_the_next_load_takes_all_waiting_batches_in_order(feed):
    feed.load(("I", 1, "initiated", 10))
    ids = [feed.load(*c, to="staging").batch_id for c in
           ([("U", 1, "in_transit", 11)], [("D", 1, "in_transit", 11)], [("I", 1, "initiated", 12), ("I", 2, "initiated", 20)])]
    last = feed.load(("U", 1, "settled", 13))
    assert last.status == "succeeded"
    assert feed.lake() == feed.live() == [("1", "settled", "13.00"), ("2", "initiated", "20.00")]
    assert not catalog.waiting_batches(feed.settings, feed.spec)["batches"]
    runs = {r["batch_id"]: r for r in catalog.runs_for(feed.settings, feed.spec)}
    assert len(runs) == 5 and all(r["status"] == "succeeded" and "datalake" in r["rows"] for r in runs.values())
    assert all(runs[i]["staged"] < runs[i]["finished"] for i in ids)
    with catalog.engine_session(feed.settings) as engine:
        history = [r["transit_status"] for r in sorted(engine.read_table(feed.spec, "datalake"), key=lambda r: r["header__change_seq"])
                   if r["payment_id"] == 1]
        base = engine.read_table(feed.spec, "base")
    assert history == ["initiated", "in_transit", "in_transit", "initiated", "settled"]  # each change is a version
    assert sorted((r["payment_id"], r["transit_status"]) for r in base) == [(1, "settled"), (2, "initiated")]


def test_run_now_loads_a_file_that_waits_and_not_again(feed):
    feed.load(("I", 1, "initiated", 10), to="staging")
    again = catalog.run_object(feed.settings, feed.spec, to="staging")
    assert [r["status"] for r in again] == ["skipped_already_loaded"] and "waits in staging" in again[0]["message"]
    out = catalog.run_object(feed.settings, feed.spec)
    assert [(r["status"], r["rows"]["datalake"]) for r in out] == [("succeeded", 1)] and feed.lake() == [("1", "initiated", "10.00")]
    assert catalog.run_object(feed.settings, feed.spec)[0]["status"] == "skipped_already_loaded"


def test_a_waiting_batch_that_does_not_load_stops_the_next_one(feed, monkeypatch):
    """The order must stay, so the next file does not go first, and nothing is lost."""
    from prism.engine.local_iceberg import LocalIcebergEngine

    feed.load(("I", 1, "initiated", 10))
    feed.load(("U", 1, "in_transit", 11), to="staging")
    monkeypatch.setattr(LocalIcebergEngine, "merge_datalake", lambda *a, **kw: 1 / 0)
    stopped = feed.load(("U", 1, "settled", 12))
    assert stopped.status == "failed" and "wait in staging" in stopped.message
    monkeypatch.undo()
    assert feed.lake() == [("1", "initiated", "10.00")] and feed.live() == [("1", "in_transit", "11.00")]
    assert [r["status"] for r in catalog.run_object(feed.settings, feed.spec)][-1] == "succeeded"
    assert feed.lake() == [("1", "settled", "12.00")]


# Which objects, and what a person sees ----------------------------------------------------------------------------

@pytest.mark.parametrize("name, reason", [(TXN, "full"), ("customer", "JSON"), ("eft_beneficiary", "full")])
def test_objects_that_cannot_wait_say_why(settings, name, reason):
    spec = catalog.load_object(settings, D, name)
    about = catalog.waiting_batches(settings, spec)
    assert not about["can_wait"] and reason in about["reason"]
    with pytest.raises(ValueError, match=reason):
        catalog.run_object(settings, spec, to="staging")


def test_only_a_mart_reads_an_object_live(settings):
    with pytest.raises(ValueError, match="only a mart"):
        modelling.save_model(settings, D, {**mart(), "layer": "master"})


def test_a_file_is_not_loaded_again_into_staging(feed):
    feed.load(("I", 1, "initiated", 10))
    with pytest.raises(ValueError, match="Reprocess"):
        catalog.run_object(feed.settings, feed.spec, to="staging", force=True)


def test_a_load_to_staging_runs_the_live_mart(feed):
    publish(feed.settings, mart(load={"run_after_load": True}))
    feed.file(("I", 1, "initiated", 10))
    out = catalog.run_object(feed.settings, feed.spec, to="staging")
    assert [(r["model"], r["status"]) for r in out[-1]["live_marts"]] == [("transit_live", "passed")]
    about = modelling.model_detail(feed.settings, D, "transit_live")["live"]
    assert about["data_up_to"] == out[-1]["finished"] and about["sources"][0]["waiting"] == 1
    assert about["datalake_only"] == []


def test_a_waiting_object_is_not_renamed_and_a_deleted_one_forgets(feed):
    feed.load(("I", 1, "initiated", 10), to="staging")
    with pytest.raises(lifecycle.LifecycleError, match="1 row waits in staging"):
        catalog.rename_object(feed.settings, D, CDC, "payment_moves")
    catalog.delete_object(feed.settings, D, CDC)
    assert not waiting.batches(feed.settings, feed.spec, "local_iceberg")


def test_the_end_of_day_check_names_the_waiting_rows(feed):
    settings = feed.settings
    feed.load(("I", 1, "initiated", 10))
    publish(settings, small("open_payments", "SELECT p.transit_status, SUM(p.amount) AS amount FROM p GROUP BY 1", ("transit_status",),
                            layer="master", inputs=[{"ref": CDC, "alias": "p"}]))
    run(settings, "open_payments")
    publish(settings, live_model.make(settings, D, "open_payments", values=["amount"])["spec"])
    feed.load(("I", 2, "initiated", 5), to="staging")
    run(settings, "open_payments_live")
    result = checked(settings, "open_payments_live")
    assert result["word"] == "behind" and f"{CDC} has rows that wait in staging" in result["reason"], result
    of_object = day_check.check_object(settings, feed.spec, DAY)
    assert of_object["word"] == "behind" and "1 row waits in staging" in of_object["reason"], of_object
    catalog.load_waiting(settings, feed.spec)
    assert day_check.check_object(settings, feed.spec, DAY)["word"] == "same"
    run(settings, "open_payments")
    run(settings, "open_payments_live")
    assert checked(settings, "open_payments_live")["word"] == "same"


def test_the_api(feed):
    api = TestClient(create_app(feed.settings))
    feed.file(("I", 1, "initiated", 10))
    url = f"/api/objects/{D}/{CDC}"
    out = api.post(f"{url}/runs", json={"to": "staging"}).json()
    assert out["results"][0]["status"] == WAITING
    assert api.get(f"{url}/waiting").json()["rows"] == 1
    done = api.post(f"{url}/waiting/load", json={}).json()
    assert [r["status"] for r in done["results"]] == ["succeeded"] and api.get(f"{url}/waiting").json()["rows"] == 0
    refused = api.post(f"/api/objects/{D}/{TXN}/runs", json={"to": "staging"})
    assert refused.status_code == 422 and "full" in refused.json()["detail"]


def test_the_command_line(feed, capsys, monkeypatch):
    monkeypatch.setattr("prism.cli.load_settings", lambda *a, **k: feed.settings)
    path = feed.file(("I", 1, "initiated", 10))
    spec = str(next(feed.settings.specs.rglob(f"{CDC}.yaml")))
    assert main(["run", str(path), "--spec", spec, "--to", "staging"]) == 0
    assert catalog.waiting_batches(feed.settings, feed.spec)["rows"] == 1
    assert main(["run", "--spec", spec, "--waiting"]) == 0
    assert "succeeded" in capsys.readouterr().out and feed.lake() == [("1", "initiated", "10.00")]
    assert main(["run", "--spec", spec, "--to", "staging", "--force"]) == 1
    assert "Reprocess" in capsys.readouterr().out


# Changes without a sequence ---------------------------------------------------------------------------------------

DMS = "bank_transfer"
TRANSFER = ("transfer_id", "transfer_status", "amount")


class Dms:
    """AWS DMS files: the rows of a full load have no sequence, and the changes after it have one."""

    def __init__(self, settings, tmp_path, engine=None):
        self.settings, self.dir, self.engine, self.n, self.rows = settings, tmp_path, engine, 0, {}
        self.spec = catalog.load_object(settings, D, DMS)

    def _values(self, transfer):
        status, amount = self.rows[transfer]
        return {**dms_cdc._transfer(transfer, status, f"{amount}.00")}

    def load(self, lines, full=False, to=None):
        """`lines`: (operation, transfer, status, amount)."""
        self.n += 1
        at = T0 + timedelta(minutes=self.n)
        path = self.dir / (f"LOAD{self.n:08d}.csv" if full else f"{at:%Y%m%d-%H%M%S}000.csv")
        with path.open("w", newline="", encoding="utf-8") as fh:
            for i, (op, transfer, status, amount) in enumerate(lines):
                self.rows[transfer] = (status, amount)
                row = [f"{at:%Y-%m-%d %H:%M:%S}.000000", *self._values(transfer).values(), "" if full else dms_cdc._seq(at, i)]
                csv.writer(fh).writerow(row if full else [op, *row])
                if op == "D":
                    del self.rows[transfer]
        landed = land_file(self.settings, self.spec, path)
        with catalog.engine_session(self.settings, self.engine) as engine:
            return run_file(self.settings, self.spec, landed, engine, now=at, business_date=DAY, staging_only=to == "staging")

    def full(self, to=None):
        return self.load([("I", k, *v) for k, v in sorted(self.rows.items())], full=True, to=to)

    def live(self, columns=TRANSFER):
        return live_rows(self.settings, DMS, self.engine, columns, "transfer_id")

    def source(self):
        return sorted((str(k), s, f"{a}.00") for k, (s, a) in self.rows.items())


def test_a_full_load_and_the_changes_after_it_can_both_wait(settings):
    spec = catalog.load_object(settings, D, DMS)
    for part in ("dms_full_load", "dms_changes"):
        assert catalog.run_object(settings, spec, sample=part, to="staging")[0]["status"] == WAITING
    seen = live_rows(settings, DMS, columns=TRANSFER, key="transfer_id")
    assert ("3", "executed", "3431.20") in seen and "4" not in {k for k, _, _ in seen} and len(seen) == 7
    catalog.load_waiting(settings, spec)
    assert live_rows(settings, DMS, columns=TRANSFER, key="transfer_id") == seen


@pytest.mark.parametrize("seed", range(6))
def test_random_full_loads_between_changes_give_the_rows_of_the_datalake(settings, tmp_path, seed):
    rng, feed = random.Random(seed), Dms(settings, tmp_path)
    every = (*TRANSFER, settings.col("batch_id"))
    feed.rows = {k: ("requested", 10 * k) for k in range(1, 7)}
    feed.full(to=rng.choice([None, "staging"]))
    for n in range(5):
        for _ in range(rng.randint(1, 3)):
            if rng.random() < 0.3 and feed.rows:
                got = feed.full(to="staging")
            else:
                lines, alive = [], dict(feed.rows)
                for _ in range(rng.randint(1, 5)):
                    k = rng.randint(1, 9)
                    if k in alive and rng.random() < 0.35:
                        lines.append(("D", k, *alive.pop(k)))
                    else:
                        op = "U" if k in alive else "I"
                        alive[k] = (rng.choice(["approved", "executed"]), rng.randint(1, 99))
                        lines.append((op, k, *alive[k]))
                got = feed.load(lines, to="staging")
            assert got.status == WAITING, got.message
        seen, whole = feed.live(), feed.live(every)
        assert seen == feed.source(), n
        assert all(r["status"] == "succeeded" for r in catalog.load_waiting(settings, feed.spec))
        assert feed.live() == seen and feed.live(every) == whole, n


def test_the_same_sequence_in_a_later_batch_changes_nothing(feed, monkeypatch):
    """The datalake keeps the first one, so the live mart does too."""
    feed.load(("I", 1, "initiated", 10))
    feed.load(("U", 1, "in_transit", 11), to="staging")
    feed.n -= 1  # the next file has the sequence of this one
    assert feed.load(("U", 1, "settled", 12), to="staging").status == WAITING
    assert feed.live() == [("1", "in_transit", "11.00")]
    catalog.load_waiting(feed.settings, feed.spec)
    assert feed.lake() == [("1", "in_transit", "11.00")]


@pytest.mark.parametrize("before", [[], [("I", 1, "initiated", 10)], [("I", 1, "initiated", 10), ("D", 1, "initiated", 10)]])
def test_a_delete_of_a_key_that_is_not_there_changes_nothing(feed, before):
    """The datalake keeps no sequence of it, so a change with a lower one that comes later still counts."""
    if before:
        feed.load(*before)
        if len(before) == 1:
            feed.load(("D", 1, "initiated", 10))
    feed.n += 2
    feed.load(("D", 1, "initiated", 10), to="staging")
    feed.n -= 2  # an older file comes later
    feed.load(("I", 1, "settled", 11), to="staging")
    seen = feed.live()
    catalog.load_waiting(feed.settings, feed.spec)
    assert feed.lake() == seen == [("1", "settled", "11.00")]


# The settings change while rows wait ------------------------------------------------------------------------------

def test_rows_that_wait_close_no_other_key_when_the_object_becomes_a_full_file(feed):
    feed.load(("I", 1, "initiated", 10), ("I", 2, "initiated", 20))
    feed.load(("U", 1, "settled", 11), to="staging")
    feed.spec = feed.spec.model_copy(update={"load_mode": "full_file"})
    seen = feed.live()
    assert [r["status"] for r in load(feed)] == ["succeeded"]
    assert feed.lake() == seen == [("1", "settled", "11.00"), ("2", "initiated", "20.00")]


def load(feed):
    with catalog.engine_session(feed.settings, feed.engine) as engine:
        return [r.to_dict() for r in pipeline.load_waiting(feed.settings, feed.spec, engine)]


def new_names(feed):
    names = {"batch_id": "load_batch_id", "record_hash": "row_hash"}
    standard_columns.apply_names(feed.settings, standard_columns.check_names(feed.settings, names, [feed.spec]))


def test_the_standard_columns_can_get_new_names_while_rows_wait(feed):
    feed.load(("I", 1, "initiated", 10), ("I", 2, "initiated", 20))
    feed.load(("U", 1, "settled", 11), to="staging")
    new_names(feed)
    want = [("1", "settled", "11.00"), ("2", "initiated", "20.00")]
    assert feed.live() == want
    assert [r["status"] for r in load(feed)] == ["succeeded"] and feed.lake() == feed.live() == want
    assert feed.load(("U", 2, "settled", 21)).status == "succeeded"


@pytest.mark.parametrize("before, after", [("append", "scd2"), ("scd2", "append")])
def test_the_history_of_the_datalake_can_change_while_rows_wait(feed, before, after):
    def history(name):
        feed.spec = feed.spec.model_copy(update={"datalake": feed.spec.datalake.model_copy(update={"history": name}),
                                                 "base": feed.spec.base.model_copy(update={"enabled": False})})
    history(before)
    feed.load(("I", 1, "initiated", 10), ("I", 2, "initiated", 20))
    feed.load(("U", 1, "settled", 11), ("I", 3, "initiated", 30), to="staging")
    history(after)

    def live():
        with catalog.engine_session(feed.settings) as engine:
            lake, rows, text = modelling._with_waiting(feed.settings, engine, feed.spec)
            con = duckdb.connect()
            con.register("__lake", lake), con.register("__waiting", rows)
            return sorted(tuple(str(r[c]) for c in COLUMNS) for r in con.sql(text).to_arrow_table().to_pylist())

    assert live() == [("1", "settled", "11.00"), ("2", "initiated", "20.00"), ("3", "initiated", "30.00")]
    assert [r["status"] for r in load(feed)] == ["succeeded"]


def test_a_key_shows_once_after_the_history_changed_twice(feed):
    """Rows of an append load have no current flag, and the older current row still has one."""
    def history(name):
        feed.spec = feed.spec.model_copy(update={"datalake": feed.spec.datalake.model_copy(update={"history": name}),
                                                 "base": feed.spec.base.model_copy(update={"enabled": False})})
    history("scd2")
    feed.load(("I", 1, "initiated", 10), ("I", 2, "initiated", 20))
    history("append")
    feed.load(("U", 2, "settled", 21))
    history("scd2")
    feed.load(("U", 1, "settled", 11), to="staging")
    assert feed.live() == [("1", "settled", "11.00"), ("2", "settled", "21.00")]


# A load that stops half way ---------------------------------------------------------------------------------------

def broken_base(monkeypatch):
    from prism.engine.local_iceberg import LocalIcebergEngine

    def full(*args, **kw):
        raise RuntimeError("disk full")

    monkeypatch.setattr(LocalIcebergEngine, "merge_base", full)


def test_a_batch_waits_until_the_base_table_has_it_too(feed, monkeypatch):
    feed.load(("I", 1, "initiated", 10))
    first = feed.load(("U", 1, "in_transit", 11), to="staging")
    second = feed.load(("U", 1, "settled", 12), to="staging")
    attempts = {r["run_id"]: r["attempt"] for r in RunControl(feed.settings.warehouse).runs()}
    broken_base(monkeypatch)
    assert [(r["status"], r["message"]) for r in load(feed)] == [("failed", "load failed: disk full")]
    assert feed.lake() == [("1", "in_transit", "11.00")] and feed.live() == [("1", "settled", "12.00")]
    monkeypatch.undo()
    out = load(feed)
    assert [(r["batch_id"], r["status"]) for r in out] == [(first.batch_id, "succeeded"), (second.batch_id, "succeeded")]
    checks = [(c["layer"], c["name"]) for c in out[0]["checks"]]
    assert len(checks) == len(set(checks))  # the checks of the first try are not listed again
    with catalog.engine_session(feed.settings) as engine:
        assert [r["transit_status"] for r in engine.read_table(feed.spec, "base")] == ["settled"]
    assert {r["run_id"]: r["attempt"] for r in RunControl(feed.settings.warehouse).runs()} == attempts


@pytest.fixture
def database(settings, sample):  # noqa: F811
    """An incremental extract with a base table. `change(amount, day)` gives the first row a new amount."""
    changed = incremental(catalog.load_object(settings, D, TXN)).model_dump(mode="json")
    publish_object(settings, TXN, source=changed["source"], load_mode=changed["load_mode"],
                   base={"enabled": True, "history": "scd1", "dedupe": "exact_duplicates"})
    spec = catalog.load_object(settings, D, TXN)
    assert catalog.run_object(settings, spec, business_date=DAY)[0]["status"] == "succeeded"

    def change(amount, day):
        sql(sample, f"UPDATE onetimetransaction SET amount = {amount}, updated_at = '2026-12-{day} 10:00:00' "
                    "WHERE transaction_id = (SELECT MIN(transaction_id) FROM onetimetransaction)")

    def first(layer):
        with catalog.engine_session(settings) as engine:
            return str(min((r for r in engine.read_table(spec, layer) if engine.is_current(r)), key=lambda r: r["transaction_id"])["amount"])

    return spec, change, first


def test_a_database_loses_no_row_when_base_fails(settings, database, monkeypatch):
    spec, change, first = database
    change(111, 26)
    assert catalog.run_object(settings, spec, business_date=DAY, to="staging")[0]["status"] == WAITING
    broken_base(monkeypatch)
    assert catalog.load_waiting(settings, spec)[0]["status"] == "failed"
    monkeypatch.undo()
    catalog.run_object(settings, spec, business_date=DAY)
    assert first("datalake") == first("base") == "111.00"


def test_a_database_reads_the_rows_again_when_a_check_stops_a_waiting_batch(settings, database, monkeypatch):
    """The place where the next extract starts moves only when the rows are loaded, as in a load without a stop."""
    spec, change, first = database
    start = jdbc_source.watermark(settings, spec)
    for amount, day in ((111, 26), (222, 27)):
        change(amount, day)
        out = catalog.run_object(settings, spec, business_date=DAY, to="staging")
        assert out[0]["rows"]["staging"] == 1  # each extract starts after the one before it
    monkeypatch.setattr(pipeline, "business_checks", lambda *a: [checks.CheckResult("total", "base", False, "wrong")])
    assert [r["status"] for r in catalog.load_waiting(settings, spec)] == ["failed", "failed"]
    monkeypatch.undo()
    assert jdbc_source.watermark(settings, spec) == start
    again = catalog.run_object(settings, spec, business_date=DAY)
    assert again[0]["status"] == "succeeded" and first("base") == "222.00"
    assert jdbc_source.watermark(settings, spec) > start


def test_a_table_that_keeps_every_row_gets_a_batch_once(feed, monkeypatch):
    feed.spec = feed.spec.model_copy(update={"datalake": feed.spec.datalake.model_copy(update={"history": "append"})})
    feed.load(("I", 1, "initiated", 10), to="staging")
    broken_base(monkeypatch)
    assert load(feed)[0]["status"] == "failed"
    monkeypatch.undo()
    assert load(feed)[0]["status"] == "succeeded"
    with catalog.engine_session(feed.settings) as engine:
        assert engine.count(feed.spec, "datalake") == 1


def test_changes_without_a_sequence_make_their_versions_once(settings, tmp_path, monkeypatch):
    feed = Dms(settings, tmp_path)
    feed.spec = feed.spec.model_copy(update={"tests": feed.spec.tests.model_copy(update={"generated": []})})  # else it stops at key_unique
    feed.load([("I", 1, "requested", 10), ("U", 1, "approved", 11)], full=True, to="staging")
    broken_base(monkeypatch)
    assert load(feed)[0]["status"] == "failed"
    monkeypatch.undo()
    assert load(feed)[0]["status"] == "succeeded"
    with catalog.engine_session(settings) as engine:
        assert sorted(r["transfer_status"] for r in engine.read_table(feed.spec, "datalake")) == ["approved", "requested"]


def test_a_waiting_batch_without_its_run_record_still_loads(feed):
    batch = feed.load(("I", 1, "initiated", 10), to="staging")
    runs = feed.settings.warehouse / "_prism" / "runs.jsonl"
    runs.write_text("", encoding="utf-8")
    out = load(feed)
    assert [(r["batch_id"], r["status"], r["file"]) for r in out] == [(batch.batch_id, "succeeded", batch.file)]
    assert [r["batch_id"] for r in catalog.runs_for(feed.settings, feed.spec)] == [batch.batch_id]


def test_waiting_rows_that_left_the_staging_table_are_an_error_for_the_mart(feed):
    feed.load(("I", 1, "initiated", 10))
    feed.load(("U", 1, "settled", 11), to="staging")
    with catalog.engine_session(feed.settings) as engine:
        engine.catalog.drop_table(f"staging.{feed.spec.table_name}")
    found = modelling.preview(feed.settings, D, mart(), limit=10)
    assert not found["ok"] and "no longer in" in str(found)
    assert "Run the object again" in load(feed)[0]["message"]
    assert feed.live() == [("1", "initiated", "10.00")]


def test_the_day_check_of_a_database_sees_rows_of_an_earlier_day_that_wait(settings, database):
    spec, change, _ = database
    change(111, 26)
    catalog.run_object(settings, spec, business_date=DAY, to="staging")
    result = day_check.check_object(settings, spec, DAY + timedelta(days=1))
    assert result["word"] == "behind" and "waits in staging" in result["reason"], result


def test_a_live_mart_counts_a_batch_from_the_time_it_came_to_staging(feed, monkeypatch):
    publish(feed.settings, mart())
    staged = feed.load(("I", 1, "initiated", 10), to="staging")
    up_to = lambda: live_model.read_up_to(feed.settings, modelling.load_model(feed.settings, D, "transit_live")[0], "local")["data_up_to"]  # noqa: E731
    assert up_to() == staged.finished
    broken_base(monkeypatch)
    load(feed)
    assert up_to() == staged.finished  # it still waits, and the load that failed brought no newer row
    monkeypatch.undo()
    load(feed)
    assert up_to() == staged.finished


# Both engines -----------------------------------------------------------------------------------------------------

def test_spark_gives_the_same_rows(spark_ok, settings, tmp_path):  # noqa: F811
    """A11, A13 and A15 on Spark, and the same rows as on the local engine."""
    (tmp_path / "s").mkdir(), (tmp_path / "l").mkdir()
    spark, local = Feed(settings, tmp_path / "s", "spark"), Feed(settings, tmp_path / "l")
    steps = [([("I", 1, "initiated", 10), ("I", 2, "initiated", 20), ("I", 4, "initiated", 40)], None),
             ([("B", 1, "initiated", 10), ("U", 1, "in_transit", 11), ("D", 2, "initiated", 20)], "staging"),
             ([("U", 4, "settled", "not a number")], "staging"),
             ([("I", 2, "initiated", 21), ("D", 4, "initiated", 40), ("I", 3, "initiated", 29)], "staging"),
             ([("U", 3, "settled", 30)], "staging")]
    for changes, to in steps:
        assert spark.load(*changes, to=to).status == local.load(*changes, to=to).status
    want = [("1", "in_transit", "11.00"), ("2", "initiated", "21.00"), ("3", "settled", "30.00")]
    assert spark.live() == local.live() == want and len(spark.lake()) == 3 != len(want) - 1
    for f in (spark, local):
        assert len(catalog.waiting_batches(settings, f.spec, f.engine)["batches"]) == 3
        assert f.load(("U", 3, "returned", 31)).status == "succeeded"
        assert f.lake() == f.live() == [*want[:2], ("3", "returned", "31.00")]
        assert not catalog.waiting_batches(settings, f.spec, f.engine)["batches"]


def test_spark_full_loads_new_names_and_a_second_try(spark_ok, settings, tmp_path, monkeypatch):  # noqa: F811
    from prism.engine.spark_iceberg import SparkIcebergEngine

    feed = Dms(settings, tmp_path, "spark")
    feed.rows = {1: ("requested", 10), 2: ("requested", 20), 3: ("requested", 30)}
    feed.full(to="staging")
    feed.load([("U", 1, "approved", 11), ("D", 2, "requested", 20)], to="staging")
    assert feed.live() == feed.source() == [("1", "approved", "11.00"), ("3", "requested", "30.00")]
    feed.spec = feed.spec.model_copy(update={"load_mode": "full_file"})  # a waiting batch closes no other key
    new_names(feed)
    assert feed.live() == feed.source()

    def full(*args, **kw):
        raise RuntimeError("disk full")

    monkeypatch.setattr(SparkIcebergEngine, "merge_base", full)
    assert [r["status"] for r in load(feed)] == ["failed"] and feed.live() == feed.source()
    monkeypatch.undo()
    # The first load that failed had saved the datalake, so base takes these rows now and says so (D215)
    assert [r["message"] for r in load(feed)] == [
        "loaded and reconciled. The 1:1 base table also got 3 rows that the datalake had already", "loaded and reconciled"]
    assert feed.live() == feed.source()
    with catalog.engine_session(settings, "spark") as engine:
        assert sorted((r["transfer_id"], r["transfer_status"]) for r in engine.read_table(feed.spec, "base")) == [
            (1, "approved"), (3, "requested")]


def test_spark_takes_a_batch_once_when_the_load_stops_after_the_save(spark_ok, settings, tmp_path, monkeypatch):  # noqa: F811
    feed = Feed(settings, tmp_path, "spark")
    feed.spec = feed.spec.model_copy(update={"datalake": feed.spec.datalake.model_copy(update={"history": "append"}),
                                             "base": feed.spec.base.model_copy(update={"enabled": False})})
    feed.load(("I", 1, "initiated", 10), to="staging")
    feed.load(("I", 2, "initiated", 20), to="staging")
    monkeypatch.setattr(RunControl, "set_load_state", lambda *a, **kw: 1 / 0)
    assert [r["status"] for r in load(feed)] == ["failed"]
    monkeypatch.undo()
    assert [r["status"] for r in load(feed)] == ["succeeded"] * 2
    with catalog.engine_session(settings, "spark") as engine:
        assert sorted(r["payment_id"] for r in engine.read_table(feed.spec, "datalake")) == [1, 2]
