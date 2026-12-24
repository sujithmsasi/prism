"""SCD2 history in base on the local engine, and engine errors as failed runs instead of crashes."""

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient

from data.synthetic import sample_db
from prism.core.config import DEFAULT_SCD2_OPEN_END
from tests.conftest import payment_term_spec
from prism.api.app import create_app
from prism.core import catalog, jdbc_source
from prism.engine.local_iceberg import LocalIcebergEngine

OPEN_END = datetime.fromisoformat(DEFAULT_SCD2_OPEN_END)
DOMAIN = "finance_accounting"
T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.setenv("PRISM_APS_URL", "")


def scd2(spec):
    return spec.model_copy(update={"base": spec.base.model_copy(update={"history": "scd2"})})


def rows(spec, settings, values: dict[int, str], batch="b1"):
    c = settings.col
    out = []
    for key, status in values.items():
        r = {col.name: None for col in spec.columns}
        r.update(payment_term_id=key, term_code=f"T{key}", days_due=30, updated_at=T0)
        r["term_code"] = status
        r.update({c("batch_id"): batch, c("load_timestamp"): T0, c("record_hash"): f"{key}-{status}",
                  c("op_type"): "I", c("schema_version"): 1, c("source_file"): "f.csv"})
        out.append(r)
    return out


def test_scd2_merge_keeps_history_and_is_idempotent(settings):
    spec = scd2(payment_term_spec())
    engine = LocalIcebergEngine(settings)
    try:
        first = engine.merge_base(spec, rows(spec, settings, {1: "A", 2: "B"}), T0)
        assert (first.inserted, first.updated, first.skipped) == (2, 0, 0)
        same = engine.merge_base(spec, rows(spec, settings, {1: "A", 2: "B"}), T0 + timedelta(days=1))
        assert (same.inserted, same.updated, same.skipped) == (0, 0, 2)

        t2 = T0 + timedelta(days=2)
        changed = engine.merge_base(spec, rows(spec, settings, {1: "A2", 2: "B", 3: "C"}), t2)
        assert (changed.inserted, changed.updated, changed.skipped) == (1, 1, 1)
        base = engine.read_table(spec, "base")
        assert len(base) == 4
        key1 = sorted((r for r in base if r["payment_term_id"] == 1), key=lambda r: r["record_effective_date"])
        assert [(r["term_code"], r["latest_row_indicator"]) for r in key1] == [("A", "N"), ("A2", "Y")]
        assert key1[0]["record_effective_date"] == T0 and key1[0]["record_expiration_date"] == t2
        assert key1[1]["record_effective_date"] == t2 and key1[1]["record_expiration_date"] == OPEN_END
        # Reprocessing the changed batch adds nothing
        again = engine.merge_base(spec, rows(spec, settings, {1: "A2", 2: "B", 3: "C"}), t2 + timedelta(hours=1))
        assert (again.inserted, again.updated) == (0, 0) and len(engine.read_table(spec, "base")) == 4
    finally:
        engine.close()


def test_switching_an_scd1_object_to_scd2_keeps_its_rows(settings):
    spec1 = payment_term_spec()
    engine = LocalIcebergEngine(settings)
    try:
        engine.merge_base(spec1, rows(spec1, settings, {1: "A"}), T0)
        spec2 = scd2(spec1)
        result = engine.merge_base(spec2, rows(spec2, settings, {1: "A2"}), T0 + timedelta(days=1))
        assert (result.inserted, result.updated) == (0, 1)
        base = engine.read_table(spec2, "base")
        assert sorted((r["term_code"], r["latest_row_indicator"]) for r in base) == [("A", "N"), ("A2", "Y")]
    finally:
        engine.close()


def test_jdbc_scd2_run_then_changes_then_reprocess(settings):
    jdbc_source.use_sample(settings, DOMAIN, "aps")
    spec = scd2(catalog.load_object(settings, DOMAIN, "onetimetransaction"))
    first = catalog.run_object(settings, spec, sample="extract")[0]
    assert first["status"] == "succeeded", first["message"]
    assert first["rows"]["base_inserted"] == 40 and first["rows"]["base_total"] == 40

    sample_db.apply_changes(settings.root / jdbc_source.SAMPLE_DIR, seed=3)
    changes = catalog.run_object(settings, spec)[0]
    assert changes["status"] == "succeeded", changes["message"]
    assert changes["rows"]["base_inserted"] == 2 and changes["rows"]["base_updated"] == 2
    assert changes["rows"]["base_total"] == 41  # latest rows: the key removed at the source is closed in base too (D214)
    assert changes["rows"]["datalake_deleted"] == 1  # the full extract closes it in the datalake
    assert next(c for c in changes["checks"] if c["name"] == "key_unique")["status"] == "pass"
    assert catalog.preview(settings, spec, "base")["total"] == 44  # plus two closed versions

    redo = catalog.run_object(settings, spec, sample="extract_full", force=True)[0]
    assert redo["status"] == "succeeded", redo["message"]
    assert redo["rows"]["base_inserted"] == 0 and redo["rows"]["base_updated"] == 0
    assert catalog.preview(settings, spec, "base")["total"] == 44


def test_engine_error_is_a_failed_run_not_a_crash(settings, monkeypatch):
    def boom(self, spec, rows, now):
        raise NotImplementedError("history xyz is not supported by the local engine")

    monkeypatch.setattr(LocalIcebergEngine, "merge_base", boom)
    client = TestClient(create_app(settings, web_dist=settings.root / "no-dist"))
    r = client.post(f"/api/objects/{DOMAIN}/adyen_settlement_detail/runs", json={"sample": "clean"})
    assert r.status_code == 200
    run = r.json()["results"][0]
    assert run["status"] == "failed" and run["message"].startswith("load not supported yet: history xyz")
    assert catalog.runs_for(settings, catalog.load_object(settings, DOMAIN, "adyen_settlement_detail"))[0]["status"] == "failed"


def test_every_seeded_object_uses_a_supported_load_pattern(settings):
    """No committed spec can reach an unimplemented history or an unknown connector at Run now."""
    for d in catalog.list_domains(settings):
        for name in d["objects"]:
            spec = catalog.load_object(settings, d["domain"], name)
            assert spec.base.history in ("scd1", "scd2")
            assert spec.source.connector in catalog.RUNNABLE_CONNECTORS or spec.source.connector == "cdc"
