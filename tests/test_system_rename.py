"""Renaming a source system added from the UI (D75)."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, jdbc_source, system_renames
from prism.core.lifecycle import LifecycleError
from prism.core.run_control import RunControl, object_key

D = "finance_accounting"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("PRISM_APS_URL", "PRISM_PAYMENTS_DB_URL"):
        monkeypatch.setenv(name, "")


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"), raise_server_exceptions=False)


def _db_system_with_object(settings):
    jdbc_source.add_system(settings, D, "payments_db", use_sample_db=True)
    out = jdbc_source.import_tables(settings, D, "payments_db", [{"schema": "aps", "table": "chargeback"}],
                                    publish=True, run=True)
    entry = out["results"][0]
    assert entry["status"] == "published" and entry["run"]["status"] == "succeeded", entry
    return entry["object"]


def test_repo_systems_are_renamed_in_a_pull_request(settings):
    check = system_renames.rename_check(settings, D, "adyen")
    assert check["allowed"] is False and "pull request" in check["reason"]
    with pytest.raises(LifecycleError):
        system_renames.rename_system(settings, D, "adyen", "payments_gateway")


def test_rename_moves_specs_tables_runs_and_keys(settings, client):
    obj = _db_system_with_object(settings)
    spec = catalog.load_object(settings, D, obj)
    old_key, old_table = object_key(spec), spec.table_name
    oid = RunControl(settings.warehouse).object_id(spec)
    page = client.get(f"/api/domains/{D}/systems/payments_db").json()
    assert page["rename"]["allowed"] is True

    r = client.post(f"/api/domains/{D}/systems/payments_db/rename", json={"new_name": "card_payments"})
    assert r.status_code == 200, r.text
    assert r.json()["objects"] == [obj]

    assert client.get(f"/api/domains/{D}/systems/payments_db").status_code == 404
    assert client.get(f"/api/domains/{D}/systems/card_payments").status_code == 200
    moved = catalog.load_object(settings, D, obj)
    assert moved.source.system == "card_payments" and moved.table_name != old_table
    assert catalog.preview(settings, moved, "datalake")["total"] > 0  # local tables renamed, data kept
    assert len(catalog.runs_for(settings, moved)) == 1
    rc = RunControl(settings.warehouse)
    assert rc.object_id(moved) == oid and object_key(moved) != old_key
    # the connection setting keeps its name, so the object still runs
    assert catalog.run_object(settings, moved, force=True)[0]["status"] == "succeeded"


def test_rename_refuses_bad_or_taken_names(settings):
    jdbc_source.add_system(settings, D, "payments_db", use_sample_db=True)
    with pytest.raises(LifecycleError, match="already has"):
        system_renames.rename_system(settings, D, "payments_db", "aps")
    with pytest.raises(LifecycleError, match="snake_case"):
        system_renames.rename_system(settings, D, "payments_db", "Card Payments")
