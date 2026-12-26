"""Requests: the agent reviews once, in Build, and later looks only at what changed (D168)."""

import json

import pytest

from prism.core import change_requests as cr
from prism.core import llm, modelling, request_delivery
from tests.request_helpers import decide_build_flags

D = "finance_accounting"


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})


def _to_build(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", "originator", model="card_transaction")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "ok", "owner")
    cr.accept(settings, D, req["id"], "owner")  # spec -> plan
    return cr.accept(settings, D, req["id"], "owner")  # plan -> build


def _open(req, stage):
    return [f for f in req["flags"] if f["stage"] == stage and not f.get("resolved_by")]


def _to_review(settings, req):
    req = cr.accept(settings, D, req["id"], "owner")  # build -> verify
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at the schedule", "owner")
    return cr.accept(settings, D, req["id"], "owner")  # verify -> review


def test_the_agent_reviews_the_build_in_build_and_mark_build_ready_waits_for_the_points(settings):
    req = _to_build(settings)
    flags = _open(req, "build")
    assert flags and all(f["kind"] == "review_finding" for f in flags)
    assert "checked it against the team's rules" in req["messages"][-1]["text"]
    assert req["build_review"]["findings"] and req["review_base"]
    assert "Clear the open flags first" in req["accept_block"]
    with pytest.raises(cr.RequestError, match="Clear the open flags first"):
        cr.accept(settings, D, req["id"], "owner")
    rule = next(f for f in flags if f.get("rule"))
    assert rule["fix"] == {"kind": "rule_stops_run", "rule": rule["rule"]}


def test_using_a_setting_suggestion_changes_the_model_at_once_with_no_rebuild(settings, monkeypatch):
    req = _to_build(settings)
    rule = next(f for f in _open(req, "build") if f.get("fix"))
    monkeypatch.setattr(request_delivery, "build_model", lambda *_a, **_k: pytest.fail("no rebuild for a setting"))
    builds = len(req["files"]["build"])
    req = cr.use_suggestion(settings, D, req["id"], rule["id"], "owner")
    done = next(f for f in req["flags"] if f["id"] == rule["id"])
    assert done["resolution"].startswith("Done by PRISM: The check") and not done.get("change")
    spec, status = modelling.load_model(settings, D, "card_transaction")
    assert status == "draft" and next(r for r in spec.tests.business if r.name == rule["rule"]).status == "active"
    assert req["build"]["yaml"] == modelling.dump_model(spec)
    assert len(req["files"]["build"]) == builds + 1 and req["files"]["build"][-1]["actor_kind"] == "agent"
    assert "owner" not in {v["author"] for v in req["files"]["build"]}  # picking a setting is not writing the build
    assert any(e["event"] == "fix_applied" for e in req["timeline"])


def test_use_all_suggestions_makes_settings_now_and_queues_the_rest_for_one_rebuild(settings, monkeypatch):
    req = _to_build(settings)
    req = cr._load(settings, D, req["id"])
    req["flags"].append({"id": "F90", "stage": "build", "kind": "review_finding", "severity": "medium",
                         "text": "`amount` is not decimal.", "suggestion": "Cast `amount` to decimal(18,2).",
                         "resolved_by": None, "resolution": None, "resolved_time": None})
    cr._save(settings, req)
    req = cr.use_suggestion(settings, D, req["id"], None, "owner")
    assert not _open(req, "build")
    assert next(f for f in req["flags"] if f["id"] == "F90")["change"] == "Cast `amount` to decimal(18,2)."
    assert all(f["resolution"].startswith("Done by PRISM") for f in req["flags"] if f["stage"] == "build" and f.get("fix"))
    notes = []
    real = request_delivery.build_model
    monkeypatch.setattr(request_delivery, "build_model", lambda s, l, r, note=None, checks=None, **_k: (notes.append(note),
                                                                                                    real(s, l, r, note, checks))[1])
    req = cr.send_back(settings, D, req["id"], "", "owner")  # Send 1 queued change to Build
    assert len(notes) == 1 and "decimal(18,2)" in notes[0] and "stop the run" not in notes[0]
    decide_build_flags(settings, D, req["id"], "owner")
    with pytest.raises(cr.RequestError, match="No open flag here has a suggestion"):
        cr.use_suggestion(settings, D, req["id"], None, "owner")


def test_review_shows_what_the_engineer_decided_in_build_and_asks_the_ai_nothing_new(settings, monkeypatch):
    req = _to_build(settings)
    decide_build_flags(settings, D, req["id"], "owner")
    calls = []
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: (calls.append(1), json.dumps({"examples": []}))[1])
    req = _to_review(settings, cr.get_request(settings, D, req["id"]))
    review = [f for f in req["flags"] if f["stage"] == "review"]
    assert review and all(f["decided_in"] == "build" and f["resolved_by"] == "owner" for f in review)
    assert not _open(req, "review")
    assert cr.for_viewer(cr.get_request(settings, D, req["id"]), "owner")["can_accept"] is False  # owner built it
    assert cr.for_viewer(cr.get_request(settings, D, req["id"]), "steward")["can_accept"] is True
    assert not calls  # the model did not change since Build reviewed it: no new AI look
    assert all(f in req["review"]["findings"] for f in req["build_review"]["findings"])  # the same look, not a new one


def test_a_later_look_raises_only_points_about_what_changed(settings, monkeypatch):
    req = _to_build(settings)
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    before = modelling.dump_model(spec)
    data = spec.model_dump(exclude_none=True)
    data["description"] = (data.get("description") or "") + " Adds settled_flag."
    data["build"]["sql"] = data["build"]["sql"].replace("SELECT", "SELECT TRUE AS settled_flag,", 1)
    modelling.save_model(settings, D, data)
    seen = []
    reply = {"findings": [{"severity": "high", "text": "`settled_flag` is always true.", "suggestion": "Work it out."},
                          {"severity": "high", "text": "`merchant_id` has no check.", "suggestion": "Add one."}],
             "summary": "two points"}
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda _l, system, messages, **_k: (seen.append((system, messages[-1]["content"])),
                                                                            json.dumps(reply))[1])
    full = cr._with_current(settings, cr._load(settings, D, req["id"]))
    out = request_delivery.review_findings(settings, llm.load_llm_settings(settings), full, before,
                                           ["`pan_token` may hold card data (decided: a vault token)"])
    texts = [f["text"] for f in out["findings"]]
    assert "`settled_flag` is always true." in texts and "`merchant_id` has no check." not in texts
    system, user = seen[-1]
    assert "later look" in system and "Changed since the last review" in user and "vault token" in user
    assert out["changed_only"] is True
    seen.clear()
    same = request_delivery.review_findings(settings, llm.load_llm_settings(settings), full, out["yaml"])
    assert not seen and "did not look again" in same["summary"]  # nothing changed: no AI call


def _fake_builds(settings, monkeypatch, outcomes):
    """build_model stand-in: each call takes the next outcome, "yes"/"no" for the asked change or "broken"."""
    calls = []

    def fake(_s, _l, r, note=None, checks=None, **_k):
        calls.append(note)
        outcome = outcomes[min(len(calls), len(outcomes)) - 1]
        if outcome == "broken":  # build_model saves the draft before it finds out the draft does not build
            data = modelling.load_model(settings, D, "card_transaction")[0].model_dump(exclude_none=True)
            data["build"]["sql"] = "SELECT broken FROM nowhere"
            modelling.save_model(settings, D, data)
            return {"ok": False, "model": "card_transaction", "drafter": "ai", "notice": None, "time": "t",
                    "error": "the draft does not build", "changes": []}
        return {"ok": True, "model": "card_transaction", "drafter": "ai", "notice": None, "time": "t", "error": None,
                "changes": [{"change": "Add `settled_flag`.", "done": outcome}],
                "yaml": modelling.dump_model(modelling.load_model(settings, D, "card_transaction")[0])}
    monkeypatch.setattr(request_delivery, "build_model", fake)
    return calls


def test_the_agent_tries_once_more_when_an_asked_change_did_not_land(settings, monkeypatch):
    req = _to_build(settings)
    calls = _fake_builds(settings, monkeypatch, ["no", "yes"])
    req = cr.send_back(settings, D, req["id"], "Add `settled_flag`.", "owner")
    assert len(calls) == 2 and "still not in the model" in calls[1]
    assert req["build"]["retried"] == ["Add `settled_flag`."] and req["build"]["changes"][0]["done"] == "yes"


def test_the_agent_tries_only_once_more(settings, monkeypatch):
    req = _to_build(settings)
    calls = _fake_builds(settings, monkeypatch, ["no", "no"])
    req = cr.send_back(settings, D, req["id"], "Add `settled_flag`.", "owner")
    assert len(calls) == 2  # one retry, then it says so: no loop
    assert req["build"]["changes"][0]["done"] == "no"


def test_a_failed_retry_keeps_the_first_build_on_disk(settings, monkeypatch):
    req = _to_build(settings)
    calls = _fake_builds(settings, monkeypatch, ["no", "broken"])
    req = cr.send_back(settings, D, req["id"], "Add `settled_flag`.", "owner")
    assert len(calls) == 2 and req["build"]["ok"] is True
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    assert "broken" not in modelling.dump_model(spec) and modelling.dump_model(spec) == req["build"]["yaml"]


def test_review_diff_lists_changed_lines():
    assert request_delivery.review_diff("a: 1\nb: 2\n", "a: 1\nb: 3\n") == ["-b: 2", "+b: 3"]
    assert request_delivery.review_diff("a: 1\n", "a: 1\n") == []


def test_at_review_a_queued_setting_change_is_made_by_prism_and_review_goes_on(settings, monkeypatch):
    req = _to_build(settings)
    decide_build_flags(settings, D, req["id"], "owner")
    req = _to_review(settings, cr.get_request(settings, D, req["id"]))
    rule = next(f for f in req["flags"] if f["stage"] == "review" and f.get("fix"))
    req = cr.reopen_flag(settings, D, req["id"], rule["id"], "steward")
    req = cr.resolve_flag(settings, D, req["id"], rule["id"], rule["suggestion"], "steward", change=True)
    monkeypatch.setattr(request_delivery, "build_model", lambda *_a, **_k: pytest.fail("no rebuild for a setting"))
    records = len(req["files"]["test-record"])
    req = cr.send_back(settings, D, req["id"], "", "steward")
    assert req["stage"] == "review"  # nothing to rebuild: PRISM made it and Verify ran again
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    assert next(r for r in spec.tests.business if r.name == rule["rule"]).status == "active"
    assert next(f for f in req["flags"] if f["id"] == rule["id"])["resolution"].startswith("Done by PRISM")
    assert len(req["files"]["test-record"]) == records + 1
    # the review shown is not out of date: the check that now stops the run is not listed as only warning
    assert not any(f.get("rule") == rule["rule"] for f in request_delivery.review_findings(
        settings, llm.load_llm_settings(settings), cr._with_current(settings, cr._load(settings, D, req["id"])),
        req["review_base"])["findings"])


def test_a_change_the_reviewer_asks_on_a_point_kept_in_build_comes_back_open(settings):
    req = _to_build(settings)
    decide_build_flags(settings, D, req["id"], "owner")  # the engineer keeps every point in Build
    req = _to_review(settings, cr.get_request(settings, D, req["id"]))
    rule = next(f for f in req["flags"] if f["stage"] == "review" and f.get("rule"))
    assert rule["decided_in"] == "build"
    req = cr.reopen_flag(settings, D, req["id"], rule["id"], "steward")
    req = cr.resolve_flag(settings, D, req["id"], rule["id"], "Make it stop the run and say why in its description",
                          "steward", change=True)
    req = cr.send_back(settings, D, req["id"], "", "steward")  # a rebuild; with no AI the change is not made
    assert req["stage"] == "build"
    again = next(f for f in req["flags"] if f["stage"] == "build" and f.get("rule") == rule["rule"])
    assert not again["resolved_by"]  # the old "Kept as it is" does not hide the asked change
    decide_build_flags(settings, D, req["id"], "owner")
    req = _to_review(settings, cr.get_request(settings, D, req["id"]))
    back = next(f for f in req["flags"] if f["stage"] == "review" and f.get("rule") == rule["rule"])
    assert not back["resolved_by"] and not back.get("decided_in")  # the reviewer decides it again


def test_a_setting_change_prism_could_not_make_stays_open(settings):
    req = _to_build(settings)
    req = cr._load(settings, D, req["id"])
    req["flags"].append({"id": "F91", "stage": "build", "kind": "review_finding", "severity": "medium",
                         "text": "The check gone_rule only warns.", "suggestion": "Make gone_rule stop the run.",
                         "fix": {"kind": "rule_stops_run", "rule": "gone_rule"},
                         "resolved_by": None, "resolution": None, "resolved_time": None})
    cr._save(settings, req)
    req = cr.use_suggestion(settings, D, req["id"], "F91", "owner")
    flag = next(f for f in req["flags"] if f["id"] == "F91")
    assert not flag["resolved_by"] and "could not make" in flag["fix_error"] and not flag.get("fix")
    assert any(e["event"] == "fix_failed" for e in req["timeline"])
    req = cr.use_suggestion(settings, D, req["id"], "F91", "owner")  # a second use queues it for Build
    assert next(f for f in req["flags"] if f["id"] == "F91")["change"] == "Make gone_rule stop the run."


def test_use_suggestion_is_refused_for_a_builder_at_review_and_for_a_decided_flag(settings):
    req = _to_build(settings)
    flag = next(f for f in _open(req, "build") if f.get("fix"))
    req = cr.use_suggestion(settings, D, req["id"], flag["id"], "owner")
    with pytest.raises(cr.RequestError, match="Press Undo first"):
        cr.use_suggestion(settings, D, req["id"], flag["id"], "owner")
    decide_build_flags(settings, D, req["id"], "owner")
    req = _to_review(settings, cr.get_request(settings, D, req["id"]))
    review = next((f for f in req["flags"] if f["stage"] == "review" and f.get("suggestion")
                   and not f.get("resolved_by")), None)
    target = review or next(f for f in req["flags"] if f["stage"] == "review")
    with pytest.raises(cr.RequestError):
        cr.use_suggestion(settings, D, req["id"], target["id"], "owner")  # owner built it, so cannot review it


def test_review_cannot_be_approved_while_verify_lines_fail(settings):
    req = _to_build(settings)
    decide_build_flags(settings, D, req["id"], "owner")
    req = _to_review(settings, cr.get_request(settings, D, req["id"]))
    for f in [f for f in req["flags"] if f["stage"] == "review" and not f.get("resolved_by")]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "safe: checked with the data owner", "steward")
    data = cr._load(settings, D, req["id"])
    data["verify"]["results"][0]["status"] = "failed"
    cr._save(settings, data)
    req = cr.for_viewer(cr.get_request(settings, D, req["id"]), "steward")
    assert req["accept_block"].startswith("After the last change, lines fail")
    with pytest.raises(cr.RequestError, match="After the last change"):
        cr.accept(settings, D, req["id"], "steward")


def test_use_routes_call_core(settings, tmp_path):
    from fastapi.testclient import TestClient

    from prism.api.app import create_app
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    req = _to_build(settings)
    flag = next(f for f in _open(req, "build") if f.get("fix"))
    got = client.post(f"/api/domains/{D}/requests/{req['id']}/flags/{flag['id']}/use")
    assert got.status_code == 200
    assert next(f for f in got.json()["flags"] if f["id"] == flag["id"])["resolution"].startswith("Done by PRISM")
    got = client.post(f"/api/domains/{D}/requests/{req['id']}/flags/use-all")
    assert got.status_code in (200, 400)
    if got.status_code == 400:
        assert "No open flag here has a suggestion" in got.text
