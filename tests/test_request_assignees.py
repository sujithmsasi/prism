"""Requests: a named person at each hand-off (D152)."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import change_requests as cr
from prism.core import llm, people
from tests.request_helpers import accept_build

D = "finance_accounting"
TEXT = "I need the settled amount per merchant per day for the reconciliation team"
ENGINEER, STEWARD, ADMIN, VIEWER = "Data engineer", "Data steward", "Platform admin", "Read-only viewer"


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def _clear_spec_flags(settings, req, who):
    for f in req["flags"]:
        if f["stage"] == "spec" and not f.get("resolved_by"):
            req = cr.resolve_flag(settings, D, req["id"], f["id"], "ok", who)
    return req


# The people source ---------------------------------------------------------------------------------------

def test_people_come_from_the_sign_in_users_by_default(settings):
    assert people.source(settings) == "prism"
    names = [p["name"] for p in people.list_people(settings)]
    assert names == sorted([ENGINEER, STEWARD, ADMIN, VIEWER], key=str.lower)
    assert people.find(settings, STEWARD) == {"id": "steward", "name": STEWARD, "role": "steward"}


def test_the_directory_source_says_plainly_it_is_not_built(settings):
    (settings.root / "config.yaml").write_text("people:\n  source: directory\n", encoding="utf-8")
    assert people.source(settings) == "directory"
    with pytest.raises(people.PeopleUnavailable, match="not built yet"):
        people.list_people(settings)
    req = cr.create_request(settings, D, TEXT, ENGINEER)
    got = cr.get_request(settings, D, req["id"])  # the page still opens; nobody can be picked
    assert got["assign"]["next"]["choices"] == [] and "not built yet" in got["assign"]["error"]


# Naming a person -----------------------------------------------------------------------------------------

def test_submit_names_who_accepts_the_intent_and_only_they_can(settings):
    req = cr.create_request(settings, D, TEXT, ENGINEER)
    choices = [p["name"] for p in cr.get_request(settings, D, req["id"])["assign"]["next"]["choices"]]
    assert ENGINEER not in choices and VIEWER not in choices and STEWARD in choices  # starter and read-only left out
    req = cr.submit_intent(settings, D, req["id"], ENGINEER, assignee=STEWARD)
    assert req["assignees"]["intent_review"]["user"] == STEWARD and req["waiting_for"] == STEWARD
    seen = cr.for_viewer(cr.get_request(settings, D, req["id"]), ADMIN)
    assert seen["viewer_waits"] is True and seen["can_accept"] is False
    assert "with Data steward" in seen["accept_block"]
    with pytest.raises(cr.RequestError, match="with Data steward"):
        cr.accept(settings, D, req["id"], ADMIN)
    assert any(e["event"] == "assigned" for e in req["timeline"])
    req = cr.accept(settings, D, req["id"], STEWARD)
    assert req["stage"] == "spec"
    assert req["assignees"]["spec"]["user"] == STEWARD  # the intent's acceptor carries on to the spec
    with pytest.raises(cr.RequestError, match="with Data steward"):
        cr.resolve_flag(settings, D, req["id"], req["flags"][0]["id"], "ok", ADMIN)


def test_a_person_who_cannot_accept_the_stage_cannot_be_named(settings):
    req = cr.create_request(settings, D, TEXT, ENGINEER)
    with pytest.raises(cr.RequestError, match="started this request"):
        cr.submit_intent(settings, D, req["id"], ENGINEER, assignee=ENGINEER)
    with pytest.raises(cr.RequestError, match="can only read"):
        cr.submit_intent(settings, D, req["id"], ENGINEER, assignee=VIEWER)
    with pytest.raises(cr.RequestError, match="not in the people list"):
        cr.submit_intent(settings, D, req["id"], ENGINEER, assignee="Someone Else")
    assert cr.get_request(settings, D, req["id"])["stage"] == "capture"  # nothing moved


def test_no_one_named_keeps_the_stage_open_to_anyone_allowed(settings):
    req = cr.create_request(settings, D, TEXT, ENGINEER)
    req = cr.submit_intent(settings, D, req["id"], ENGINEER)
    assert req["waiting_for"] is None
    assert cr.for_viewer(cr.get_request(settings, D, req["id"]), ADMIN)["viewer_waits"] is False


def _to_review(settings, reviewer):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", ENGINEER, model="card_transaction")
    cr.submit_intent(settings, D, req["id"], ENGINEER, assignee=STEWARD)
    req = _clear_spec_flags(settings, cr.accept(settings, D, req["id"], STEWARD), STEWARD)
    cr.accept(settings, D, req["id"], STEWARD)  # spec -> plan
    cr.accept(settings, D, req["id"], ENGINEER)  # plan -> build
    req = accept_build(settings, D, req["id"], ENGINEER)  # build -> verify
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at it", ENGINEER)
    return cr.accept(settings, D, req["id"], ENGINEER, assignee=reviewer)  # verify -> review


def test_send_to_review_names_the_reviewer_and_a_second_round_goes_back_to_them(settings):
    req = _to_review(settings, STEWARD)
    assert req["stage"] == "review" and req["waiting_for"] == STEWARD
    flag = next(f for f in req["flags"] if f["stage"] == "review")
    with pytest.raises(cr.RequestError, match="with Data steward"):
        cr.resolve_flag(settings, D, req["id"], flag["id"], "fine", ADMIN)
    with pytest.raises(cr.RequestError, match="with Data steward"):
        cr.send_back(settings, D, req["id"], "Please drop pan_token.", ADMIN)
    req = cr.send_back(settings, D, req["id"], "Please drop pan_token.", STEWARD)
    assert req["stage"] == "build" and req["waiting_for"] == ENGINEER  # the engineer makes the change (D165)
    req = cr.accept(settings, D, req["id"], ENGINEER)  # build -> verify
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at it", ENGINEER)
    nxt = cr.get_request(settings, D, req["id"])["assign"]["next"]
    assert nxt["stage"] == "review" and nxt["default"] == STEWARD
    req = cr.accept(settings, D, req["id"], ENGINEER)  # no one chosen: the same reviewer gets it back
    assert req["waiting_for"] == STEWARD


def test_an_author_cannot_be_named_reviewer(settings):
    with pytest.raises(cr.RequestError, match="wrote this request"):
        _to_review(settings, ENGINEER)


# Reassign ------------------------------------------------------------------------------------------------

def test_reassign_by_the_namer_the_named_person_or_an_admin(settings):
    req = cr.create_request(settings, D, TEXT, ENGINEER)
    req = cr.submit_intent(settings, D, req["id"], ENGINEER, assignee=STEWARD)
    with pytest.raises(cr.RequestError, match="can change who"):
        cr.assign(settings, D, req["id"], ADMIN, VIEWER)
    req = cr.assign(settings, D, req["id"], ADMIN, STEWARD)  # the named person hands it on
    assert req["waiting_for"] == ADMIN
    req = cr.assign(settings, D, req["id"], STEWARD, ADMIN)  # an admin can always change it
    req = cr.assign(settings, D, req["id"], "", ADMIN)  # the person who named them can clear it
    assert req["waiting_for"] is None
    kinds = [e["event"] for e in req["timeline"]]
    assert kinds.count("assigned") == 1 and kinds.count("reassigned") == 3
    with pytest.raises(cr.RequestError, match="at that stage"):
        cr.assign(settings, D, req["id"], STEWARD, ENGINEER, stage="plan")
    with pytest.raises(cr.RequestError, match="not named here"):
        cr.assign(settings, D, req["id"], STEWARD, ENGINEER, stage="live")


def test_the_requests_list_says_who_it_waits_for(settings):
    req = cr.create_request(settings, D, TEXT, ENGINEER)
    cr.submit_intent(settings, D, req["id"], ENGINEER, assignee=STEWARD)
    row = cr.list_requests(settings, D)[0]
    assert row["waiting_for"] == STEWARD


# The engineer owns Plan, Build and Verify (D165) ---------------------------------------------------------

def _to_spec(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", ENGINEER, model="card_transaction")
    cr.submit_intent(settings, D, req["id"], ENGINEER, assignee=STEWARD)
    return _clear_spec_flags(settings, cr.accept(settings, D, req["id"], STEWARD), STEWARD)


def test_accepting_the_spec_hands_the_build_to_the_engineer(settings):
    req = _to_spec(settings)
    nxt = req["assign"]["next"]
    assert nxt["stage"] == "plan" and nxt["default"] == ENGINEER  # the engineer who wrote the request
    req = cr.accept(settings, D, req["id"], STEWARD)  # spec -> plan, no one picked
    assert req["stage"] == "plan" and req["waiting_for"] == ENGINEER
    assert req["assignees"]["engineer"]["by"] == STEWARD
    assert "named Data engineer to build, verify and fix it" in req["timeline"][-3:][0]["detail"] or any(
        "named Data engineer to build, verify and fix it" in e["detail"] for e in req["timeline"])
    seen = cr.for_viewer(cr.get_request(settings, D, req["id"]), STEWARD)
    assert seen["viewer_waits"] and "The build is with Data engineer" in seen["accept_block"]
    with pytest.raises(cr.RequestError, match="The build is with Data engineer"):
        cr.accept(settings, D, req["id"], STEWARD)
    assigned = sum(e["event"] in ("assigned", "reassigned") for e in req["timeline"])
    cr.accept(settings, D, req["id"], ENGINEER)  # plan -> build
    req = accept_build(settings, D, req["id"], ENGINEER)  # build -> verify
    assert req["stage"] == "verify" and req["waiting_for"] == ENGINEER
    assert sum(e["event"] in ("assigned", "reassigned") for e in req["timeline"]) == assigned  # no noise per step
    line = next(r for r in req["verify"]["results"] if r["status"] != "passed")
    for step in (lambda: cr.confirm_check(settings, D, req["id"], line["id"], "passed", "seen", STEWARD),
                 lambda: cr.send_back(settings, D, req["id"], "change it", STEWARD),
                 lambda: cr.reopen_spec(settings, D, req["id"], "change it", STEWARD),
                 lambda: cr.write_examples(settings, D, req["id"], STEWARD)):
        with pytest.raises(cr.RequestError, match="The build is with Data engineer"):
            step()
    cr.confirm_check(settings, D, req["id"], line["id"], "passed", "seen", ENGINEER)


def test_the_steward_names_another_engineer(settings):
    req = _to_spec(settings)
    with pytest.raises(cr.RequestError, match="can only read"):
        cr.accept(settings, D, req["id"], STEWARD, assignee=VIEWER)
    req = cr.accept(settings, D, req["id"], STEWARD, assignee=ADMIN)
    assert req["waiting_for"] == ADMIN
    req = cr.assign(settings, D, req["id"], ENGINEER, ADMIN)  # the engineer hands it on, as at any hand-off
    assert req["waiting_for"] == ENGINEER


def test_a_fix_that_changes_the_spec_goes_back_to_the_steward_then_to_the_engineer(settings):
    req = _to_spec(settings)
    cr.accept(settings, D, req["id"], STEWARD)  # spec -> plan
    cr.accept(settings, D, req["id"], ENGINEER)  # plan -> build
    req = accept_build(settings, D, req["id"], ENGINEER)  # build -> verify
    with pytest.raises(cr.RequestError, match="The note is empty"):
        cr.reopen_spec(settings, D, req["id"], " ", ENGINEER)
    req = cr.reopen_spec(settings, D, req["id"], "Refunds can be zero, so the agreed rule needs a change.", ENGINEER)
    assert req["stage"] == "spec" and req["waiting_for"] == STEWARD
    assert any(e["event"] == "spec_change_asked" for e in req["timeline"])
    assert len(req["files"]["spec"]) == 2  # the agent redrafted the spec with the note
    req = _clear_spec_flags(settings, req, STEWARD)
    req = cr.accept(settings, D, req["id"], STEWARD)  # the new spec goes straight back to the engineer
    assert req["stage"] == "plan" and req["waiting_for"] == ENGINEER


# API -----------------------------------------------------------------------------------------------------

def test_people_assign_and_submit_through_the_api(client):
    client.post("/api/auth/login", json={"username": "engineer", "password": "prism"})
    assert [p["name"] for p in client.get("/api/people").json()["people"]][0] == ENGINEER
    created = client.post(f"/api/domains/{D}/requests", json={"text": TEXT}).json()
    rid = created["id"]
    r = client.post(f"/api/domains/{D}/requests/{rid}/submit", json={"assignee": STEWARD})
    assert r.status_code == 200 and r.json()["waiting_for"] == STEWARD
    assert r.json()["viewer_waits"] is True and r.json()["can_reassign"] is True  # the person who named them
    r = client.post(f"/api/domains/{D}/requests/{rid}/assign", json={"user": "Nobody"})
    assert r.status_code == 409
    client.post("/api/auth/login", json={"username": "steward", "password": "prism"})
    got = client.get(f"/api/domains/{D}/requests/{rid}").json()
    assert got["viewer_waits"] is False and got["can_accept"] is True
    r = client.post(f"/api/domains/{D}/requests/{rid}/accept", json={})
    assert r.status_code == 200 and r.json()["stage"] == "spec"
    assert client.post(f"/api/domains/{D}/requests/{rid}/accept").status_code in (200, 409)  # body is optional


def test_the_engineer_asks_for_a_spec_change_through_the_api(client, settings):
    req = _to_spec(settings)
    cr.accept(settings, D, req["id"], STEWARD)
    client.post("/api/auth/login", json={"username": "steward", "password": "prism"})
    r = client.post(f"/api/domains/{D}/requests/{req['id']}/spec-change", json={"text": "change the rule"})
    assert r.status_code == 409 and "The build is with Data engineer" in r.json()["detail"]
    client.post("/api/auth/login", json={"username": "engineer", "password": "prism"})
    r = client.post(f"/api/domains/{D}/requests/{req['id']}/spec-change", json={"text": "change the rule"})
    assert r.status_code == 200 and r.json()["stage"] == "spec" and r.json()["waiting_for"] == STEWARD


# Who acts after the spec, and who may review (D167) -------------------------------------------------------

def _drop_engineer(settings, req_id):
    """A request made before D165 has no engineer named for Plan, Build and Verify."""
    req = cr._load(settings, D, req_id)
    (req.get("assignees") or {}).pop("engineer", None)
    cr._save(settings, req)


def _clear_verify(settings, req, who):
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at it", who)
    return req


def test_a_steward_who_corrected_the_intent_can_still_review(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", ENGINEER, model="card_transaction")
    cr.submit_intent(settings, D, req["id"], ENGINEER, assignee=STEWARD)
    intent = cr.get_request(settings, D, req["id"])["current"]["intent"]
    cr.edit_file(settings, D, req["id"], "intent", intent + "\nRefunds keep their own reference.\n", STEWARD)
    req = _clear_spec_flags(settings, cr.accept(settings, D, req["id"], STEWARD), STEWARD)
    cr.accept(settings, D, req["id"], STEWARD)  # spec -> plan, the engineer named
    cr.accept(settings, D, req["id"], ENGINEER)
    req = _clear_verify(settings, accept_build(settings, D, req["id"], ENGINEER), ENGINEER)
    choices = [p["name"] for p in cr.get_request(settings, D, req["id"])["assign"]["next"]["choices"]]
    assert STEWARD in choices and ENGINEER not in choices  # shaping the need is not building it
    req = cr.accept(settings, D, req["id"], ENGINEER, assignee=STEWARD)
    assert req["stage"] == "review" and STEWARD not in req["authors"]
    assert cr.for_viewer(cr.get_request(settings, D, req["id"]), STEWARD)["viewer_waits"] is False


def test_whoever_accepted_the_build_cannot_review_it(settings):
    req = _to_spec(settings)
    req = cr.accept(settings, D, req["id"], STEWARD, assignee=ADMIN)  # the admin builds this one
    cr.accept(settings, D, req["id"], ADMIN)  # plan -> build
    req = _clear_verify(settings, accept_build(settings, D, req["id"], ADMIN), ADMIN)
    choices = [p["name"] for p in cr.get_request(settings, D, req["id"])["assign"]["next"]["choices"]]
    assert ADMIN not in choices and STEWARD in choices
    with pytest.raises(cr.RequestError, match="built this request"):
        cr.accept(settings, D, req["id"], ADMIN, assignee=ADMIN)


def test_the_person_who_accepted_the_spec_cannot_build_it(settings):
    req = _to_spec(settings)
    choices = [p["name"] for p in req["assign"]["next"]["choices"]]
    assert STEWARD not in choices and ENGINEER in choices  # the steward named to accept the spec
    with pytest.raises(cr.RequestError, match="the spec, so someone else builds it"):
        cr.accept(settings, D, req["id"], STEWARD, assignee=STEWARD)
    req = cr.accept(settings, D, req["id"], STEWARD)  # spec -> plan, the engineer named
    with pytest.raises(cr.RequestError, match="accepts the spec"):
        cr.assign(settings, D, req["id"], STEWARD, ENGINEER)
    with pytest.raises(cr.RequestError, match="cannot be left with no one"):
        cr.assign(settings, D, req["id"], "", ENGINEER)
    assert STEWARD not in [p["name"] for p in req["assign"]["current"]["choices"]]


def test_an_old_request_with_no_engineer_waits_for_one(settings):
    req = _to_spec(settings)
    req = cr.accept(settings, D, req["id"], STEWARD)  # spec -> plan
    _drop_engineer(settings, req["id"])
    seen = cr.for_viewer(cr.get_request(settings, D, req["id"]), STEWARD)
    assert seen["needs_engineer"] is True and seen["can_accept"] is False
    assert "No engineer is named" in seen["accept_block"]
    for who in (STEWARD, ENGINEER):
        with pytest.raises(cr.RequestError, match="No engineer is named"):
            cr.accept(settings, D, req["id"], who)
    req = cr.assign(settings, D, req["id"], ENGINEER, ENGINEER)  # anyone allowed names the engineer
    assert req["waiting_for"] == ENGINEER and req["needs_engineer"] is False
    assert cr.accept(settings, D, req["id"], ENGINEER)["stage"] == "build"


def test_review_sends_an_old_request_back_to_the_engineer_not_the_reviewer(settings):
    req = _to_spec(settings)
    cr.accept(settings, D, req["id"], STEWARD)
    cr.accept(settings, D, req["id"], ENGINEER)
    req = _clear_verify(settings, accept_build(settings, D, req["id"], ENGINEER), ENGINEER)
    req = cr.accept(settings, D, req["id"], ENGINEER, assignee=STEWARD)  # verify -> review
    _drop_engineer(settings, req["id"])
    req = cr.send_back(settings, D, req["id"], "Please drop pan_token.", STEWARD)
    assert req["stage"] == "build" and req["waiting_for"] == ENGINEER  # who built it before, never the reviewer
    with pytest.raises(cr.RequestError, match="The build is with Data engineer"):
        cr.accept(settings, D, req["id"], STEWARD)


def test_a_change_check_does_not_look_for_the_model_or_step_names():
    from prism.core import request_delivery as rd
    from prism.core.model_spec import ModelSpec

    spec = ModelSpec.model_validate({
        "model": "payment_gateway_base", "layer": "base", "domain": D,
        "inputs": [{"ref": "adyen_payments", "alias": "p"}],
        "key": ["event_ref"],
        "build": {"mode": "steps", "output": "out", "steps": [
            {"name": "typed", "type": "sql", "sql": "SELECT CAST(booking AS TIMESTAMP_NTZ) AS booking_ts, ref FROM p"},
            {"name": "out", "type": "sql", "sql": "SELECT ref AS event_ref, booking_ts, "
                                                  "CAST(current_timestamp() AS TIMESTAMP_NTZ) AS load_ts_utc FROM typed"}]}})
    sql, skip = rd.change_scope(spec)
    assert "TIMESTAMP_NTZ" in sql and {"payment_gateway_base", "typed", "out", "p"} <= skip
    made = rd.check_changes([
        {"change": "Add `load_ts_utc` in `payment_gateway_base`, in UTC.", "done": "yes"},
        {"change": "Cast `booking_ts` in the `typed` step to TIMESTAMP_NTZ.", "done": "yes"},
        {"change": "Add `settled_ts` to the output.", "done": "yes"}], sql, ["event_ref", "booking_ts", "load_ts_utc"],
        skip)
    assert [c["done"] for c in made] == ["yes", "yes", "no"]
    assert "`settled_ts`" in made[2]["how"]


def test_after_a_spec_change_the_engineer_who_accepts_the_spec_does_not_keep_the_build(settings):
    req = _to_spec(settings)
    req = cr.accept(settings, D, req["id"], STEWARD, assignee=ADMIN)  # the admin builds
    req = cr.reopen_spec(settings, D, req["id"], "Refunds can be zero, so the rule needs a change.", ADMIN)
    req = _clear_spec_flags(settings, cr.assign(settings, D, req["id"], ADMIN, STEWARD), ADMIN)
    with pytest.raises(cr.RequestError, match="accepts the spec, so someone else builds it"):
        cr.accept(settings, D, req["id"], ADMIN, assignee=ADMIN)
    req = cr.accept(settings, D, req["id"], ADMIN)  # no name: the build goes to someone else
    assert req["stage"] == "plan" and req["waiting_for"] not in (ADMIN, None)
