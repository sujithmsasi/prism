"""The Spark engine against the PyIceberg engine on the same files (D64).

Each scenario runs the same files, with the same load time, through both engines and compares statuses, counts and
the full datalake and base tables. These tests need PySpark, Java 17+ and the Iceberg runtime (PRISM_SPARK_JARS or
Maven access); they are skipped otherwise, so `make test` stays green on a laptop without Spark.
"""

from __future__ import annotations

import csv
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pyarrow as pa
import pytest

from data.synthetic import dms_cdc, qlik_cdc
from data.synthetic.generate import write_fixtures
from prism.connectors.file_csv import land_file
from prism.core import catalog
from prism.core.spec import ObjectSpec
from prism.core.pipeline import run_file
from prism.core.run_control import RunControl
from prism.engine.local_iceberg import LocalIcebergEngine
from prism.engine.spark_iceberg import spark_status
from tests.conftest import payment_term_spec

pytestmark = pytest.mark.spark
D = "finance_accounting"
T0 = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)
VOLATILE = {"load_timestamp"}  # identical too, but compared through batch_id already


@pytest.fixture(scope="module")
def spark_ok():
    status = spark_status()
    if not status["available"]:
        pytest.skip(f"Spark engine not available: {status['reason']}")
    try:
        from prism.engine.spark_iceberg import get_session
        from prism.core.config import load_settings

        get_session(load_settings())
    except Exception as exc:  # noqa: BLE001 - no Iceberg runtime jar reachable, for example
        pytest.skip(f"Spark session could not start: {exc}")
    return True


def _norm(v):
    if isinstance(v, datetime):
        return v.astimezone(timezone.utc)
    if isinstance(v, Decimal):
        return v.normalize()
    return v


def _rows(engine, spec, layer):
    rows = [{k: _norm(v) for k, v in r.items()} for r in engine.read_table(spec, layer)]
    return sorted(rows, key=lambda r: tuple(str(r.get(k)) for k in sorted(r)))


def _run_both(settings, spec, files, business_dates=None):
    """Run the files in order through both engines, each in its own warehouse; return both results lists."""
    from pathlib import Path

    out = {}
    for name in ("local", "spark"):
        s = settings.__class__(**{**settings.__dict__, "landing": settings.root / name / "landing",
                                  "warehouse": settings.root / name / "warehouse"})
        engine = catalog.make_engine(s, name)
        results = []
        for i, f in enumerate(files):
            landed = land_file(s, spec, Path(f))
            bd = business_dates[i] if business_dates else T0.date()
            results.append(run_file(s, spec, landed, engine, now=T0 + timedelta(hours=i), business_date=bd))
        out[name] = (engine, results)
    return out


def _assert_same(spec, both, layers=("datalake", "base")):
    (le, lr), (se, sr) = both["local"], both["spark"]
    assert [r.status for r in sr] == [r.status for r in lr], [(r.status, r.message) for r in sr]
    for a, b in zip(lr, sr):
        assert b.rows == a.rows, (a.file, a.rows, b.rows)
        assert b.engine == "spark_iceberg" and a.engine == "local_iceberg"
    for layer in layers:
        assert _rows(se, spec, layer) == _rows(le, spec, layer), layer
    le.close()


def test_four_demo_fixtures_give_identical_tables(spark_ok, settings, spec, tmp_path):
    fx = write_fixtures(tmp_path / "fx")
    both = _run_both(settings, spec, [fx["clean"], fx["resent"], fx["extra_column"], fx["bad_data"]])
    assert [r.status for r in both["spark"][1]] == ["succeeded", "succeeded", "stopped_schema_change",
                                                     "stopped_tests_failed"]
    _assert_same(spec, both)
    spark_checks = {c.name: c for c in both["spark"][1][0].checks}
    assert spark_checks["one_latest_row_per_key"].passed and spark_checks["windows_do_not_overlap"].passed


def _changed_copy(src, dst, row_index, column, value):
    with open(src, newline="", encoding="utf-8") as fh:
        rows = list(csv.reader(fh))
    rows[row_index + 1][rows[0].index(column)] = value
    with open(dst, "w", newline="", encoding="utf-8") as fh:
        csv.writer(fh).writerows(rows)
    return dst


def test_changed_row_becomes_a_new_scd2_version(spark_ok, settings, spec, tmp_path):
    fx = write_fixtures(tmp_path / "fx")
    changed = _changed_copy(fx["clean"], tmp_path / "fx" / "settlement_detail_report_batch_101_v2.csv",
                            0, "Merchant Reference", "changed-ref")
    both = _run_both(settings, spec, [fx["clean"], changed])
    second = both["spark"][1][1]
    assert second.status == "succeeded", second.message
    assert (second.rows["datalake_inserted"], second.rows["datalake_updated"]) == (0, 1)
    _assert_same(spec, both)
    lake = both["spark"][0].read_table(spec, "datalake")
    assert sum(1 for r in lake if r["latest_row_indicator"] == "N") == 1


def test_qlik_cdc_apply_matches_the_local_engine(spark_ok, settings, tmp_path):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    files = qlik_cdc.write_files(tmp_path / "qlik")
    both = _run_both(settings, spec, [files["initial"], files["changes"], files["changes"]],
                     [date(2026, 11, 29), date(2026, 11, 30), date(2026, 11, 30)])
    day2 = both["spark"][1][1]
    assert (day2.rows["datalake_inserted"], day2.rows["datalake_updated"], day2.rows["datalake_skipped"]) == (2, 6, 5)
    assert day2.rows["datalake_deleted"] == 1
    assert both["spark"][1][2].status == "skipped_already_loaded"
    _assert_same(spec, both)
    # key_unique on change files (D109): key + sequence on staging, one current row per key in the datalake
    for engine in ("local", "spark"):
        checks = {(c.layer, c.name): c.status for c in both[engine][1][1].checks}
        assert checks[("staging", "key_unique")] == checks[("datalake", "key_unique")] == "pass", engine
    spark = both["spark"][0]
    assert spark.duplicate_current_keys(spec, "datalake") == []
    # A second current row for a key is found, and a row without the flag counts as current (as locally)
    ident = spark.ident(spec, "datalake")
    from pyspark.sql import functions as F

    one = spark.spark.table(ident).where("latest_row_indicator = 'Y'").limit(1).collect()
    spark.spark.createDataFrame(one, spark.spark.table(ident).schema) \
        .withColumn("latest_row_indicator", F.lit(None).cast("string")).writeTo(ident).append()
    assert spark.duplicate_current_keys(spec, "datalake") == [one[0]["key_hash"]]


@pytest.mark.parametrize("fmt", ["csv", "parquet"])
def test_dms_full_load_and_changes_match_the_local_engine(spark_ok, settings, tmp_path, fmt):
    """AWS DMS (D98): headerless CSV or Parquet, a full load without Op, then changes in transact_seq order."""
    spec = catalog.load_object(settings, D, "bank_transfer")
    if fmt == "parquet":
        data = spec.model_dump(mode="json")
        data["source"].update(file_format="parquet", file_pattern="*.parquet", csv_header=None)
        spec = type(spec).model_validate(data)
    files = dms_cdc.write_files(tmp_path / f"dms_{fmt}", fmt)
    both = _run_both(settings, spec, [files["full_load"], files["changes"]], [date(2026, 11, 29), date(2026, 11, 30)])
    day1, day2 = both["spark"][1]
    assert day1.status == "succeeded" and day1.rows["datalake_inserted"] == 6, day1.message
    assert (day2.rows["datalake_inserted"], day2.rows["datalake_updated"], day2.rows["datalake_skipped"]) == (2, 6, 0)
    assert day2.rows["datalake_deleted"] == 1
    _assert_same(spec, both)


def test_full_snapshot_closes_missing_keys(spark_ok, settings, tmp_path):
    spec = payment_term_spec(source={"system": "aps", "connector": "file_csv", "location": "landing/aps/payment_term",
                                     "file_pattern": "*.csv"},
                             datalake={"history": "scd2", "effective_date": "business_date"})
    header = "payment_term_id,term_code,days_due,updated_at\n"
    f1 = tmp_path / "payment_term_20261129.csv"
    f1.write_text(header + "1,NET30,30,2026-11-01 00:00:00\n2,NET60,60,2026-11-01 00:00:00\n"
                  "3,NET90,90,2026-11-01 00:00:00\n", encoding="utf-8")
    f2 = tmp_path / "payment_term_20261130.csv"
    f2.write_text(header + "1,NET30,30,2026-11-01 00:00:00\n2,NET60,45,2026-11-20 00:00:00\n", encoding="utf-8")
    both = _run_both(settings, spec, [f1, f2], [date(2026, 11, 29), date(2026, 11, 30)])
    day2 = both["spark"][1][1]
    assert day2.status == "succeeded", day2.message
    assert day2.rows["datalake_deleted"] == 1 and day2.rows["datalake_updated"] == 1
    _assert_same(spec, both)


@pytest.mark.parametrize("load_mode", ["incremental_file", "full_file"])
def test_repeated_and_unchanged_rows_are_counted_as_on_the_local_engine(spark_ok, settings, tmp_path, load_mode):
    """The counts of rows that make no new version come from one query and plain sums, not from a query for each."""
    spec = payment_term_spec(load_mode=load_mode, source={
        "system": "aps", "connector": "file_csv", "location": "landing/aps/payment_term", "file_pattern": "*.csv"})
    a, b, c = (f"{i},NET{i}0,{i}0,2026-11-01 00:00:00\n" for i in (1, 2, 3))
    changed = "2,NET20,25,2026-11-20 00:00:00\n"
    files = []
    for name, rows in (("1", a + b + c), ("2", a + a + b + b + c), ("3", a + a + changed + changed + c), ("4", c)):
        files.append(tmp_path / f"payment_term_{name}.csv")
        files[-1].write_text("payment_term_id,term_code,days_due,updated_at\n" + rows, encoding="utf-8")
    both = _run_both(settings, spec, files)
    names = ("datalake_inserted", "datalake_updated", "datalake_skipped")
    assert [tuple(r.rows[n] for n in names) for r in both["spark"][1]] == [(3, 0, 0), (0, 0, 5), (0, 1, 4), (0, 0, 1)]
    _assert_same(spec, both)


def test_changes_sent_again_in_another_file_change_nothing(spark_ok, settings, tmp_path):
    spec = catalog.load_object(settings, D, "payment_in_transit")
    files = qlik_cdc.write_files(tmp_path / "qlik")
    again = files["changes"].with_name("payment_in_transit__ct_20261130T090000.csv")
    again.write_bytes(files["changes"].read_bytes().rstrip(b"\r\n"))
    both = _run_both(settings, spec, [files["initial"], files["changes"], again])
    last = both["spark"][1][2]
    assert last.status == "succeeded", last.message
    assert last.rows["datalake_inserted"] == last.rows["datalake_updated"] == 0 < last.rows["datalake_skipped"]
    _assert_same(spec, both)


def test_an_older_change_file_loaded_again_changes_nothing(spark_ok, settings, tmp_path):
    """The first file again, after the second one deleted payment 4 and settled payment 3."""
    spec = catalog.load_object(settings, D, "payment_in_transit")
    files = qlik_cdc.write_files(tmp_path / "qlik")
    again = files["initial"].with_name("payment_in_transit__ct_20261130T090000.csv")
    again.write_bytes(files["initial"].read_bytes().rstrip(b"\r\n"))
    both = _run_both(settings, spec, [files["initial"], files["changes"], again])
    last = both["spark"][1][2]
    assert last.status == "succeeded", last.message
    assert last.rows["datalake_inserted"] == last.rows["datalake_updated"] == 0 < last.rows["datalake_skipped"]
    spark = both["spark"][0]
    current = {r["payment_id"] for r in spark.read_table(spec, "datalake") if r["latest_row_indicator"] == "Y"}
    base = {r["payment_id"]: r["transit_status"] for r in spark.read_table(spec, "base")}
    assert 4 not in current and 4 not in base and base[3] == "settled"
    _assert_same(spec, both)


def test_staging_is_append_only_and_read_by_snapshot(spark_ok, settings, spec, tmp_path):
    fx = write_fixtures(tmp_path / "fx")
    both = _run_both(settings, spec, [fx["bad_data"], fx["clean"]])
    engine, results = both["spark"]
    assert [r.status for r in results] == ["stopped_tests_failed", "succeeded"]
    assert engine.count(spec, "staging") == 80  # both batches kept in staging
    lake_batches = {r["batch_id"] for r in engine.read_table(spec, "datalake")}
    assert lake_batches == {results[1].batch_id}  # the rejected batch never reached the datalake

    s = settings.__class__(**{**settings.__dict__, "warehouse": settings.root / "spark" / "warehouse"})
    rc = RunControl(s.warehouse)
    state = rc.table("load_state")
    assert len(state) == 1 and state[0]["hop"] == "staging_to_datalake" and state[0]["last_snapshot_id"]
    audits = {(a["run_id"], a["layer"]): a for a in rc.table("table_audit")}
    base = audits[(results[1].batch_id, "base")]
    assert base["inserted"] == 40 and base["total_rows"] == 40 and base["snapshot_id"]
    controls = rc.table("control_result", results[1].batch_id)
    assert {"one_latest_row_per_key", "staging_to_datalake"} <= {c["name"] for c in controls}
    runs = rc.runs()
    assert [r["engine"] for r in runs] == ["spark_iceberg", "spark_iceberg"]


def test_preview_reads_spark_tables_without_a_jvm(spark_ok, settings, spec, tmp_path):
    fx = write_fixtures(tmp_path / "fx")
    engine = catalog.make_engine(settings, "spark")
    run_file(settings, spec, land_file(settings, spec, fx["clean"]), engine, now=T0)
    data = catalog.preview(settings, spec, "datalake", engine="spark")
    assert data["total"] == 40 and "latest_row_indicator" in data["columns"]
    assert "source_row_number" not in catalog.preview(settings, spec, "staging", engine="spark")["columns"]


def test_spark_run_streams_stages_snapshots_and_commits_to_the_live_log(spark_ok, settings):
    from prism.core import run_log

    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    result = catalog.run_object(settings, spec, sample="clean", engine="spark", log_id="spark-live")[0]
    assert result["status"] == "succeeded", result["message"]
    texts = [line["text"] for line in run_log.live("spark-live")["lines"]]
    assert any(t.startswith("Staging: appended 40 rows") for t in texts)
    assert any(t.startswith("Datalake: incremental read of staging snapshot") for t in texts)
    assert any(t.startswith("Spark stage") for t in texts)
    saved = run_log.saved(settings.warehouse, result["batch_id"])
    assert saved and any("MERGE" in line["text"] for line in saved)


def _model_rows(table):
    return sorted(({k: _norm(v) for k, v in r.items()} for r in table.to_pylist()),
                  key=lambda r: tuple(str(r.get(k)) for k in sorted(r)))


@pytest.mark.parametrize("model", ["settlement_entry", "card_transaction"])
def test_models_verify_and_run_on_spark_like_duckdb(spark_ok, settings, model):
    """The model SQL (written for DuckDB) runs in Spark SQL over the Spark tables and gives the same output (D66)."""
    from prism.core import modelling, run_log

    adyen = catalog.load_object(settings, D, "adyen_settlement_detail")
    for name in ("local", "spark"):  # the same input data in both engines' datalakes
        assert catalog.run_object(settings, adyen, sample="clean", engine=name)[0]["status"] == "succeeded"
    spec, _ = modelling.load_model(settings, D, model)
    local = modelling.preview(settings, D, spec.model_dump(mode="json"))
    spark = modelling.preview(settings, D, spec.model_dump(mode="json"), engine="spark", log_id=f"m-{model}")
    assert spark["ok"], spark.get("error")
    assert spark["engine"] == "spark" and spark["engine_sql"]
    assert spark["row_count"] == local["row_count"]
    assert [t["status"] for t in spark["tests"]] == [t["status"] for t in local["tests"]]
    assert [i["source"] for i in spark["inputs"]][0] in ("spark datalake", "synthetic")
    texts = [line["text"] for line in run_log.live(f"m-{model}")["lines"]]
    assert any(t.startswith("Running the model SQL in Spark SQL") for t in texts)

    ran = modelling.run_model(settings, D, model, engine="spark")
    assert ran["status"] == "passed", ran["message"]
    assert ran["engine"] == "spark" and any("Wrote" in line["text"] for line in ran["log"])
    with catalog.engine_session(settings, "spark") as eng:
        out = eng.load_arrow(spec.layer, spec.model)
    with catalog.engine_session(settings, "local") as eng:
        modelling.run_model(settings, D, model)
        ref = eng.load_arrow(spec.layer, spec.model)
    drop = {"created_ts", "updated_ts"}
    assert _model_rows(out.drop_columns(list(drop))) == _model_rows(ref.drop_columns(list(drop)))
    data = modelling.model_data(settings, D, model, engine="spark")
    assert data["total"] == out.num_rows and data["engine"] == "spark"


def test_chunked_full_extract_on_spark_closes_missing_keys_once(spark_ok, settings, monkeypatch):
    """A database table extracted in parts (D69) loads on Spark like one file: removed keys closed once."""
    from data.synthetic import sample_db
    from prism.core import jdbc_source

    monkeypatch.setenv("PRISM_APS_URL", "")
    monkeypatch.setenv("PRISM_JDBC_CHUNK_ROWS", "15")
    jdbc_source.use_sample(settings, D, "aps")
    spec = catalog.load_object(settings, D, "paninfo")
    day1 = catalog.run_object(settings, spec, business_date=date(2026, 11, 29), engine="spark")
    assert [r["status"] for r in day1] == ["succeeded"] * 3, [r["message"] for r in day1]
    summary = sample_db.apply_changes(settings.root / jdbc_source.SAMPLE_DIR, seed=7)["aps.paninfo"]
    day2 = catalog.run_object(settings, spec, business_date=date(2026, 11, 30), engine="spark")
    assert all(r["status"] in ("succeeded", "skipped_already_loaded") for r in day2), [r["message"] for r in day2]
    assert sum(r["rows"].get("datalake_deleted", 0) for r in day2) == summary["deleted"]
    engine = catalog.make_engine(settings, "spark")
    lake = engine.read_table(spec, "datalake")
    assert len([r for r in lake if r["latest_row_indicator"] == "Y"]) == 40 + 2 - 1
    assert len([r for r in lake if r["latest_row_indicator"] == "N"]) == 3


def test_spark_runs_again_after_its_tables_were_dropped(spark_ok, settings):
    """Spark tables removed (by hand or by Delete object) while run control still remembers a staging snapshot:
    the next run reads the new staging table from its start instead of failing (D72)."""
    from prism.engine.spark_iceberg import drop_spark_tables

    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    assert catalog.run_object(settings, spec, sample="clean", engine="spark")[0]["status"] == "succeeded"
    assert set(drop_spark_tables(settings, spec.table_name)) == {"staging", "datalake", "base"}
    again = catalog.run_object(settings, spec, sample="clean", engine="spark", force=True)[0]
    assert again["status"] == "succeeded", again["message"]
    assert again["rows"]["datalake_inserted"] == 40


@pytest.mark.spark
def test_spark_monitor_logs_a_stage_that_ends_between_polls(spark_ok, tmp_path, monkeypatch):
    """The monitor polls twice a second; a short stage used to start and end between polls and never reach the
    live log, so this test's neighbour failed when Spark was warm. Stages are now also found through the run's jobs."""
    from prism.core.config import load_settings
    from prism.engine import spark_iceberg

    lines: list[str] = []
    monkeypatch.setattr(spark_iceberg, "log", lambda text, *a, **k: lines.append(text))
    spark = spark_iceberg.get_session(load_settings())
    with spark_iceberg.SparkMonitor(spark, tmp_path / "none.log", interval=60):  # no poll happens during the run
        spark.range(10).selectExpr("sum(id)").collect()
    assert any(t.startswith("Spark stage") and "started" in t for t in lines)
    assert any(t.startswith("Spark stage") and "finished" in t for t in lines)


def test_the_lines_under_a_spark_error_keep_its_level(spark_ok, tmp_path, monkeypatch):
    """Spark's own lines are folded away in the app, so the rest of an error must not count as one of them."""
    from prism.core.config import load_settings
    from prism.engine import spark_iceberg

    lines: list[tuple[str, str]] = []
    monkeypatch.setattr(spark_iceberg, "log", lambda text, level="info": lines.append((level, text)))
    path = tmp_path / "spark.log"
    with spark_iceberg.SparkMonitor(spark_iceberg.get_session(load_settings()), path, interval=60) as monitor:
        path.write_text("10:00:00 INFO SparkWrite: Committed\n10:00:01 ERROR Executor: Task failed\n"
                        "java.io.IOException: disk\n", encoding="utf-8")
        monitor._poll()
        with path.open("a", encoding="utf-8") as fh:
            fh.write("Caused by: no space\n10:00:02 INFO SparkWrite: Committed\n")
    assert [level for level, text in lines if not text.startswith("Spark stage")] == [
        "spark", "error", "error", "error", "spark"]


def test_json_object_and_child_tables_match_the_local_engine(settings, spark_ok, tmp_path):
    """D178: the same two exports, split and opened into four tables, on both engines."""
    from data.synthetic.mdm_json import write_files
    from prism.core import json_source

    spec = catalog.load_object(settings, D, "customer")
    files = list(write_files(tmp_path / "mdm").values())
    results, tables = {}, {}
    for name in ("local", "spark"):
        with catalog.engine_session(settings, name) as eng:
            results[name] = [json_source.run_json_file(settings, spec, eng, f, now=T0 + timedelta(days=i))
                             for i, f in enumerate(files)]
            tables[name] = [_rows(eng, s, "datalake") for s in (spec, *spec.child_specs())]
    for a, b in zip(results["local"], results["spark"]):
        assert a["status"] == b["status"] == "succeeded", b["message"]
        assert a["json"]["tables"] == b["json"]["tables"]
    for layer in ("staging", "datalake"):  # the table list on the Data tab, read without a Spark session
        counts = catalog.row_counts(settings, spec, layer, "spark")
        assert counts == {s.object: catalog.preview(settings, s, layer, 1, engine="spark")["total"]
                          for s in (spec, *spec.child_specs())} and all(counts.values())
    assert tables["local"] == tables["spark"]


def test_a_small_load_starts_no_python_programs_and_writes_one_file_a_table(settings, spark_ok, monkeypatch):
    """Rows handed over as Python objects need a Python program for each task (on Windows a new one every time, never
    reused), and one small file for each processor core. They now go through Arrow, which needs neither."""
    from pyspark.core.rdd import RDD

    def refuse(*_):
        raise AssertionError("this step starts Python workers")

    monkeypatch.setattr(RDD, "_to_java_object_rdd", refuse)
    spec = catalog.load_object(settings, D, "customer")
    for loads, sample in enumerate(("mdm_day1", "mdm_day2"), start=1):  # the second also closes rows
        (run,) = catalog.run_object(settings, spec, sample=sample, engine="spark")
        assert run["status"] == "succeeded", run["message"]
        with catalog.engine_session(settings, "spark") as eng:
            for table in (spec, *spec.child_specs()):
                assert eng.spark.table(f"{eng.ident(table, 'staging')}.files").count() == loads, table.object


def test_a_small_load_asks_spark_few_questions(settings, spark_ok):
    """Each Spark job costs a second or more on a slow laptop, whatever the size of the data."""
    from prism.core import run_log

    spec = catalog.load_object(settings, D, "customer")
    (run,) = catalog.run_object(settings, spec, sample="mdm_day1", engine="spark", log_id="few")
    assert run["status"] == "succeeded", run["message"]
    ran = [line["text"] for line in run_log.live("few")["lines"]
           if line["text"].startswith("Spark stage") and "finished" in line["text"] and "(0/" not in line["text"]]
    assert len(ran) <= 30 * 4, len(ran)  # four tables


def test_a_large_frame_keeps_its_partitions(settings, spark_ok, monkeypatch):
    from prism.engine import spark_iceberg

    monkeypatch.setattr(spark_iceberg, "PARTITION_BYTES", 100)
    with catalog.engine_session(settings, "spark") as eng:
        table = pa.table({"k": [f"{i:06d}" for i in range(4000)]})
        assert eng.frame_from_arrow(table).rdd.getNumPartitions() == min(4000, eng.spark.sparkContext.defaultParallelism)
        assert sorted(r["k"] for r in eng.frame_from_arrow(table).collect()) == table["k"].to_pylist()
        monkeypatch.setattr(spark_iceberg, "PARTITION_BYTES", 10**9)
        assert eng.frame_from_arrow(table).rdd.getNumPartitions() == 1
        assert eng.frame_from_arrow(table.slice(0, 0)).count() == 0
        monkeypatch.setattr(type(eng.spark), "version", property(lambda _: "3.5.6"))  # Glue: no Arrow table there
        two = pa.table({"k": ["a", None], "n": pa.array([1, 2], pa.int32())})
        assert [tuple(r) for r in eng.frame_from_arrow(two).collect()] == [("a", 1), (None, 2)]
        assert eng.frame_from_arrow(two.slice(0, 0)).count() == 0


def test_rest_api_object_and_the_tables_of_its_lists_match_the_local_engine(settings, spark_ok):
    """D179: a full pull, then one booking changed, one with an item less and one gone, on both engines."""
    import copy

    from rest_helpers import SYS, add_system, onboard

    from prism.connectors.rest_api.mock_api import demo_api, reset_demo_api

    reset_demo_api()
    add_system(settings, SYS)
    spec = onboard(settings, lists={"$.slots": "table"}, extract="full", window=None, initial_from=None,
                   deletes="full_compare", deleted_when=None)
    before = copy.deepcopy(demo_api().records)
    after = copy.deepcopy(before)
    after[0]["slots"][0]["minutes"] = 5
    next(r for r in after if len(r["slots"]) == 2)["slots"].pop()
    after.pop()
    changes, tables = {}, {}
    for name in ("local", "spark"):
        changes[name] = []
        for records in (before, after):
            demo_api().records = copy.deepcopy(records)
            [run] = catalog.run_object(settings, spec, sample="pull", engine=name)
            assert run["status"] == "succeeded", run["message"]
            changes[name].append(run["rest_api"]["tables"])
        with catalog.engine_session(settings, name) as eng:
            flag = settings.scd2("is_current")
            tables[name] = [[(r["record_hash"], r["key_hash"], r[flag]) for r in _rows(eng, s, "datalake")]
                            for s in (spec, *spec.child_specs())]
    reset_demo_api()
    assert changes["local"] == changes["spark"]
    assert [sorted(t) for t in tables["local"]] == [sorted(t) for t in tables["spark"]]


def _terms(tmp_path, name, rows):
    f = tmp_path / name
    f.write_text("payment_term_id,term_code,days_due,updated_at\n" + "".join(
        f"{k},{code},{days},2026-11-01 00:00:00\n" for k, code, days in rows), encoding="utf-8")
    return f


def _terms_spec(left_out=False, **over):
    data = payment_term_spec().model_dump(mode="json", exclude={"source"})
    data.update(source={"system": "aps", "connector": "file_csv", "location": "aps/terms",
                        "file_pattern": "terms_*.csv"}, load_mode="incremental_file", base={"enabled": True}, **over)
    for c in data["columns"]:
        c["staging_only"] = left_out and c["name"] == "days_due"
    return payment_term_spec().model_validate(data)


def test_a_left_out_column_gives_identical_tables(spark_ok, settings, tmp_path):
    """The column goes to the datalake first, then stays in staging (D182)."""
    from prism.connectors.file_csv import land_file as land

    before, after = _terms_spec(), _terms_spec(left_out=True)
    files = [_terms(tmp_path, "terms_1.csv", [(1, "A", 30), (2, "B", 30)]),
             _terms(tmp_path, "terms_2.csv", [(1, "A2", 45), (2, "B", 60)]),
             _terms(tmp_path, "terms_3.csv", [(1, "A2", 50), (2, "B", 70), (3, "C", 10)])]
    both = {}
    for name in ("local", "spark"):
        s = settings.__class__(**{**settings.__dict__, "landing": settings.root / name / "landing",
                                  "warehouse": settings.root / name / "warehouse"})
        engine = catalog.make_engine(s, name)
        both[name] = (engine, [run_file(s, spec, land(s, spec, f), engine, now=T0 + timedelta(hours=i),
                                        business_date=T0.date())
                               for i, (spec, f) in enumerate(zip((before, after, after), files))])
    _assert_same(after, both)
    spark = both["spark"][0]
    assert both["spark"][1][2].rows["datalake_skipped"] == 2  # only days_due changed, so no new version
    lake = {(r["term_code"], r["latest_row_indicator"]): r["days_due"] for r in spark.read_table(after, "datalake")}
    assert lake[("A", "N")] == 30 and lake[("A2", "Y")] is None and lake[("C", "Y")] is None
    assert {r["days_due"] for r in spark.read_table(after, "staging")} >= {50, 70, 10}


def test_append_tables_and_layouts_are_identical(spark_ok, settings, tmp_path):
    spec = _terms_spec(datalake={"history": "append"})
    both = _run_both(settings, spec, [_terms(tmp_path, "terms_1.csv", [(1, "A", 30), (2, None, 45)][:1])])
    le, se = both["local"][0], both["spark"][0]
    for layer in ("datalake", "base"):
        assert se.spark.table(se.table(spec, layer)).columns == [f.name for f in le.table(spec, layer).schema().fields]
    assert se.spark.table(se.table(spec, "staging")).columns[-1] == "source_row_number"
    _assert_same(spec, both)


def test_an_older_spark_table_gets_the_standard_order_and_new_names(spark_ok, settings, tmp_path):
    """A table with another column order, whose standard columns had other names, is changed in place (D182). A
    staging batch that Spark has not read yet keeps working too."""
    from prism.core import standard_columns
    from prism.engine.spark_iceberg import read_static

    spec = _terms_spec()
    engine = catalog.make_engine(settings, "spark")
    run_file(settings, spec, land_file(settings, spec, _terms(tmp_path, "terms_1.csv", [(1, "A", 30)])), engine, now=T0,
             business_date=T0.date())
    ident = engine.ident(spec, "datalake")
    engine.spark.sql(f"ALTER TABLE {ident} ALTER COLUMN days_due AFTER latest_row_indicator")
    engine.control.set_load_state(engine.control.object_id(spec), "staging_to_datalake", engine.name,
                                  last_snapshot_id=None, run_id=None, last_business_date=None)
    standard_columns.apply_names(settings, {"batch_id": "load_batch", "is_current": "is_latest"})
    assert "load_batch" in read_static(settings, "datalake", spec.table_name).column_names
    result = run_file(settings, spec, land_file(settings, spec, _terms(tmp_path, "terms_2.csv", [(1, "A2", 30)])), engine,
                      now=T0 + timedelta(hours=1), business_date=T0.date())
    assert result.status == "succeeded", result.message
    wanted = engine.schema(spec, "datalake").names
    at = wanted.index("days_due")
    assert wanted[at + 1] == "updated_at"
    wanted[at:at + 2] = ["updated_at", "days_due"]  # days_due was moved behind it above, and source columns stay as they are
    assert engine.spark.table(ident).columns == wanted
    assert sorted((r["term_code"], r["is_latest"], r["days_due"]) for r in engine.read_table(spec, "datalake")) == [
        ("A", "N", 30), ("A2", "Y", 30)]


def test_spark_renames_a_load_column_before_a_source_column_takes_its_old_name(spark_ok, settings, tmp_path):
    from prism.core import standard_columns

    spec = _terms_spec()
    engine = catalog.make_engine(settings, "spark")
    run_file(settings, spec, land_file(settings, spec, _terms(tmp_path, "terms_1.csv", [(1, "A", 30)])), engine, now=T0,
             business_date=T0.date())
    was = engine.read_table(spec, "datalake")[0]["source_file"]
    standard_columns.apply_names(settings, {"source_file": "landing_file"})
    data = spec.model_dump(mode="json")
    data["columns"].append({"name": "source_file", "source": "source_file", "type": "string"})
    wider = ObjectSpec.model_validate(data)
    assert engine.spark.table(engine.table(wider, "datalake")).columns == engine.schema(wider, "datalake").names
    row = engine.read_table(wider, "datalake")[0]
    assert (row["landing_file"], row["source_file"]) == (was, None) and was
