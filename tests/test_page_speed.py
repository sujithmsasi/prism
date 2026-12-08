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
