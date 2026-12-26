"""Deleting an object and its leftovers, and pages that survive broken local state (D72)."""

import os

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog
from prism.core.ledger import Ledger
from prism.core.lifecycle import LifecycleError
from prism.core.run_control import RunControl
from tests.test_rerun_rename import _onboard_payouts

D, NEW = "finance_accounting", "adyen_payout_summary"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"), raise_server_exceptions=False)


def test_delete_removes_spec_tables_records_and_state_so_it_can_be_onboarded_again(settings, tmp_path, client):
    sample, _ = _onboard_payouts(settings, tmp_path)
    spec = catalog.load_object(settings, D, NEW)
    first = catalog.run_object(settings, spec, sample=f"upload:{sample['id']}")[0]
    assert first["status"] == "succeeded"
    rc = RunControl(settings.warehouse)
    oid = rc.object_id(spec)
    rc.set_load_state(oid, "staging_to_datalake", "spark_iceberg", last_snapshot_id=123)
    spark_dir = settings.warehouse / "spark" / "datalake" / spec.table_name / "metadata"
    spark_dir.mkdir(parents=True)  # a table the Spark engine wrote
    (spark_dir / "version-hint.text").write_text("1", encoding="utf-8")
    assert catalog.object_detail(settings, D, NEW)["delete"]["allowed"] is True

    r = client.delete(f"/api/objects/{D}/{NEW}")
    assert r.status_code == 200, r.text
    out = r.json()
    assert set(out["tables_dropped"]["local"]) == {"staging", "datalake"}  # no base table without base.enabled
    assert "datalake" in out["tables_dropped"]["spark"] and not spark_dir.exists()
    with pytest.raises(catalog.NotFound):
        catalog.load_object(settings, D, NEW)
    assert NEW not in {o["object"] for o in catalog.object_summaries(settings, D)}
    assert rc.load_state(oid, "staging_to_datalake", "spark_iceberg") is None
    assert not [k for k in Ledger(settings.warehouse)._loaded() if spec.table_name in k]
    assert client.get(f"/api/domains/{D}/page").status_code == 200

    # Onboarded again under the same name: loads like new, not "already loaded"
    sample2, _ = _onboard_payouts(settings, tmp_path)
    again = catalog.run_object(settings, catalog.load_object(settings, D, NEW), sample=f"upload:{sample2['id']}")[0]
    assert again["status"] == "succeeded" and again["rows"]["datalake_inserted"] == 25


def test_delete_a_seeded_object_hides_it_in_this_workspace_until_reset(settings, client):
    obj = "eft_rejection"
    repo_file = next((settings.specs / D).rglob(f"{obj}.yaml"))
    assert catalog.delete_check(settings, D, obj)["allowed"] is True
    r = client.delete(f"/api/objects/{D}/{obj}")
    assert r.status_code == 200, r.text
    assert r.json()["seeded"] is True
    assert repo_file.exists()
    with pytest.raises(catalog.NotFound):
        catalog.load_object(settings, D, obj)
    assert obj not in catalog.baseline_paths(settings, D) and obj in catalog.baseline_paths(settings, D, strict=True)
    catalog.reset_local_data(settings)
    assert catalog.load_object(settings, D, obj).object == obj


def test_delete_refuses_objects_models_use(settings):
    check = catalog.delete_check(settings, D, "adyen_settlement_detail")
    assert check["allowed"] is False and "settlement_entry" in check["reason"]
    with pytest.raises(LifecycleError):
        catalog.delete_object(settings, D, "adyen_settlement_detail")
    with pytest.raises(catalog.NotFound):
        catalog.delete_object(settings, D, "no_such_object")


def test_delete_an_unpublished_draft(settings, tmp_path):
    _onboard_payouts(settings, tmp_path, publish=False)
    out = catalog.delete_object(settings, D, NEW)
    assert out["drafts_discarded"] == 1


def test_a_broken_spec_file_does_not_take_the_pages_down(settings, tmp_path, client):
    sample, _ = _onboard_payouts(settings, tmp_path)
    catalog.run_object(settings, catalog.load_object(settings, D, NEW), sample=f"upload:{sample['id']}")
    path = catalog._object_paths(settings, D)[NEW]
    path.write_text("object: [half deleted", encoding="utf-8")  # edited or cut short by hand
    for url in (f"/api/domains/{D}/page", f"/api/domains/{D}/sidebar", "/api/portfolio", "/api/search?q=adyen",
                f"/api/domains/{D}/model-inputs", f"/api/domains/{D}/systems/adyen"):
        assert client.get(url).status_code == 200, url
    assert NEW not in {o["object"] for o in catalog.object_summaries(settings, D)}


def test_unreadable_spark_table_previews_empty(settings, client):
    meta = settings.warehouse / "spark" / "datalake" / "fin_adyen_settlement_detail" / "metadata"
    meta.mkdir(parents=True)
    (meta / "version-hint.text").write_text("3", encoding="utf-8")  # v3.metadata.json was deleted by hand
    r = client.get(f"/api/objects/{D}/adyen_settlement_detail/data?layer=datalake&engine=spark")
    assert r.status_code == 200 and r.json()["total"] == 0


def test_reset_goes_on_past_a_locked_file_and_says_so(settings, monkeypatch, client):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    catalog.run_object(settings, spec, sample="clean")
    log = settings.warehouse / "_prism" / "logs" / "spark.log"
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text("held open by the JVM", encoding="utf-8")
    real = os.unlink

    def locked(path, *a, **k):
        if str(path).endswith("spark.log"):
            raise PermissionError("in use by another process")
        return real(path, *a, **k)

    monkeypatch.setattr(os, "unlink", locked)
    r = client.post("/api/local/reset")
    assert r.status_code == 200, r.text
    assert any(p.endswith("spark.log") for p in r.json()["left"])
    assert not (settings.warehouse / "catalog.db").exists() and not settings.landing.exists()
    monkeypatch.setattr(os, "unlink", real)
    assert client.get(f"/api/domains/{D}/page").status_code == 200
    assert catalog.run_object(settings, spec, sample="clean")[0]["status"] == "succeeded"
