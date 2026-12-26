"""D106: a file in an earlier published layout loads with blanks; a missing-columns flag is never a dead end."""

import csv

import pytest
from fastapi.testclient import TestClient

from data.synthetic.generate import HEADER, file_name, generate_batch, write_csv
from prism.api.app import create_app
from prism.connectors.file_csv import land_file
from prism.core import catalog, lifecycle
from prism.core.ledger import Ledger

D, O = "finance_accounting", "adyen_settlement_detail"
BASE = f"/api/objects/{D}/{O}"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def _publish_v2(settings):
    """The demo path: batch 101 loads, batch 102 brings Acquirer Reference, version 2 is published."""
    spec = catalog.load_object(settings, D, O)
    assert catalog.run_object(settings, spec, sample="clean")[0]["status"] == "succeeded"
    assert catalog.run_object(settings, spec, sample="extra_column")[0]["status"] == "stopped_schema_change"
    event = catalog.schema_events_for(settings, spec)[0]
    draft = catalog.start_draft(settings, D, O, source_event=event["batch_id"])
    catalog.approve_draft(settings, draft["id"])
    catalog.publish_draft(settings, draft["id"])
    live = catalog.load_object(settings, D, O)
    assert live.spec_version == 2
    return live


def _land_without(settings, spec, tmp_path, drop: str, batch: int = 104):
    """A file in the version 1 layout minus one more column."""
    rows = generate_batch(batch, 10, 7)
    path = write_csv(tmp_path / "in" / file_name(batch), rows, [h for h in HEADER if h != drop])
    return land_file(settings, spec, path)


def _pending(settings, spec):
    return [e for e in catalog.schema_events_for(settings, spec) if e["decision"] == "pending"]


def test_reprocessing_an_older_file_after_a_new_column_loads_it_with_blanks(settings):
    """The reported bug: version 2 added a column, batch 101 (version 1 layout) was flagged and stuck."""
    live = _publish_v2(settings)
    run = catalog.run_object(settings, live, sample="clean", force=True)[0]
    assert run["status"] == "succeeded", run["message"]
    assert run["layout_version"] == 1 and run["blank_columns"] == ["acquirer_reference"]
    assert "layout of spec version 1" in run["message"]
    assert not _pending(settings, live)
    assert catalog.object_summary(settings, live)["open_alerts"] == 0
    rows = [r for r in catalog.preview(settings, live, "datalake")["rows"] if r["batch_number"] == 101]
    assert rows and all(r["acquirer_reference"] is None for r in rows)


def test_a_new_file_in_an_earlier_layout_loads_without_force(settings):
    live = _publish_v2(settings)
    run = catalog.run_object(settings, live, sample="resent")[0]
    assert run["status"] == "succeeded", run["message"]
    assert run["layout_version"] == 1


def test_loading_the_file_resolves_its_earlier_flag(settings):
    """A workspace from before this fix: batch 101 was already flagged. Loading it clears that flag."""
    live = _publish_v2(settings)
    Ledger(settings.warehouse).record_schema_event({
        "object": O, "file": file_name(101), "batch_id": "old_flag", "time": "2026-12-07T23:00:00+00:00",
        "added": [], "missing": ["Acquirer Reference"], "decision": "pending", "policy": "stop_and_flag"})
    run = catalog.run_object(settings, live, sample="clean", force=True)[0]
    event = next(e for e in catalog.schema_events_for(settings, live) if e["batch_id"] == "old_flag")
    assert event["decision"] == "loaded_with_blanks" and event["resolved_in_batch"] == run["batch_id"]


def test_a_missing_column_no_earlier_version_lacked_still_stops(settings, tmp_path):
    spec = catalog.load_object(settings, D, O)
    _land_without(settings, spec, tmp_path, drop="Interchange (NC)")
    run = catalog.run_object(settings, spec)[0]
    assert run["status"] == "stopped_schema_change"
    assert _pending(settings, spec)[0]["missing"] == ["Interchange (NC)"]


def test_a_missing_columns_flag_does_not_open_an_empty_draft(settings, tmp_path):
    spec = catalog.load_object(settings, D, O)
    _land_without(settings, spec, tmp_path, drop="Interchange (NC)")
    catalog.run_object(settings, spec)
    event = _pending(settings, spec)[0]
    with pytest.raises(lifecycle.LifecycleError, match="no new columns"):
        catalog.start_draft(settings, D, O, source_event=event["batch_id"])
    assert lifecycle.open_draft(settings, D, O) is None


def test_load_with_blanks_accepts_a_flagged_file_once(settings, tmp_path):
    spec = catalog.load_object(settings, D, O)
    _land_without(settings, spec, tmp_path, drop="Interchange (NC)")
    catalog.run_object(settings, spec)
    event = _pending(settings, spec)[0]
    assert event["actions"] == {"load_with_blanks": True, "review": False, "dismiss": True}

    run = catalog.load_with_blanks(settings, D, O, event["batch_id"])
    assert run["status"] == "succeeded", run["message"]
    assert run["blank_columns"] == ["interchange"] and run["layout_version"] is None
    done = next(e for e in catalog.schema_events_for(settings, spec) if e["batch_id"] == event["batch_id"])
    assert done["decision"] == "loaded_with_blanks" and done["resolved_in_batch"] == run["batch_id"]
    # Only that file: the same layout arriving again is flagged again
    _land_without(settings, spec, tmp_path, drop="Interchange (NC)", batch=105)
    assert catalog.run_object(settings, spec)[-1]["status"] == "stopped_schema_change"


def test_a_missing_key_column_cannot_load_with_blanks_but_can_be_dismissed(settings, tmp_path):
    spec = catalog.load_object(settings, D, O)
    _land_without(settings, spec, tmp_path, drop="Psp Reference")
    catalog.run_object(settings, spec)
    event = _pending(settings, spec)[0]
    assert event["actions"]["load_with_blanks"] is False and "key" in event["actions_note"]
    with pytest.raises(lifecycle.LifecycleError, match="key"):
        catalog.load_with_blanks(settings, D, O, event["batch_id"])

    catalog.dismiss_schema_event(settings, D, O, event["batch_id"])
    assert catalog.object_summary(settings, spec)["open_alerts"] == 0
    assert catalog.schema_events_for(settings, spec)[0]["decision"] == "dismissed"


def test_new_columns_flag_still_offers_review(settings):
    spec = catalog.load_object(settings, D, O)
    catalog.run_object(settings, spec, sample="clean")
    catalog.run_object(settings, spec, sample="extra_column")
    event = _pending(settings, spec)[0]
    assert event["actions"] == {"load_with_blanks": False, "review": True, "dismiss": True}


def test_api_load_with_blanks_and_dismiss(client, settings, tmp_path):
    spec = catalog.load_object(settings, D, O)
    _land_without(settings, spec, tmp_path, drop="Interchange (NC)")
    catalog.run_object(settings, spec)
    event = client.get(f"{BASE}/schema-events").json()[0]
    r = client.post(f"{BASE}/schema-events/{event['batch_id']}/load-with-blanks")
    assert r.status_code == 200 and r.json()["status"] == "succeeded"
    assert client.post(f"{BASE}/schema-events/{event['batch_id']}/load-with-blanks").status_code == 409
    assert client.post(f"{BASE}/schema-events/nope/dismiss").status_code == 404

    _land_without(settings, spec, tmp_path, drop="Psp Reference", batch=106)
    catalog.run_object(settings, spec)
    flagged = _pending(settings, spec)[0]
    r = client.post(f"{BASE}/drafts", json={"source_event": flagged["batch_id"]})
    assert r.status_code == 409 and "no new columns" in r.json()["detail"]
    assert client.post(f"{BASE}/schema-events/{flagged['batch_id']}/dismiss").json()["decision"] == "dismissed"


def test_layout_check_reads_published_versions_only(settings):
    """An earlier layout is a version someone published: the repo baseline and the UI's published versions."""
    live = _publish_v2(settings)
    layouts = catalog.earlier_layouts(settings, live)
    assert [v for v, _ in layouts] == [1]
    with open(catalog.sample_file(settings, "clean"), newline="", encoding="utf-8") as fh:
        header = next(csv.reader(fh))
    assert set(header) == layouts[0][1]


def test_an_old_empty_draft_from_a_missing_columns_flag_still_opens(settings):
    """The person's state after D106 shipped: the editor URL still names the flag that made the empty draft.
    Reopening it must return that draft (which offers Discard), not a 409 that leaves the page blank."""
    live = _publish_v2(settings)
    Ledger(settings.warehouse).record_schema_event({
        "object": O, "file": file_name(101), "batch_id": "old_flag", "time": "2026-12-07T23:00:00+00:00",
        "added": [], "missing": ["Acquirer Reference"], "decision": "pending", "policy": "stop_and_flag"})
    stuck = lifecycle.create_draft(settings, D, O, live.model_dump(mode="json"), live, source="schema_change",
                                   source_event="old_flag")
    assert catalog.start_draft(settings, D, O, source_event="old_flag")["id"] == stuck["id"]


def test_load_with_blanks_loads_a_file_whose_content_loaded_under_an_older_spec(settings):
    """A flag raised by reprocessing a file under version 2, while its content had loaded under version 1. Load
    with blanks used to skip it as already loaded ("Reprocess to run it again") and leave the flag open."""
    live = _publish_v2(settings)
    Ledger(settings.warehouse).record_schema_event({
        "object": O, "file": file_name(101), "batch_id": "old_flag", "time": "2026-12-07T23:00:00+00:00",
        "added": [], "missing": ["Acquirer Reference"], "decision": "pending", "policy": "stop_and_flag"})
    event = next(e for e in _pending(settings, live) if e["batch_id"] == "old_flag")
    assert event["actions"]["load_with_blanks"] is True

    run = catalog.load_with_blanks(settings, D, O, "old_flag")
    assert run["status"] == "succeeded", run["message"]
    assert run["reprocessed_from"] and run["spec_version"] == 2
    done = next(e for e in catalog.schema_events_for(settings, live) if e["batch_id"] == "old_flag")
    assert done["decision"] == "loaded_with_blanks" and done["resolved_in_batch"] == run["batch_id"]
    assert catalog.object_summary(settings, live)["open_alerts"] == 0
