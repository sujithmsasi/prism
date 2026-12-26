"""Requests: each step is locked to a role from directory groups, mock directory, Access page, Make it live (D169)."""

import csv
import io
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import access, auth, llm, people
from prism.core import change_requests as cr
from tests.request_helpers import accept_build, decide_build_flags

D = "finance_accounting"
PO, LEAD, ENG, ENG2 = "Product owner", "Data engineering lead", "Data engineer", "Second engineer"
SCI, SCI_LEAD, ADMIN, VIEWER = "Data scientist", "Data science lead", "Platform admin", "Read-only viewer"
SAFE = "Checked with the data owner; it is safe to go on"


@pytest.fixture(autouse=True)
def mock_directory(settings, monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})
    access.set_source(settings, "mock")


def _decide(settings, req, who):
    for f in req["flags"]:
        if f.get("stage") == req["stage"] and not f.get("resolved_by"):
            req = cr.resolve_flag(settings, D, req["id"], f["id"], SAFE if f["severity"] == "high" else "ok", who)
    return req


def _to_spec(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", PO, model="card_transaction")
    req = cr.submit_intent(settings, D, req["id"], PO, assignee=LEAD)
    req = _decide(settings, req, LEAD)
    return cr.accept(settings, D, req["id"], LEAD, assignee=LEAD)  # intent -> spec, with the lead


def _to_review(settings):
    req = _decide(settings, _to_spec(settings), LEAD)
    req = cr.accept(settings, D, req["id"], LEAD, assignee=ENG)  # spec -> plan, the engineer builds
    req = cr.accept(settings, D, req["id"], ENG)  # plan -> build
    req = accept_build(settings, D, req["id"], ENG)  # build -> verify
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at it", ENG)
    req = cr.accept(settings, D, req["id"], ENG)  # verify -> review
    assert req["stage"] == "review"
    return _decide(settings, req, LEAD)


def test_the_mock_directory_lists_people_with_roles_from_their_groups(settings):
    everyone = people.list_people(settings, D)
    assert all(re.fullmatch(r"e\d{6}", p["id"]) for p in everyone)
    eng = next(p for p in everyone if p["name"] == ENG)
    assert eng["roles"] == ["engineer"] and eng["role"] == "engineer"
    groups = {g["name"]: g for g in access.groups_view(settings)}
    assert groups["PRISM-FINANCE-ACCOUNTING-ENGINEER"]["role"] == "engineer"
    assert groups["PRISM-ADMIN"]["domain"] is None


def test_mock_users_sign_in_with_their_employee_id_and_their_groups_show_active(settings):
    user, _token = auth.sign_in(settings, "e100101", auth.DEFAULT_PASSWORD)
    assert user["name"] == ENG and user["role"] == "engineer"
    groups = {g["name"]: g["status"] for g in access.groups_view(settings)}
    assert groups["PRISM-FINANCE-ACCOUNTING-ENGINEER"] == "Active"
    assert groups["PRISM-FINANCE-ACCOUNTING-DE-LEAD"] == "Proposed"


def test_only_owners_of_a_need_raise_a_request(settings):
    for who in (ADMIN, VIEWER):
        with pytest.raises(cr.RequestError, match="cannot raise a request"):
            cr.create_request(settings, D, "Refunds show as negative amounts.", who, model="card_transaction")
    assert cr.create_request(settings, D, "Refunds show as negative amounts.", PO, model="card_transaction")


def test_only_the_area_lead_accepts_the_spec(settings):
    req = _to_spec(settings)
    assert req["assign"]["current"]["stage"] == "spec"
    assert [p["name"] for p in req["assign"]["current"]["choices"]] == [LEAD]
    with pytest.raises(cr.RequestError, match="not a data engineering technical lead"):
        cr.assign(settings, D, req["id"], ENG, ADMIN)
    with pytest.raises(cr.RequestError, match="cannot accept the spec"):
        cr.accept(settings, D, req["id"], ENG)


def test_the_engineer_for_a_base_model_is_an_engineer_and_for_a_mart_a_data_scientist(settings):
    req = _to_spec(settings)
    assert {p["name"] for p in req["assign"]["next"]["choices"]} == {ENG, ENG2}
    data = cr._load(settings, D, req["id"])
    data["layer"] = "mart"
    cr._save(settings, data)
    req = cr.get_request(settings, D, req["id"])
    assert {p["name"] for p in req["assign"]["next"]["choices"]} == {SCI}
    assert [p["name"] for p in req["assign"]["current"]["choices"]] == [SCI_LEAD]


def test_the_admin_cannot_approve_and_the_lead_can(settings):
    req = _to_review(settings)
    with pytest.raises(cr.RequestError, match="cannot approve at Review"):
        cr.accept(settings, D, req["id"], ADMIN)
    assert cr.for_viewer(cr.get_request(settings, D, req["id"]), ADMIN)["can_accept"] is False
    req = cr.accept(settings, D, req["id"], LEAD)
    assert req["approved"]["by"] == LEAD


def test_approval_hands_the_request_back_to_the_engineer_who_makes_it_live(settings):
    req = cr.accept(settings, D, _to_review(settings)["id"], LEAD)
    assert req["stage"] == "review" and req["releasing"] and req["waiting_for"] == ENG
    assert req["assign"]["current"]["title"] == "Make it live"
    with pytest.raises(cr.RequestError, match="approved and waits to be made live"):
        cr.send_back(settings, D, req["id"], "one more thing", LEAD)
    with pytest.raises(cr.RequestError, match="cannot make it live"):
        cr.accept(settings, D, req["id"], LEAD)
    assert cr.for_viewer(cr.get_request(settings, D, req["id"]), ENG)["can_accept"] is True
    req = cr.accept(settings, D, req["id"], ENG)
    assert req["stage"] == "live" and req["live"]["by"] == ENG
    assert any(e["event"] == "made_live" for e in req["timeline"])


def test_the_engineer_hands_make_it_live_to_another_engineer(settings):
    req = cr.accept(settings, D, _to_review(settings)["id"], LEAD)
    with pytest.raises(cr.RequestError, match="not a data engineer"):
        cr.assign(settings, D, req["id"], PO, ENG)
    req = cr.assign(settings, D, req["id"], ENG2, ENG)
    assert req["waiting_for"] == ENG2
    assert any("named Second engineer to make it live" in e["detail"] for e in req["timeline"])
    with pytest.raises(cr.RequestError, match="makes it live"):
        cr.accept(settings, D, req["id"], ENG)
    assert cr.accept(settings, D, req["id"], ENG2)["stage"] == "live"


def test_with_the_prism_sign_in_users_the_old_rules_stay(settings):
    access.set_source(settings, "prism")
    req = cr.create_request(settings, D, "Refunds show as negative amounts.", "Platform admin", model="card_transaction")
    assert req["people"] is None and "people" not in cr.for_viewer(req, "Platform admin")


def test_in_role_mode_someone_not_signed_in_or_unknown_cannot_act(settings):
    with pytest.raises(cr.RequestError, match="Sign in"):
        cr.create_request(settings, D, "Refunds show as negative amounts.", None, model="card_transaction")
    req = _to_spec(settings)
    for who in (None, "Someone else"):
        with pytest.raises(cr.RequestError):
            cr.accept(settings, D, req["id"], who)
    import json
    saved = json.loads((cr._dir(settings, D, req["id"]) / "request.json").read_text(encoding="utf-8"))
    assert "people" not in saved  # the roles map is worked out on each load, never stored


def test_the_company_directory_cannot_be_picked_until_it_is_connected(settings):
    with pytest.raises(access.AccessError, match="not connected yet"):
        access.set_source(settings, "directory")


def test_a_draft_changed_after_approval_cannot_go_live_and_the_approval_can_be_taken_back(settings):
    from prism.core import modelling
    req = cr.accept(settings, D, _to_review(settings)["id"], LEAD)
    data = modelling.load_model(settings, D, "card_transaction")[0].model_dump(exclude_none=True)
    data["description"] = "Changed after approval."
    modelling.save_model(settings, D, data)
    with pytest.raises(cr.RequestError, match="changed after it was approved"):
        cr.accept(settings, D, req["id"], ENG)
    with pytest.raises(cr.RequestError, match="Only Data engineer"):
        cr.withdraw_approval(settings, D, req["id"], "The description changed after approval.", ENG2)
    req = cr.withdraw_approval(settings, D, req["id"], "The description changed after approval.", ENG)
    assert not req["releasing"] and not req.get("approved") and req["waiting_for"] == LEAD
    req = cr.accept(settings, D, req["id"], LEAD)  # the lead approves the draft as it is now
    assert cr.accept(settings, D, req["id"], ENG)["stage"] == "live"


def test_the_approver_cannot_take_make_it_live(settings):
    req = cr.accept(settings, D, _to_review(settings)["id"], LEAD)
    with pytest.raises(cr.RequestError, match="Only Data engineer or a platform admin"):
        cr.assign(settings, D, req["id"], ENG2, LEAD)
    assert cr.assign(settings, D, req["id"], ENG2, ADMIN)["waiting_for"] == ENG2


def test_groups_go_proposed_sent_created_and_the_csv_lists_every_group(settings):
    names = [g["name"] for g in access.groups_view(settings)]
    view = access.mark_sent(settings, names[:2])
    assert [g["status"] for g in view["groups"][:3]] == ["Sent to IS", "Sent to IS", "Proposed"]
    view = access.set_real_name(settings, names[0], "  CORP-PRISM-ADMINS ")
    assert view["groups"][0]["status"] == "Created" and view["groups"][0]["real_name"] == "CORP-PRISM-ADMINS"
    with pytest.raises(access.AccessError, match="does not propose"):
        access.mark_sent(settings, ["NOT-A-GROUP"])
    with pytest.raises(access.AccessError, match="no commas"):
        access.set_real_name(settings, names[0], "a,b")
    rows = list(csv.DictReader(io.StringIO(access.groups_csv(settings))))
    assert [r["proposed_group"] for r in rows] == names
    assert rows[0]["real_group"] == "CORP-PRISM-ADMINS" and rows[0]["domain"] == "all domains"


def test_the_access_page_api_and_who_may_change_it(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    got = client.get("/api/access").json()
    assert got["source"] == "mock" and got["role_mode"] is True and got["mock_users"]
    first = got["groups"][0]["name"]
    nobody = client.put("/api/access/source", json={"source": "prism"})  # not signed in: cannot switch roles off
    assert nobody.status_code == 403 and "Sign in" in nobody.text
    assert client.post("/api/auth/login", json={"username": "e100101", "password": auth.DEFAULT_PASSWORD}).status_code == 200
    refused = client.put(f"/api/access/groups/{first}", json={"real_name": "X"})
    assert refused.status_code == 403 and "platform admin or the data governance lead" in refused.text
    assert client.post("/api/auth/login", json={"username": "e100271", "password": auth.DEFAULT_PASSWORD}).status_code == 200
    ok = client.put(f"/api/access/groups/{first}", json={"real_name": "CORP-ADMINS"})
    assert ok.status_code == 200 and ok.json()["groups"][0]["status"] == "Created"
    assert client.post("/api/access/groups/sent", json={"names": [first]}).status_code == 200
    out = client.get("/api/access/groups.csv")
    assert out.status_code == 200 and out.headers["content-type"].startswith("text/csv")
    assert "proposed_group" in out.text and first in out.text
    assert client.put("/api/access/source", json={"source": "nobody"}).status_code == 422
    assert client.put("/api/access/source", json={"source": "prism"}).json()["source"] == "prism"


def test_decide_build_flags_helper_still_works_for_the_named_engineer(settings):
    req = _decide(settings, _to_spec(settings), LEAD)
    req = cr.accept(settings, D, req["id"], LEAD, assignee=ENG)
    req = cr.accept(settings, D, req["id"], ENG)
    with pytest.raises(cr.RequestError, match="The build is with Data engineer"):
        decide_build_flags(settings, D, req["id"], ENG2)


def test_the_web_app_has_a_name_for_every_role(settings):
    """A role with no name in the web app shows as a blank in the account menu and on the sign-in page."""
    text = (Path(__file__).parents[1] / "web/src/workspace.ts").read_text(encoding="utf-8")
    labels = text.split("export const ROLE_LABEL", 1)[1].split("};", 1)[0]
    assert set(re.findall(r"^  (\w+): ", labels, re.M)) == set(auth.ROLES)
