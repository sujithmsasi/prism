"""Requests: the request type sets the steps; Minor fix moves up to Change; Emergency is reviewed after it is live
(D170)."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import access, llm, modelling
from prism.core import change_requests as cr

D = "finance_accounting"
MODEL = "card_transaction"
ENG, STEWARD = "Data engineer", "Data steward"
TEXT = "Fix the description of card_transaction; one row per transaction; ready by 06:00 UTC."


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})


def _built(settings, kind):
    req = cr.create_request(settings, D, TEXT, "originator", model=MODEL, kind=kind)
    return cr.submit_intent(settings, D, req["id"], "originator", assignee=ENG)


def _verified(settings, req):
    req = cr.accept(settings, D, req["id"], ENG)  # build -> verify
    for f in [f for f in req["flags"] if f["stage"] == "build" and not f.get("resolved_by")]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "Checked; it is safe to go on", ENG)
    return req


def _to_verify(settings, req):
    for f in [f for f in req["flags"] if f["stage"] == "build" and not f.get("resolved_by")]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "Checked; it is safe to go on", ENG)
    req = cr.accept(settings, D, req["id"], ENG)
    assert req["stage"] == "verify"
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at it", ENG)
    return req


def test_the_type_defaults_from_the_model_and_light_types_need_a_model(settings):
    assert cr.create_request(settings, D, TEXT, "originator", model=MODEL)["type"] == "change"
    assert cr.create_request(settings, D, TEXT, "originator")["type"] == "new_asset"
    for kind in ("minor_fix", "emergency", "change"):
        with pytest.raises(cr.RequestError, match="Pick the model"):
            cr.create_request(settings, D, TEXT, "originator", kind=kind)
    with pytest.raises(cr.RequestError, match="Pick a request type"):
        cr.create_request(settings, D, TEXT, "originator", kind="quick")


def test_a_minor_fix_skips_intent_spec_and_plan_and_goes_straight_to_the_engineer(settings):
    req = _built(settings, "minor_fix")
    assert req["stage"] == "build" and req["waiting_for"] == ENG and req["type_label"] == "Minor fix"
    skipped = [s["id"] for s in req["stages"] if s.get("skipped")]
    assert skipped == ["intent_review", "spec", "plan"]
    assert req["build"]["ok"]
    req = _to_verify(settings, req)
    assert req["stage"] == "verify"  # nothing beyond a minor fix changed, so it stays one


def test_a_minor_fix_may_set_the_speed(settings):
    """The speed says what to expect and starts no run (D183), so it is not a change to how the model loads."""
    req = _built(settings, "minor_fix")
    data = modelling.load_model(settings, D, MODEL)[0].model_dump(exclude_none=True)
    modelling.save_model(settings, D, {**data, "freshness_tier": "intraday", "refresh": {"every": "20 minutes"}})
    assert _to_verify(settings, req)["type"] == "minor_fix"


def test_a_minor_fix_that_changes_the_logic_moves_up_to_change(settings):
    req = _built(settings, "minor_fix")
    data = modelling.load_model(settings, D, MODEL)[0].model_dump(exclude_none=True)
    data["build"]["sql"] = data["build"]["sql"].replace("SELECT", "SELECT 1 AS extra_flag,", 1)
    modelling.save_model(settings, D, data)
    for f in [f for f in req["flags"] if f["stage"] == "build" and not f.get("resolved_by")]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "Checked; it is safe to go on", ENG)
    req = cr.accept(settings, D, req["id"], ENG)
    assert req["type"] == "change" and req["stage"] == "intent_review"
    assert any(e["event"] == "type_changed" and "logic" in e["detail"] for e in req["timeline"])
    assert not any(s.get("skipped") for s in req["stages"])


def test_asking_to_change_the_spec_moves_a_minor_fix_up(settings):
    req = _built(settings, "minor_fix")
    req = cr.reopen_spec(settings, D, req["id"], "The threshold must change too.", ENG)
    assert req["type"] == "change" and req["stage"] == "intent_review"


def test_an_emergency_goes_live_after_verify_and_a_lead_reviews_it_later(settings):
    req = _to_verify(settings, _built(settings, "emergency"))
    assert [s["id"] for s in req["stages"] if s.get("skipped")] == ["intent_review", "spec", "plan", "review"]
    req = cr.accept(settings, D, req["id"], ENG)
    assert req["stage"] == "live" and req["late_review"]["due"] and not req["late_review"]["done"]
    assert cr.list_requests(settings, D)[0]["late_review"]["due"] == req["late_review"]["due"]
    with pytest.raises(cr.RequestError, match="built this request"):
        cr.late_review(settings, D, req["id"], "Looked at the fix.", ENG)
    req = cr.late_review(settings, D, req["id"], "Looked at the fix; the load is right again.", STEWARD)
    assert req["late_review"]["done"]["by"] == STEWARD
    with pytest.raises(cr.RequestError, match="already reviewed"):
        cr.late_review(settings, D, req["id"], "Again.", STEWARD)


def test_in_role_mode_only_the_area_lead_reviews_an_emergency_later(settings):
    access.set_source(settings, "mock")
    req = cr.create_request(settings, D, TEXT, "Product owner", model=MODEL, kind="emergency")
    req = cr.submit_intent(settings, D, req["id"], "Product owner", assignee=ENG)
    req = cr.accept(settings, D, _to_verify(settings, req)["id"], ENG)
    assert req["stage"] == "live"
    with pytest.raises(cr.RequestError, match="not a data engineering technical lead"):
        cr.late_review(settings, D, req["id"], "Looked at it.", STEWARD)
    req = cr.late_review(settings, D, req["id"], "Looked at the fix; the load is right again.", "Data engineering lead")
    assert req["late_review"]["done"]["by"] == "Data engineering lead"


def test_at_capture_a_light_type_names_the_engineer_next_and_the_emergency_says_its_review_days(settings):
    req = cr.get_request(settings, D, cr.create_request(settings, D, TEXT, "originator", model=MODEL, kind="emergency")["id"])
    assert req["assign"]["next"]["stage"] == "build"
    assert req["review_within_days"] == 2
    change = cr.get_request(settings, D, cr.create_request(settings, D, TEXT, "originator", model=MODEL)["id"])
    assert change["assign"]["next"]["stage"] == "intent_review" and "review_within_days" not in change


def test_a_request_made_before_types_keeps_every_step(settings):
    made = cr.create_request(settings, D, TEXT, "originator", model=MODEL)
    old = cr._load(settings, D, made["id"])
    old.pop("type")
    cr._save(settings, old)
    req = cr.get_request(settings, D, made["id"])
    assert req["type_label"] is None and not any(s.get("skipped") for s in req["stages"])


def test_the_admin_edits_the_types_once_for_everyone(settings):
    view = access.set_request_type(settings, "emergency", {"review_within_days": 5, "use_for": "Production is down."})
    emergency = next(t for t in view["request_types"] if t["id"] == "emergency")
    assert emergency["review_within_days"] == 5 and emergency["use_for"] == "Production is down."
    assert "then Review within 5 days" in emergency["steps_label"]
    with pytest.raises(access.AccessError, match="always on"):
        access.set_request_type(settings, "new_asset", {"enabled": False})
    with pytest.raises(access.AccessError, match="Only Emergency"):
        access.set_request_type(settings, "minor_fix", {"review_within_days": 3})
    access.set_request_type(settings, "minor_fix", {"enabled": False})
    with pytest.raises(cr.RequestError, match="switched off"):
        cr.create_request(settings, D, TEXT, "originator", model=MODEL, kind="minor_fix")


def test_the_api_takes_the_type_and_the_late_review(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    got = client.post(f"/api/domains/{D}/requests", json={"text": TEXT, "model": MODEL, "type": "emergency"})
    assert got.status_code == 200 and got.json()["type"] == "emergency"
    assert client.post(f"/api/domains/{D}/requests/{got.json()['id']}/late-review", json={"text": "x"}).status_code == 409
    changed = client.put("/api/access/request-types/emergency", json={"review_within_days": 3})
    assert changed.status_code == 200
    assert next(t for t in changed.json()["request_types"] if t["id"] == "emergency")["review_within_days"] == 3
