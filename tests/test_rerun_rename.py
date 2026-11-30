"""Reprocessing a file that is already loaded (D44) and renaming an object (D45)."""

import pytest
from fastapi.testclient import TestClient

from data.synthetic.payouts import write_payouts
from prism.api.app import create_app
from prism.core import catalog, onboard
from prism.core.ledger import Ledger
from prism.core.lifecycle import LifecycleError

D, O = "finance_accounting", "adyen_settlement_detail"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def _publish_rule_change(settings):
    """Edit the business tests and publish: a compatible change that bumps the spec version."""
    draft = catalog.start_draft(settings, D, O)
    spec = dict(draft["spec"])
    spec["tests"] = {**spec["tests"], "business": spec["tests"]["business"] + [
        {"name": "gross_not_negative_sample", "rule": "gross_credit >= 0 or gross_credit is null",
         "description": "added in a test"}]}
    catalog.save_draft(settings, draft["id"], spec)
    catalog.approve_draft(settings, draft["id"])
    catalog.publish_draft(settings, draft["id"])
    return catalog.load_object(settings, D, O)


def test_skip_says_how_to_reprocess_and_names_the_spec_change(settings):
    spec = catalog.load_object(settings, D, O)
    assert catalog.run_object(settings, spec, sample="clean")[0]["status"] == "succeeded"
    skipped = catalog.run_object(settings, spec, sample="clean")[0]
    assert skipped["status"] == "skipped_already_loaded" and "Reprocess" in skipped["message"]

    live = _publish_rule_change(settings)
    assert live.spec_version == 2
    skipped = catalog.run_object(settings, live, sample="clean")[0]
    assert skipped["status"] == "skipped_already_loaded"
    assert "spec version 1" in skipped["message"] and "live spec is version 2" in skipped["message"]

    again = catalog.run_object(settings, live, sample="clean", force=True)[0]
    assert again["status"] == "succeeded", again["message"]
    assert again["reprocessed_from"] and again["spec_version"] == 2
    assert "reprocessed with spec version 2" in again["message"]
    assert any(c["name"] == "gross_not_negative_sample" for c in again["checks"])
    assert catalog.preview(settings, live, "base")["total"] == 40  # base MERGE skips the exact duplicates


def test_reprocess_through_the_api(client):
    base = f"/api/objects/{D}/{O}/runs"
    assert client.post(base, json={"sample": "clean"}).json()["results"][0]["status"] == "succeeded"
    assert client.post(base, json={"sample": "clean"}).json()["results"][0]["status"] == "skipped_already_loaded"
    res = client.post(base, json={"sample": "clean", "force": True}).json()["results"][0]
    assert res["status"] == "succeeded" and res["reprocessed_from"]


def _onboard_payouts(settings, tmp_path, name="adyen_payout_summary", publish=True):
    path = write_payouts(tmp_path)
    sample = onboard.save_sample(settings, path.name, path.read_bytes())
    draft = catalog.onboard_draft(settings, D, "adyen", name, sample["id"])
    if publish:
        catalog.approve_draft(settings, draft["id"])
        catalog.publish_draft(settings, draft["id"])
    return sample, draft


def test_rename_moves_versions_tables_and_history(settings, tmp_path):
    sample, _ = _onboard_payouts(settings, tmp_path)
    spec = catalog.load_object(settings, D, "adyen_payout_summary")
    assert catalog.run_object(settings, spec, sample=f"upload:{sample['id']}")[0]["status"] == "succeeded"
    assert catalog.object_detail(settings, D, "adyen_payout_summary")["rename"]["allowed"] is True

    out = catalog.rename_object(settings, D, "adyen_payout_summary", "adyen_payouts")
    assert out["object"] == "adyen_payouts" and set(out["tables_renamed"]) == {"staging", "datalake", "base"}

    with pytest.raises(catalog.NotFound):
        catalog.load_object(settings, D, "adyen_payout_summary")
    renamed = catalog.load_object(settings, D, "adyen_payouts")
    assert renamed.object == "adyen_payouts" and renamed.table_name == "fin_adyen_payouts"
    assert catalog.preview(settings, renamed, "datalake")["total"] == 25
    assert len(catalog.runs_for(settings, renamed)) == 1
    assert [v["version"] for v in catalog.object_versions(settings, D, "adyen_payouts")] == [1]
    # the loaded-file record moved too, so the same file is still recognised
    again = catalog.run_object(settings, renamed, sample=f"upload:{sample['id']}")[0]
    assert again["status"] == "skipped_already_loaded"
    assert all(k.startswith("fin_adyen_payouts:") for k in Ledger(settings.warehouse)._loaded())

    # editing continues under the new name
    draft = catalog.start_draft(settings, D, "adyen_payouts")
    assert draft["spec"]["object"] == "adyen_payouts"


def test_rename_an_unpublished_onboarding_draft(settings, tmp_path):
    _, draft = _onboard_payouts(settings, tmp_path, publish=False)
    catalog.rename_object(settings, D, "adyen_payout_summary", "adyen_payouts")
    moved = catalog.get_draft(settings, draft["id"])
    assert moved["object"] == "adyen_payouts" and moved["spec"]["object"] == "adyen_payouts"
    catalog.approve_draft(settings, draft["id"])
    assert catalog.publish_draft(settings, draft["id"])["published_version"] == 1
    assert catalog.load_object(settings, D, "adyen_payouts").object == "adyen_payouts"


def test_rename_guards(settings, tmp_path):
    _onboard_payouts(settings, tmp_path)
    check = catalog.object_detail(settings, D, O)["rename"]
    assert check["allowed"] is False and "pull request" in check["reason"]
    with pytest.raises(LifecycleError, match="pull request"):
        catalog.rename_object(settings, D, O, "adyen_settlements")
    with pytest.raises(LifecycleError, match="already exists"):
        catalog.rename_object(settings, D, "adyen_payout_summary", O)
    with pytest.raises(LifecycleError, match="snake_case"):
        catalog.rename_object(settings, D, "adyen_payout_summary", "Bad Name")
    with pytest.raises(catalog.NotFound):
        catalog.rename_object(settings, D, "nothing_here", "something")


def test_a_draft_cannot_change_its_object_name(settings):
    draft = catalog.start_draft(settings, D, O)
    with pytest.raises(LifecycleError, match="Rename object"):
        catalog.save_draft(settings, draft["id"], {**draft["spec"], "object": "other_name"})


def test_rename_api(client, settings, tmp_path):
    _onboard_payouts(settings, tmp_path)
    url = f"/api/objects/{D}/adyen_payout_summary/rename"
    assert client.post(url, json={"new_name": "Bad Name"}).status_code == 409
    res = client.post(url, json={"new_name": "adyen_payouts"})
    assert res.status_code == 200 and res.json()["object"] == "adyen_payouts"
    assert client.get(f"/api/objects/{D}/adyen_payouts").status_code == 200
    assert client.post(f"/api/objects/{D}/{O}/rename", json={"new_name": "x_y"}).status_code == 409
    assert client.post(f"/api/objects/{D}/missing_obj/rename", json={"new_name": "x_y"}).status_code == 404
