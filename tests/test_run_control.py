"""Run control tables, engine choice and controls that stop a run (D64). No Spark needed."""

from datetime import date, datetime, timedelta, timezone

import os

import pytest
from fastapi.testclient import TestClient

from data.synthetic.generate import write_fixtures
from prism.api.app import create_app
from prism.cli import main
from prism.connectors.file_csv import land_file
from prism.core import catalog
from prism.core.checks import CheckResult
from prism.core.pipeline import run_file
from prism.core.run_control import RunControl, load_pattern, object_key
from prism.engine import spark_iceberg
from prism.engine.local_iceberg import LocalIcebergEngine

BASE = "/api/objects/finance_accounting/adyen_settlement_detail"
T0 = datetime(2026, 11, 30, 6, 0, tzinfo=timezone.utc)


def test_registry_gives_one_stable_object_id(settings, spec):
    rc = RunControl(settings.warehouse)
    first = rc.object_id(spec)
    assert rc.object_id(spec) == first and len(first) == 32
    assert object_key(spec) == "finance_accounting.adyen.adyen_settlement_detail"
    assert rc.table("object_registry")[0]["load_pattern"] == load_pattern(spec) == "scd2"


def test_load_state_and_rejected_snapshots(settings, spec):
    rc = RunControl(settings.warehouse)
    oid = rc.object_id(spec)
    assert rc.load_state(oid, "staging_to_datalake", "spark_iceberg") is None
    rc.set_load_state(oid, "staging_to_datalake", "spark_iceberg", last_snapshot_id=11, run_id="r1")
    rc.set_load_state(oid, "staging_to_datalake", "spark_iceberg", last_business_date="2026-11-30")
    state = rc.load_state(oid, "staging_to_datalake", "spark_iceberg")
    assert state["last_snapshot_id"] == 11 and state["last_business_date"] == "2026-11-30"
    rc.reject_snapshot(oid, "spark_iceberg", 12, "b2")
    assert rc.rejected_snapshots(oid, "spark_iceberg") == {12}
    assert rc.rejected_snapshots(oid, "local_iceberg") == set()


def test_local_runs_write_run_control_audit_and_controls(settings, spec, tmp_path):
    fx = write_fixtures(tmp_path / "fx")
    engine = LocalIcebergEngine(settings)
    ok = run_file(settings, spec, land_file(settings, spec, fx["clean"]), engine, now=T0,
                  business_date=date(2026, 11, 30))
    again = run_file(settings, spec, land_file(settings, spec, fx["clean"]), engine, now=T0 + timedelta(minutes=1), force=True,
                     business_date=date(2026, 11, 30))
    late = run_file(settings, spec, land_file(settings, spec, fx["resent"]), engine, now=T0 + timedelta(minutes=2),
                    business_date=date(2026, 11, 1))
    engine.close()
    assert (ok.run_type, again.run_type, late.run_type) == ("manual", "reprocess", "backfill")
    rc = RunControl(settings.warehouse)
    runs = rc.runs()
    assert [r["attempt"] for r in runs] == [1, 2, 1]
    assert {r["engine"] for r in runs} == {"local_iceberg"} and runs[0]["status"] == "succeeded"
    audit = {a["layer"]: a for a in rc.table("table_audit", ok.batch_id)}
    assert set(audit) == {"staging", "datalake", "base"}
    assert audit["datalake"]["inserted"] == 40 and audit["base"]["inserted"] == 40
    controls = rc.table("control_result", ok.batch_id)
    assert {"key_unique", "datalake_to_base"} <= {c["name"] for c in controls}
    assert all(c["severity"] in ("fail", "warn") for c in controls)


class FailingControls(LocalIcebergEngine):
    """The local engine with a datalake control that always fails."""

    base_called = False

    def layer_controls(self, spec, layer, batch_id):
        return [CheckResult("one_latest_row_per_key", layer, False, "two latest rows")] if layer == "datalake" else []

    def merge_base(self, *args, **kwargs):
        self.base_called = True
        return super().merge_base(*args, **kwargs)


def test_a_fail_control_stops_the_run_before_base(settings, spec, tmp_path):
    fx = write_fixtures(tmp_path / "fx")
    engine = FailingControls(settings)
    result = run_file(settings, spec, land_file(settings, spec, fx["clean"]), engine, now=T0)
    assert result.status == "failed" and "base not loaded" in result.message
    assert not engine.base_called and engine.count(spec, "base") == 0
    engine.close()
    failed = [c for c in RunControl(settings.warehouse).table("control_result") if c["status"] == "FAIL"]
    assert [(c["layer"], c["name"], c["severity"]) for c in failed] == [("datalake", "one_latest_row_per_key", "fail")]


def test_engine_choice_and_unknown_engine(settings):
    assert catalog.resolve_engine(settings) == "local"
    assert catalog.resolve_engine(settings, "spark_iceberg") == "spark"
    with pytest.raises(ValueError):
        catalog.resolve_engine(settings, "flink")
    assert catalog.make_engine(settings, "local").name == "local_iceberg"


@pytest.fixture
def no_java(monkeypatch):
    monkeypatch.setattr(spark_iceberg, "_java_binary", lambda: None)
    monkeypatch.setattr(spark_iceberg.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(spark_iceberg, "_session", None)


def test_spark_without_java_says_what_to_install(settings, no_java):
    status = spark_iceberg.spark_status(settings)
    assert not status["available"] and "JAVA_HOME" in status["reason"]
    with pytest.raises(catalog.EngineUnavailable, match="Java"):
        catalog.make_engine(settings, "spark")
    options = {o["value"]: o for o in catalog.engine_options(settings)}
    assert options["local"]["available"] and options["local"]["default"]
    assert not options["spark"]["available"] and "JAVA_HOME" in options["spark"]["reason"]


def _fake_java(folder, major):
    """A java that only answers -version, like the org laptop's Zulu 11 or a portable Temurin 17."""
    bin_dir = folder / "bin"
    bin_dir.mkdir(parents=True)
    java = bin_dir / "java"
    java.write_text(f'#!/bin/sh\necho \'openjdk version "{major}.0.21" 2023-10-17 LTS\' >&2\n', encoding="utf-8")
    java.chmod(0o755)
    return folder


@pytest.fixture
def pyspark_present(monkeypatch):
    monkeypatch.setattr(spark_iceberg.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(spark_iceberg.os, "name", "posix")


@pytest.mark.skipif(os.name == "nt", reason="fake java is a shell script")
def test_only_java_11_on_path_says_spark_needs_17(settings, tmp_path, monkeypatch, pyspark_present):
    old = _fake_java(tmp_path / "zulu11", 11)
    monkeypatch.delenv("JAVA_HOME", raising=False)
    monkeypatch.setenv("PATH", str(old / "bin"))
    reason = spark_iceberg.spark_status(settings)["reason"]
    assert reason.startswith("Only Java 11 found") and "needs Java 17" in reason and "setup-spark.ps1" in reason
    monkeypatch.setenv("JAVA_HOME", str(old))
    assert spark_iceberg.spark_status(settings)["reason"].startswith("JAVA_HOME points to Java 11")


@pytest.mark.skipif(os.name == "nt", reason="fake java is a shell script")
def test_java_home_17_wins_over_an_older_java_first_on_path(settings, tmp_path, monkeypatch, pyspark_present):
    old, jdk = _fake_java(tmp_path / "zulu11", 11), _fake_java(tmp_path / "jdk-17", 17)
    monkeypatch.setenv("JAVA_HOME", str(jdk))
    monkeypatch.setenv("PATH", os.pathsep.join([str(old / "bin"), "/usr/bin"]))
    status = spark_iceberg.spark_status(settings)
    assert status["available"] and status["java"] == 17
    assert "java on PATH is Java 11" in status["note"]
    spec_option = {o["value"]: o for o in catalog.engine_options(settings)}["spark"]
    assert "Note: java on PATH is Java 11" in spec_option["detail"]
    spark_iceberg.use_java_home_first()
    assert os.environ["PATH"].split(os.pathsep)[:2] == [str(jdk / "bin"), str(old / "bin")]


@pytest.mark.skipif(os.name == "nt", reason="fake java is a shell script")
def test_spark_settings_from_env_file_written_by_setup_script(settings, tmp_path, monkeypatch, pyspark_present):
    jdk = _fake_java(tmp_path / "tools" / "jdk-17.0.13+11", 17)
    jar = tmp_path / "tools" / "jars" / "iceberg-spark-runtime-4.1_2.13-1.11.0.jar"
    (settings.root / ".env").write_text(f"ANTHROPIC_API_KEY=\nJAVA_HOME={jdk}\nPRISM_SPARK_JARS={jar}\n",
                                        encoding="utf-8")
    for name in ("JAVA_HOME", "PRISM_SPARK_JARS"):
        monkeypatch.setenv(name, "")  # this terminal set nothing; restored after the test
    status = spark_iceberg.spark_status(settings)
    assert status["available"] and status["java"] == 17
    assert os.environ["JAVA_HOME"] == str(jdk) and os.environ["PRISM_SPARK_JARS"] == str(jar)
    other = _fake_java(tmp_path / "jdk-21", 21)
    monkeypatch.setenv("JAVA_HOME", str(other))  # a terminal's own JDK 17+ wins over .env
    spark_iceberg.apply_env_file(settings)
    assert os.environ["JAVA_HOME"] == str(other)
    zulu11 = _fake_java(tmp_path / "zulu11", 11)
    monkeypatch.setenv("JAVA_HOME", str(zulu11))  # a system JAVA_HOME on Java 11 does not
    assert spark_iceberg.spark_status(settings)["available"] and os.environ["JAVA_HOME"] == str(jdk)


def test_spark_without_pyspark(settings, monkeypatch):
    monkeypatch.setattr(spark_iceberg.importlib.util, "find_spec", lambda name: None)
    assert 'pip install -e ".[spark]"' in spark_iceberg.spark_status(settings)["reason"]


def test_run_now_on_spark_without_java_is_refused_cleanly(settings, tmp_path, no_java):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    engines = client.get("/api/engines").json()
    assert [e["value"] for e in engines] == ["local", "spark"]
    res = client.post(BASE + "/runs", json={"sample": "clean", "engine": "spark"})
    assert res.status_code == 409 and "Java" in res.json()["detail"]
    assert client.get(BASE + "/runs").json() == []  # nothing landed or run
    assert not (settings.landing).exists() or not any(settings.landing.rglob("*.csv"))
    ok = client.post(BASE + "/runs", json={"sample": "clean"})  # the local engine still runs
    assert ok.status_code == 200 and ok.json()["results"][0]["engine"] == "local_iceberg"
    rc = client.get(BASE + "/run-control").json()
    assert rc[0]["status"] == "succeeded" and {a["layer"] for a in rc[0]["audit"]} == {"staging", "datalake", "base"}
    assert client.post(BASE + "/runs", json={"sample": "clean", "engine": "flink"}).status_code == 422
    empty = client.get(BASE + "/data?layer=datalake&engine=spark").json()
    assert empty["total"] == 0 and empty["engine"] == "spark"


def test_session_settings(settings, monkeypatch):
    monkeypatch.delenv("PRISM_SPARK_JARS", raising=False)
    conf = spark_iceberg.session_conf(settings)
    assert conf["spark.jars.packages"].startswith("org.apache.iceberg:iceberg-spark-runtime-")
    assert conf["spark.sql.catalog.prism.type"] == "hadoop"
    assert conf["spark.sql.catalog.prism.warehouse"] == (settings.warehouse / "spark").as_uri()
    assert conf["spark.sql.session.timeZone"] == "UTC"
    monkeypatch.setenv("PRISM_SPARK_JARS", "/opt/jars/iceberg.jar")
    settings.spark = {"catalog": {"type": "glue", "warehouse": "s3://example/warehouse"}, "conf": {"spark.x": 1}}
    conf = spark_iceberg.session_conf(settings)
    assert conf["spark.jars"] == "/opt/jars/iceberg.jar" and "spark.jars.packages" not in conf
    assert conf["spark.sql.catalog.prism.type"] == "glue" and conf["spark.x"] == "1"


def test_helpers():
    assert spark_iceberg.parse_java_version('openjdk version "17.0.12" 2024-07-16') == 17
    assert spark_iceberg.parse_java_version('java version "1.8.0_402"') == 8
    assert spark_iceberg.parse_java_version("garbage") is None
    assert spark_iceberg.java_date_format("%Y%m%d") == "yyyyMMdd"
    assert spark_iceberg.java_date_format("%Y-%m-%d %H:%M:%S") == "yyyy-MM-dd HH:mm:ss"


def test_cli_engines_and_runs(settings, monkeypatch, capsys, tmp_path, no_java):
    monkeypatch.setattr("prism.cli.load_settings", lambda config_file=None: settings)
    assert main(["engines"]) == 0
    out = capsys.readouterr().out
    assert "ok  local" in out and "--  spark" in out and "JAVA_HOME" in out
    assert main(["runs"]) == 0
    assert "no runs recorded" in capsys.readouterr().out
    with pytest.raises(SystemExit, match="Java"):
        main(["run", "--engine", "spark"])


def test_spark_windows_file_uris_open_as_drive_paths():
    """Spark on Windows writes file:/C:/...; PyIceberg must open C:/... (WinError 123 otherwise)."""
    from prism.engine.spark_iceberg import LocalFileIO, file_io_properties, local_file_path

    assert local_file_path("/C:/work/prism/warehouse/spark/x.parquet") == "C:/work/prism/warehouse/spark/x.parquet"
    assert local_file_path("///D:/w/a.avro") == "D:/w/a.avro"
    assert local_file_path("/srv/w/a.avro") == "/srv/w/a.avro"
    assert LocalFileIO.parse_location("file:/C:/work/w/m.json") == ("file", "", "C:/work/w/m.json")
    assert LocalFileIO.parse_location("file:///C:/work/w/m.json") == ("file", "", "C:/work/w/m.json")
    assert LocalFileIO.parse_location("file:/tmp/w/m.json") == ("file", "", "/tmp/w/m.json")
    from pyiceberg.io import load_file_io

    assert isinstance(load_file_io(file_io_properties()), LocalFileIO)


def test_run_log_is_live_while_running_and_saved_per_run(settings, tmp_path):
    from prism.core import run_log

    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    res = client.post(BASE + "/runs", json={"sample": "clean", "log_id": "abc-123"})
    assert res.status_code == 200
    batch = res.json()["results"][0]["batch_id"]
    live = client.get("/api/run-logs/abc-123").json()
    assert live["done"] and not live["failed"]
    texts = [line["text"] for line in live["lines"]]
    assert texts[0].startswith("Run now: finance_accounting.adyen_settlement_detail on the local engine")
    assert any(t.startswith("Datalake: 40 new") for t in texts)
    assert any("Base: 40 inserted" in t for t in texts) and "succeeded" in texts[-1]
    assert client.get("/api/run-logs/abc-123", params={"after": len(texts)}).json()["lines"] == []
    saved = client.get(f"{BASE}/runs/{batch}/log").json()
    assert saved["saved"] and saved["lines"][0]["text"].startswith("settlement_detail_report_batch_101.csv: run on")
    assert client.get(f"{BASE}/runs/nope/log").status_code == 404
    assert client.get("/api/run-logs/unknown").json()["known"] is False
    # Outside a run, logging is a no-op; bad ids are not captured
    run_log.log("nobody listens")
    with run_log.capture("../bad"):
        run_log.log("ignored")
    assert run_log.live("../bad")["known"] is False


def test_run_log_marks_a_refused_spark_run_failed(settings, tmp_path, no_java):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    assert client.post(BASE + "/runs", json={"sample": "clean", "engine": "spark", "log_id": "s1"}).status_code == 409
    live = client.get("/api/run-logs/s1").json()
    assert live["done"] and live["failed"] and "Java" in live["lines"][-1]["text"]
