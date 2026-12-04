"""PySpark and the Iceberg Spark runtime must be built for the same Spark (D88). No JVM is started."""

from __future__ import annotations

import os
import sys
import tomllib
import types
from pathlib import Path

import pytest

from prism.engine import spark_iceberg as si

REPO = Path(__file__).resolve().parents[1]
JAR_41 = "iceberg-spark-runtime-4.1_2.13-1.11.0.jar"


def _spark_dir(folder: Path, version: str, scala: str = "2.13") -> Path:
    jars = folder / "jars"
    jars.mkdir(parents=True)
    for name in (f"spark-sql_{scala}-{version}.jar", f"spark-core_{scala}-{version}.jar", "py4j-0.10.9.9.jar"):
        (jars / name).write_bytes(b"")
    return folder


@pytest.fixture
def installed(tmp_path, monkeypatch):
    """Pretend the venv has PySpark <version> (its pip package with the Spark jars inside), and no SPARK_HOME."""
    def install(version: str, scala: str = "2.13") -> Path:
        pkg = _spark_dir(tmp_path / f"pyspark-{version}-{scala}", version, scala)
        monkeypatch.setattr(si, "_pyspark_package_dir", lambda: pkg)
        monkeypatch.setattr("importlib.metadata.version", lambda name: version)
        return pkg

    for var in ("SPARK_HOME", "PRISM_SPARK_JARS", "PYSPARK_PYTHON", "PYSPARK_DRIVER_PYTHON"):
        monkeypatch.delenv(var, raising=False)  # and restored afterwards, whatever the test sets
    return install


def test_pin_in_pyproject_is_exact_and_matches_the_fallback():
    extra = tomllib.loads((REPO / "pyproject.toml").read_text(encoding="utf-8"))["project"]["optional-dependencies"]
    assert extra["spark"] == [f"pyspark=={si.PINNED_PYSPARK}"]
    assert si.spark_line(si.PINNED_PYSPARK) == si.TESTED_SPARK
    assert si.pinned_pyspark() == si.PINNED_PYSPARK  # read from the installed metadata, or the fallback


def test_runtime_artifact_follows_the_installed_spark(installed):
    installed("4.1.4")
    rt = si.spark_runtime()
    assert (rt["version"], rt["line"], rt["scala"], rt["source"]) == ("4.1.4", "4.1", "2.13", "pyspark")
    assert si.default_packages() == "org.apache.iceberg:iceberg-spark-runtime-4.1_2.13:1.11.0"
    installed("4.0.1")
    assert si.iceberg_runtime_artifact(si.spark_runtime()) == "iceberg-spark-runtime-4.0_2.13"
    installed("3.5.6", scala="2.12")
    assert si.default_packages() == "org.apache.iceberg:iceberg-spark-runtime-3.5_2.12:1.11.0"


def test_session_packages_are_derived_when_nothing_is_configured(settings, installed):
    installed("4.0.1")
    assert si.session_conf(settings)["spark.jars.packages"].endswith("iceberg-spark-runtime-4.0_2.13:1.11.0")
    settings.spark = {"packages": "org.apache.iceberg:iceberg-spark-runtime-4.0_2.13:1.10.0"}
    assert si.session_conf(settings)["spark.jars.packages"].endswith("4.0_2.13:1.10.0")  # config still wins


def test_spark_41_jar_with_pyspark_40_is_refused_with_the_fix(settings, installed, monkeypatch):
    """The org laptop case: setup fetched the 4.1 jar, then something downgraded PySpark to 4.0."""
    installed("4.0.1")
    monkeypatch.setenv("PRISM_SPARK_JARS", str(Path("tools") / "jars" / JAR_41))
    problem = si.runtime_problem(settings, si.spark_runtime())
    assert f"({JAR_41}) is built for Spark 4.1 (Scala 2.13)" in problem
    assert "starts PySpark 4.0.1" in problem
    assert f'pip install "pyspark=={si.pinned_pyspark()}"' in problem
    assert "iceberg-spark-runtime-4.0_2.13-1.11.0.jar" in problem  # the jar to fetch if 4.0 was meant
    installed("4.1.4")
    assert si.runtime_problem(settings, si.spark_runtime()) is None
    installed("4.1.4", scala="2.12")
    assert "(Scala 2.13)" in si.runtime_problem(settings, si.spark_runtime())


def test_config_packages_for_another_spark_are_refused(settings, installed):
    installed("4.1.4")
    settings.spark = {"packages": "org.apache.iceberg:iceberg-spark-runtime-4.0_2.13:1.11.0"}
    problem = si.runtime_problem(settings, si.spark_runtime())
    assert problem.startswith("The Iceberg runtime in config.yaml spark.packages") and "Spark 4.0" in problem
    settings.spark = {"packages": "org.example:other:1.0"}  # no Iceberg runtime named: nothing to compare
    assert si.runtime_problem(settings, si.spark_runtime()) is None


def test_spark_home_wins_and_a_different_one_is_refused(settings, installed, tmp_path, monkeypatch):
    installed("4.1.4")
    home = _spark_dir(tmp_path / "spark-4.0.1-bin-hadoop3", "4.0.1")
    monkeypatch.setenv("SPARK_HOME", str(home))
    rt = si.spark_runtime()
    assert (rt["version"], rt["source"], rt["pyspark"]) == ("4.0.1", "SPARK_HOME", "4.1.4")
    problem = si.runtime_problem(settings, rt)
    assert problem.startswith("SPARK_HOME points to Spark 4.0.1") and "Remove-Item Env:SPARK_HOME" in problem
    monkeypatch.setenv("SPARK_HOME", str(tmp_path / "missing"))  # no jars there: PySpark's own Spark is read
    assert si.spark_runtime()["source"] == "pyspark"


def test_spark_status_reports_the_mismatch_before_java(settings, installed, monkeypatch):
    installed("4.0.1")
    monkeypatch.setattr(si.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(si, "_java_binary", lambda: None)  # would say "Java not found" if checked first
    monkeypatch.setenv("PRISM_SPARK_JARS", JAR_41)
    status = si.spark_status(settings)
    assert not status["available"] and status["spark"] == "4.0.1"
    assert "is built for Spark 4.1" in status["reason"] and "Java" not in status["reason"]


def test_untested_spark_line_is_a_note_not_a_block(settings, installed, monkeypatch):
    installed("4.0.1")
    monkeypatch.setattr(si.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(si, "_java_binary", lambda: sys.executable)
    monkeypatch.setattr(si, "_java_home_binary", lambda: None)
    monkeypatch.setattr(si, "java_major", lambda java: 17)
    monkeypatch.setattr(si.os, "name", "posix")
    status = si.spark_status(settings)  # no jar configured: the 4.0 runtime is derived, so it can start
    assert status["available"] and status["iceberg_runtime"].endswith("iceberg-spark-runtime-4.0_2.13:1.11.0")
    assert "tested on Spark 4.1" in status["note"]


def test_session_start_with_a_wrong_jar_says_what_to_do(settings, installed, monkeypatch):
    """A jar whose name does not show its Spark gets past the check; the Java error at start-up is translated."""
    installed("4.0.1")
    monkeypatch.setattr(si, "spark_status", lambda s: {"available": True, "pyspark": "4.0.1", "java": 17})
    monkeypatch.setattr(si, "_session", None)
    monkeypatch.setenv("PRISM_SPARK_JARS", "/opt/jars/iceberg-runtime.jar")
    java_error = ("An error occurred while calling o55.conf.\n: java.lang.NoSuchMethodError: 'void org.apache.spark"
                  ".sql.catalyst.parser.ParserInterface.$init$(org.apache.spark.sql.catalyst.parser.ParserInterface)'")

    class Conf:
        def get(self, key):
            raise RuntimeError(java_error)

    class Builder:
        def __getattr__(self, name):
            return lambda *a, **k: self

        def getOrCreate(self):
            return types.SimpleNamespace(conf=Conf(), version="4.0.1")

    fake_sql = types.ModuleType("pyspark.sql")
    fake_sql.SparkSession = types.SimpleNamespace(builder=Builder())
    monkeypatch.setitem(sys.modules, "pyspark", types.ModuleType("pyspark"))
    monkeypatch.setitem(sys.modules, "pyspark.sql", fake_sql)
    with pytest.raises(si.SparkUnavailable) as err:
        si.get_session(settings)
    msg = str(err.value)
    assert "built for another Spark or Scala version" in msg and "Spark 4.0.1" in msg
    assert f'pip install "pyspark=={si.pinned_pyspark()}"' in msg and "NoSuchMethodError" in msg
    assert si._session is None  # the next attempt starts fresh


@pytest.mark.skipif(os.name == "nt", reason="fake python is a shell script")
def test_spark_workers_run_this_python_not_another_on_the_machine(tmp_path, monkeypatch):
    """The org laptop's second error: PYSPARK_PYTHON named a Python 3.12, PRISM ran on 3.14 (PYTHON_VERSION_MISMATCH).
    The fake answers 2.7 so it differs from whichever Python runs the tests."""
    other = tmp_path / "python312"
    other.write_text("#!/bin/sh\necho 2.7\n", encoding="utf-8")
    other.chmod(0o755)
    monkeypatch.setenv("PYSPARK_PYTHON", str(other))
    monkeypatch.delenv("PYSPARK_DRIVER_PYTHON", raising=False)
    here = "%d.%d" % sys.version_info[:2]
    note = si.worker_python()
    assert note == f"PYSPARK_PYTHON pointed to Python 2.7 ({other}); Spark uses this Python {here} instead"
    assert os.environ["PYSPARK_PYTHON"] == str(other)  # only reported
    assert si.worker_python(apply=True) == note
    assert os.environ["PYSPARK_PYTHON"] == os.environ["PYSPARK_DRIVER_PYTHON"] == sys.executable
    assert si.worker_python() is None
    other.write_text(f"#!/bin/sh\necho {here}\n", encoding="utf-8")  # same minor version: the person's choice stays
    monkeypatch.setenv("PYSPARK_PYTHON", str(other))
    assert si.worker_python(apply=True) is None and os.environ["PYSPARK_PYTHON"] == str(other)
    monkeypatch.setenv("PYSPARK_PYTHON", str(tmp_path / "gone" / "python.exe"))
    assert "a Python that does not run" in si.worker_python(apply=True)


def test_python_version_against_what_pyspark_supports(monkeypatch):
    assert si.SUPPORTED_PYTHON[0] <= sys.version_info[:2] <= si.SUPPORTED_PYTHON[1]
    assert si.python_support_note() is None
    monkeypatch.setattr(si, "SUPPORTED_PYTHON", ((3, 10), (3, 9)))
    assert "supports Python 3.10 to 3.9" in si.python_support_note()


def test_spark_status_notes_a_stray_pyspark_python(settings, installed, tmp_path, monkeypatch):
    installed("4.1.4")
    monkeypatch.setattr(si.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(si, "_java_binary", lambda: sys.executable)
    monkeypatch.setattr(si, "_java_home_binary", lambda: None)
    monkeypatch.setattr(si, "java_major", lambda java: 17)
    monkeypatch.setattr(si.os, "name", "posix")
    monkeypatch.setattr(si, "_python_minor", lambda exe: "2.7")
    monkeypatch.setenv("PYSPARK_PYTHON", str(tmp_path / "python312"))
    status = si.spark_status(settings)
    assert status["available"] and "PYSPARK_PYTHON pointed to Python 2.7" in status["note"]
