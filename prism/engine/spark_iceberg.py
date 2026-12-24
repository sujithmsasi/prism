"""Spark engine: one generic PySpark runner path writing Iceberg tables with MERGE INTO (D64).

It implements the same Engine protocol as the PyIceberg engine, so core (`run_file`), the checks, the ledger and
the spec are unchanged. What differs is how each layer is written, following docs/run-control-and-controls.md:

- staging is append-only: each batch is one Iceberg `append` snapshot.
- the datalake reads staging incrementally by snapshot id (from load_state.last_snapshot_id to the current
  snapshot), one snapshot at a time, and applies it with a single `MERGE INTO`: SCD2 versions with
  record_effective_date / record_expiration_date / latest_row_indicator (names from config), Qlik CDC apply
  (before-images skipped, changes in sequence order, each change a version, deletes as tombstones, idempotent
  by sequence), full snapshots closing missing keys. load_state advances only after the MERGE commits.
- base reads this run's batch from staging by batch id and MERGEs it (SCD1 or SCD2).
- controls after each layer: one latest row per key (fail), no overlapping windows (warn), datalake vs base.

Locally it runs Spark in this process (`local[*]`) with an Iceberg Hadoop catalog in `warehouse/spark`. On Glue or
EMR only the session settings change (config `spark.catalog`, e.g. the Glue catalog on S3); the code path is the same.
The PyIceberg engine stays the default; this one is chosen per run.
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import pyarrow as pa
from pyiceberg.io.pyarrow import PyArrowFileIO

from prism.core import change_list, model_history, row_hash, standard_columns, table_format, waiting
from prism.core.checks import CheckResult
from prism.core.config import Settings
from prism.core.run_control import HOP_STAGING_TO_DATALAKE, RunControl
from prism.core.run_log import log
from prism.core.spec import ObjectSpec
from prism.core.standard_columns import ROW_NUMBER  # staging only, so "last row per key wins" is exact
from prism.engine import spark_versions
from prism.engine.base import FOLLOWED, MergeResult
from prism.engine.local_iceberg import OP_BEFORE_IMAGE, OP_DELETE, TableSchemas

CATALOG = "prism"
LAYERS = ("staging", "datalake", "base")
DUPLICATE_KEY_LIMIT = 1000  # duplicate_current_keys returns at most this many keys (D109)
ICEBERG_VERSION = "1.11.0"  # the Iceberg release; the runtime artifact comes from the Spark PySpark starts (D88)
TESTED_SPARK = "4.1"  # the Spark line PRISM pins (pyproject extra `spark`) and tests
PINNED_PYSPARK = "4.1.4"  # fallback when the installed package metadata cannot be read; keep equal to pyproject
MERGE_KEYS = 1_000  # changed keys, at most, that a model's MERGE names, so Spark skips files without them (D191)
KEYS_IN_A_LIST = 200  # Iceberg skips no file for a longer IN list
FEW_KEYS = 200_000  # touched keys, at most, that Spark sends to every task to find their old rows (D187)
PARTITION_BYTES = 64 * 2**20  # rows PRISM hands to Spark: one task, and so one data file, for each 64 MB
DEFAULT_PACKAGES = f"org.apache.iceberg:iceberg-spark-runtime-{TESTED_SPARK}_2.13:{ICEBERG_VERSION}"
TABLE_PROPERTIES = {
    "write.delete.mode": "merge-on-read",
    "write.update.mode": "merge-on-read",
    "write.merge.mode": "merge-on-read",
}


def table_properties(written_in: int = table_format.DEFAULT) -> dict[str, str]:
    return {"format-version": str(written_in), **TABLE_PROPERTIES}


# On a model's table (D191): whether each key hash is there once, and the key columns all of its hashes were made of
ONE_ROW_PER_KEY, HASHED_KEY = "prism.one-row-per-key", "prism.hashed-key"
OP = "__prism_op"  # what a load does with a row: I new, U changed, D gone, S the same
ALIKE = "__prism_alike"  # the old and the new row have the same values
MIN_JAVA = 17

_session = None
_spark_log: Path | None = None  # the Spark log file of the running session
_session_lock = threading.Lock()


# Spark storage levels for a step kept with persist (D156).
STORAGE_LEVELS = {"memory": "MEMORY_ONLY", "memory_and_disk": "MEMORY_AND_DISK", "disk": "DISK_ONLY"}


class RowsDoNotFit(ValueError):
    """Rows that a model's table keeps have values that its new column types cannot hold."""


class SparkUnavailable(RuntimeError):
    """PySpark, Java or (on Windows) winutils is missing; the message says what to install."""


# Availability --------------------------------------------------------------------------------------

def _java_home_binary() -> str | None:
    home = os.environ.get("JAVA_HOME")
    if home:
        for name in ("java.exe", "java"):
            candidate = Path(home) / "bin" / name
            if candidate.exists():
                return str(candidate)
    return None


def _java_binary() -> str | None:
    """The java Spark will start: JAVA_HOME's when it is set (spark-submit prefers it), else the first on PATH."""
    return _java_home_binary() or shutil.which("java")


SPARK_ENV_VARS = ("JAVA_HOME", "HADOOP_HOME", "PRISM_SPARK_JARS")


def apply_env_file(settings: Settings | None) -> None:
    """Take JAVA_HOME, HADOOP_HOME and PRISM_SPARK_JARS from .env when this terminal has not set them.

    scripts/setup-spark.ps1 writes them there, so `python -m prism serve` finds Spark without spark-env.ps1."""
    if settings is None:
        return
    from prism.core.local_systems import env_file_value

    for name in SPARK_ENV_VARS:
        value = env_file_value(settings, name)
        if not value:
            continue
        value = os.path.expandvars(value)
        if not os.environ.get(name):
            os.environ[name] = value
        elif name == "JAVA_HOME" and os.path.normcase(os.environ[name]) != os.path.normcase(value):
            # A system-wide JAVA_HOME often still points to an old Java (an installed Java 11): .env's JDK 17 wins then
            current = _java_home_binary()
            major = java_major(current) if current else None
            if major is None or major < MIN_JAVA:
                os.environ[name] = value


def _put_first_on_path(bin_dir: str) -> None:
    parts = [p for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    if parts and os.path.normcase(parts[0]) == os.path.normcase(bin_dir):
        return
    os.environ["PATH"] = os.pathsep.join([bin_dir, *[p for p in parts if os.path.normcase(p) != os.path.normcase(bin_dir)]])


def use_java_home_first() -> None:
    """Put JAVA_HOME\\bin first on this process's PATH, so nothing Spark starts picks an older system java.

    On Windows HADOOP_HOME\\bin goes on PATH too, where Hadoop loads hadoop.dll from."""
    hadoop = os.environ.get("HADOOP_HOME")
    if os.name == "nt" and hadoop and (Path(hadoop) / "bin").is_dir():
        _put_first_on_path(str(Path(hadoop) / "bin"))
    java = _java_home_binary()
    if java:
        _put_first_on_path(str(Path(java).parent))


JDK_HINT = ("Run .\\scripts\\setup-spark.ps1 once (downloads a Java 17 JDK to %USERPROFILE%\\tools and sets "
            "JAVA_HOME in .env), or unzip a JDK 17 and set JAVA_HOME; the system Java can stay as it is "
            "(docs/spark-local-setup.md)")


# Answers of `java -version` and `python -c ...` by executable file version (D125). Starting a JVM only to read its
# version takes seconds on a busy laptop, and every object page asks which engines can run. A binary that is
# replaced (a new JDK in the same folder) has another modification time or size and is asked again.
_PROBES: dict[tuple[str, str, int, int], Any] = {}
_probes_lock = threading.Lock()


def _probe(kind: str, executable: str, run):
    try:
        resolved = shutil.which(executable) or executable
        st = os.stat(resolved)
        key = (kind, os.path.normcase(os.path.abspath(resolved)), st.st_mtime_ns, st.st_size)
    except OSError:
        return run()  # not a file we can stat: ask every time
    with _probes_lock:
        if key in _PROBES:
            return _PROBES[key]
    value = run()
    if value is not None:  # a failed probe is asked again next time
        with _probes_lock:
            _PROBES[key] = value
    return value


def java_major(java: str) -> int | None:
    """The Java major version from `java -version` (17, 21, ...), or None when it cannot be read."""
    def run() -> int | None:
        try:
            out = subprocess.run([java, "-version"], capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return None
        return parse_java_version(out.stderr + out.stdout)

    return _probe("java", java, run)


def parse_java_version(text: str) -> int | None:
    m = re.search(r'version "(\d+)(?:\.(\d+))?', text)
    if not m:
        return None
    major = int(m.group(1))
    return int(m.group(2) or 0) if major == 1 else major  # "1.8.0" is Java 8


# Spark and Iceberg runtime versions (D88) --------------------------------------------------------------
# The Iceberg Spark runtime jar is compiled against one Spark line (major.minor) and one Scala version. Loaded into
# another Spark it fails while the session starts, with a Java NoSuchMethodError deep in Spark's SQL parser. So the
# artifact is derived from the Spark that PySpark will actually start, and a jar built for another Spark is refused
# with a message before any JVM starts.

_CORE_JAR = re.compile(r"^spark-core_(\d+\.\d+)-(\d+\.\d+\.\d+\S*)\.jar$")
_RUNTIME = re.compile(r"iceberg-spark-runtime-(\d+\.\d+)_(\d+\.\d+)")


def pinned_pyspark() -> str:
    """The PySpark version the `spark` extra pins, read from the installed prism metadata (pyproject is the source)."""
    from importlib.metadata import PackageNotFoundError, requires

    try:
        for req in requires("prism") or []:
            m = re.match(r"pyspark\s*==\s*([\w.]+)", req)
            if m:
                return m.group(1)
    except PackageNotFoundError:
        pass
    return PINNED_PYSPARK


def spark_line(version: str) -> str:
    """'4.1.4' -> '4.1'."""
    return ".".join(version.split(".")[:2])


def _pyspark_package_dir() -> Path | None:
    spec = importlib.util.find_spec("pyspark")
    locations = list(getattr(spec, "submodule_search_locations", None) or []) if spec else []
    return Path(locations[0]) if locations else None


def _spark_in(jars_dir: Path) -> tuple[str, str] | None:
    """(version, scala) of the Spark whose jars are in jars_dir, from its spark-core_<scala>-<version>.jar."""
    if not jars_dir.is_dir():
        return None
    for jar in sorted(jars_dir.iterdir()):
        m = _CORE_JAR.match(jar.name)
        if m:
            return m.group(2), m.group(1)
    return None


def spark_runtime() -> dict[str, Any]:
    """The Spark that PySpark will start here, without starting it: SPARK_HOME's when it is set (PySpark prefers it),
    else the one inside the pip package. Keys: version, line, scala, source ('pyspark' or 'SPARK_HOME'), home,
    pyspark (the Python package's version)."""
    from importlib.metadata import PackageNotFoundError, version

    try:
        package_version = version("pyspark")
    except PackageNotFoundError:
        package_version = None
    found, source, home = None, "pyspark", None
    spark_home = os.environ.get("SPARK_HOME")
    if spark_home:
        found = _spark_in(Path(spark_home) / "jars")
        if found:
            source, home = "SPARK_HOME", spark_home
    if not found:
        pkg = _pyspark_package_dir()
        found = _spark_in(pkg / "jars") if pkg else None
        home = str(pkg) if pkg else None
    if found:
        spark_version, scala = found
    else:  # no jars to read: trust the package version; Spark 4 is built for Scala 2.13 only
        spark_version = package_version or "unknown"
        scala = "2.13" if spark_version[:1] >= "4" else "2.12"
    return {"version": spark_version, "line": spark_line(spark_version), "scala": scala, "source": source,
            "home": home, "pyspark": package_version}


def iceberg_runtime_artifact(runtime: dict[str, Any]) -> str:
    """The Iceberg runtime artifact for this Spark, e.g. iceberg-spark-runtime-4.1_2.13."""
    return f"iceberg-spark-runtime-{runtime['line']}_{runtime['scala']}"


def default_packages(runtime: dict[str, Any] | None = None) -> str:
    """The Maven coordinate fetched when no jar is configured: the runtime built for the Spark installed here."""
    runtime = runtime or spark_runtime()
    if runtime["version"] == "unknown":
        return DEFAULT_PACKAGES
    return f"org.apache.iceberg:{iceberg_runtime_artifact(runtime)}:{ICEBERG_VERSION}"


def runtime_targets(value: str) -> list[tuple[str, str, str]]:
    """(name, spark line, scala) for each Iceberg Spark runtime named in a spark.jars or spark.jars.packages value."""
    out = []
    for part in re.split(r"[,;]", value or ""):
        part = part.strip()
        m = _RUNTIME.search(part)
        if m:
            name = Path(part).name if ("/" in part or "\\" in part) else part
            out.append((name, m.group(1), m.group(2)))
    return out


def configured_runtime(settings: Settings | None) -> tuple[str, str] | None:
    """(where, value) of the Iceberg runtime set by hand: PRISM_SPARK_JARS (a jar) or config spark.packages."""
    cfg = (settings.spark if settings is not None else None) or {}
    env = cfg.get("jars_env") or "PRISM_SPARK_JARS"
    if os.environ.get(env):
        return env, os.environ[env]
    if cfg.get("packages"):
        return "config.yaml spark.packages", str(cfg["packages"])
    return None


def runtime_problem(settings: Settings | None, runtime: dict[str, Any]) -> str | None:
    """Why this Spark and the configured Iceberg runtime cannot start together, with the fix; None when they can."""
    fix = f'Run: pip install "pyspark=={pinned_pyspark()}" (the version PRISM pins), then restart PRISM.'
    if runtime["source"] == "SPARK_HOME" and runtime["pyspark"] and \
            spark_line(runtime["pyspark"]) != runtime["line"]:
        return (f"SPARK_HOME points to Spark {runtime['version']} ({runtime['home']}), but PySpark "
                f"{runtime['pyspark']} is installed and PySpark starts SPARK_HOME's Spark. Remove SPARK_HOME "
                f"(Remove-Item Env:SPARK_HOME, and from your user environment variables), then restart PRISM.")
    configured = configured_runtime(settings)
    if configured is None or runtime["version"] == "unknown":
        return None
    where, value = configured
    for name, line, scala in runtime_targets(value):
        if (line, scala) != (runtime["line"], runtime["scala"]):
            started = (f"SPARK_HOME's Spark {runtime['version']} ({runtime['home']})"
                       if runtime["source"] == "SPARK_HOME" else f"PySpark {runtime['version']}")
            hint = (" Or remove SPARK_HOME so PySpark uses its own Spark." if runtime["source"] == "SPARK_HOME"
                    else "")
            return (f"The Iceberg runtime in {where} ({name}) is built for Spark {line} (Scala {scala}), but this "
                    f"environment starts {started} (Scala {runtime['scala']}). {fix}{hint} "
                    f"If you meant to change Spark, run .\\scripts\\setup-spark.ps1 again to fetch the matching "
                    f"jar ({iceberg_runtime_artifact(runtime)}-{ICEBERG_VERSION}.jar).")
    return None


def spark_status(settings: Settings | None = None) -> dict[str, Any]:
    """Whether the Spark engine can start here, and if not, exactly what is missing (no JVM is started)."""
    status: dict[str, Any] = {"engine": "spark", "available": False, "reason": "", "pyspark": None, "java": None}
    apply_env_file(settings)
    if importlib.util.find_spec("pyspark") is None:
        status["reason"] = 'PySpark is not installed. Run: pip install -e ".[spark]"'
        return status
    from importlib.metadata import PackageNotFoundError, version

    try:
        status["pyspark"] = version("pyspark")
    except PackageNotFoundError:
        status["pyspark"] = "unknown"
    runtime = spark_runtime()
    status["spark"] = runtime["version"]
    status["iceberg_runtime"] = (os.path.basename(configured_runtime(settings)[1]) if configured_runtime(settings)
                                 else default_packages(runtime))
    problem = runtime_problem(settings, runtime)
    if problem:
        status["reason"] = problem
        return status
    java = _java_binary()
    if not java:
        status["reason"] = f"Java not found. {JDK_HINT}"
        return status
    major = java_major(java)
    status["java"] = major
    from_home = _java_home_binary() is not None
    if major is not None and major < MIN_JAVA:
        if from_home:
            status["reason"] = (f"JAVA_HOME points to Java {major} ({os.environ.get('JAVA_HOME')}); Spark 4.1 needs "
                                f"Java {MIN_JAVA} or later. {JDK_HINT}")
        else:
            status["reason"] = (f"Only Java {major} found ({java}, on PATH; JAVA_HOME is not set). Spark 4.1 needs "
                                f"Java {MIN_JAVA} or later. {JDK_HINT}")
        return status
    path_java = shutil.which("java")
    if from_home and path_java and os.path.normcase(path_java) != os.path.normcase(java):
        path_major = java_major(path_java)
        if path_major is not None and path_major < MIN_JAVA:
            status["note"] = (f"java on PATH is Java {path_major} ({path_java}); Spark uses JAVA_HOME "
                              f"(Java {major}) and puts it first on PATH for this server")
    if os.name == "nt":
        hadoop = os.environ.get("HADOOP_HOME")
        if not hadoop or not (Path(hadoop) / "bin" / "winutils.exe").exists():
            status["reason"] = ("winutils.exe not found. Run .\\scripts\\setup-spark.ps1, or put winutils.exe and "
                                "hadoop.dll in %HADOOP_HOME%\\bin and set HADOOP_HOME (docs/spark-local-setup.md)")
            return status
    for extra in (worker_python(), python_support_note()):
        if extra:
            status["note"] = f"{status['note']}; {extra}" if status.get("note") else extra
    if runtime["line"] != TESTED_SPARK and runtime["version"] != "unknown":
        tested = (f"PRISM is tested on Spark {TESTED_SPARK} and this is Spark {runtime['version']}; "
                  f'pip install "pyspark=={pinned_pyspark()}" to match')
        status["note"] = f"{status['note']}; {tested}" if status.get("note") else tested
    status["available"] = True
    return status


# Python for Spark's workers (D88) ---------------------------------------------------------------------
# Spark starts Python worker processes for Python code (Arrow conversion, UDFs) with PYSPARK_PYTHON, and they refuse
# to run when their Python minor version differs from the driver's (PYTHON_VERSION_MISMATCH). A PYSPARK_PYTHON left
# in the user's environment by another tool, or "python3" on PATH when it is unset, is often another Python. The
# workers always run the Python that runs PRISM, unless the variable already names a Python of the same minor version.

PYSPARK_PYTHON_VARS = ("PYSPARK_PYTHON", "PYSPARK_DRIVER_PYTHON")
SUPPORTED_PYTHON = ((3, 10), (3, 14))  # what the pinned PySpark declares (its PyPI classifiers)


def _python_minor(executable: str) -> str | None:
    """'3.12' for a python executable, None when it cannot be run."""
    def run() -> str | None:
        try:
            out = subprocess.run([executable, "-c", "import sys; print('%d.%d' % sys.version_info[:2])"],
                                 capture_output=True, text=True, timeout=20)
        except (OSError, subprocess.SubprocessError):
            return None
        m = re.match(r"^(\d+\.\d+)\s*$", out.stdout or "")
        return m.group(1) if out.returncode == 0 and m else None

    return _probe("python", executable, run)


def worker_python(apply: bool = False) -> str | None:
    """Make Spark's Python workers run this Python. Returns a note naming each variable that pointed elsewhere;
    with apply=True the variables are set to sys.executable for this process (the user's environment is untouched)."""
    here = "%d.%d" % sys.version_info[:2]
    notes = []
    for var in PYSPARK_PYTHON_VARS:
        current = os.environ.get(var)
        if current and os.path.normcase(os.path.abspath(current)) != os.path.normcase(os.path.abspath(sys.executable)):
            minor = _python_minor(current)
            if minor == here:
                continue  # the user's choice, and the same minor version: keep it
            notes.append(f"{var} pointed to {'Python ' + minor if minor else 'a Python that does not run'} "
                         f"({current}); Spark uses this Python {here} instead")
        if apply:
            os.environ[var] = sys.executable
    return "; ".join(notes) or None


def python_support_note() -> str | None:
    low, high = SUPPORTED_PYTHON
    if not (low <= sys.version_info[:2] <= high):
        return (f"PySpark {pinned_pyspark()} supports Python {low[0]}.{low[1]} to {high[0]}.{high[1]}, and PRISM runs "
                f"on Python {sys.version_info[0]}.{sys.version_info[1]}; make the venv with Python "
                f"{low[0]}.{low[1]} to {high[0]}.{high[1]}")
    return None


# Session -------------------------------------------------------------------------------------------

def spark_warehouse(settings: Settings) -> Path:
    value = settings.spark.get("warehouse")
    if value:
        path = Path(os.path.expandvars(str(value)))
        return path if path.is_absolute() else (settings.root / path).resolve()
    return settings.warehouse / "spark"


def session_conf(settings: Settings) -> dict[str, str]:
    """Spark settings for the local run. Glue or EMR: set spark.catalog (type glue, an s3 warehouse) instead."""
    cfg = settings.spark
    conf = {
        "spark.sql.extensions": "org.apache.iceberg.spark.extensions.IcebergSparkSessionExtensions",
        "spark.sql.session.timeZone": "UTC",
        "spark.sql.shuffle.partitions": "4",
        "spark.ui.enabled": "false",
        "spark.sql.sources.partitionOverwriteMode": "dynamic",
        "spark.sql.runSQLOnFiles": "false",  # model SQL sees its inputs only, never parquet.`/a/path` (D66)
        f"spark.sql.catalog.{CATALOG}": "org.apache.iceberg.spark.SparkCatalog",
        f"spark.sql.catalog.{CATALOG}.type": "hadoop",
        f"spark.sql.catalog.{CATALOG}.warehouse": spark_warehouse(settings).as_uri(),
        # No table cache: "Reset local data" deletes the warehouse while the session lives on.
        f"spark.sql.catalog.{CATALOG}.cache-enabled": "false",
        "spark.driver.extraJavaOptions": "-Duser.timezone=UTC "
                                         f"-Dlog4j2.configurationFile={log4j_config(settings).as_uri()}",
    }
    for key, value in (cfg.get("catalog") or {}).items():
        conf[f"spark.sql.catalog.{CATALOG}.{key}"] = str(value)
    jars = os.environ.get(cfg.get("jars_env") or "PRISM_SPARK_JARS")
    if jars:
        conf["spark.jars"] = jars
    else:
        conf["spark.jars.packages"] = str(cfg.get("packages") or default_packages())
    for key, value in (cfg.get("conf") or {}).items():
        conf[str(key)] = str(value)
    return conf


LOG4J = """# Written by PRISM (D65): warnings to the console, warnings and Iceberg commits to {file_name}
rootLogger.level = warn
rootLogger.appenderRef.console.ref = console
rootLogger.appenderRef.file.ref = file
appender.console.type = Console
appender.console.name = console
appender.console.target = SYSTEM_ERR
appender.console.layout.type = PatternLayout
appender.console.layout.pattern = %d{{yy/MM/dd HH:mm:ss}} %p %c{{1}}: %m%n
appender.console.filter.threshold.type = ThresholdFilter
appender.console.filter.threshold.level = warn
appender.file.type = File
appender.file.name = file
appender.file.fileName = {file_name}
appender.file.layout.type = PatternLayout
appender.file.layout.pattern = %d{{HH:mm:ss}} %p %c{{1}}: %m%n
logger.commit.name = org.apache.iceberg.SnapshotProducer
logger.commit.level = info
logger.write.name = org.apache.iceberg.spark.source.SparkWrite
logger.write.level = info
logger.hint.name = org.apache.iceberg.hadoop.HadoopTableOperations
logger.hint.level = error
logger.plan.name = org.apache.spark.util.SparkStringUtils
logger.plan.level = error
"""


def spark_log_file(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "logs" / "spark.log"


def log4j_config(settings: Settings) -> Path:
    """A log4j2 file that copies Spark's warnings and Iceberg's commit lines to spark_log_file, so a run's live log
    can show them (the JVM's own output never reaches Python)."""
    path = settings.warehouse / "_prism" / "logs" / "spark-log4j2.properties"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(LOG4J.format(file_name=spark_log_file(settings).as_posix()), encoding="utf-8")
    return path


def get_session(settings: Settings):
    """One SparkSession per process, started on first use (10 to 30 seconds) and reused by later runs."""
    global _session, _spark_log
    with _session_lock:
        if _session is not None:
            return _session
        status = spark_status(settings)
        if not status["available"]:
            raise SparkUnavailable(status["reason"])
        moved = worker_python(apply=True)  # workers on another Python fail with PYTHON_VERSION_MISMATCH
        if moved:
            log(f"Note: {moved}")
        use_java_home_first()
        from pyspark.sql import SparkSession

        spark_warehouse(settings).mkdir(parents=True, exist_ok=True)
        conf = session_conf(settings)
        _spark_log = spark_log_file(settings)
        source = conf.get("spark.jars") or conf.get("spark.jars.packages")
        log(f"Starting Spark ({os.environ.get('PRISM_SPARK_MASTER') or settings.spark.get('master') or 'local[*]'}, "
            f"PySpark {status['pyspark']}, Java {status['java']}); Iceberg runtime: {source}")
        log("The first start takes 10 to 30 seconds, longer while the Iceberg jar downloads")
        started = time.time()
        builder = SparkSession.builder.appName("prism-runner").master(
            os.environ.get("PRISM_SPARK_MASTER") or str(settings.spark.get("master") or "local[*]"))
        for key, value in conf.items():
            builder = builder.config(key, value)
        try:
            session = builder.getOrCreate()
            session.conf.get("spark.sql.session.timeZone")  # builds the session state, which loads Iceberg's parser
            _session = session
        except Exception as exc:  # noqa: BLE001 - py4j errors carry the Java exception as text
            _stop_failed_context()
            text = str(exc)
            if any(k in text for k in ("NoSuchMethodError", "NoClassDefFoundError", "ClassNotFoundException",
                                       "AbstractMethodError", "IncompatibleClassChangeError")):
                first = next((ln.strip(" :") for ln in text.splitlines() if "Error" in ln or "Exception" in ln), "")
                raise SparkUnavailable(
                    f"Spark could not load the Iceberg runtime ({source}) into Spark {spark_runtime()['version']}. "
                    f"The jar is built for another Spark or Scala version. To fix it, run pip install "
                    f'"pyspark=={pinned_pyspark()}" and check that SPARK_HOME is not set. Then run '
                    f"python -m prism engines and restart PRISM. Java said: {first[:300]}") from exc
            raise
        log(f"Spark {_session.version} ready in {time.time() - started:.0f}s; Iceberg catalog on "
            f"{spark_warehouse(settings)}")
        return _session


class SparkMonitor:
    """While a run is going: log each Spark stage as it starts and finishes, and the new lines of the Spark log
    file (warnings, Iceberg commits), into the run's live log."""

    def __init__(self, spark, log_file: Path, interval: float = 0.5):
        self.spark, self.log_file, self.interval = spark, log_file, interval
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, name="prism-spark-monitor", daemon=True)
        self._offset = log_file.stat().st_size if log_file.exists() else 0
        self._seen: dict[int, str] = {}
        self._level = "spark"  # of the last line of the Spark log
        try:  # jobs from before this run; a stage of a later job is this run's even when it ends between polls
            self._old_jobs = set(spark.sparkContext.statusTracker().getJobIdsForGroup())
        except Exception:  # noqa: BLE001 - the monitor must never break a run
            self._old_jobs = set()

    def __enter__(self):
        self._thread.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()
        self._thread.join(timeout=5)
        self._poll()  # the last lines

    def _loop(self) -> None:
        while not self._stop.wait(self.interval):
            try:
                self._poll()
            except Exception:  # noqa: BLE001 - the monitor must never break a run
                pass

    def _poll(self) -> None:
        tracker = self.spark.sparkContext.statusTracker()
        active = set(tracker.getActiveStageIds())
        stages = set(active)
        for job in tracker.getJobIdsForGroup():  # stages that started and ended between two polls
            if job not in self._old_jobs and (info := tracker.getJobInfo(job)) is not None:
                stages.update(info.stageIds)
        for sid in sorted(stages):
            info = tracker.getStageInfo(sid)
            if info and sid not in self._seen:
                self._seen[sid] = info.name
                what = info.name.split(" at ")[0]
                what = "query" if what.startswith("$") else what
                log(f"Spark stage {sid} started: {what} ({info.numTasks} tasks)", "spark")
        for sid in [s for s in list(self._seen) if s not in active and self._seen[s] != "done"]:
            info = tracker.getStageInfo(sid)
            done = f"{info.numCompletedTasks}/{info.numTasks} tasks" if info else "finished"
            log(f"Spark stage {sid} finished ({done})", "spark")
            self._seen[sid] = "done"
        if self.log_file.exists():
            with self.log_file.open("r", encoding="utf-8", errors="replace") as fh:
                fh.seek(self._offset)
                chunk = fh.read()
                self._offset = fh.tell()
            for line in chunk.splitlines():
                if line.strip():
                    if re.match(r"\d\d:\d\d:\d\d ", line):  # a line without a time belongs to the one before it
                        self._level = "error" if " ERROR " in line else "warn" if " WARN " in line else "spark"
                    log(re.sub(r"^\d\d:\d\d:\d\d ", "", line.strip()), self._level)  # the log line keeps its own time


def _stop_failed_context() -> None:
    """A session that failed to start leaves its SparkContext (and the jars it loaded) alive in this process; stop
    it, so the next attempt starts clean instead of reusing the broken one."""
    try:
        from pyspark import SparkContext

        if SparkContext._active_spark_context is not None:
            SparkContext._active_spark_context.stop()
    except Exception:  # noqa: BLE001 - best effort
        pass


def stop_session() -> None:
    global _session
    with _session_lock:
        if _session is not None:
            _session.stop()
            _session = None


# Types ---------------------------------------------------------------------------------------------

def spark_sql_type(t: pa.DataType) -> str:
    if pa.types.is_string(t):
        return "STRING"
    if pa.types.is_int32(t):
        return "INT"
    if pa.types.is_int64(t):
        return "BIGINT"
    if pa.types.is_boolean(t):
        return "BOOLEAN"
    if pa.types.is_date(t):
        return "DATE"
    if pa.types.is_timestamp(t):
        return "TIMESTAMP"
    if pa.types.is_decimal(t):
        return f"DECIMAL({t.precision},{t.scale})"
    if pa.types.is_floating(t):
        return "DOUBLE"
    if pa.types.is_list(t):
        return f"ARRAY<{spark_sql_type(t.value_type)}>"
    raise TypeError(f"no Spark type for {t}")


def struct_type(schema: pa.Schema):
    from pyspark.sql import types as T

    def one(t: pa.DataType):
        if pa.types.is_string(t):
            return T.StringType()
        if pa.types.is_int32(t):
            return T.IntegerType()
        if pa.types.is_int64(t):
            return T.LongType()
        if pa.types.is_boolean(t):
            return T.BooleanType()
        if pa.types.is_date(t):
            return T.DateType()
        if pa.types.is_timestamp(t):
            return T.TimestampType()
        if pa.types.is_decimal(t):
            return T.DecimalType(t.precision, t.scale)
        if pa.types.is_list(t):
            return T.ArrayType(one(t.value_type))
        return T.DoubleType()

    return T.StructType([T.StructField(f.name, one(f.type), True) for f in schema])


def java_date_format(fmt: str) -> str:
    """A strptime format (%Y%m%d) as a Spark datetime pattern (yyyyMMdd)."""
    out = fmt
    for py, java in (("%Y", "yyyy"), ("%m", "MM"), ("%d", "dd"), ("%H", "HH"), ("%M", "mm"), ("%S", "ss"),
                     ("%y", "yy"), ("%f", "SSSSSS")):
        out = out.replace(py, java)
    return out


def _q(name: str) -> str:
    return f"`{name}`"


def _wide(old: str, new: str) -> str:
    """The type in which an old value and its value in the new type are compared: `5` and `5.00` are the same number."""
    if old != "string":
        return old
    if new.startswith("decimal") or new in ("tinyint", "smallint", "int", "bigint"):
        return "decimal(38,18)"
    return "timestamp" if new in ("date", "timestamp") else new


def _types(df) -> dict[str, str]:
    return {f.name: f.dataType.simpleString() for f in df.schema.fields}


def _one_row(df, first):
    """One row for each key hash: the first in this order."""
    from pyspark.sql import Window
    from pyspark.sql import functions as F

    n = F.row_number().over(Window.partitionBy("key_hash").orderBy(first))
    return df.withColumn("__prism_n", n).where("__prism_n = 1").drop("__prism_n")


def _union(parts: list[Any]):
    out = parts[0]
    for df in parts[1:]:
        out = out.unionByName(df)
    return out


def _hash_text(name: str, dtype: str, between: str) -> str | None:
    """Spark SQL for the text prism/core/row_hash.py hashes for a value, or None for a type Spark writes in another
    way (a floating point number, a list). `between` stands between a date and its time."""
    col = _q(name)
    if dtype == "string":
        return col
    if dtype == "boolean":
        return f"CASE WHEN {col} THEN 'True' WHEN NOT {col} THEN 'False' END"
    if dtype in ("timestamp", "timestamp_ntz"):
        parts = f"date_format({col}, 'yyyy-MM-dd'), '{between}', date_format({col}, 'HH:mm:ss')"
        fraction = f"date_format({col}, 'SSSSSS')"
        zone = "'+00:00'" if dtype == "timestamp" else "''"
        return f"concat({parts}, if({fraction} = '000000', '', concat('.', {fraction})), {zone})"
    scale = re.fullmatch(r"decimal\(\d+,(\d+)\)", dtype)  # a longer scale can come out as 0E-10
    if dtype in ("tinyint", "smallint", "int", "bigint", "date") or (scale and int(scale.group(1)) <= 6):
        return f"cast({col} AS STRING)"
    return None


def _aware(value: Any) -> Any:
    """Timestamps aware in UTC, like the PyIceberg engine."""
    if isinstance(value, datetime) and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)  # Arrow without a zone: the session zone, which is UTC
    return value


def _local_to_utc(value: Any) -> Any:
    """collect() on Spark 3.5 gives naive times in the driver's local zone."""
    if isinstance(value, datetime) and value.tzinfo is None:
        try:
            return value.astimezone(timezone.utc)
        except (OverflowError, ValueError):  # 9999-12-31 open end near the edge of the range
            return value.replace(tzinfo=timezone.utc)
    return value


# Engine --------------------------------------------------------------------------------------------

class SparkIcebergEngine(TableSchemas):
    name = "spark_iceberg"
    duplicate_key_limit = DUPLICATE_KEY_LIMIT
    ledger_scope = "spark/"  # its own record of loaded files: a file loaded by the local engine still runs here

    def __init__(self, settings: Settings, spark=None):
        self.settings = settings
        self.spark = spark or get_session(settings)
        self.control = RunControl(settings.warehouse)
        self._snapshots: dict[str, int] = {}  # layer -> snapshot id this run committed (table_audit)
        self._stays: set[str] = set()  # tables this run said keep the newer Iceberg format (D198)
        self.cat = self._register_catalog()
        for ns in LAYERS:
            self.spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {self.cat}.{ns}")

    def _register_catalog(self) -> str:
        """The session's catalog is `prism`. Settings with another warehouse (tests, a second workspace) get a
        catalog of their own in the same session, registered at run time."""
        conf = {k: v for k, v in session_conf(self.settings).items() if k.startswith(f"spark.sql.catalog.{CATALOG}")}
        wanted = conf[f"spark.sql.catalog.{CATALOG}.warehouse"]
        if self.spark.conf.get(f"spark.sql.catalog.{CATALOG}.warehouse", None) == wanted:
            return CATALOG
        import hashlib

        name = f"{CATALOG}_{hashlib.sha1(wanted.encode('utf-8')).hexdigest()[:10]}"
        for key, value in conf.items():
            self.spark.conf.set(key.replace(f"spark.sql.catalog.{CATALOG}", f"spark.sql.catalog.{name}", 1), value)
        return name

    def close(self) -> None:
        """The session is kept for the next run; stop_session() ends it."""

    def monitor(self) -> SparkMonitor:
        """Stream Spark stages and the Spark log into the run's live log while the run goes (D65)."""
        return SparkMonitor(self.spark, _spark_log or spark_log_file(self.settings))

    # Tables ------------------------------------------------------------------------------------
    def ident(self, spec: ObjectSpec, layer: str) -> str:
        return f"{self.cat}.{layer}.{spec.table_name}"

    def spark_schema(self, spec: ObjectSpec, layer: str) -> pa.Schema:
        schema = self.schema(spec, layer)
        if layer == "staging":
            schema = schema.append(pa.field(ROW_NUMBER, pa.int32()))
        return schema

    def _exists(self, ident: str) -> bool:
        return self.spark.catalog.tableExists(ident)

    def table(self, spec: ObjectSpec, layer: str) -> str:
        """Create the table on first use; add columns a newer spec version brings (null for old rows)."""
        wanted = spec.datalake.table_format if layer != "staging" else table_format.DEFAULT  # staging only gets new rows
        return self._fit(spec, self.ident(spec, layer), layer, self.spark_schema(spec, layer), wanted)

    def _in_format(self, ident: str, wanted: int) -> int:
        """The Iceberg format to write a table in (D198): the higher of the one it has and the one its spec asks for,
        because a table never goes back. A table in the lower one moves first; that writes no data file again."""
        now = self._iceberg_table(ident).operations().current().formatVersion() if self._exists(ident) else wanted
        if now < wanted:
            self._set_property(ident, "format-version", str(wanted))
            log(table_format.moved(ident, wanted))
        elif now > wanted and ident not in self._stays:
            log(table_format.stays(ident, now, wanted), "warn")
            self._stays.add(ident)
        return max(now, wanted)

    def _fit(self, spec: ObjectSpec | None, ident: str, layer: str, schema: pa.Schema,
             wanted: int = table_format.DEFAULT) -> str:
        written_in = self._in_format(ident, wanted)
        if not self._exists(ident):
            cols = ", ".join(f"{_q(f.name)} {spark_sql_type(f.type)}" for f in schema)
            part = " PARTITIONED BY (load_date)" if layer == "datalake" else ""
            props = ", ".join(f"'{k}'='{v}'" for k, v in table_properties(written_in).items())
            self.spark.sql(f"CREATE TABLE {ident} ({cols}) USING iceberg{part} TBLPROPERTIES ({props})")
            return ident
        now = self.spark.table(ident).columns
        old = standard_columns.earlier_names(self.settings, now, [c.name for c in spec.columns] if spec else ())
        for name, new in old.items():
            self.spark.sql(f"ALTER TABLE {ident} RENAME COLUMN {_q(name)} TO {_q(new)}")
        now = [old.get(n, n) for n in now]
        missing = [f for f in schema if f.name not in now]
        if missing:
            cols = ", ".join(f"{_q(f.name)} {spark_sql_type(f.type)}" for f in missing)
            self.spark.sql(f"ALTER TABLE {ident} ADD COLUMNS ({cols})")
            now += [f.name for f in missing]
        for name, after in standard_columns.moves(now, standard_columns.in_order(self.settings, layer, now)):
            place = f"AFTER {_q(after)}" if after else "FIRST"
            self.spark.sql(f"ALTER TABLE {ident} ALTER COLUMN {_q(name)} {place}")
        return ident

    def _iceberg_table(self, ident: str):
        """The Iceberg table behind a name. Its snapshots are read from here, because the same question asked as a
        query on the table's metadata tables is a Spark job each time (D184)."""
        util = self.spark.sparkContext._jvm.org.apache.iceberg.spark.Spark3Util
        return util.loadIcebergTable(self.spark._jsparkSession, ident)

    def _current_snapshot(self, ident: str) -> int | None:
        snap = self._iceberg_table(ident).currentSnapshot()
        return snap.snapshotId() if snap is not None else None

    def _frame(self, spec: ObjectSpec, layer: str, rows: list[dict[str, Any]]):
        schema = self.spark_schema(spec, layer)
        return self.frame_from_arrow(pa.Table.from_pylist(rows, schema=schema), struct_type(schema))

    def frame_from_arrow(self, table: pa.Table, schema=None):
        """Rows of this process as a DataFrame. They go through Arrow, which the JVM reads itself (D184): rows given
        as Python objects need a Python program for each task, and on Windows Spark starts a new one every time.
        Spark would also cut a small batch into one piece, and one data file, for each processor core."""
        if self.spark.version.startswith("3."):  # Spark 3.5 (Glue 5.1) takes no Arrow table
            rows = list(zip(*(c.to_pylist() for c in table.columns)))
            df = self.spark.createDataFrame(rows, schema or struct_type(table.schema))
        else:
            df = self.spark.createDataFrame(table, schema)
        return df.coalesce(max(1, -(-table.nbytes // PARTITION_BYTES)))

    # SCD2 column helpers -----------------------------------------------------------------------
    @property
    def _cur(self) -> str:
        return self.settings.scd2("is_current")

    def _is_current_col(self, alias: str | None = None):
        from pyspark.sql import functions as F

        col = F.col(f"{alias}.{self._cur}" if alias else self._cur)
        return (col == F.lit(self._flag["current"])) | col.isNull()

    def _open_end(self):
        from pyspark.sql import functions as F

        end = self.settings.scd2_open_end
        return F.lit(end).cast("timestamp") if end is not None else F.lit(None).cast("timestamp")

    def _key_hash(self, spec: ObjectSpec):
        """The null-safe key (D18) in Spark: sha256 of the trimmed key parts joined by \\x1f, blanks as ''."""
        from pyspark.sql import functions as F

        parts = [F.coalesce(F.trim(F.col(k).cast("string")), F.lit("")) for k in spec.key]
        return F.sha2(F.concat_ws("\x1f", *parts), 256)

    def _effective(self, spec: ObjectSpec, now: datetime):
        """record_effective_date of a new version (D59) as a Spark expression."""
        from pyspark.sql import functions as F

        dl = spec.datalake
        how = dl.effective_date or "arrival"
        now_lit = F.lit(now).cast("timestamp")
        if how == "business_date":
            return F.coalesce(F.col(self.settings.col("etl_business_date")).cast("timestamp"), now_lit)
        if how == "column":
            return F.coalesce(F.col(dl.effective_date_column).cast("timestamp"), now_lit)
        if how == "file_name":
            found = F.regexp_extract(F.col(self.settings.col("source_file")), dl.effective_date_pattern, 1)
            return F.to_timestamp(found, java_date_format(dl.effective_date_format or "%Y%m%d"))
        return now_lit

    # Staging -----------------------------------------------------------------------------------
    def write_staging(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> int:
        """Append the batch as one Iceberg snapshot. Staging keeps every batch; the datalake reads new snapshots."""
        ident = self.table(spec, "staging")
        numbered = [{**r, ROW_NUMBER: i} for i, r in enumerate(rows, start=1)]
        self._frame(spec, "staging", numbered).writeTo(ident).append()
        self._snapshots["staging"] = self._current_snapshot(ident)
        log(f"Staging: appended {len(rows)} rows to {ident} as snapshot {self._snapshots['staging']}")
        return len(rows)

    @property
    def staging_snapshot(self) -> int | None:
        return self._snapshots.get("staging")

    def _staged(self, spec: ObjectSpec, batch: dict[str, Any]):
        """The rows of a waiting batch (D212). None when its snapshot is gone, for example after the tables were deleted."""
        ident = self.ident(spec, "staging")
        snap = self._iceberg_table(ident).snapshot(batch["snapshot_id"]) if self._exists(ident) else None
        return self._read_snapshot(spec, {"snapshot_id": snap.snapshotId(), "parent_id": snap.parentId()}) if snap is not None else None

    def staged_rows(self, spec: ObjectSpec, batch: dict[str, Any]) -> list[dict[str, Any]]:
        if self._exists(self.ident(spec, "staging")):
            self.table(spec, "staging")  # today's column names, also when no file came since they changed (D182)
        df = self._staged(spec, batch)
        self._snapshots["staging"] = batch["snapshot_id"]
        return self._rows_of(df.orderBy(ROW_NUMBER).drop(ROW_NUMBER)) if df is not None else []

    def live_parts(self, spec: ObjectSpec, batches: list[dict[str, Any]]) -> tuple[Any, Any, bool]:
        """For a live mart: the datalake table as of its save of now, the rows of these waiting batches with their key and their
        place, and if some datalake rows have no current flag (D212). Spark reads the rows later, and then a newer save must not count."""
        from pyspark.sql import functions as F

        lake = None
        if self._exists(ident := self.ident(spec, "datalake")):
            lake = self.table_frame("datalake", spec.table_name, self._current_snapshot(ident))
        if lake is None:
            lake = self.frame_from_arrow(self.schema(spec, "datalake").empty_table())
        staged = None
        for n, batch in enumerate(batches, 1):
            rows = self._staged(spec, batch)
            if rows is None:
                raise waiting.RowsGone(batch, self.ident(spec, "staging"))
            rows = rows.withColumn("key_hash", self._key_hash(spec)).withColumn(waiting.BATCH_NO, F.lit(n)) \
                .withColumnRenamed(ROW_NUMBER, waiting.ROW_NO)
            staged = rows if staged is None else staged.unionByName(rows, allowMissingColumns=True)
        # Quick, because Iceberg knows for each file if a column has blanks
        blanks = self._cur in lake.columns and lake.where(F.col(self._cur).isNull()).limit(1).count() > 0
        return lake, staged, blanks

    def _ancestors(self, ident: str, after: int | None = None) -> tuple[list[dict[str, Any]], bool]:
        """Snapshots of the table's current lineage that came after snapshot `after`, oldest first: id, parent id,
        operation. Without `after`, or when the lineage does not have it, that is every one. Also says whether
        `after` was found."""
        table = self._iceberg_table(ident)
        out, snap = [], table.currentSnapshot()
        while snap is not None and snap.snapshotId() != after:
            out.append({"snapshot_id": snap.snapshotId(), "parent_id": snap.parentId(), "operation": snap.operation()})
            snap = table.snapshot(snap.parentId()) if snap.parentId() is not None else None
        return list(reversed(out)), snap is not None

    def _pending(self, spec: ObjectSpec, object_id: str, batch_id: str | None) -> list[dict[str, Any]]:
        """Staging append snapshots after load_state.last_snapshot_id, minus batches that stopped at staging, and minus the
        waiting ones other than the batch that loads now (D212)."""
        ident = self.ident(spec, "staging")
        state = self.control.load_state(object_id, HOP_STAGING_TO_DATALAKE, self.name) or {}
        last = state.get("last_snapshot_id")
        after, found = self._ancestors(ident, last)
        if last is not None and not found:
            # The staging table was dropped and made again (Spark tables deleted by hand, object deleted and
            # onboarded again): read it from the start. Each MERGE skips rows equal to the current version, so
            # reading a batch twice adds nothing (D72).
            log(f"Staging: snapshot {last} that the datalake read last is no longer in {ident} (the table was made "
                "again); reading staging from its first snapshot", "warn")
        left_out = self.control.rejected_snapshots(object_id, self.name)
        left_out |= {b["snapshot_id"] for b in waiting.batches(self.settings, spec, self.name) if b["batch_id"] != batch_id}
        return [s for s in after if s["operation"] == "append" and s["snapshot_id"] not in left_out]

    def _read_snapshot(self, spec: ObjectSpec, snap: dict[str, Any]):
        """Only the rows that snapshot appended (Iceberg incremental read)."""
        ident = self.ident(spec, "staging")
        if snap["parent_id"] is None:  # the table's first snapshot: everything in it
            first = self.spark.sql(f"SELECT * FROM {ident} VERSION AS OF {int(snap['snapshot_id'])}")
            return self._today(spec, first)
        return self._today(spec, self.spark.read.format("iceberg")
                           .option("start-snapshot-id", snap["parent_id"])
                           .option("end-snapshot-id", snap["snapshot_id"])
                           .load(ident))

    def _today(self, spec: ObjectSpec, df):
        """A snapshot read as of its own time, or a table that got no file since, has the column names of that time: give them
        today's names, and add the columns the table got since, blank (D182)."""
        from pyspark.sql import functions as F

        old = standard_columns.earlier_names(self.settings, df.columns, [c.name for c in spec.columns])
        for name, new in old.items():
            df = df.withColumnRenamed(name, new)
        for f in self.spark_schema(spec, "staging"):
            if f.name not in df.columns:
                df = df.withColumn(f.name, F.lit(None).cast(spark_sql_type(f.type)))
        return df

    def discard_staging_batch(self, spec: ObjectSpec, batch_id: str) -> None:
        """The batch stopped at staging: record its snapshot so the datalake never reads it."""
        sid = self._snapshots.get("staging")
        if sid is not None:
            log(f"Staging: snapshot {sid} rejected; the datalake will never read it", "warn")
            self.control.reject_snapshot(self.control.object_id(spec), self.name, sid, batch_id)

    # Datalake ----------------------------------------------------------------------------------
    def append_datalake(self, spec: ObjectSpec, rows: list[dict[str, Any]]) -> None:
        self.merge_datalake(spec, rows, datetime.now(timezone.utc))

    def merge_datalake(self, spec: ObjectSpec, rows: list[dict[str, Any]], now: datetime) -> MergeResult:
        """Apply every staging snapshot not read yet, oldest first, one MERGE each; return this batch's counts.
        Earlier snapshots are batches a failed run left behind: applying them again is safe (idempotent)."""
        if spec.datalake.history not in ("scd2", "append"):
            raise NotImplementedError(f"datalake history {spec.datalake.history!r} is not supported")
        batch_id = rows[0][self.settings.col("batch_id")] if rows else None
        object_id = self.control.object_id(spec)
        ident = self.table(spec, "datalake")
        result = MergeResult(0, 0, len(rows))  # when an earlier try took the batch, and the load stopped after that (D212)
        pending, others = self._pending(spec, object_id, batch_id), False
        there = waiting.in_datalake(self.settings, self, spec, batch_id)
        log(f"Datalake: {len(pending)} new staging snapshot(s) after snapshot "
            f"{(self.control.load_state(object_id, HOP_STAGING_TO_DATALAKE, self.name) or {}).get('last_snapshot_id')}")
        for snap in pending:
            log(f"Datalake: incremental read of staging snapshot {snap['snapshot_id']} "
                f"(parent {snap['parent_id']}) and MERGE INTO {ident}")
            src = self._read_snapshot(spec, snap)
            if there and snap["snapshot_id"] == self._snapshots.get("staging"):
                got = MergeResult(0, 0, len(rows))
            elif spec.datalake.history == "append":
                got = self._append(spec, src, now)
            else:
                got = self._merge_scd2(spec, src, now)
            log(f"Datalake: snapshot {snap['snapshot_id']} applied: {got.inserted} new, {got.updated} changed, "
                f"{got.skipped} unchanged, {got.deleted} closed; load_state advanced")
            self.control.set_load_state(object_id, HOP_STAGING_TO_DATALAKE, self.name,
                                        last_snapshot_id=snap["snapshot_id"], run_id=batch_id,
                                        last_business_date=str(rows[0].get(self.settings.col("etl_business_date")))
                                        if rows else None)
            if snap["snapshot_id"] == self._snapshots.get("staging") or batch_id in {
                    r[0] for r in src.select(self.settings.col("batch_id")).distinct().collect()}:
                result = got
            else:
                others = True
        result.others = others
        self._snapshots["datalake"] = self._current_snapshot(ident)
        return result

    def _append(self, spec: ObjectSpec, src, now: datetime) -> MergeResult:
        from pyspark.sql import functions as F

        ident = self.ident(spec, "datalake")
        cols = [f.name for f in self.schema(spec, "datalake")]
        out = src.withColumn("load_date", F.to_date(F.col(self.settings.col("load_timestamp")))) \
            .withColumn("key_hash", self._key_hash(spec))
        n = out.count()
        if n:
            with self._listed(spec, now, out, lambda: out.select(
                    "key_hash", *change_list.parent_columns(spec), F.lit(change_list.NEW).alias("change_type"))
                    .dropDuplicates(["key_hash"])):
                out.select(*cols).writeTo(ident).append()
        return MergeResult(inserted=n, updated=0, skipped=0)

    # Change list (D187) ------------------------------------------------------------------------
    @contextmanager
    def _listed(self, spec: ObjectSpec, now: datetime, load, changes: Callable[[], Any]) -> Iterator[None]:
        """Write the change list, then let the datalake save inside carry its position. `load` is a Load, or a
        DataFrame with a row of the batch. `changes` gives key_hash, change_type and changed_columns for each key."""
        if not spec.datalake.change_list:
            yield
            return
        from pyspark.sql import functions as F

        everything = change_list.starts_over(self._last_save(self.ident(spec, "datalake")), now)
        if isinstance(load, change_list.Load):
            load = self._load_frame(load)
        else:
            ts = self.settings.col("load_timestamp")
            load = load.limit(1).select(*(self.settings.col(n) for n in ("batch_id", "load_timestamp",
                                                                         "etl_business_date")),
                                        F.to_date(F.col(ts)).alias("load_date"))
        with self._carrying(self._save_list(f"{self.cat}.datalake.{change_list.table_name(spec.table_name)}", spec, load,
                                            now, everything, changes)):
            yield

    def _load_frame(self, load: change_list.Load):
        about, shape = load.columns(self.settings), change_list.schema(self.settings, None)
        return self.frame_from_arrow(pa.Table.from_pylist([about], schema=pa.schema([f for f in shape if f.name in about])))

    def _save_list(self, ident: str, spec: ObjectSpec | None, load, now: datetime, everything: bool,
                   changes: Callable[[], Any]) -> dict[str, str]:
        """Add rows to a change list. Returns the properties that the save after it must carry."""
        from pyspark.sql import functions as F

        shape = change_list.schema(self.settings, spec)
        rows = load.withColumn("change_type", F.lit(change_list.ALL)) if everything else \
            changes().crossJoin(F.broadcast(load))
        rows = rows.select(*(F.col(f.name) if f.name in rows.columns else
                             F.lit(None).cast(spark_sql_type(f.type)).alias(f.name) for f in shape))
        rows.writeTo(self._fit(spec, ident, "datalake", shape)).append()
        return change_list.save_properties(self._current_snapshot(ident), everything, now)

    def _list_model_changes(self, layer: str, name: str, load: change_list.Load, n: int, fits: bool,
                            changes: Callable[[], Any]) -> dict[str, str]:
        """The same for `n` changed rows of a model's table (D196). `fits`: the table stays, with its columns."""
        last = self._last_save(f"{self.cat}.{layer}.{name}") if fits else None
        everything = change_list.starts_over(last, load.at)
        if not n and not everything:
            return change_list.same_place(last)
        self.spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {self.cat}.{layer}")
        return self._save_list(f"{self.cat}.{layer}.{change_list.table_name(name)}", None, self._load_frame(load),
                               load.at, everything, changes)

    @contextmanager
    def _carrying(self, properties: dict[str, str]) -> Iterator[None]:
        """Each save in the block carries these snapshot properties."""
        keys = {f"spark.sql.iceberg.snapshot-property.{k}": v for k, v in properties.items()}
        for k, v in keys.items():
            self.spark.conf.set(k, v)
        try:
            yield
        finally:
            for k in keys:
                self.spark.conf.unset(k)

    def _last_save(self, ident: str) -> dict[str, str] | None:
        """The summary of the latest save that changed rows; one that only rewrote files is passed over."""
        table = self._iceberg_table(ident)
        snap = table.currentSnapshot()
        while snap is not None and snap.operation() == "replace":
            snap = table.snapshot(snap.parentId()) if snap.parentId() is not None else None
        return dict(snap.summary()) if snap is not None else None

    def _net_changes(self, spec: ObjectSpec, kept, current, has_old: bool, few: bool):
        """What the batch did to each key it touched, from its last version (`kept`) and the row before the batch.
        With few keys their old rows are picked out first, so a small load does not sort the whole table."""
        from pyspark.sql import functions as F

        names, parent = change_list.compared_columns(spec), change_list.parent_columns(spec)
        blank_now = change_list.left_out_columns(spec, current.columns, self.schema(spec, "datalake").names)
        gone = F.coalesce(F.col(self.settings.col("op_type")), F.lit("")) == OP_DELETE
        kind = F.when(gone, change_list.GONE).when(F.col("_has_cur"), change_list.CHANGED).otherwise(change_list.NEW)
        last = kept.where(F.col("_last"))
        if not has_old or not (names or blank_now):
            blank = F.array().cast("array<string>")
            return last.select("key_hash", *parent, kind.alias("change_type"),
                               F.when(kind == change_list.CHANGED, blank).alias("changed_columns"))
        new = last.select("key_hash", *parent, kind.alias("change_type"),
                          *(F.col(n).alias(f"_new_{i}") for i, n in enumerate(names)))
        old = current.select("key_hash", *(F.col(n).alias(f"_old_{i}") for i, n in enumerate([*names, *blank_now])))
        if few:
            old = old.join(F.broadcast(last.where(F.col("_has_cur")).select("key_hash")), "key_hash", "left_semi")
        differs = F.filter(F.array(
            *(F.when(~F.col(f"_new_{i}").eqNullSafe(F.col(f"_old_{i}")), F.lit(n)) for i, n in enumerate(names)),
            *(F.when(F.col(f"_old_{i}").isNotNull(), F.lit(n)) for i, n in enumerate(blank_now, start=len(names))),
        ), lambda x: x.isNotNull())
        return new.join(old, "key_hash", "left").select(
            "key_hash", *parent, "change_type",
            F.when(F.col("change_type") == change_list.CHANGED, differs).alias("changed_columns"))

    def _gone_changes(self, spec: ObjectSpec, gone):
        """The changes for datalake rows that a load closes; `gone` has their key as _merge_key."""
        from pyspark.sql import functions as F

        return gone.select(F.col("_merge_key").alias("key_hash"), *change_list.parent_columns(spec),
                           F.lit(change_list.GONE).alias("change_type"),
                           F.lit(None).cast("array<string>").alias("changed_columns"))

    def _merge_scd2(self, spec: ObjectSpec, src, now: datetime) -> MergeResult:
        """One snapshot into the SCD2 datalake with a single MERGE INTO.

        Per key, changes are ordered (CDC: by sequence; files: by row). Before-images and CDC changes at or below
        the sequence of the current version, or of the delete when the key has none, are skipped. A change equal to
        the state before it (same record hash, or a delete when there is nothing to delete) is skipped. Every
        remaining change is a version, valid until the next one's effective date (lead); the last is current unless
        it is a delete (tombstone, effective = expiration). The current version of every touched key is closed at the
        first change's effective date.
        A full snapshot also closes keys it no longer has."""
        from pyspark.sql import Window
        from pyspark.sql import functions as F

        c, s = self.settings.col, self.settings.scd2
        rh, op, ts = c("record_hash"), c("op_type"), c("load_timestamp")
        eff_col, exp_col, cur_col = s("effective_from"), s("effective_to"), s("is_current")
        flag_cur, flag_exp = F.lit(self._flag["current"]), F.lit(self._flag["expired"])
        cdc = spec.source.connector == "cdc"
        seq = spec.source.sequence_column if cdc else None
        # Rows with no sequence come last, in the order of the file, as on the local engine
        by = [F.col(seq).asc_nulls_last(), F.col(ROW_NUMBER)] if seq else [F.col(ROW_NUMBER)]
        ident = self.ident(spec, "datalake")
        is_delete = F.coalesce(F.col(op), F.lit("")) == OP_DELETE

        src = cached = src.withColumn("key_hash", self._key_hash(spec)).cache()
        size = src.agg(F.count(F.lit(1)).alias("rows"), F.countDistinct("key_hash").alias("keys")).collect()[0]
        if size["rows"] == 0:
            cached.unpersist()
            return MergeResult(0, 0, 0)
        repeats = 0  # exact repeats of a key in a file
        all_keys = src.select("key_hash").distinct()
        if cdc:
            src = src.where(F.coalesce(F.col(op), F.lit("")) != OP_BEFORE_IMAGE)
        elif size["rows"] > size["keys"]:  # files, extracts: exact repeats of a key skipped, the last row for a key wins
            w = Window.partitionBy("key_hash").orderBy(*by)
            if spec.base.dedupe == "exact_duplicates":
                src = src.withColumn("_dup", F.lag(rh).over(w) == F.col(rh))
                repeats = src.where(F.col("_dup")).count()
                src = src.where(~F.coalesce(F.col("_dup"), F.lit(False))).drop("_dup")
            last = Window.partitionBy("key_hash").orderBy(F.col(ROW_NUMBER).desc())
            src = src.withColumn("_rn", F.row_number().over(last)).where(F.col("_rn") == 1).drop("_rn")

        current = self.spark.table(ident).where(self._is_current_col())
        state_cols = [F.col("key_hash"), F.col(rh).alias("_cur_hash"), F.lit(True).alias("_has_cur")]
        if seq:
            state_cols.append(F.col(seq).alias("_cur_seq"))
        state = current.select(*state_cols)
        j = src.join(state, "key_hash", "left").withColumn("_has_cur", F.coalesce(F.col("_has_cur"), F.lit(False)))
        if seq:
            j = j.join(self._last_deletes(spec, all_keys), "key_hash", "left")
            known = F.when(F.col("_has_cur"), F.col("_cur_seq")).otherwise(F.col("_last_seq"))
            j = j.where(~F.coalesce(F.col(seq) <= known, F.lit(False))).drop("_last_seq")

        eff = self._effective(spec, now)
        j = j.withColumn("_eff", eff)
        if spec.datalake.effective_date == "file_name":
            bad = j.where(F.col("_eff").isNull()).select(c("source_file")).limit(1).collect()
            if bad:
                raise ValueError(f"file name {bad[0][0]!r} does not match datalake.effective_date_pattern "
                                 f"{spec.datalake.effective_date_pattern!r}")

        # Redundant changes: equal to the state before them (the raw previous change stands in for the state).
        w = Window.partitionBy("key_hash").orderBy(*by)
        first = F.row_number().over(w) == 1
        prev_is_state = F.when(first, F.col("_has_cur")).otherwise(
            F.coalesce(F.lag(op).over(w), F.lit("")) != OP_DELETE)
        prev_hash = F.when(first, F.col("_cur_hash")).otherwise(F.lag(rh).over(w))
        j = j.withColumn("_redundant", F.when(is_delete, ~prev_is_state)
                         .otherwise(prev_is_state & (F.coalesce(prev_hash, F.lit("")) == F.col(rh))))
        kept = j.where(~F.col("_redundant")).drop("_redundant")

        w2 = Window.partitionBy("key_hash").orderBy(*by)
        k_first = F.row_number().over(w2) == 1
        kept = (kept
                .withColumn("_next_eff", F.lead("_eff").over(w2))
                .withColumn("_prev_state", F.when(k_first, F.col("_has_cur")).otherwise(
                    F.coalesce(F.lag(op).over(w2), F.lit("")) != OP_DELETE))
                .withColumn("_first", k_first)
                .withColumn("_last", F.lead(F.lit(1)).over(w2).isNull())
                .withColumn(eff_col, F.col("_eff"))
                .withColumn(exp_col, F.when(is_delete, F.col("_eff"))
                            .otherwise(F.coalesce(F.col("_next_eff"), self._open_end())))
                .withColumn(cur_col, F.when(is_delete | F.col("_next_eff").isNotNull(), flag_exp).otherwise(flag_cur))
                .withColumn("load_date", F.to_date(F.col(ts)))
                .cache())

        counts = kept.agg(
            F.count(F.lit(1)).alias("kept"),
            F.sum(F.when(is_delete, 1).otherwise(0)).alias("deleted"),
            F.sum(F.when(~is_delete & F.col("_prev_state"), 1).otherwise(0)).alias("changed"),
            F.sum(F.when(~is_delete & ~F.col("_prev_state"), 1).otherwise(0)).alias("new"),
        ).collect()[0]
        deleted = counts["deleted"] or 0
        updated = (counts["changed"] or 0) + deleted
        inserted = counts["new"] or 0
        # Rows that are no version, without a query for each reason. CDC: every other row (before-images, changes at
        # or below the current sequence, no real change). Files: the exact repeats, and the keys that did not change.
        skipped = (size["rows"] if cdc else repeats + size["keys"]) - counts["kept"]
        changes = counts["kept"]

        closes = kept.where(F.col("_first") & F.col("_has_cur")).select(
            F.col("key_hash").alias("_merge_key"), F.col("_eff").alias("_close_at"))
        if spec.load_mode == "full_file":  # keys missing from a full snapshot are closed (D60)
            gone_at = F.lit(now).cast("timestamp")
            if spec.datalake.effective_date in ("business_date", "file_name"):
                gone_at = F.lit(src.select(eff.alias("e")).limit(1).collect()[0]["e"]).cast("timestamp")
            parent = change_list.parent_columns(spec)
            gone = current.select("key_hash", *parent).join(all_keys, "key_hash", "left_anti").select(
                F.col("key_hash").alias("_merge_key"), gone_at.alias("_close_at"), *parent)
            n_gone = gone.count()
            deleted += n_gone
            changes += n_gone
            closes = closes.unionByName(gone.drop(*parent))

        if not changes:
            kept.unpersist()
            cached.unpersist()
            return MergeResult(inserted=inserted, updated=updated, skipped=skipped, deleted=deleted)
        cols = [f.name for f in self.schema(spec, "datalake")]
        inserts = kept.select(*cols, F.lit(None).cast("string").alias("_merge_key"),
                              F.lit(None).cast("timestamp").alias("_close_at"))
        typed = {f.name: spark_sql_type(f.type) for f in self.schema(spec, "datalake")}
        close_rows = closes.select(*[F.lit(None).cast(typed[n]).alias(n) for n in cols], "_merge_key", "_close_at")
        source = inserts.unionByName(close_rows)
        view = f"prism_src_{spec.table_name}"
        source.createOrReplaceTempView(view)
        col_list = ", ".join(_q(n) for n in cols)

        def listed():
            touched = self._net_changes(spec, kept, current, has_old=updated > 0, few=size["keys"] <= FEW_KEYS)
            return touched.unionByName(self._gone_changes(spec, gone)) if spec.load_mode == "full_file" else touched

        with self._listed(spec, now, cached, listed):
            self.spark.sql(f"""
                MERGE INTO {ident} t USING {view} s
                ON t.key_hash = s._merge_key AND (t.{_q(cur_col)} = '{self._flag['current']}' OR t.{_q(cur_col)} IS NULL)
                WHEN MATCHED THEN UPDATE SET t.{_q(exp_col)} = s._close_at, t.{_q(cur_col)} = '{self._flag['expired']}'
                WHEN NOT MATCHED AND s._merge_key IS NULL THEN INSERT ({col_list}) VALUES ({', '.join('s.' + _q(n) for n in cols)})
            """)
        self.spark.catalog.dropTempView(view)
        kept.unpersist()
        cached.unpersist()
        return MergeResult(inserted=inserted, updated=updated, skipped=skipped, deleted=deleted)

    def count_datalake_batch(self, spec: ObjectSpec, batch_id: str) -> int:
        from pyspark.sql import functions as F

        return self.spark.table(self.table(spec, "datalake")).where(
            F.col(self.settings.col("batch_id")) == batch_id).count()

    # Base --------------------------------------------------------------------------------------
    def _batch_from_staging(self, spec: ObjectSpec, rows: list[dict[str, Any]]):
        """This run's batch, read back from staging by batch id (the run control's batch ids)."""
        from pyspark.sql import functions as F

        bid = self.settings.col("batch_id")
        batch_id = rows[0][bid]
        return self.spark.table(self.ident(spec, "staging")).where(F.col(bid) == batch_id) \
            .withColumn("key_hash", self._key_hash(spec))

    def _last_deletes(self, spec: ObjectSpec, keys):
        """key_hash and _last_seq: for each of these keys that the datalake has a delete of, the sequence of the delete
        loaded last (D205)."""
        from pyspark.sql import functions as F

        c, seq = self.settings.col, spec.source.sequence_column
        last = F.max(F.struct(F.col(c("load_timestamp")).alias("at"), F.col(seq).alias("seq")))
        return (self.spark.table(self.ident(spec, "datalake")).where(F.col(c("op_type")) == OP_DELETE)
                .select("key_hash", c("load_timestamp"), seq).join(keys, "key_hash", "left_semi")
                .groupBy("key_hash").agg(last.getField("seq").alias("_last_seq")))

    def _base_incoming(self, spec: ObjectSpec, batch):
        """The row of each key that base takes, and the rows already counted as skipped. For change files base is a copy
        of the datalake, which has this batch already (D205): for each key of the batch, the row that is current there,
        or a delete when there is none. The result is cached, so that the counts and the MERGE read the datalake once."""
        from pyspark.sql import Window
        from pyspark.sql import functions as F

        if spec.source.connector != "cdc":
            return self._incoming(spec, batch)
        op = self.settings.col("op_type")
        if spec.datalake.history == "append":  # it has no current row: the last change of the file counts
            last = Window.partitionBy("key_hash").orderBy(F.col(spec.source.sequence_column).desc_nulls_first(),
                                                          F.col(ROW_NUMBER).desc())
            rows = (batch.where(F.coalesce(F.col(op), F.lit("")) != OP_BEFORE_IMAGE)
                    .withColumn("_rn", F.row_number().over(last)).where(F.col("_rn") == 1).drop("_rn"))
        else:
            keys = batch.select("key_hash").distinct()
            current = (self.spark.table(self.table(spec, "datalake")).where(self._is_current_col())
                       .join(keys, "key_hash", "left_semi").withColumn("_has_cur", F.lit(True)))
            rows = keys.join(current, "key_hash", "left").withColumn(
                op, F.when(F.col("_has_cur"), F.col(op)).otherwise(OP_DELETE)).drop("_has_cur")
        return rows.cache(), 0

    def _incoming(self, spec: ObjectSpec, src):
        """The last row per key of a file or an extract, and the rows skipped as exact repeats of a key in the batch."""
        from pyspark.sql import Window
        from pyspark.sql import functions as F

        rh, order = self.settings.col("record_hash"), F.col(ROW_NUMBER)
        w = Window.partitionBy("key_hash").orderBy(order)
        dups = 0
        if spec.base.dedupe == "exact_duplicates":
            src = src.withColumn("_dup", F.lag(rh).over(w) == F.col(rh))
            dups = src.where(F.col("_dup")).count()
            src = src.where(~F.coalesce(F.col("_dup"), F.lit(False))).drop("_dup")
        last = Window.partitionBy("key_hash").orderBy(order.desc())
        return src.withColumn("_rn", F.row_number().over(last)).where(F.col("_rn") == 1).drop("_rn"), dups

    def close_missing_keys(self, spec: ObjectSpec, keys: set[str], now: datetime, business_date=None,
                           batch_id: str | None = None) -> int:
        """After the last part of a chunked full snapshot (D69): close the current datalake version of every key
        that was in none of the parts, with one MERGE. Returns the number closed."""
        from pyspark.sql import functions as F

        ident = self.table(spec, "datalake")
        before = self._current_snapshot(ident)
        cur_col, exp_col = self._cur, self.settings.scd2("effective_to")
        seen = self.frame_from_arrow(pa.table({"key_hash": pa.array(keys, pa.string())}))
        at = datetime.combine(business_date, datetime.min.time(), timezone.utc) if (
            business_date and spec.datalake.effective_date == "business_date") else now
        parent = change_list.parent_columns(spec)
        gone = (self.spark.table(ident).where(self._is_current_col()).select("key_hash", *parent)
                .join(seen, "key_hash", "left_anti").select(F.col("key_hash").alias("_merge_key"),
                                                            F.lit(at).cast("timestamp").alias("_close_at"), *parent)
                .cache())
        n = gone.count()
        if n:
            view = f"prism_gone_{spec.table_name}"
            gone.createOrReplaceTempView(view)
            with self._listed(spec, now, change_list.Load(batch_id, now, business_date), lambda: self._gone_changes(spec, gone)):
                self.spark.sql(f"""
                    MERGE INTO {ident} t USING {view} s
                    ON t.key_hash = s._merge_key AND (t.{_q(cur_col)} = '{self._flag['current']}' OR t.{_q(cur_col)} IS NULL)
                    WHEN MATCHED THEN UPDATE SET t.{_q(exp_col)} = s._close_at, t.{_q(cur_col)} = '{self._flag['expired']}'
                """)
            self.spark.catalog.dropTempView(view)
            log(f"Datalake: closed {n} current version(s) of keys missing from the chunked full snapshot")
        self.match_base(spec, now, before, closes=True)
        gone.unpersist()
        return n

    def close_rows(self, spec: ObjectSpec, column: str, values: dict[str, datetime], keep: set[str],
                   load: change_list.Load | None = None) -> int:
        """Close the current datalake versions whose `column` is in `values`, at the time given there, except the keys
        in `keep` (D178), with one MERGE. `load` is for the change list. Same result as the local engine."""
        if not values:
            return 0
        from pyspark.sql import functions as F

        ident = self.table(spec, "datalake")
        before = self._current_snapshot(ident)
        cur_col, exp_col = self._cur, self.settings.scd2("effective_to")
        gone_at = self.frame_from_arrow(pa.table({
            "_in": pa.array(values, pa.string()),
            "_close_at": pa.array(values.values(), pa.timestamp("us", tz="UTC"))}))
        kept = self.frame_from_arrow(pa.table({"key_hash": pa.array(keep, pa.string())}))

        parent = change_list.parent_columns(spec)
        load = load or change_list.Load(None, datetime.now(timezone.utc), None)
        gone = (self.spark.table(ident).where(self._is_current_col())
                .select("key_hash", F.col(column).alias("_in"), *parent)
                .join(gone_at, "_in").join(kept, "key_hash", "left_anti")
                .select(F.col("key_hash").alias("_merge_key"), "_close_at", *parent).cache())
        n = gone.count()
        if n:
            view = f"prism_close_{spec.table_name}"
            gone.createOrReplaceTempView(view)
            with self._listed(spec, load.at, load, lambda: self._gone_changes(spec, gone)):
                self.spark.sql(f"""
                    MERGE INTO {ident} t USING {view} s
                    ON t.key_hash = s._merge_key AND (t.{_q(cur_col)} = '{self._flag['current']}' OR t.{_q(cur_col)} IS NULL)
                    WHEN MATCHED THEN UPDATE SET t.{_q(exp_col)} = s._close_at, t.{_q(cur_col)} = '{self._flag['expired']}'
                """)
            self.spark.catalog.dropTempView(view)
        self.match_base(spec, load.at, before, closes=True)
        gone.unpersist()
        return n

    def datalake_save(self, spec: ObjectSpec) -> int | None:
        return self._current_snapshot(self.table(spec, "datalake"))

    def _followed(self, spec: ObjectSpec) -> str | None:
        return self._iceberg_table(self.table(spec, "base")).properties().get(FOLLOWED)

    def match_base(self, spec: ObjectSpec, now: datetime, before: int | None = None, *, closes: bool = False) -> int:
        """The 1:1 base table follows the current rows of the datalake. A row that the datalake closed ends in a base with
        history (D214): change files have a delete row, but a full file or extract has none. A row that base does not have,
        because it was off then, is copied (D215). Same result as the
        local engine.
        `before` is the save of the datalake before this load. Base remembers the save that it last followed. When the two are
        the same, it has all rows, and the tables are not compared. `closes`: the load may have closed rows with no delete row.
        Returns the number of rows that were copied."""
        if not spec.base.enabled or spec.datalake.history != "scd2":
            return 0
        level = before is not None and self._followed(spec) == str(before)
        copied = 0
        if not level or (closes and spec.base.history == "scd2"):
            copied = self._compare_base(spec, now, copy=not level)
        if (save := str(self.datalake_save(spec))) != self._followed(spec):
            self.spark.sql(f"ALTER TABLE {self.table(spec, 'base')} SET TBLPROPERTIES ('{FOLLOWED}'='{save}')")
        return copied

    def _compare_base(self, spec: ObjectSpec, now: datetime, copy: bool) -> int:
        from pyspark.sql import functions as F

        rh, scd2 = self.settings.col("record_hash"), spec.base.history == "scd2"
        lake = self.spark.table(self.table(spec, "datalake")).where(self._is_current_col())
        base = self.spark.table(self.table(spec, "base"))
        base = (base.where(self._is_current_col()) if scd2 else base).select("key_hash", F.col(rh).alias("_old_hash"))
        gone = base.join(lake.select("key_hash"), "key_hash", "left_anti").select("key_hash")
        if scd2:
            self._close_in_base(spec, gone, now)
        if not copy:
            return 0
        same = [lake["key_hash"] == base["key_hash"], F.coalesce(lake[rh], F.lit("")) == F.coalesce(base["_old_hash"], F.lit(""))]
        behind = lake.join(base, same, "left_anti").dropDuplicates(["key_hash"]).cache()
        n, incoming = behind.count(), behind
        if not scd2:  # deleted while base was off. The others closed because a full file did not have them
            ts, op = self.settings.col("load_timestamp"), self.settings.col("op_type")
            last = F.max(F.struct(F.col(ts), (F.col(op) == OP_DELETE).alias("deleted")))
            deleted = (self.spark.table(self.table(spec, "datalake")).select("key_hash", ts, op).join(gone, "key_hash", "left_semi")
                       .groupBy("key_hash").agg(last.getField("deleted").alias("deleted")).where("deleted")
                       .select("key_hash", F.lit(OP_DELETE).alias(op)))
            incoming = behind.unionByName(deleted, allowMissingColumns=True)
        incoming = incoming.cache()
        if rows := incoming.count():
            self._write_base(spec, incoming, now)
            log(f"Base: rows that the datalake had already: {n} copied, {rows - n} removed")
        incoming.unpersist()
        behind.unpersist()
        return n

    def _close_in_base(self, spec: ObjectSpec, gone, now: datetime) -> None:
        from pyspark.sql import functions as F

        ident, view = self.table(spec, "base"), f"prism_base_gone_{spec.table_name}"
        gone = gone.select(F.col("key_hash").alias("_merge_key")).cache()
        n = gone.count()
        if n:
            gone.createOrReplaceTempView(view)
            at = f"TIMESTAMP '{now.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')}'"
            cur, start, end = _q(self._cur), _q(self.settings.scd2("effective_from")), _q(self.settings.scd2("effective_to"))
            self.spark.sql(f"""
                MERGE INTO {ident} t USING {view} s
                ON t.key_hash = s._merge_key AND (t.{cur} = '{self._flag['current']}' OR t.{cur} IS NULL)
                WHEN MATCHED THEN UPDATE SET t.{start} = coalesce(t.{start}, t.created_ts), t.{end} = {at},
                    t.{cur} = '{self._flag['expired']}', t.updated_ts = {at}
            """)
            self._snapshots["base"] = self._current_snapshot(ident)
            self.spark.catalog.dropTempView(view)
            log(f"Base: closed {n} rows that the datalake closed")
        gone.unpersist()

    def current_keys(self, spec: ObjectSpec) -> list[str]:
        """key_hash of every current datalake row."""
        found = self.spark.table(self.table(spec, "datalake")).where(self._is_current_col()).select("key_hash")
        return [r[0] for r in found.collect()]

    def merge_base(self, spec: ObjectSpec, rows: list[dict[str, Any]], now: datetime) -> MergeResult:
        """SCD1 MERGE on the null-safe key: insert new keys, update changed rows, skip exact duplicates, delete a
        key whose last change is a delete. SCD2 keeps history instead."""
        if not rows:
            return MergeResult(0, 0, 0)
        batch = self._batch_from_staging(spec, rows).cache()
        rows_in = batch.count()
        incoming, skipped = self._base_incoming(spec, batch)
        got = self._write_base(spec, incoming, now)
        incoming.unpersist()
        batch.unpersist()
        skipped += got.skipped
        if spec.source.connector == "cdc":  # superseded changes and before-images count as skipped (recon)
            skipped = max(rows_in - got.inserted - got.updated, 0)
        return MergeResult(inserted=got.inserted, updated=got.updated, skipped=skipped, deleted=got.deleted)

    def _write_base(self, spec: ObjectSpec, incoming, now: datetime) -> MergeResult:
        """Merge one row for each key into base."""
        from pyspark.sql import functions as F

        if spec.base.history == "scd2":
            return self._write_base_scd2(spec, incoming, now)
        if spec.base.history != "scd1":
            raise NotImplementedError(f"base history {spec.base.history!r} is not supported")
        rh, op = self.settings.col("record_hash"), self.settings.col("op_type")
        ident = self.table(spec, "base")
        existing = self.spark.table(ident).select("key_hash", F.col(rh).alias("_old_hash"),
                                                  F.lit(True).alias("_exists"))
        j = incoming.join(existing, "key_hash", "left").withColumn("_exists", F.coalesce(F.col("_exists"),
                                                                                          F.lit(False)))
        is_delete = F.coalesce(F.col(op), F.lit("")) == OP_DELETE
        same = (F.col("_old_hash") == F.col(rh)) if spec.base.dedupe == "exact_duplicates" else F.lit(False)
        n = j.agg(
            F.sum(F.when(is_delete & F.col("_exists"), 1).otherwise(0)).alias("removed"),
            F.sum(F.when(is_delete & ~F.col("_exists"), 1).otherwise(0)).alias("delete_missing"),
            F.sum(F.when(~is_delete & ~F.col("_exists"), 1).otherwise(0)).alias("inserted"),
            F.sum(F.when(~is_delete & F.col("_exists") & same, 1).otherwise(0)).alias("same"),
            F.sum(F.when(~is_delete & F.col("_exists") & ~same, 1).otherwise(0)).alias("updated"),
        ).collect()[0]
        removed, inserted, updated = n["removed"] or 0, n["inserted"] or 0, n["updated"] or 0
        skipped = (n["delete_missing"] or 0) + (n["same"] or 0)

        cols = [f.name for f in self.schema(spec, "base")]
        payload = [x for x in cols if x not in ("created_ts", "updated_ts")]
        if not (inserted or updated or removed):  # nothing to change: no empty commit
            return MergeResult(inserted=0, updated=0, skipped=skipped, deleted=0)
        source = incoming.select(*payload, F.col(op).alias("_op"))
        view = f"prism_base_{spec.table_name}"
        source.createOrReplaceTempView(view)
        now_sql = f"TIMESTAMP '{now.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')}'"
        changed = f"t.{_q(rh)} <> s.{_q(rh)} OR t.{_q(rh)} IS NULL" if spec.base.dedupe == "exact_duplicates" else "true"
        sets = ", ".join(f"t.{_q(x)} = s.{_q(x)}" for x in payload if x != "key_hash")
        # The row is replaced: a column no longer in the layout is blank, not a value of the row before (D182)
        sets += "".join(f", t.{_q(x)} = NULL" for x in self.spark.table(ident).columns if x not in cols)
        self.spark.sql(f"""
            MERGE INTO {ident} t USING {view} s ON t.key_hash = s.key_hash
            WHEN MATCHED AND coalesce(s._op, '') = '{OP_DELETE}' THEN DELETE
            WHEN MATCHED AND ({changed}) THEN UPDATE SET {sets}, t.updated_ts = {now_sql}
            WHEN NOT MATCHED AND coalesce(s._op, '') <> '{OP_DELETE}' THEN
                INSERT ({', '.join(_q(x) for x in payload)}, created_ts, updated_ts)
                VALUES ({', '.join('s.' + _q(x) for x in payload)}, {now_sql}, {now_sql})
        """)
        self.spark.catalog.dropTempView(view)
        self._snapshots["base"] = self._current_snapshot(ident)
        return MergeResult(inserted=inserted, updated=updated + removed, skipped=skipped, deleted=removed)

    def _write_base_scd2(self, spec: ObjectSpec, incoming, now: datetime) -> MergeResult:
        """SCD2 base: a changed row closes the current version at load time and adds a new current one. A deleted key
        only closes it (D214)."""
        from pyspark.sql import functions as F

        rh = self.settings.col("record_hash")
        s = self.settings.scd2
        eff_col, exp_col, cur_col = s("effective_from"), s("effective_to"), s("is_current")
        ident = self.table(spec, "base")
        current = self.spark.table(ident).where(self._is_current_col()).select(
            "key_hash", F.col(rh).alias("_old_hash"), F.lit(True).alias("_exists"))
        j = incoming.join(current, "key_hash", "left").withColumn("_exists", F.coalesce(F.col("_exists"),
                                                                                         F.lit(False)))
        gone = F.coalesce(F.col(self.settings.col("op_type")) == OP_DELETE, F.lit(False))
        j = j.withColumn("_gone", gone).where(F.when(F.col("_gone"), F.col("_exists")).otherwise(
            ~(F.col("_exists") & (F.col("_old_hash") == F.col(rh))))).cache()
        n = j.agg(F.sum(F.when(F.col("_exists"), 1).otherwise(0)).alias("changed"),
                  F.sum(F.when(F.col("_gone"), 1).otherwise(0)).alias("gone"),
                  F.sum(F.when(~F.col("_exists"), 1).otherwise(0)).alias("new")).collect()[0]
        inserted, updated = n["new"] or 0, n["changed"] or 0
        skipped = incoming.count() - inserted - updated

        now_lit = F.lit(now).cast("timestamp")
        cols = [f.name for f in self.schema(spec, "base")]
        typed = {f.name: spark_sql_type(f.type) for f in self.schema(spec, "base")}
        versions = (j.where(~F.col("_gone")).withColumn("created_ts", now_lit).withColumn("updated_ts", now_lit)
                    .withColumn(eff_col, now_lit).withColumn(exp_col, self._open_end())
                    .withColumn(cur_col, F.lit(self._flag["current"]))
                    .select(*cols, F.lit(None).cast("string").alias("_merge_key")))
        closes = j.where(F.col("_exists")).select(*[F.lit(None).cast(typed[x]).alias(x) for x in cols],
                                                  F.col("key_hash").alias("_merge_key"))
        view = f"prism_base_{spec.table_name}"
        versions.unionByName(closes).createOrReplaceTempView(view)
        now_sql = f"TIMESTAMP '{now.astimezone(timezone.utc).strftime('%Y-%m-%d %H:%M:%S.%f')}'"
        if inserted or updated:
            self.spark.sql(f"""
                MERGE INTO {ident} t USING {view} s
                ON t.key_hash = s._merge_key AND (t.{_q(cur_col)} = '{self._flag['current']}' OR t.{_q(cur_col)} IS NULL)
                WHEN MATCHED THEN UPDATE SET t.{_q(eff_col)} = coalesce(t.{_q(eff_col)}, t.created_ts), t.{_q(exp_col)} = {now_sql},
                    t.{_q(cur_col)} = '{self._flag['expired']}', t.updated_ts = {now_sql}
                WHEN NOT MATCHED AND s._merge_key IS NULL THEN INSERT ({', '.join(_q(x) for x in cols)})
                    VALUES ({', '.join('s.' + _q(x) for x in cols)})
            """)
        self.spark.catalog.dropTempView(view)
        j.unpersist()
        self._snapshots["base"] = self._current_snapshot(ident)
        return MergeResult(inserted=inserted, updated=updated, skipped=skipped, deleted=n["gone"] or 0)

    # Controls (D64) ----------------------------------------------------------------------------
    def layer_controls(self, spec: ObjectSpec, layer: str, batch_id: str) -> list[CheckResult]:
        """Integrity controls after a layer is written. fail stops the run; warn is recorded."""
        out: list[CheckResult] = []
        scd2 = (spec.datalake.history if layer == "datalake" else spec.base.history) == "scd2"
        ident = self.ident(spec, layer)
        if not self._exists(ident):
            return out
        cur, eff, exp = self._cur, self.settings.scd2("effective_from"), self.settings.scd2("effective_to")
        if scd2:
            dup = self.duplicate_current_keys(spec, layer, limit=5)
            out.append(CheckResult("one_latest_row_per_key", layer, not dup,
                                   "every key has at most one latest row" if not dup
                                   else f"{len(dup)}+ keys have more than one latest row",
                                   [k[:12] for k in dup]))
            overlap = self.spark.sql(f"""
                SELECT key_hash FROM (
                  SELECT key_hash, {_q(exp)} AS until,
                         LEAD({_q(eff)}) OVER (PARTITION BY key_hash ORDER BY {_q(eff)}, {_q(exp)}) AS next_from
                  FROM {ident}) WHERE next_from IS NOT NULL AND until > next_from""").limit(5).collect()
            out.append(CheckResult("windows_do_not_overlap", layer, not overlap,
                                   "no version's window overlaps the next one" if not overlap
                                   else f"{len(overlap)}+ keys have overlapping versions",
                                   [r["key_hash"][:12] for r in overlap], blocking=False))
        if layer == "base" and spec.base.history == "scd1" and spec.datalake.history == "scd2" \
                and spec.load_mode != "full_file":
            dl = self.spark.sql(f"SELECT COUNT(*) AS n FROM {self.ident(spec, 'datalake')} "
                                f"WHERE {_q(cur)} = '{self._flag['current']}'").collect()[0]["n"]
            base = self.spark.table(ident).count()
            out.append(CheckResult("datalake_matches_base", "base", dl == base,
                                   f"latest datalake rows {dl} = base rows {base}", blocking=False))
        return out

    def duplicate_current_keys(self, spec: ObjectSpec, layer: str = "datalake",
                               limit: int = DUPLICATE_KEY_LIMIT) -> list[str]:
        """key_hash values with more than one latest row (D109), at most `limit` of them. A row without the flag
        counts as current, as on the local engine."""
        ident = self.ident(spec, layer)
        if not self._exists(ident):
            return []
        rows = (self.spark.table(ident).where(self._is_current_col()).groupBy("key_hash").count()
                .where("count > 1").select("key_hash").orderBy("key_hash").limit(limit).collect())
        return [r["key_hash"] for r in rows]

    def audit(self, spec: ObjectSpec) -> dict[str, dict[str, Any]]:
        """Totals and the snapshot id each layer committed, for table_audit."""
        from pyspark.sql import functions as F

        out: dict[str, dict[str, Any]] = {}
        for layer in LAYERS:
            ident = self.ident(spec, layer)
            if not self._exists(ident):
                continue
            scd2 = layer != "staging" and \
                (spec.datalake.history if layer == "datalake" else spec.base.history) == "scd2"
            if scd2:
                total, current = self.spark.table(ident).agg(
                    F.count(F.lit(1)), F.count(F.when(self._is_current_col(), 1))).collect()[0]
            else:
                total = current = self.spark.table(ident).count()
            out[layer] = {"total_rows": total, "current_rows": current,
                          "snapshot_id": self._snapshots.get(layer)}
        return out

    # Models on Spark (D66) ----------------------------------------------------------------------
    def table_frame(self, layer: str, name: str, save: int | None = None, versions: bool = False):
        """A Spark table as a DataFrame, now or as of one of its saves; None when it does not exist or is empty. Of a model
        that keeps history only the latest rows, unless `versions` asks for all (D214)."""
        ident = f"{self.cat}.{layer}.{name}"
        if not self._exists(ident):
            return None
        df = self.spark.table(ident)
        if save is not None:
            df = self.spark.read.option("versionAsOf", save).table(ident)
        if layer == "datalake":  # not loaded since a standard column got a new name: read it under that name
            for old, new in standard_columns.earlier_names(self.settings, df.columns).items():
                df = df.withColumnRenamed(old, new)
            df = spark_versions.lake_at(self.settings, df, self.as_of) if self.as_of is not None else df
        elif versions or self.table_says(layer, name) is not None:
            df = self._model_rows(ident, df, versions)
        return df if self._has_rows(ident) else None

    def _model_rows(self, ident: str, df, versions: bool):
        df = spark_versions.every_version(self.settings, df)
        if versions:
            return df
        says = {name: self._property(ident, name) or "" for name in (model_history.LEFT_COLUMNS, model_history.VERSION_NUMBER)}
        return df.where(spark_versions.is_latest(self.settings)).drop(*model_history.hidden(self.settings, df.columns, says))

    def table_says(self, layer: str, name: str, what: str = model_history.PROPERTY) -> str | None:
        """A property of model_history that a model's table has: the print of the logic behind its latest versions, or another
        one. None when it does not have it."""
        ident = f"{self.cat}.{layer}.{name}"
        return self._property(ident, what) if self._exists(ident) else None

    def _has_rows(self, ident: str) -> bool:
        return self._surely_has_rows(ident) or self.spark.table(ident).limit(1).count() > 0

    def _surely_has_rows(self, ident: str) -> bool:
        """Whether the numbers that Iceberg keeps with the last save already show a row that is not deleted."""
        snap = self._iceberg_table(ident).currentSnapshot()
        if snap is None:
            return False
        rows, *deleted = (int(snap.summary().get(f"total-{x}") or 0) for x in ("records", "position-deletes", "equality-deletes"))
        return rows > sum(deleted)

    def current_state(self, spec: ObjectSpec):
        """An object's current rows in the Spark datalake (latest row per key, current versions only): its
        business columns plus batch id and load time, as a DataFrame; None before Spark has loaded it."""
        from pyspark.sql import Window
        from pyspark.sql import functions as F

        df = self.table_frame("datalake", spec.table_name)
        if df is None:
            return None
        batch, loaded = self.settings.col("batch_id"), self.settings.col("load_timestamp")
        if self._cur in df.columns:
            df = df.where(self._is_current_col())
        w = Window.partitionBy(*spec.key).orderBy(F.col(loaded).desc())
        cols = [c.name for c in spec.columns if c.name in df.columns] + [batch, loaded]
        return df.withColumn("_rn", F.row_number().over(w)).where(F.col("_rn") == 1).select(*cols)

    def history_frame(self, spec: ObjectSpec):
        """Every row of an object's Spark datalake table (`read: history`, D128), as the local engine reads it;
        None before Spark has loaded it."""
        return self.table_frame("datalake", spec.table_name)

    def with_null_columns(self, df, columns: dict[str, pa.DataType], order: list[str]):
        """`df` with each of `columns` added as a typed blank column (D158), then `order` first and the rest after:
        a spec column that the Spark table does not have yet reads blank, as Iceberg reads an added column."""
        from pyspark.sql import functions as F

        for name, t in columns.items():
            df = df.withColumn(name, F.lit(None).cast(spark_sql_type(t)))
        first = [c for c in order if c in df.columns]
        return df.select(*first, *[c for c in df.columns if c not in first])

    def filter_frame(self, df, sql: str):
        """A model input's filter (D128): `sql` selects from `__flt`, which is the input, with its values already
        written in. Returns a DataFrame (lazy, like the input)."""
        return self.frame_of(sql, {"__flt": df})

    def frame_of(self, sql: str, views: dict[str, Any]):
        """A SELECT over these DataFrames as a DataFrame. Spark has looked up the names by then, so they can go."""
        for name, df in views.items():
            df.createOrReplaceTempView(name)
        try:
            return self.spark.sql(sql)
        finally:
            for name in views:
                self.spark.catalog.dropTempView(name)

    def to_arrow(self, df) -> pa.Table:
        return df.toArrow()

    @contextmanager
    def sql_frame(self, sql: str, views: dict[str, Any]) -> Iterator[Any]:
        """A model's SELECT over its inputs, registered as temporary views under their aliases, as a DataFrame that
        can be used until the block ends."""
        for alias, df in views.items():
            df.createOrReplaceTempView(alias)
        try:
            yield self.spark.sql(sql)
        finally:
            for alias in views:
                self.spark.catalog.dropTempView(alias)

    def run_sql(self, sql: str, views: dict[str, Any]) -> pa.Table:
        with self.sql_frame(sql, views) as df:
            return df.toArrow()

    def run_stages(self, stages: list[dict[str, Any]], views: dict[str, Any], work: str) -> pa.Table:
        """The last stage's rows, brought into Python."""
        with self.stage_frame(stages, views, work) as df:
            return df.toArrow()

    @contextmanager
    def stage_frame(self, stages: list[dict[str, Any]], views: dict[str, Any], work: str,
                    ready: Callable[[dict[str, Any]], None] | None = None) -> Iterator[Any]:
        """Run a model as stages (D156), the way LUMEN runs them: each stage's SQL (values already written in)
        over the inputs and the earlier stages, kept as the stage says, then registered under the stage's name.
        A stage's `release` list is let go once its rows are worked out (at once for checkpoint and table stages,
        after the output for the last stage). Gives the last stage as a DataFrame that can be used until the block
        ends. `ready` is called for each stage while all it reads is still there."""
        from pyspark import StorageLevel

        for alias, df in views.items():
            df.createOrReplaceTempView(alias)
        kept: dict[str, tuple[str, Any]] = {}
        tables: list[str] = []
        run = uuid.uuid4().hex[:8]  # two runs of one model never share a work table
        try:
            for i, stage in enumerate(stages):
                df = self.spark.sql(stage["sql"])  # no WITH in stage SQL (D156): see modelling.spark_stages
                keep = stage.get("keep", "none")
                if keep == "cache":
                    df = df.cache()
                elif keep == "persist":
                    df = df.persist(getattr(StorageLevel, STORAGE_LEVELS[stage.get("storage") or "memory_and_disk"]))
                elif keep == "checkpoint":
                    df = df.localCheckpoint()
                elif keep == "table":
                    self.spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {self.cat}.work")
                    ident = f"{self.cat}.work.{work}__{stage['name']}__{run}"
                    df.writeTo(ident).using("iceberg").createOrReplace()
                    tables.append(ident)
                    df = self.spark.table(ident)
                df.createOrReplaceTempView(stage["name"])
                kept[stage["name"]] = (keep, df)
                log(f"Stage {stage['name']} ready (keep: {keep})")
                if ready is not None:
                    ready(stage)
                if i == len(stages) - 1:
                    yield df
                for name in stage.get("release", []):
                    self._release(*kept[name], ident=f"{self.cat}.work.{work}__{name}__{run}")
        finally:
            for name, (keep, df) in kept.items():
                if keep in ("cache", "persist", "checkpoint"):
                    df.unpersist()
                self.spark.catalog.dropTempView(name)
            for ident in tables:
                self.spark.sql(f"DROP TABLE IF EXISTS {ident} PURGE")
            for alias in views:
                self.spark.catalog.dropTempView(alias)

    def _release(self, keep: str, df, ident: str) -> None:
        if keep in ("cache", "persist", "checkpoint"):
            df.unpersist()
            log(f"Let go of {ident.split('__')[1]} ({keep})")
        elif keep == "table":
            log(f"Work table {ident} is no longer read; it is dropped after the run")

    def load_arrow(self, layer: str, name: str, save: int | None = None, versions: bool = False) -> pa.Table | None:
        """The whole table as Arrow, as on the local engine."""
        ident = f"{self.cat}.{layer}.{name}"
        if not self._exists(ident):
            return None
        if self.table_says(layer, name) is not None:
            df = self.spark.table(ident) if save is None else self.spark.read.option("versionAsOf", save).table(ident)
            return self._model_rows(ident, df, versions).toArrow()
        return standard_columns.arrange(self.settings, layer, self.spark.table(ident).toArrow())

    def replace_table(self, layer: str, name: str, data: pa.Table, says: dict[str, str] | None = None) -> None:
        """Rebuild a model's output table in full, from rows in Python. `says`: what the table says about its keys (D216)."""
        self._replace(layer, name, self.frame_from_arrow(data), one_row_per_key=False, says=says)
        log(f"Wrote {data.num_rows} rows to {self.cat}.{layer}.{name}")

    def bring_rows(self, layer: str, name: str, other: str, before: datetime | None = None, by: str = "", number: Any = None) -> None:
        """The rows of another table without old versions, whose keys this table does not have. With `before` only the ones whose
        time in the column `by` is earlier. `number` gives them their version numbers again (D217)."""
        from pyspark.sql import functions as F

        rows, ident, of = self.table_frame(layer, other, versions=True), f"{self.cat}.{layer}.{name}", f"{self.cat}.{layer}.{other}"
        if rows is None or "key_hash" not in rows.columns:
            return
        start, end, flag = model_history.names(self.settings)
        if before is not None:
            rows = rows.where(F.col(by if by in rows.columns else "updated_ts") < F.lit(before).cast("timestamp"))
        if not self._exists(ident):
            says = {k: v for k in model_history.SAYS if (v := self._property(of, k)) is not None}
            return self._replace(layer, name, rows, one_row_per_key=False, hashed_key=self._property(of, HASHED_KEY) or "",
                                 split_by=flag if flag in rows.columns else None, says=says)
        there = self.spark.table(ident)
        if flag not in rows.columns:
            rows = rows.withColumns({start: F.col("updated_ts"), end: F.lit(self.settings.scd2_open_end).cast("timestamp"),
                                     flag: F.lit(self.settings.scd2_flags["current"])})
        rows = number(rows.join(there.select("key_hash"), "key_hash", "left_anti"))
        rows.select([(F.col(f"`{f.name}`") if f.name in rows.columns else F.lit(None)).cast(f.dataType).alias(f.name)
                     for f in there.schema]).writeTo(ident).append()

    def take_place_of(self, layer: str, name: str, other: str, wanted: int = table_format.DEFAULT) -> None:
        """The table gets all rows of another one that keeps history, and what it says about them, in one save (D217). The time
        when a key was first written stays."""
        from pyspark.sql import functions as F

        ident, old = f"{self.cat}.{layer}.{other}", self.table_frame(layer, name, versions=True)
        rows = self.spark.table(ident)
        if old is not None and {"key_hash", "created_ts"} <= set(old.columns):
            first = old.groupBy("key_hash").agg(F.min("created_ts").alias("__first"))
            rows = rows.join(first, "key_hash", "left").withColumn("created_ts", F.least("created_ts", "__first")).select(rows.columns)
        self._replace(layer, name, rows, one_row_per_key=False, hashed_key=self._property(ident, HASHED_KEY) or "",
                      wanted=wanted, split_by=model_history.names(self.settings)[2],
                      says={k: self._property(ident, k) or "" for k in model_history.SAYS})

    def drop_table(self, layer: str, name: str) -> None:
        self.spark.sql(f"DROP TABLE IF EXISTS {self.cat}.{layer}.{name} PURGE")

    def _replace(self, layer: str, name: str, df, one_row_per_key: bool, hashed_key: str = "",
                 wanted: int = table_format.DEFAULT, split_by: str | None = None, says: dict[str, str] | None = None) -> None:
        self.spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {self.cat}.{layer}")
        ident = f"{self.cat}.{layer}.{name}"
        writer = df.writeTo(ident).using("iceberg")
        for key, value in {**table_properties(self._in_format(ident, wanted)), ONE_ROW_PER_KEY: str(one_row_per_key).lower(),
                           HASHED_KEY: hashed_key, **(says or {})}.items():
            writer = writer.tableProperty(key, value)
        if split_by:
            writer = writer.partitionedBy(split_by)
        writer.createOrReplace()

    # What a model reads to build only the changed rows (D192) ------------------------------------
    def save_place(self, layer: str, name: str) -> dict[str, Any] | None:
        """The table's latest save that changed rows, and the place in its change list that belongs to it. None for a
        table without rows: a model then reads other rows (D128)."""
        ident = f"{self.cat}.{layer}.{name}"
        if not self._exists(ident) or not self._has_rows(ident):
            return None
        table = self._iceberg_table(ident)
        snap = table.currentSnapshot()
        while snap is not None and snap.operation() == "replace":
            snap = table.snapshot(snap.parentId()) if snap.parentId() is not None else None
        if snap is None:
            return None
        at = snap.summary().get(change_list.POSITION)
        return {"snapshot": snap.snapshotId(), "list": int(at) if at else None}

    def has_save(self, layer: str, name: str, snapshot_id: int) -> bool:
        return self._ancestors(f"{self.cat}.{layer}.{name}", snapshot_id)[1]

    def listed_keys(self, layer: str, name: str, after: int, upto: int) -> tuple[bool, Any]:
        """The keys a change list got after one of its saves, up to another: whether a row says that all rows may have
        changed, and the keys. No keys when the list does not have both saves in this order."""
        from pyspark.sql import functions as F

        ident = f"{self.cat}.{layer}.{name}"
        if after == upto or not self._exists(ident):
            return False, None
        table = self._iceberg_table(ident)
        snap = table.snapshot(upto)
        while snap is not None and snap.snapshotId() != after:
            snap = table.snapshot(snap.parentId()) if snap.parentId() is not None else None
        if snap is None:
            return False, None
        rows = self.spark.read.format("iceberg").option("start-snapshot-id", after).option("end-snapshot-id", upto) \
            .load(ident).select("key_hash", "change_type")
        everything = rows.where(F.col("change_type") == change_list.ALL).limit(1).count() > 0
        return everything, rows.where(F.col("key_hash").isNotNull()).select("key_hash").distinct()

    def model_place(self, layer: str, name: str) -> str | None:
        """What the model's last run saved with its rows (changed_rows.Place)."""
        ident = f"{self.cat}.{layer}.{name}"
        return (self._last_save(ident) or {}).get(change_list.READ_UP_TO) if self._exists(ident) else None

    def query_frame(self, sql: str, frames: dict[str, Any]) -> Any:
        """Spark SQL over named frames, as a DataFrame. Spark has looked up the names by then, so they can go."""
        for name, df in frames.items():
            df.createOrReplaceTempView(name)
        try:
            return self.spark.sql(sql)
        finally:
            for name in frames:
                self.spark.catalog.dropTempView(name)

    def rows_as_they_are(self, df) -> tuple[Any, int]:
        """The rows of `df` worked out once, as a DataFrame that does not look back at where they came from, and how many
        there are. `persist` alone does not do this for a frame that SQL reads by name: Spark lets the kept rows go when
        the name is dropped or given to another frame. A few rows become part of the plan, so Spark knows their size and
        does not shuffle the large table they are joined with."""
        kept = df.persist()
        try:
            n = kept.count()
            if n <= FEW_KEYS:
                return self.frame_from_arrow(kept.toArrow(), kept.schema), n
            return kept.localCheckpoint(), n
        finally:
            kept.unpersist()

    def save_model_place(self, layer: str, name: str, properties: dict[str, str]) -> None:
        """A save without rows, for a run that found nothing to write: the next run reads only what comes after."""
        save = self._iceberg_table(f"{self.cat}.{layer}.{name}").newAppend()
        for key, value in properties.items():
            save = save.set(key, value)
        save.commit()

    def table_columns(self, layer: str, name: str) -> list[str] | None:
        ident = f"{self.cat}.{layer}.{name}"
        return self.spark.table(ident).columns if self._exists(ident) else None

    # Models written with a MERGE (D191) ---------------------------------------------------------
    def with_hashes(self, df, key: list[str], business: list[str] | None = None):
        """`df` with `key_hash` and `record_hash` (of all its columns, or of `business`), the same values as
        prism/core/row_hash.py gives. Spark makes the text itself for the types in `_hash_text`. Values of any other
        type go through that module in a Python program."""
        from pyspark.sql import functions as F

        types = {f.name: f.dataType for f in df.schema.fields}

        def text(name: str, between: str):
            sql = _hash_text(name, types[name].simpleString(), between)
            if sql is None:
                sent, in_python = row_hash.in_python(types[name])
                value = F.udf(in_python, "string", useArrow=False)(F.col(name).cast(sent))
            else:
                value = F.expr(sql)
            return F.coalesce(value, F.lit(""))

        named = [F.concat(F.lit(f"{c}="), text(c, "T")) for c in sorted(business or types)]
        sha = [F.sha2(F.concat_ws(row_hash.SEPARATOR, *parts), 256) for parts in ([text(k, " ") for k in key], named)]
        return df.select("*", sha[0].alias("key_hash"), sha[1].alias("record_hash"))

    @contextmanager
    def staged(self, df, name: str) -> Iterator[Any]:
        """A model's result, worked out once and kept in a work table until the block ends. The checks and the write
        then read only the columns they need, and the result does not have to fit in memory. A table left by a run
        that was killed is dropped first: a model has one run at a time."""
        self.spark.sql(f"CREATE NAMESPACE IF NOT EXISTS {self.cat}.work")
        for left in self.spark.sql(f"SHOW TABLES IN {self.cat}.work LIKE '{name}__result__*'").collect():
            self.spark.sql(f"DROP TABLE IF EXISTS {self.cat}.work.{left['tableName']} PURGE")
        ident = f"{self.cat}.work.{name}__result__{uuid.uuid4().hex[:8]}"
        try:
            df.writeTo(ident).using("iceberg").create()
            yield self.spark.table(ident)
        finally:
            self.spark.sql(f"DROP TABLE IF EXISTS {ident} PURGE")

    def write_model(self, layer: str, name: str, rows, key: list[str], now: datetime, *, pattern: str = "merge",
                    detect: bool = True, delete_missing: bool = False, rebuild: Any = None, ops: Any = None,
                    wanted: int = table_format.DEFAULT, keep: model_history.Keep | None = None,
                    says: dict[str, str] | None = None, with_numbers: Callable[[Any], Any] = lambda old: old
                    ) -> tuple[dict[str, int], int, model_history.Counts | None]:
        """Write a model's rows (from `with_hashes` and `staged`) and return the counts and the rows in the table.
        merge: one MERGE with only the new, changed and gone rows; append: the rows are added. The table is written
        again as a whole only when its columns are not the same any more, or it has more than one row for a key.

        With `rebuild` (changed_rows.Rebuild) the save also carries the place in the inputs. When it built only the
        touched rows, they are compared with the old rows of the touched keys (`rebuild.old`), and only those can go.
        With `keep` the old versions of the rows stay in the table (D214). `says` is what the table says about its keys, and
        `with_numbers` gives the rows that the run does not build their surrogate key (D216)."""
        from pyspark.sql import functions as F

        ident = f"{self.cat}.{layer}.{name}"
        stamp = F.lit(now.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f")).cast("timestamp")
        for column, t in _types(rows).items():  # after the hashes, whose text says whether a time has a zone
            if t == "timestamp_ntz":
                rows = rows.withColumn(column, F.col(column).cast("timestamp"))
        new = rows.withColumn("created_ts", stamp).withColumn("updated_ts", stamp)
        self._in_format(ident, wanted)
        if keep is not None:
            counts, versions = spark_versions.Write(self, layer, name, new, key, keep, wanted).run(delete_missing, rebuild, ops)
            return counts, versions.latest, versions
        old = self.spark.table(ident) if self._exists(ident) else None
        if old is not None and "key_hash" not in old.columns:
            old = None
        same_columns = old is not None and _types(old) == _types(new) and all(
            (self._property(ident, k) or "") == v for k, v in (says or {}).items())
        if old is not None and "record_hash" not in old.columns:  # written before the model had a load block
            old = self._with_record_hash(old, new, key)
        old = with_numbers(old) if old is not None and not same_columns else old
        total = rows.count()
        if pattern == "append":
            if same_columns:
                if self._property(ident, ONE_ROW_PER_KEY) != "false":
                    self._set_property(ident, ONE_ROW_PER_KEY, "false")
                new.writeTo(ident).append()
            else:
                parts = [new] if old is None else [self._fit_rows(old, new), new]
                self._replace(layer, name, _union(parts), one_row_per_key=False, wanted=wanted, says=says)
            return {"inserted": total, "updated": 0, "unchanged": 0, "deleted": 0}, self.spark.table(ident).count(), None

        def carry(rows_after: int, n: int = 0, listed: Callable[[], Any] = lambda: None) -> dict[str, str]:
            """What the save carries; the change list is written here, just before that save (D196)."""
            return {} if rebuild is None else {
                change_list.READ_UP_TO: rebuild.place(rows_after),
                **self._list_model_changes(layer, name, rebuild.load, n, same_columns, listed)}

        if old is None:
            with self._carrying(carry(total)):
                self._replace(layer, name, new, one_row_per_key=True, hashed_key=",".join(key), wanted=wanted, says=says)
            return {"inserted": total, "updated": 0, "unchanged": 0, "deleted": 0}, total, None
        few = rebuild is not None and not rebuild.all_rows

        whole = not same_columns or not self._one_row_per_key(ident)
        if whole:
            old = _one_row(old, F.col("updated_ts").desc())
        # Only the hashes are compared, not the whole rows
        found = (rebuild.old if few else old).select("key_hash", F.col("record_hash").alias("__prism_old"),
                                                     F.lit(True).alias("__prism_there"))
        same = F.col("__prism_old").eqNullSafe(F.col("__prism_new")) if detect else F.lit(False)
        alike = F.col("__prism_old").eqNullSafe(F.col("__prism_new"))  # such a row was not wrong (D192)
        op = F.when(F.col("__prism_new").isNull(), "D").when(F.col("__prism_there").isNull(), "I") \
            .when(same, "S").otherwise("U")
        touched = rows.select("key_hash", F.col("record_hash").alias("__prism_new")) \
            .join(found, "key_hash", "full" if delete_missing else "left") \
            .select("key_hash", op.alias(OP), alike.alias(ALIKE)).where(f"{OP} <> 'S'").persist()
        changes = None
        try:
            counted = {r[OP]: r["count"] for r in touched.groupBy(OP).count().collect()}
            inserted, updated, deleted = (counted.get(x, 0) for x in "IUD")
            n = inserted + updated + deleted
            after = (rebuild.before.rows if few else old.count()) + inserted - deleted
            compare = rebuild is not None and same_columns  # with other columns, no row is as it was
            if n and (compare or not whole):
                changes = self._changed_rows(old, new, touched, n)
                changes = changes.persist() if n <= FEW_KEYS else changes
            if compare:
                differ = changes if detect or not n else self._changed_rows(old, new, touched.where(f"NOT {ALIKE}"), n)
                rebuild.compared(differ.select(*key) if n else None, ops)

            def listed():
                return touched.select("key_hash", F.col(OP).alias("change_type"))

            if whole:
                log(f"The columns or keys of {ident} are not as before, so the whole table is written again")
                with self._carrying(carry(after, n, listed)):
                    self._replace(layer, name, self._all_rows(old, new, touched), one_row_per_key=True,
                                  hashed_key=",".join(key) if delete_missing else "", wanted=wanted, says=says)
            elif n:
                with self._carrying(carry(after, n, listed)):
                    self._merge_model(ident, name, changes, key, n)
            else:
                log(f"No row of {ident} changed, so nothing is written")
                has_list = change_list.same_place(self._last_save(ident))
                if rebuild is not None and (rebuild.moved(after) or not has_list):
                    self.save_model_place(layer, name, carry(after))
            return ({"inserted": inserted, "updated": updated, "unchanged": total - inserted - updated,
                     "deleted": deleted}, after, None)
        finally:
            touched.unpersist()
            if changes is not None:
                changes.unpersist()

    def one_of_each_key(self, rows, total: int):
        """The model's rows with one row for each key (the lowest record hash, as on the local engine), and how many
        there are. A run whose key test passed has only that already, except for keys that differ in '' and blank."""
        from pyspark.sql import functions as F

        keys = rows.select("key_hash").distinct().count()
        if keys == total:
            return rows
        log(row_hash.repeated_keys(total - keys), "warn")
        return _one_row(rows, F.col("record_hash"))

    def _changed_rows(self, old, new, touched, n: int):
        """The new and changed rows, and the old rows that are gone, each with what happens to it."""
        from pyspark.sql import functions as F

        ops = F.broadcast(touched) if n <= FEW_KEYS else touched
        return new.join(ops.where(f"{OP} <> 'D'"), "key_hash").select(*new.columns, OP).unionByName(
            old.join(ops.where(f"{OP} = 'D'"), "key_hash").select(*new.columns, OP))

    def _all_rows(self, old, new, touched):
        """The whole table after the load. A row that did not change keeps its times, a changed one its first time."""
        from pyspark.sql import functions as F

        first, last = F.col("__prism_created"), F.col("__prism_updated")
        times = old.select("key_hash", F.col("created_ts").alias("__prism_created"),
                           F.col("updated_ts").alias("__prism_updated"))
        out = new.join(times, "key_hash", "left").join(touched, "key_hash", "left") \
            .withColumn("created_ts", F.coalesce(first, "created_ts")) \
            .withColumn("updated_ts", F.when(F.col(OP).isNull(), last).otherwise(F.col("updated_ts")))
        gone = touched.where(f"{OP} = 'D'").select("key_hash")
        stay = old.join(new.select("key_hash").unionByName(gone), "key_hash", "left_anti")
        return _union([out.select(*new.columns), self._fit_rows(stay, new)])

    def _merge_model(self, ident: str, name: str, changes, key: list[str], n: int) -> None:
        """One MERGE with the changed rows. Its condition also names the changed keys, or at least their lowest and
        highest value, so Spark reads only the files that can have them."""
        view = f"prism_model_{name}"
        columns = [c for c in changes.columns if c != OP]
        on = ["t.key_hash = s.key_hash"]
        if n <= MERGE_KEYS:
            hashes = sorted(r[0] for r in changes.select("key_hash").collect())
            lists = [hashes[i:i + KEYS_IN_A_LIST] for i in range(0, n, KEYS_IN_A_LIST)]
            on.append("(" + " OR ".join(f"t.key_hash IN ({', '.join(repr(h) for h in some)})" for some in lists) + ")")
        if self._hashes_are_of(ident, key):
            on += self._key_ranges(changes, key)
        log(f"MERGE of {n} rows into {ident}" + (", with their keys in its condition" if n <= MERGE_KEYS else ""))
        sets = ", ".join(f"t.{_q(c)} = s.{_q(c)}" for c in columns if c not in ("key_hash", "created_ts"))
        changes.createOrReplaceTempView(view)
        try:
            self.spark.sql(f"""
                MERGE INTO {ident} t USING {view} s ON {' AND '.join(on)}
                WHEN MATCHED AND s.{OP} = 'D' THEN DELETE
                WHEN MATCHED THEN UPDATE SET {sets}
                WHEN NOT MATCHED AND s.{OP} <> 'D' THEN INSERT ({', '.join(_q(c) for c in columns)})
                    VALUES ({', '.join('s.' + _q(c) for c in columns)})
            """)
        finally:
            self.spark.catalog.dropTempView(view)
        log(f"Saved {ident} (snapshot {self._current_snapshot(ident)})")

    def _key_ranges(self, changes, key: list[str]) -> list[str]:
        """The lowest and highest changed value of each key column that is a number, a date or a time. A column with
        a blank value is left out: a range never matches a blank. Only for a table whose hashes were all made of
        these columns: then an old row that the MERGE must find has the same values."""
        from pyspark.sql import functions as F

        types = {k: t for k, t in _types(changes).items() if k in key
                 and (t in ("tinyint", "smallint", "int", "bigint", "date", "timestamp") or t.startswith("decimal"))}
        if not types:
            return []
        ask = [f(k).cast("string").alias(f"{k}_{i}") for k in types for i, f in enumerate((F.min, F.max))]
        found = changes.agg(F.count(F.lit(1)).alias("_n"), *[F.count(k).alias(f"{k}_n") for k in types],
                            *ask).collect()[0]
        return [f"t.{_q(k)} BETWEEN CAST('{found[k + '_0']}' AS {t}) AND CAST('{found[k + '_1']}' AS {t})"
                for k, t in types.items() if found[f"{k}_n"] == found["_n"]]

    def _with_record_hash(self, old, new, key: list[str]):
        """Rows written before models had a record hash. A column they do not have counts as blank."""
        from pyspark.sql import functions as F

        business = [c for c in new.columns if c not in row_hash.MODEL_COLUMNS]
        df = old.withColumnRenamed("key_hash", "__prism_key").withColumns(
            {c: F.lit(None).cast("string") for c in business if c not in old.columns})
        return self.with_hashes(df, [k for k in key if k in df.columns], business) \
            .select(*[F.col("__prism_key").alias(c) if c == "key_hash" else c for c in old.columns], "record_hash")

    def _fit_rows(self, old, new, remedy: str = "Give the column a new name, or turn on delete_missing to remove these rows",
                  exact: bool = False):
        """Old rows with the columns the model has now: a new column is blank, one that is gone is dropped. Refused
        when a value does not fit the new type of its column. `exact`: also when the value would be rounded or cut."""
        from pyspark.errors import AnalysisException
        from pyspark.sql import functions as F

        have, columns = _types(old), []
        for c, t in _types(new).items():
            value = F.col(c)
            if c not in have:
                value = F.lit(None).cast(t)
            elif have[c] != t:
                filled = old.where(value.isNotNull())
                try:
                    fits = value.try_cast(t).isNotNull()
                    if exact:
                        fits &= value.try_cast(t).try_cast(_wide(have[c], t)).eqNullSafe(value.try_cast(_wide(have[c], t)))
                    lost = filled.where(~fits).count()
                    value = value.try_cast(t)
                except AnalysisException:  # Spark has no such cast at all
                    lost, value = filled.count(), F.lit(None).cast(t)
                if lost:
                    raise RowsDoNotFit(
                        f"Column {c} is now {t}, but was {have[c]}. {lost} rows that stay in the table have a value "
                        f"that does not fit. Nothing is written. {remedy}")
            columns.append(value.alias(c))
        return old.select(*columns)

    def _property(self, ident: str, name: str) -> str | None:
        return self._iceberg_table(ident).properties().get(name)

    def _set_property(self, ident: str, name: str, value: str) -> None:
        self.spark.sql(f"ALTER TABLE {ident} SET TBLPROPERTIES ('{name}'='{value}')")

    def _one_row_per_key(self, ident: str) -> bool:
        """Whether a MERGE finds one row for each key. Asked of the rows once, then kept on the table."""
        if self._property(ident, ONE_ROW_PER_KEY) == "true":
            return True
        from pyspark.sql import functions as F

        total, keys = self.spark.table(ident).agg(F.count(F.lit(1)), F.countDistinct("key_hash")).collect()[0]
        if total == keys:
            self._set_property(ident, ONE_ROW_PER_KEY, "true")
        return total == keys

    def _hashes_are_of(self, ident: str, key: list[str]) -> bool:
        """Whether every key hash in the table was made of these columns. It is not when the model had another key
        before. Asked of the rows once for each key, then kept on the table."""
        columns, seen = ",".join(key), self._property(ident, HASHED_KEY)
        if seen in (columns, f"not {columns}"):
            return seen == columns
        old = self.spark.table(ident).select("key_hash", *key).withColumnRenamed("key_hash", "__prism_key")
        ok = self.with_hashes(old, key, key).where("NOT (__prism_key <=> key_hash)").limit(1).count() == 0
        self._set_property(ident, HASHED_KEY, columns if ok else f"not {columns}")
        return ok

    # Reading -----------------------------------------------------------------------------------
    def read_table(self, spec: ObjectSpec, layer: str, limit: int | None = None) -> list[dict[str, Any]]:
        df = self.spark.table(self.table(spec, layer))
        if layer == "staging":
            df = df.drop(ROW_NUMBER)
        if limit is not None:
            df = df.limit(limit)
        return self._rows_of(df)

    @staticmethod
    def _rows_of(df) -> list[dict[str, Any]]:
        if hasattr(df, "toArrow"):  # Spark 4: through Arrow, timestamps come back in the session zone (UTC)
            return [{k: _aware(v) for k, v in r.items()} for r in df.toArrow().to_pylist()]
        return [{k: _local_to_utc(v) for k, v in r.asDict().items()} for r in df.collect()]  # Spark 3.5 (Glue)

    def count(self, spec: ObjectSpec, layer: str) -> int:
        return self.spark.table(self.table(spec, layer)).count()

    def count_current(self, spec: ObjectSpec, layer: str = "datalake") -> int:
        """Current versions only (SCD2 latest rows); a table without the flag counts every row."""
        df = self.spark.table(self.table(spec, layer))
        return df.where(self._is_current_col()).count() if self._cur in df.columns else df.count()

    def rename_tables(self, old_table: str, new_table: str) -> list[str]:
        """The local Hadoop catalog cannot rename tables; a catalog that can (Glue, REST) renames all three."""
        renamed = []
        names = [(layer, old_table, new_table) for layer in LAYERS]
        names.append(("datalake", change_list.table_name(old_table), change_list.table_name(new_table)))
        for layer, a, b in names:
            old, new = f"{self.cat}.{layer}.{a}", f"{self.cat}.{layer}.{b}"
            if self._exists(old):
                try:
                    self.spark.sql(f"ALTER TABLE {old} RENAME TO {new}")
                    if a == old_table:
                        renamed.append(layer)
                except Exception:  # noqa: BLE001 - HadoopCatalog: rename not supported
                    continue
        return renamed


# Reading Spark tables without a JVM (the UI's Data tab) -------------------------------------------

_DRIVE_URI_PATH = re.compile(r"^/+([A-Za-z]:[/\\])")


def local_file_path(path: str) -> str:
    """Spark on Windows writes Iceberg locations as file:/C:/...; the path part is then /C:/..., which Windows
    cannot open (WinError 123). Drop the slashes before a drive letter; other paths are unchanged."""
    return _DRIVE_URI_PATH.sub(r"\1", path)


class LocalFileIO(PyArrowFileIO):
    """PyArrow file IO that also opens Spark's Windows file URIs (file:/C:/... and file:///C:/...)."""

    @staticmethod
    def parse_location(location: str, properties=None) -> tuple[str, str, str]:
        scheme, netloc, path = PyArrowFileIO.parse_location(location, properties or {})
        if scheme == "file":
            path = local_file_path(path)
        return scheme, netloc, path


def file_io_properties() -> dict[str, str]:
    """PyIceberg properties that load LocalFileIO."""
    return {"py-io-impl": f"{LocalFileIO.__module__}.LocalFileIO"}


def static_table(settings: Settings, layer: str, name: str):
    """A Spark warehouse table read through PyIceberg, without a Spark session or Java; None when Spark has not
    written it. The Hadoop catalog keeps the current metadata version in version-hint.text."""
    from pyiceberg.table import StaticTable

    meta = spark_warehouse(settings) / layer / name / "metadata"
    hint = meta / "version-hint.text"
    if not hint.exists():
        return None
    path = meta / f"v{hint.read_text(encoding='utf-8').strip()}.metadata.json"
    if not path.exists():
        return None
    return StaticTable.from_metadata(str(path), properties=file_io_properties())


def read_static(settings: Settings, layer: str, name: str) -> pa.Table | None:
    """Every row of a Spark warehouse table as Arrow, without Java (D164); None when Spark has not written it."""
    tbl = static_table(settings, layer, name)
    if tbl is None or tbl.current_snapshot() is None:
        return None
    data = standard_columns.arrange(settings, layer, tbl.scan().to_arrow())
    return data.drop_columns([ROW_NUMBER]) if ROW_NUMBER in data.column_names else data


def drop_spark_tables(settings: Settings, table_name: str) -> list[str]:
    """Drop the object's Spark tables (D72). With a Spark session running in this process the catalog drops them
    (so Spark forgets its cached metadata); otherwise the Hadoop catalog's table folders are removed, no JVM."""
    import shutil

    dropped = []
    for layer, name in [*((x, table_name) for x in LAYERS), ("datalake", change_list.table_name(table_name))]:
        folder = spark_warehouse(settings) / layer / name
        if _session is not None:
            try:
                import hashlib

                wanted = session_conf(settings)[f"spark.sql.catalog.{CATALOG}.warehouse"]
                cat = CATALOG if _session.conf.get(f"spark.sql.catalog.{CATALOG}.warehouse", None) == wanted else \
                    f"{CATALOG}_{hashlib.sha1(wanted.encode('utf-8')).hexdigest()[:10]}"
                _session.sql(f"DROP TABLE IF EXISTS {cat}.{layer}.{name} PURGE")
            except Exception as exc:  # noqa: BLE001 - fall back to removing the folder
                log(f"Spark: DROP TABLE {layer}.{name} failed ({exc}); removing its folder", "warn")
        if folder.exists():
            shutil.rmtree(folder, ignore_errors=True)
        if not folder.exists() and name == table_name:
            dropped.append(layer)
    return dropped


def read_spark_table(settings: Settings, spec: ObjectSpec, layer: str, limit: int | None = None
                     ) -> tuple[list[str], list[dict[str, Any]], int] | None:
    """Columns, rows and total of a table the Spark engine wrote, read with PyIceberg from the Hadoop catalog's
    metadata files. None when Spark has not written it yet."""
    return read_spark_layer(settings, layer, spec.table_name, limit, of_object=True)


def count_spark_layer(settings: Settings, layer: str, name: str) -> int:
    """Rows of a table the Spark engine wrote; 0 when it has not written the table yet."""
    tbl = static_table(settings, layer, name)
    return 0 if tbl is None else count_rows(settings, tbl)


def count_rows(settings: Settings, tbl) -> int:
    """Rows of an Iceberg table, read with PyIceberg. The number in the last save also has the rows a MERGE replaced
    or removed. So files with such rows are read, one narrow column of them; the others give their number."""
    columns = tbl.schema().column_names
    col = next((c for c in (settings.col("batch_id"), "updated_ts") if c in columns), "*")
    return tbl.scan(selected_fields=(col,)).count()


def read_spark_layer(settings: Settings, layer: str, name: str, limit: int | None = None, of_object: bool = False
                     ) -> tuple[list[str], list[dict[str, Any]], int] | None:
    from pyiceberg.table import StaticTable

    meta = spark_warehouse(settings) / layer / name / "metadata"
    hint = meta / "version-hint.text"
    if not hint.exists():
        return None
    path = meta / f"v{hint.read_text(encoding='utf-8').strip()}.metadata.json"
    tbl = StaticTable.from_metadata(str(path), properties=file_io_properties())
    data = standard_columns.arrange(settings, layer, tbl.scan().to_arrow(), of_object)
    if model_history.keeps(tbl.properties):
        data = model_history.latest(settings, data, tbl.properties)
    if ROW_NUMBER in data.column_names:
        data = data.drop_columns([ROW_NUMBER])
    total = data.num_rows
    if limit is not None:
        data = data.slice(0, limit)
    return data.column_names, data.to_pylist(), total
