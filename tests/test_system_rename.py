"""Renaming and deleting source systems from the UI (D75, D76)."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, jdbc_source, local_overrides, system_renames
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


def test_seeded_systems_are_renamed_in_this_workspace_only(settings, client):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    first_sample = next(iter(catalog.SAMPLES))
    assert catalog.run_object(settings, spec, sample=first_sample)[0]["status"] == "succeeded"
    repo_file = settings.specs / D / "adyen_settlement_detail.yaml"
    repo_text = repo_file.read_text(encoding="utf-8")
    check = system_renames.rename_check(settings, D, "adyen")
    assert check["allowed"] is True and check["seeded"] is True

    r = client.post(f"/api/domains/{D}/systems/adyen/rename", json={"new_name": "payments_gateway"})
    assert r.status_code == 200, r.text
    assert repo_file.read_text(encoding="utf-8") == repo_text  # specs/ untouched
    dom = catalog.load_domain(settings, D)
    renamed = next(s for s in dom.source_systems if s.name == "payments_gateway")
    assert "adyen" not in {s.name for s in dom.source_systems}
    assert renamed.method("file_csv").landing_location == f"landing/{D}/payments_gateway/"
    moved = catalog.load_object(settings, D, "adyen_settlement_detail")
    assert moved.source.system == "payments_gateway" and moved.spec_version == spec.spec_version + 1
    assert moved.table_name != spec.table_name
    assert catalog.preview(settings, moved, "datalake")["total"] > 0  # tables moved with the data

    # a second rename starts from the first; Reset local data brings the repo name back
    system_renames.rename_system(settings, D, "payments_gateway", "card_gateway")
    assert catalog.load_object(settings, D, "adyen_settlement_detail").source.system == "card_gateway"
    assert local_overrides.load(settings, D)["system_names"] == {"adyen": "card_gateway"}
    catalog.reset_local_data(settings)
    assert catalog.load_object(settings, D, "adyen_settlement_detail").source.system == "adyen"


def test_delete_a_seeded_system_hides_it_and_its_objects(settings, client):
    page = client.get(f"/api/domains/{D}/systems/bank_gateway").json()
    assert page["delete"]["allowed"] is True and page["delete"]["seeded"] is True
    objects = page["delete"]["objects"]
    assert objects

    r = client.delete(f"/api/domains/{D}/systems/bank_gateway")
    assert r.status_code == 200, r.text
    assert sorted(r.json()["objects"]) == sorted(objects)
    assert client.get(f"/api/domains/{D}/systems/bank_gateway").status_code == 404
    live = {s.object for s in catalog.live_specs(settings, D)}
    assert not live & set(objects)
    assert (settings.specs / D / "bank_gateway").is_dir()  # repo files stay

    catalog.reset_local_data(settings)
    assert client.get(f"/api/domains/{D}/systems/bank_gateway").status_code == 200


def test_a_system_whose_objects_models_read_is_not_deleted(settings, client):
    check = system_renames.delete_system_check(settings, D, "adyen")
    assert check["allowed"] is False and "settlement_entry" in check["reason"]
    assert client.delete(f"/api/domains/{D}/systems/adyen").status_code == 409


def test_delete_a_system_added_from_the_ui(settings, client):
    obj = _db_system_with_object(settings)
    r = client.delete(f"/api/domains/{D}/systems/payments_db")
    assert r.status_code == 200, r.text
    assert r.json()["objects"] == [obj] and r.json()["seeded"] is False
    assert client.get(f"/api/domains/{D}/systems/payments_db").status_code == 404
    with pytest.raises(catalog.NotFound):
        catalog.load_object(settings, D, obj)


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
