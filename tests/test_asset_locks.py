"""Asset locks: a published asset changes only through a request (or a lead's opening); a new asset is locked to its
creator; the lock holder alone changes it; hand-over and admin release (D171)."""

import json
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import access, asset_locks, auth, catalog, llm, modelling, run_groups, workflows
from prism.core import change_requests as cr

D = "finance_accounting"
MODEL, OBJ, FLOW = "card_transaction", "adyen_settlement_detail", "card_activity_daily"
PO, LEAD, ENG, ENG2 = "Product owner", "Data engineering lead", "Data engineer", "Second engineer"
STEWARD, ADMIN, SCI = "Data steward", "Platform admin", "Data scientist"
TEXT = "Fix the description of card_transaction; one row per transaction; ready by 06:00 UTC."


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})


@contextmanager
def as_user(name):
    """A change made through the API by a signed-in person."""
    token = auth.current_user.set({"name": name, "username": name})
    try:
        with asset_locks.web_call():
            yield
    finally:
        auth.current_user.reset(token)


def _copy(settings, name="card_copy"):
    data = modelling.load_model(settings, D, MODEL)[0].model_dump(exclude_none=True)
    return {**data, "model": name}


def test_with_the_prism_sign_in_users_nothing_is_locked(settings):
    with as_user(STEWARD):
        modelling.save_model(settings, D, _copy(settings, MODEL))
    assert asset_locks.lock_of(settings, "model", D, MODEL) is None


def test_a_published_model_is_read_only_and_a_new_one_is_locked_to_its_maker(settings):
    access.set_source(settings, "mock")
    with as_user(ENG), pytest.raises(asset_locks.LockError, match="published, so it is read-only.*raise a request"):
        modelling.save_model(settings, D, _copy(settings, MODEL))
    with as_user(STEWARD), pytest.raises(asset_locks.LockError, match="Only a data engineer or the data engineering"):
        modelling.save_model(settings, D, _copy(settings))
    with as_user(ENG):
        modelling.save_model(settings, D, _copy(settings))
    lock = asset_locks.lock_of(settings, "model", D, "card_copy")
    assert lock["owner"] == ENG and lock["reason"] == "new"
    with as_user(ENG2), pytest.raises(asset_locks.LockError, match="Data engineer has been making it as a new asset"):
        modelling.save_model(settings, D, _copy(settings))
    with as_user(ENG2), pytest.raises(asset_locks.LockError):
        modelling.discard_draft(settings, D, "card_copy")
    with as_user(ENG):
        modelling.publish_model(settings, D, "card_copy")
    assert asset_locks.lock_of(settings, "model", D, "card_copy") is None  # first publish: now read-only
    with as_user(ENG), pytest.raises(asset_locks.LockError, match="published"):
        modelling.save_model(settings, D, _copy(settings))
    view = asset_locks.page(settings, "model", D, "card_copy", ENG)
    assert view["can_edit"] is False and [e["event"] for e in view["history"]] == ["released", "locked"]


def test_someone_not_signed_in_changes_nothing(settings):
    access.set_source(settings, "mock")
    with asset_locks.web_call(), pytest.raises(asset_locks.LockError, match="Sign in first"):
        modelling.save_model(settings, D, _copy(settings))


def test_a_request_locks_its_model_to_the_engineer_until_it_is_dropped(settings):
    access.set_source(settings, "mock")
    req = cr.create_request(settings, D, TEXT, PO, model=MODEL, kind="minor_fix")
    req = cr.submit_intent(settings, D, req["id"], PO, assignee=ENG)  # a Minor fix goes straight to Build
    lock = asset_locks.lock_of(settings, "model", D, MODEL)
    assert lock["owner"] == ENG and lock["request"] == req["id"]
    with as_user(ENG2), pytest.raises(asset_locks.LockError, match=f"Data engineer has been changing it in {req['id']}"):
        modelling.save_model(settings, D, _copy(settings, MODEL))
    with as_user(ENG):  # the engineer can edit the draft on the Models page too
        modelling.save_model(settings, D, _copy(settings, MODEL))
    cr.assign(settings, D, req["id"], ENG2, ENG)  # the engineer hands the build over
    assert asset_locks.lock_of(settings, "model", D, MODEL)["owner"] == ENG2
    with as_user(ENG2), pytest.raises(asset_locks.LockError, match="Change the engineer on"):
        asset_locks.hand_over(settings, "model", D, MODEL, ENG, ENG2)
    cr.delete_request(settings, D, req["id"], PO, model_draft="remove")
    assert asset_locks.lock_of(settings, "model", D, MODEL) is None


def test_a_second_request_waits_for_the_first_ones_lock(settings):
    access.set_source(settings, "mock")
    with as_user(ENG):
        modelling.save_model(settings, D, _copy(settings))  # a new model, locked to the engineer
    req = cr.create_request(settings, D, TEXT, PO, model="card_copy", kind="minor_fix")
    with pytest.raises(cr.RequestError, match="card_copy is locked: Data engineer has been making it as a new asset"):
        cr.submit_intent(settings, D, req["id"], PO, assignee=ENG2)


def test_the_lead_opens_a_published_ingestion_object_for_an_engineer(settings):
    access.set_source(settings, "mock")
    with as_user(ENG), pytest.raises(asset_locks.LockError, match="ask the data engineering technical lead to open it"):
        catalog.start_draft(settings, D, OBJ)
    with pytest.raises(asset_locks.LockError, match="Only the data engineering technical lead"):
        asset_locks.open_for_change(settings, "object", D, OBJ, ENG, "New column from the bank.", ENG)
    with pytest.raises(asset_locks.LockError, match="not a data engineer"):
        asset_locks.open_for_change(settings, "object", D, OBJ, STEWARD, "New column from the bank.", LEAD)
    with pytest.raises(asset_locks.LockError, match="changes only through a request"):
        asset_locks.open_for_change(settings, "model", D, MODEL, ENG, "New column from the bank.", LEAD)
    view = asset_locks.open_for_change(settings, "object", D, OBJ, ENG, "New column from the bank.", LEAD)
    assert view["lock"]["owner"] == ENG and view["lock"]["reason"] == "opened"
    with as_user(ENG2), pytest.raises(asset_locks.LockError, match="opened by the lead"):
        catalog.start_draft(settings, D, OBJ)
    with as_user(ENG):
        draft = catalog.start_draft(settings, D, OBJ)
        spec = {**draft["spec"], "description": "Settlement details, one row per line of the report."}
        catalog.save_draft(settings, draft["id"], spec)
        catalog.approve_draft(settings, draft["id"])
        catalog.publish_draft(settings, draft["id"])
    assert asset_locks.lock_of(settings, "object", D, OBJ) is None
    events = [e["event"] for e in asset_locks.page(settings, "object", D, OBJ, LEAD)["history"]]
    assert events == ["released", "locked"]


def test_the_lead_is_told_to_open_it_and_not_sent_to_themselves(settings):
    access.set_source(settings, "mock")
    with as_user(LEAD), pytest.raises(asset_locks.LockError, match="you can open it for an engineer") as refused:
        catalog.start_draft(settings, D, OBJ)
    assert "Press Open for a change" in str(refused.value) and "ask the" not in str(refused.value)
    assert "you can open it for an engineer" in asset_locks.page(settings, "object", D, OBJ, LEAD)["why"]
    assert "ask the data engineering technical lead" in asset_locks.page(settings, "object", D, OBJ, ENG)["why"]
    # Once it is locked to someone, nobody can open it again: the way forward is that person.
    view = asset_locks.open_for_change(settings, "object", D, OBJ, ENG, "New column from the bank.", LEAD)
    assert "ask Data engineer to hand it over" in view["why"] and "open it for you" not in view["why"]


def test_the_lead_opens_it_for_themselves_only_when_no_engineer_is_available(settings):
    access.set_source(settings, "mock")
    why = "Set the speed for this table."
    assert asset_locks.page(settings, "object", D, OBJ, LEAD)["open_self"] == LEAD
    assert asset_locks.page(settings, "object", D, OBJ, ENG)["open_self"] is None
    with pytest.raises(asset_locks.LockError, match="Say why no engineer is available"):
        asset_locks.open_for_change(settings, "object", D, OBJ, LEAD, why, LEAD)
    with pytest.raises(asset_locks.LockError, match="Say why it must change"):
        asset_locks.open_for_change(settings, "object", D, OBJ, LEAD, "", LEAD, "Both engineers are on leave.")
    with pytest.raises(asset_locks.LockError, match="not a data engineer"):  # another lead is not a way round
        asset_locks.open_for_change(settings, "object", D, OBJ, "Data science lead", why, LEAD, "Both are on leave.")
    with pytest.raises(asset_locks.LockError, match="changes only through a request"):
        asset_locks.open_for_change(settings, "model", D, MODEL, LEAD, why, LEAD, "Both engineers are on leave.")
    view = asset_locks.open_for_change(settings, "object", D, OBJ, LEAD, why, LEAD, "Both engineers are on leave.")
    assert view["can_edit"] and view["can_hand_over"] and view["lock"]["owner"] == LEAD
    assert view["history"][0]["note"] == f"{why} No engineer available: Both engineers are on leave."
    with as_user(ENG), pytest.raises(asset_locks.LockError, match="Data engineering lead has been changing it"):
        catalog.start_draft(settings, D, OBJ)
    with as_user(LEAD):
        draft = catalog.start_draft(settings, D, OBJ)
        catalog.save_draft(settings, draft["id"], {**draft["spec"], "description": "Settlement details, one row per line."})
        catalog.approve_draft(settings, draft["id"])
        catalog.publish_draft(settings, draft["id"])
    assert asset_locks.lock_of(settings, "object", D, OBJ) is None
    with as_user(LEAD), pytest.raises(asset_locks.LockError, match="read-only"):  # open once, change once
        catalog.start_draft(settings, D, OBJ)


def _change(settings, text):
    draft = catalog.start_draft(settings, D, OBJ)
    catalog.save_draft(settings, draft["id"], {**draft["spec"], "description": text})
    catalog.approve_draft(settings, draft["id"])
    return catalog.publish_draft(settings, draft["id"])


def _sent(settings, name, **entry):
    """A pull request PRISM opened in the domain repository, as Publish to domain repo records it."""
    path = settings.warehouse / "_prism" / "domain_publish" / D / f"{name}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"publishes": [{"version": 2, "number": 7, **entry}]}), encoding="utf-8")


def test_a_published_change_can_be_corrected_until_it_is_sent(settings):
    access.set_source(settings, "mock")
    _sent(settings, OBJ, opened_at="2026-01-01T00:00:00+00:00")  # an older version was sent; that does not count
    asset_locks.open_for_change(settings, "object", D, OBJ, ENG, "New column from the bank.", LEAD)
    with as_user(ENG):
        _change(settings, "First try.")
        with pytest.raises(asset_locks.LockError, match="you can open it again to correct it"):
            catalog.start_draft(settings, D, OBJ)
    assert asset_locks.page(settings, "object", D, OBJ, ENG)["can_correct"]
    assert not asset_locks.page(settings, "object", D, OBJ, ENG2)["can_correct"]
    with pytest.raises(asset_locks.LockError, match="Only the person who made the last change"):
        asset_locks.correct(settings, "object", D, OBJ, "Wrong column name.", ENG2)
    with pytest.raises(asset_locks.LockError, match="Say what must be corrected"):
        asset_locks.correct(settings, "object", D, OBJ, "", ENG)
    view = asset_locks.correct(settings, "object", D, OBJ, "Wrong column name.", ENG)
    assert view["can_edit"] and view["lock"]["reason"] == "correction" and not view["can_correct"]
    assert "correcting it" in asset_locks.page(settings, "object", D, OBJ, ENG2)["why"]
    with as_user(ENG):
        assert _change(settings, "Second try.")["published_version"] == 3
    assert asset_locks.page(settings, "object", D, OBJ, ENG)["can_correct"]  # and again, while it is not sent
    _sent(settings, OBJ, opened_at="2099-01-01T00:00:00+00:00")
    assert not asset_locks.page(settings, "object", D, OBJ, ENG)["can_correct"]
    with pytest.raises(asset_locks.LockError, match="already sent to the domain repository"):
        asset_locks.correct(settings, "object", D, OBJ, "Wrong column name.", ENG)


def test_a_change_sent_with_its_run_group_is_sent(settings):
    access.set_source(settings, "mock")
    asset_locks.open_for_change(settings, "object", D, OBJ, ENG, "New column from the bank.", LEAD)
    with as_user(ENG):
        _change(settings, "First try.")
    _sent(settings, "_run_groups/other", opened_at="2099-01-01T00:00:00+00:00", members=["something_else"])
    assert asset_locks.page(settings, "object", D, OBJ, ENG)["can_correct"]
    _sent(settings, "_run_groups/daily", opened_at="2099-01-01T00:00:00+00:00", members=[OBJ])
    assert not asset_locks.page(settings, "object", D, OBJ, ENG)["can_correct"]


def test_only_a_published_change_can_be_corrected(settings):
    access.set_source(settings, "mock")
    assert not asset_locks.page(settings, "object", D, OBJ, ENG)["can_correct"]  # nobody changed it here
    asset_locks.open_for_change(settings, "object", D, OBJ, ENG, "New column from the bank.", LEAD)
    asset_locks.hand_over(settings, "object", D, OBJ, ENG2, ENG)
    with as_user(ENG2):
        _change(settings, "First try.")
    assert asset_locks.page(settings, "object", D, OBJ, ENG2)["can_correct"]  # the last person who held it
    assert not asset_locks.page(settings, "object", D, OBJ, ENG)["can_correct"]
    asset_locks.open_for_change(settings, "object", D, OBJ, ENG, "Another change.", LEAD)
    with as_user(ENG):
        catalog.discard_draft(settings, catalog.start_draft(settings, D, OBJ)["id"])
    assert not asset_locks.page(settings, "object", D, OBJ, ENG)["can_correct"]
    with as_user(ENG):
        modelling.save_model(settings, D, _copy(settings))
        modelling.publish_model(settings, D, "card_copy")
    assert not asset_locks.page(settings, "model", D, "card_copy", ENG)["can_correct"]  # a model needs a request
    with pytest.raises(asset_locks.LockError, match="changes only through a request"):
        asset_locks.correct(settings, "model", D, "card_copy", "Wrong column name.", ENG)


def test_hand_over_and_the_admin_release(settings):
    access.set_source(settings, "mock")
    with as_user(ENG):
        modelling.save_model(settings, D, _copy(settings))
    with pytest.raises(asset_locks.LockError, match="Only Data engineer or a platform admin"):
        asset_locks.hand_over(settings, "model", D, "card_copy", ENG2, STEWARD)
    asset_locks.hand_over(settings, "model", D, "card_copy", ENG2, ENG)
    with as_user(ENG2):
        modelling.save_model(settings, D, _copy(settings))
    with pytest.raises(asset_locks.LockError, match="Only the person who holds it, or a platform admin"):
        asset_locks.release(settings, "model", D, "card_copy", "They are away this week.", ENG)
    with pytest.raises(asset_locks.LockError, match="Say why the lock goes"):
        asset_locks.release(settings, "model", D, "card_copy", "", ADMIN)
    view = asset_locks.release(settings, "model", D, "card_copy", "Second engineer is away this week.", ADMIN)
    assert view["lock"] is None and view["history"][0]["note"] == "Second engineer is away this week."


def test_workflows_follow_the_lock_too(settings):
    access.set_source(settings, "mock")
    data = workflows.load_workflow(settings, D, FLOW)[0].model_dump(mode="json", exclude_none=True)
    with as_user(ENG), pytest.raises(asset_locks.LockError, match="Workflow card_activity_daily is published"):
        workflows.save_draft(settings, D, FLOW, data)
    asset_locks.open_for_change(settings, "workflow", D, FLOW, ENG, "Add the refunds model.", LEAD)
    with as_user(ENG):
        workflows.save_draft(settings, D, FLOW, {**data, "description": "Card activity, every morning."})
        workflows.discard_draft(settings, D, FLOW)
    assert asset_locks.lock_of(settings, "workflow", D, FLOW) is None


def test_the_api_shows_the_lock_and_refuses_with_409(settings, tmp_path):
    access.set_source(settings, "mock")
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    assert client.post("/api/auth/login", json={"username": "e100101", "password": auth.DEFAULT_PASSWORD}).status_code == 200
    got = client.get(f"/api/domains/{D}/locks/model/{MODEL}").json()
    assert got["enforced"] and got["can_edit"] is False and "published" in got["why"]
    refused = client.put(f"/api/domains/{D}/models/{MODEL}", json={"spec": _copy(settings, MODEL)})
    assert refused.status_code == 409 and "read-only" in refused.json()["detail"]
    assert client.post("/api/auth/login", json={"username": "e100251", "password": auth.DEFAULT_PASSWORD}).status_code == 200
    opened = client.post(f"/api/domains/{D}/locks/object/{OBJ}/open", json={"engineer": ENG, "reason": "A new column."})
    assert opened.status_code == 200 and opened.json()["lock"]["owner"] == ENG
    assert client.get(f"/api/domains/{D}/locks").json()[0]["name"] == OBJ
    alone = client.post(f"/api/domains/{D}/locks/workflow/{FLOW}/open", json={
        "engineer": LEAD, "reason": "Add the refunds model.", "no_engineer": "Both engineers are on leave."})
    assert alone.status_code == 200 and alone.json()["can_edit"]
    refused = client.post(f"/api/domains/{D}/locks/run_group/adyen/correct", json={"reason": "Wrong name."})
    assert refused.status_code == 409
    assert client.get(f"/api/domains/{D}/locks/nothing/{OBJ}").status_code == 404


def _live_emergency(settings):
    """An Emergency on card_transaction, built by the engineer and made live from Verify."""
    req = cr.create_request(settings, D, TEXT, PO, model=MODEL, kind="emergency")
    req = cr.submit_intent(settings, D, req["id"], PO, assignee=ENG)
    for f in [f for f in req["flags"] if f["stage"] == "build" and not f.get("resolved_by")]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "Checked; it is safe to go on", ENG)
    req = cr.accept(settings, D, req["id"], ENG)
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at it", ENG)
    return cr.accept(settings, D, req["id"], ENG)


def test_going_live_lets_the_requests_lock_go(settings):
    access.set_source(settings, "mock")
    req = _live_emergency(settings)
    assert req["stage"] == "live" and asset_locks.lock_of(settings, "model", D, MODEL) is None
    history = asset_locks.page(settings, "model", D, MODEL, ENG)["history"]
    assert history[0]["event"] == "released" and history[0]["note"] == "the request is live"


def test_outside_the_request_its_engineer_only_edits_the_draft(settings):
    access.set_source(settings, "mock")
    req = cr.create_request(settings, D, TEXT, PO, model=MODEL, kind="minor_fix")
    cr.submit_intent(settings, D, req["id"], PO, assignee=ENG)
    for who in (ENG, LEAD):
        with as_user(who), pytest.raises(modelling.ModelError, match=f"{req['id']} is changing card_transaction"):
            modelling.publish_model(settings, D, MODEL)
    with as_user(ENG), pytest.raises(modelling.ModelError, match=f"{req['id']} is changing card_transaction"):
        modelling.delete_model(settings, D, MODEL)
    with as_user(ENG), pytest.raises(asset_locks.LockError, match="Only the request publishes it"):  # the lock too
        asset_locks.guard(settings, "model", D, MODEL, published=True, action="delete")


def test_a_roll_back_does_not_give_its_raiser_the_model(settings):
    access.set_source(settings, "mock")
    live = _live_emergency(settings)
    with as_user(PO):
        back = cr.rollback_request(settings, D, live["id"], "The fix broke the morning totals.", PO)
    lock = asset_locks.lock_of(settings, "model", D, MODEL)
    assert lock["request"] == back["id"] and lock["owner"] is None
    with as_user(PO), pytest.raises(asset_locks.LockError, match="no engineer is named yet"):
        modelling.save_model(settings, D, _copy(settings, MODEL))
    with as_user(PO), pytest.raises(asset_locks.LockError):
        modelling.discard_draft(settings, D, MODEL)


def test_a_data_scientist_makes_a_mart_model_and_an_engineer_does_not(settings):
    access.set_source(settings, "mock")
    mart = {**_copy(settings, "card_mart"), "layer": "mart"}
    with as_user(ENG), pytest.raises(asset_locks.LockError, match="Only a data scientist or the data science lead"):
        modelling.save_model(settings, D, mart)
    with as_user(SCI):
        modelling.save_model(settings, D, mart)
    assert asset_locks.lock_of(settings, "model", D, "card_mart")["owner"] == SCI


def test_a_refused_save_locks_nothing(settings):
    access.set_source(settings, "mock")
    bad = {**_copy(settings), "inputs": [{"kind": "object", "ref": "no_such_object", "alias": "x"}]}
    with as_user(ENG), pytest.raises(modelling.ModelError):
        modelling.save_model(settings, D, bad)
    assert asset_locks.lock_of(settings, "model", D, "card_copy") is None


def test_only_the_named_person_asks_the_agent_for_a_missing_file(settings):
    access.set_source(settings, "mock")
    req = cr.create_request(settings, D, TEXT, PO, model=MODEL, kind="minor_fix")
    req = cr.submit_intent(settings, D, req["id"], PO, assignee=ENG)
    with pytest.raises(cr.RequestError):
        cr.draft_stage(settings, D, req["id"], STEWARD)


def test_a_failed_step_does_not_keep_a_lock(settings, monkeypatch):
    access.set_source(settings, "mock")
    req = cr.create_request(settings, D, TEXT, PO, model=MODEL, kind="minor_fix")

    def broken(*_a, **_k):
        raise RuntimeError("the agent stopped")

    monkeypatch.setattr(cr, "_build_turn", broken)
    with pytest.raises(RuntimeError):
        cr.submit_intent(settings, D, req["id"], PO, assignee=ENG)
    assert cr.get_request(settings, D, req["id"])["stage"] == "capture"
    assert asset_locks.lock_of(settings, "model", D, MODEL) is None


def test_a_new_run_group_is_locked_to_its_maker_and_a_lead_may_publish_it(settings):
    access.set_source(settings, "mock")
    data = {"name": "daily_small", "domain": D, "members": ["paninfo", "onetimetransaction"]}
    with as_user(STEWARD), pytest.raises(asset_locks.LockError, match="can create a new run group"):
        run_groups.save_draft(settings, D, "daily_small", data)
    with as_user(ENG):
        run_groups.save_draft(settings, D, "daily_small", data)
    with as_user(ENG2), pytest.raises(asset_locks.LockError):
        run_groups.publish(settings, D, "daily_small")
    with as_user(LEAD):  # the lead approves and publishes someone else's work
        run_groups.publish(settings, D, "daily_small")
    assert asset_locks.lock_of(settings, "run_group", D, "daily_small") is None
    with as_user(ENG), pytest.raises(asset_locks.LockError, match="Run group daily_small is published"):
        run_groups.delete_group(settings, D, "daily_small")


def test_a_renamed_asset_keeps_its_lock_and_history(settings):
    access.set_source(settings, "mock")
    with as_user(ENG):
        modelling.save_model(settings, D, _copy(settings))
    asset_locks.renamed(settings, "model", D, "card_copy", "card_copy_2")
    assert asset_locks.lock_of(settings, "model", D, "card_copy") is None
    assert asset_locks.lock_of(settings, "model", D, "card_copy_2")["owner"] == ENG
    assert asset_locks.page(settings, "model", D, "card_copy_2", ENG)["history"][0]["event"] == "locked"
