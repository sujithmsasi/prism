"""Pages that list objects read only what they show: the sidebar opens no tables, the source system page reads
one system's objects, row counts are reused until a table changes, and models are read once."""

from pyiceberg.table import DataScan

from data.synthetic.generate import HEADER, file_name, generate_batch, write_csv
from prism.connectors.file_csv import land_file
from prism.core import catalog, modelling, navigation, system_renames

D, O = "finance_accounting", "adyen_settlement_detail"


def _ran(settings):
    spec = catalog.load_object(settings, D, O)
    assert catalog.run_object(settings, spec, sample="clean")[0]["status"] == "succeeded"
    return spec


def test_sidebar_opens_no_tables(settings, monkeypatch):
    _ran(settings)

    def no_engine(*_a, **_k):
        raise AssertionError("the sidebar must not open an engine session")

    monkeypatch.setattr(catalog, "engine_session", no_engine)
    systems = {s["name"]: s for s in navigation.sidebar(settings, D)["systems"]}
    assert systems["adyen"]["health"] == "healthy" and systems["adyen"]["object_count"] >= 1


def test_system_page_summarises_only_its_own_objects(settings, monkeypatch):
    _ran(settings)
    seen = []
    real = catalog.object_summary

    def spy(settings_, spec, *a, **k):
        seen.append(spec.source.system)
        return real(settings_, spec, *a, **k)

    monkeypatch.setattr(catalog, "object_summary", spy)
    page = navigation.source_system_page(settings, D, "adyen")
    assert set(seen) == {"adyen"}
    assert [o["object"] for o in page["objects"]] == [O]
    assert page["objects"][0]["datalake_rows"] > 0 and page["runs"]


def test_row_counts_are_reused_until_the_table_changes(settings, monkeypatch, tmp_path):
    spec = _ran(settings)
    scans = []
    real = DataScan.to_arrow

    def counting(self):
        scans.append(1)
        return real(self)

    monkeypatch.setattr(DataScan, "to_arrow", counting)
    first = navigation.source_system_page(settings, D, "adyen")["objects"][0]["datalake_rows"]
    n = len(scans)
    assert n > 0
    assert navigation.source_system_page(settings, D, "adyen")["objects"][0]["datalake_rows"] == first
    assert len(scans) == n  # nothing changed: no scan

    land_file(settings, spec, write_csv(tmp_path / "in" / file_name(104), generate_batch(104, 10, 7), HEADER))
    assert catalog.run_object(settings, spec)[-1]["status"] == "succeeded"  # a commit: the count is read again
    scans.clear()
    again = navigation.source_system_page(settings, D, "adyen")["objects"][0]["datalake_rows"]
    assert scans and again == first + 10


def test_delete_check_reads_each_model_once(settings, monkeypatch):
    calls = []
    real = modelling.load_model

    def spy(*a, **k):
        calls.append(a[2])
        return real(*a, **k)

    monkeypatch.setattr(modelling, "load_model", spy)
    system_renames.delete_system_check(settings, D, "aps")
    assert len(calls) == len(set(calls)) == len(modelling.model_names(settings, D))


# D125: pages after sign-in reuse parsed specs and drafts, read counts without the run lock, and the engines list
# does not start Java each time.

def test_unchanged_specs_are_parsed_once_and_callers_get_their_own_copy(tmp_path, monkeypatch):
    from prism.core import spec_io

    src = next(p for p in sorted((spec_io.Path("specs") / D).glob("*.yaml")) if not p.name.startswith("_"))
    path = tmp_path / src.name
    path.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
    parses = []
    real = spec_io._load_yaml
    monkeypatch.setattr(spec_io, "_load_yaml", lambda text: parses.append(1) or real(text))

    first = spec_io.load_object_spec(path)
    first.description = "changed by a caller"
    second = spec_io.load_object_spec(path)
    assert len(parses) == 1
    assert second.description != "changed by a caller"  # the cache keeps the file's content

    path.write_text(path.read_text(encoding="utf-8").replace(f"object: {second.object}", "object: renamed_obj"),
                    encoding="utf-8")
    assert spec_io.load_object_spec(path).object == "renamed_obj" and len(parses) == 2


def test_drafts_are_read_again_only_when_their_file_changes(settings, monkeypatch):
    from prism.core import lifecycle

    spec = catalog.load_object(settings, D, O)
    draft = catalog.start_draft(settings, D, O)
    reads = []
    real = lifecycle.Path.read_text

    def counting(self, *a, **k):
        if self.parent.name == "drafts":
            reads.append(self.name)
        return real(self, *a, **k)

    monkeypatch.setattr(lifecycle.Path, "read_text", counting)
    lifecycle.list_drafts(settings, D)
    reads.clear()
    listed = lifecycle.list_drafts(settings, D, open_only=True)
    assert reads == [] and [d["id"] for d in listed] == [draft["id"]]
    listed[0]["status"] = "changed by a caller"
    assert lifecycle.list_drafts(settings, D, open_only=True)[0]["status"] == "draft"

    data = spec.model_dump(mode="json")
    data["description"] = "a saved edit"
    catalog.save_draft(settings, draft["id"], data)
    assert lifecycle.list_drafts(settings, D, open_only=True)[0]["spec"]["description"] == "a saved edit"

    lifecycle.discard_draft(settings, draft["id"])
    assert lifecycle.list_drafts(settings, D, open_only=True) == []


def test_page_counts_do_not_wait_for_a_run(settings):
    import threading

    _ran(settings)
    holding, release = threading.Event(), threading.Event()

    def run_in_progress():
        with catalog._run_lock:
            holding.set()
            release.wait(10)

    t = threading.Thread(target=run_in_progress)
    t.start()
    holding.wait(5)
    done = {}
    reader = threading.Thread(target=lambda: done.setdefault("page", navigation.source_system_page(settings, D, "adyen")))
    reader.start()
    reader.join(5)
    release.set()
    t.join()
    assert "page" in done, "the system page waited for the run lock"
    assert done["page"]["objects"][0]["datalake_rows"] > 0


def test_page_counts_create_no_tables(settings):
    from prism.engine.local_iceberg import LocalIcebergEngine

    spec = _ran(settings)
    eng = LocalIcebergEngine(settings)
    eng.catalog.drop_table(f"base.{spec.table_name}")
    eng.close()
    obj = navigation.source_system_page(settings, D, "adyen")["objects"][0]
    assert obj["base_rows"] == 0 and obj["datalake_rows"] > 0
    eng = LocalIcebergEngine(settings)
    assert not eng.catalog.table_exists(f"base.{spec.table_name}")
    eng.close()


def test_health_opens_no_engine(settings, monkeypatch):
    def no_engine(*_a, **_k):
        raise AssertionError("health must not open an engine session")

    monkeypatch.setattr(catalog, "engine_session", no_engine)
    assert catalog.health(settings) == {"status": "ok", "engine": "local_iceberg"}


def test_java_version_is_asked_once_per_binary(tmp_path, monkeypatch):
    from prism.engine import spark_iceberg

    java = tmp_path / "java"
    java.write_text("fake", encoding="utf-8")
    calls = []

    class Out:
        stdout, returncode = "", 0
        stderr = 'openjdk version "17.0.9" 2023-10-17'

    monkeypatch.setattr(spark_iceberg.subprocess, "run", lambda *a, **k: calls.append(a) or Out())
    assert spark_iceberg.java_major(str(java)) == 17
    assert spark_iceberg.java_major(str(java)) == 17
    assert len(calls) == 1
    java.write_text("a newer JDK in the same folder", encoding="utf-8")
    assert spark_iceberg.java_major(str(java)) == 17 and len(calls) == 2


def test_warm_up_loads_the_engine_in_the_background():
    import sys

    catalog.warm_up().join(30)
    assert "prism.engine.local_iceberg" in sys.modules
