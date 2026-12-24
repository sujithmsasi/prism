"""Rows that wait in staging (D212): a load stops there, a live mart reads them, and the next load takes them along."""

from __future__ import annotations

import csv
import random
from datetime import date, datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from data.synthetic import qlik_cdc
from prism.api.app import create_app
from prism.cli import main
from prism.connectors.file_csv import land_file
from prism.core import catalog, day_check, jdbc_source, lifecycle, live_model, modelling, waiting
from prism.core.pipeline import WAITING, run_file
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


# Both engines -----------------------------------------------------------------------------------------------------

def test_spark_gives_the_same_rows(spark_ok, settings, tmp_path):  # noqa: F811
    """A11, A13 and A15 on Spark, and the same rows as on the local engine."""
    (tmp_path / "s").mkdir(), (tmp_path / "l").mkdir()
    spark, local = Feed(settings, tmp_path / "s", "spark"), Feed(settings, tmp_path / "l")
    steps = [([("I", 1, "initiated", 10), ("I", 2, "initiated", 20), ("I", 4, "initiated", 40)], None),
             ([("B", 1, "initiated", 10), ("U", 1, "in_transit", 11), ("D", 2, "initiated", 20)], "staging"),
             ([("U", 4, "settled", "not a number")], "staging"),
             ([("I", 2, "initiated", 21), ("D", 4, "initiated", 40), ("I", 3, "settled", 30)], "staging")]
    for changes, to in steps:
        assert spark.load(*changes, to=to).status == local.load(*changes, to=to).status
    want = [("1", "in_transit", "11.00"), ("2", "initiated", "21.00"), ("3", "settled", "30.00")]
    assert spark.live() == local.live() == want and len(spark.lake()) == 3 != len(want) - 1
    for f in (spark, local):
        assert f.load(("U", 3, "returned", 31)).status == "succeeded"
        assert f.lake() == f.live() == [*want[:2], ("3", "returned", "31.00")]
        assert not catalog.waiting_batches(settings, f.spec, f.engine)["batches"]
