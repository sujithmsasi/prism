import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, lifecycle

D, O = "finance_accounting", "adyen_settlement_detail"
BASE = f"/api/objects/{D}/{O}"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def test_schema_change_accepted_published_and_rerun_loads(settings):
    spec = catalog.load_object(settings, D, O)
    assert catalog.run_object(settings, spec, sample="clean")[0]["status"] == "succeeded"
    assert catalog.run_object(settings, spec, sample="extra_column")[0]["status"] == "stopped_schema_change"
    event = catalog.schema_events_for(settings, spec)[0]

    draft = catalog.start_draft(settings, D, O, source_event=event["batch_id"])
    assert draft["spec"]["columns"][-1]["name"] == "acquirer_reference" and draft["change"]["kind"] == "compatible"
    assert catalog.start_draft(settings, D, O)["id"] == draft["id"]  # one open draft per object

    with pytest.raises(lifecycle.LifecycleError):
        catalog.publish_draft(settings, draft["id"])  # not approved yet
    approved = catalog.approve_draft(settings, draft["id"])
    assert approved["status"] == "approved" and approved["approved_by"] == "local user"
    published = catalog.publish_draft(settings, draft["id"])
    assert published["status"] == "published" and published["published_version"] == 2

    live = catalog.load_object(settings, D, O)
    assert live.spec_version == 2 and live.columns[-1].name == "acquirer_reference"
    assert catalog.schema_events_for(settings, live)[0]["decision"] == "accepted"
    assert [v["version"] for v in catalog.object_versions(settings, D, O)] == [2, 1]
    assert catalog.object_summary(settings, live)["open_alerts"] == 0

    rerun = catalog.run_object(settings, live, sample="extra_column")[0]
    assert rerun["status"] == "succeeded", rerun["message"]
    base = catalog.preview(settings, live, "base")
    assert base["total"] == 80 and "acquirer_reference" in base["columns"]
    batch_102 = [r for r in base["rows"] if r["batch_number"] == 102]
    assert batch_102 and all(r["acquirer_reference"] for r in batch_102)

    # Reset brings the demo back to the committed baseline
    catalog.reset_local_data(settings)
    assert catalog.load_object(settings, D, O).spec_version == 1


def test_save_validates_and_editing_unapproves(settings):
    draft = catalog.start_draft(settings, D, O)
    data = dict(draft["spec"])
    data["description"] = "edited"
    saved = catalog.save_draft(settings, draft["id"], data)
    assert saved["valid"] and saved["change"]["kind"] == "compatible"
    catalog.approve_draft(settings, draft["id"])
    data["owner"] = "someone else"
    assert catalog.save_draft(settings, draft["id"], data)["status"] == "draft"

    bad = dict(data, key=[])
    saved = catalog.save_draft(settings, draft["id"], bad)
    assert not saved["valid"] and saved["errors"][0]["loc"] == ["key"]
    with pytest.raises(lifecycle.LifecycleError, match="validation"):
        catalog.approve_draft(settings, draft["id"])


def test_breaking_change_needs_confirmation_and_unchanged_cannot_be_approved(settings):
    draft = catalog.start_draft(settings, D, O)
    with pytest.raises(lifecycle.LifecycleError, match="nothing changed"):
        catalog.approve_draft(settings, draft["id"])
    data = dict(draft["spec"], key=draft["spec"]["key"][:3])
    catalog.save_draft(settings, draft["id"], data)
    with pytest.raises(lifecycle.LifecycleError, match="breaking"):
        catalog.approve_draft(settings, draft["id"])
    assert catalog.approve_draft(settings, draft["id"], confirm_breaking=True)["status"] == "approved"


def test_discard_closes_the_draft(settings):
    draft = catalog.start_draft(settings, D, O)
    assert catalog.discard_draft(settings, draft["id"])["status"] == "discarded"
    assert catalog.start_draft(settings, D, O)["id"] != draft["id"]
    with pytest.raises(catalog.NotFound):
        catalog.get_draft(settings, "../../etc")


def test_api_lifecycle(client):
    draft = client.post(BASE + "/drafts", json={}).json()
    assert draft["status"] == "draft" and draft["yaml"].startswith("spec_version: 1")
    spec = draft["spec"]
    spec["description"] = "edited in the UI"
    saved = client.put(f"/api/drafts/{draft['id']}", json={"spec": spec}).json()
    assert saved["change"]["kind"] == "compatible"
    assert client.post(f"/api/drafts/{draft['id']}/publish").status_code == 409
    assert client.post(f"/api/drafts/{draft['id']}/approve", json={}).json()["status"] == "approved"
    published = client.post(f"/api/drafts/{draft['id']}/publish").json()
    assert published["published_version"] == 2
    detail = client.get(BASE).json()
    assert detail["summary"]["spec_version"] == 2 and detail["open_draft"] is None
    assert "edited in the UI" in detail["yaml"]
    assert client.get("/api/drafts/000000000000").status_code == 404
    assert client.delete(f"/api/drafts/{draft['id']}").status_code == 409


def test_schema_change_review_replaces_an_untouched_draft(settings):
    """Opening the editor leaves an unchanged draft; "Review in spec editor" must still add the new column."""
    spec = catalog.load_object(settings, D, O)
    idle = catalog.start_draft(settings, D, O)  # the editor was opened and left without edits
    assert idle["change"]["kind"] == "none"
    catalog.run_object(settings, spec, sample="clean")
    catalog.run_object(settings, spec, sample="extra_column")
    event = catalog.schema_events_for(settings, spec)[0]

    draft = catalog.start_draft(settings, D, O, source_event=event["batch_id"])
    assert draft["id"] != idle["id"] and draft["source_event"] == event["batch_id"]
    assert draft["spec"]["columns"][-1]["name"] == "acquirer_reference"
    assert lifecycle.get_draft(settings, idle["id"])["status"] == "discarded"


def test_schema_change_review_keeps_a_draft_with_edits(settings):
    spec = catalog.load_object(settings, D, O)
    edited = catalog.start_draft(settings, D, O)
    data = dict(edited["spec"], description="edited by a person")
    edited = catalog.save_draft(settings, edited["id"], data)
    catalog.run_object(settings, spec, sample="clean")
    catalog.run_object(settings, spec, sample="extra_column")
    event = catalog.schema_events_for(settings, spec)[0]

    assert catalog.start_draft(settings, D, O, source_event=event["batch_id"])["id"] == edited["id"]
