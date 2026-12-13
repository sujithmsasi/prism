"""Requests: a named person at each hand-off (D151)."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import change_requests as cr
from prism.core import llm, people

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
    req = cr.accept(settings, D, req["id"], ENGINEER)  # build -> verify
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at it", ENGINEER)
    return cr.accept(settings, D, req["id"], ENGINEER, assignee=reviewer)  # verify -> review


def test_send_to_review_names_the_reviewer_and_a_second_round_goes_back_to_them(settings):
    req = _to_review(settings, STEWARD)
    assert req["stage"] == "review" and req["waiting_for"] == STEWARD
    flag = next(f for f in req["flags"] if f["stage"] == "review" and not f.get("resolved_by"))
    with pytest.raises(cr.RequestError, match="with Data steward"):
        cr.resolve_flag(settings, D, req["id"], flag["id"], "fine", ADMIN)
    with pytest.raises(cr.RequestError, match="with Data steward"):
        cr.send_back(settings, D, req["id"], "Please drop pan_token.", ADMIN)
    req = cr.send_back(settings, D, req["id"], "Please drop pan_token.", STEWARD)
    assert req["stage"] == "build"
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
    req = cr.assign(settings, D, req["id"], "", ENGINEER)  # the person who named them can clear it
    assert req["waiting_for"] is None
    kinds = [e["event"] for e in req["timeline"]]
    assert kinds.count("assigned") == 1 and kinds.count("reassigned") == 3
    with pytest.raises(cr.RequestError, match="not named here"):
        cr.assign(settings, D, req["id"], STEWARD, ENGINEER, stage="plan")


def test_the_requests_list_says_who_it_waits_for(settings):
    req = cr.create_request(settings, D, TEXT, ENGINEER)
    cr.submit_intent(settings, D, req["id"], ENGINEER, assignee=STEWARD)
    row = cr.list_requests(settings, D)[0]
    assert row["waiting_for"] == STEWARD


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
