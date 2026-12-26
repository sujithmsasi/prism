"""Requests: capture, intent review and spec for model work, and the Jira/Confluence mock (D134)."""

import json
import re

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import change_requests as cr
from prism.core import llm, request_agent, request_delivery, settings_store, work_items
from tests.request_helpers import accept_build

D = "finance_accounting"
TEXT = "I need the settled amount per merchant per day for the reconciliation team"


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


# Jira and Confluence mock ------------------------------------------------------------------------------

def test_mock_is_the_default_and_answers_synthetic_stories(settings):
    view = work_items.view(settings)
    assert view["jira"]["mode"] == "mock" and view["confluence"]["mode"] == "mock"
    assert [s["key"] for s in work_items.search_stories(settings, "merchant")] == ["FIN-101", "FIN-103"]
    story = work_items.fetch_story(settings, "fin-101")
    assert story["key"] == "FIN-101" and story["source"]["server"] == "mock"
    assert work_items.fetch_page(settings, "CONF-2002")["title"] == "Card data handling rules"
    with pytest.raises(work_items.WorkItemsError, match="not a Jira key"):
        work_items.fetch_story(settings, "nope")
    with pytest.raises(work_items.WorkItemsError, match="not found"):
        work_items.fetch_story(settings, "FIN-999")


def test_settings_validate_and_never_store_a_token(settings, monkeypatch):
    with pytest.raises(work_items.WorkItemsError, match="https://"):
        work_items.save(settings, {"jira": {"mode": "mcp", "server_url": "http://jira.example"}})
    with pytest.raises(work_items.WorkItemsError, match="URL is needed"):
        work_items.save(settings, {"jira": {"mode": "mcp"}})
    with pytest.raises(work_items.WorkItemsError, match="environment variable name"):
        work_items.save(settings, {"jira": {"mode": "mcp", "server_url": "https://mcp.example.test/v1",
                                            "auth": "token", "token_env": "abc def"}})
    monkeypatch.setenv("JIRA_MCP_TOKEN", "secret-value")
    view = work_items.save(settings, {"jira": {"mode": "mcp", "server_url": "https://mcp.example.test/v1",
                                               "auth": "token", "token_env": "JIRA_MCP_TOKEN"}})
    assert view["jira"]["token_set"] is True and view["confluence"]["mode"] == "mock"
    stored = settings_store.local_path(settings).read_text(encoding="utf-8")
    assert "secret-value" not in stored and "JIRA_MCP_TOKEN" in stored


def test_mcp_mode_says_plainly_that_the_client_is_not_built(settings):
    work_items.save(settings, {"jira": {"mode": "mcp", "server_url": "https://mcp.example.test"}})
    with pytest.raises(work_items.WorkItemsUnavailable, match="no MCP client yet"):
        work_items.fetch_story(settings, "FIN-101")
    result = work_items.test_connection(settings, "jira")
    assert result["ok"] is False and "Switch Jira to Mock" in result["message"]
    assert work_items.test_connection(settings, "confluence")["ok"] is True


# The analyst ---------------------------------------------------------------------------------------------

def test_matching_layer_grain_and_slug():
    items = [{"ref": "onetimetransaction", "system": "aps", "data": "synthetic", "description": "",
              "columns": [{"name": "transaction_id"}, {"name": "merchant_account"}, {"name": "amount"}]},
             {"ref": "paninfo", "system": "aps", "data": "synthetic", "description": "",
              "columns": [{"name": "pan_token"}, {"name": "card_scheme"}]},
             {"ref": "eft_return", "system": "bank", "data": "synthetic", "description": "",
              "columns": [{"name": "return_id"}]}]
    hits = request_agent.match_inputs(items, "Card transactions joined to the card token")
    assert [h["ref"] for h in hits] == ["onetimetransaction", "paninfo"] or \
           [h["ref"] for h in hits] == ["paninfo", "onetimetransaction"]
    assert request_agent.guess_layer("a monthly summary for the dashboard") == "mart"
    assert request_agent.guess_layer("golden record of merchants") == "master"
    assert request_agent.guess_layer("transactions with tokens") == "base"
    assert request_agent.inferred("settled amount per merchant per day")["grain"] == "One row per merchant per day"
    assert request_agent.inferred("Available by 06:00 UTC for the previous day")["timing"].startswith("Available by 06:00")
    assert request_agent._slug("Settled amount per merchant per day for the reconciliation team") == \
        "settled_amount_merchant_day_reconciliation"


def test_rules_intent_keeps_every_template_heading(settings):
    req = cr.create_request(settings, D, TEXT, "originator")
    intent = req["current"]["intent"]
    for heading in request_agent._headings(request_agent.template("intent")["body"]):
        assert f"## {heading}" in intent
    assert f"> {TEXT}" in intent  # the originator's own words, quoted
    assert req["layer"] == "mart" and req["model_name"] == "settled_amount_merchant_day_reconciliation"
    assert "adyen_settlement_detail" in req["inputs"]
    assert {q["topic"] for q in req["questions"]} == {"timing"}  # grain and reader are in the words, and a mart keeps no history
    assert all(len(q["options"]) >= 2 for q in req["questions"])
    agent = req["messages"][-1]
    assert agent["role"] == "agent" and agent["drafter"] == "rules" and "No API key." in agent["notice"]
    assert req["files"]["intent"][0]["actor_kind"] == "agent"


def test_answers_redraft_the_intent_and_are_not_asked_again(settings):
    req = cr.create_request(settings, D, TEXT, "originator")
    q = next(q for q in req["questions"] if q["topic"] == "timing")
    req = cr.answer_question(settings, D, req["id"], q["id"], "Daily, ready by 06:00 UTC", "originator")
    assert [x["answer"] for x in req["questions"] if x["id"] == q["id"]] == ["Daily, ready by 06:00 UTC"]
    assert sum(1 for x in req["questions"] if x["topic"] == "timing") == 1
    assert len(req["files"]["intent"]) == 2 and "daily, ready by 06:00 UTC" in req["current"]["intent"]


def test_a_person_edit_is_kept_by_the_rules_agent(settings):
    req = cr.create_request(settings, D, TEXT, "originator")
    edited = req["current"]["intent"].replace("## Outcome", "## Outcome\nMy own words.")
    req = cr.edit_file(settings, D, req["id"], "intent", edited, "originator", note="tightened outcome")
    assert req["files"]["intent"][-1] | {"time": None} == {
        "version": 2, "author": "originator", "actor_kind": "person", "time": None, "note": "tightened outcome",
        "drafter": None}
    req = cr.send_message(settings, D, req["id"], "It feeds the morning check", "originator")
    assert len(req["files"]["intent"]) == 2 and "My own words." in req["current"]["intent"]
    assert req["messages"][-1]["text"].startswith("I kept your edited intent")
    with pytest.raises(cr.RequestError, match="no changes"):
        cr.edit_file(settings, D, req["id"], "intent", req["current"]["intent"], "originator")


def test_story_start_reads_jira_and_linked_confluence(settings):
    req = cr.create_request(settings, D, "", "originator", story="FIN-102")
    assert req["title"] == "Card transactions with masked card token for disputes"
    assert [s["kind"] for s in req["sources"]] == ["jira", "confluence"]
    assert req["sources"][1]["added_by"] == "agent"
    assert "Ticket: FIN-102" in req["current"]["intent"]
    assert "The full card number never appears." in req["current"]["intent"]
    assert "paninfo" in req["inputs"]


def test_sources_text_upload_and_limits(settings):
    req = cr.create_request(settings, D, "beneficiary master", "originator")
    req = cr.add_source(settings, D, req["id"], "upload", "originator", name="notes.md",
                        text="One row per beneficiary. Daily.")
    assert req["sources"][-1]["name"] == "notes.md"
    assert "grain" not in {q["topic"] for q in req["questions"] if not q["answer"]}
    with pytest.raises(cr.RequestError, match=r"\.md or \.txt"):
        cr.add_source(settings, D, req["id"], "upload", "originator", name="brief.docx", text="x")
    with pytest.raises(cr.RequestError, match="limit"):
        cr.add_source(settings, D, req["id"], "text", "originator", text="x" * (cr.MAX_SOURCE_CHARS + 1))
    req = cr.add_source(settings, D, req["id"], "confluence", "originator", ref="CONF-2001")
    assert req["sources"][-1]["kind"] == "confluence"


def test_stages_accept_self_accept_flags_and_spec(settings):
    req = cr.create_request(settings, D, TEXT, "originator")
    rid = req["id"]
    with pytest.raises(cr.RequestError, match="Submit the intent"):
        cr.accept(settings, D, rid, "owner")
    req = cr.submit_intent(settings, D, rid, "originator")
    assert req["stage"] == "intent_review" and req["can_accept"]
    with pytest.raises(cr.RequestError, match="needs Capture"):
        cr.send_message(settings, D, rid, "more", "originator")
    req = cr.send_back(settings, D, rid, "Say which currency", "owner")
    assert req["stage"] == "capture"
    req = cr.submit_intent(settings, D, rid, "originator")
    with pytest.raises(cr.RequestError, match="someone else accepts intent.md"):
        cr.accept(settings, D, rid, "originator")
    req = cr.accept(settings, D, rid, "owner")
    assert req["accepted"]["intent"]["self_accepted"] is False
    assert req["stage"] == "spec" and req["current"]["spec"]
    for heading in request_agent._headings(request_agent.template("spec")["body"]):
        assert f"## {heading}" in req["current"]["spec"]
    assert "star_schema" in req["current"]["spec"]  # the standard it applied is cited
    kinds = {f["kind"] for f in req["flags"]}
    assert {"synthetic_only", "open_question"} <= kinds
    assert not req["can_accept"] and "F1" in req["accept_block"]
    with pytest.raises(cr.RequestError, match="Clear the open flags"):
        cr.accept(settings, D, rid, "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, rid, f["id"], "Accepted for the demo", "owner")
    req = cr.send_back(settings, D, rid, "Mention the currency split", "owner")  # spec: the agent redrafts
    assert req["stage"] == "spec" and len(req["files"]["spec"]) == 2
    assert "Mention the currency split" in req["current"]["spec"]
    assert all(f["resolved_by"] == "owner" for f in req["flags"])  # same flags stay cleared
    req = cr.accept(settings, D, rid, "owner")
    assert req["stage"] == "plan" and req["accepted"]["spec"]["self_accepted"] is False
    assert [s["id"] for s in req["stages"]] == list(cr.STAGES)
    assert cr.list_requests(settings, D)[0] | {"updated": None, "created": None} == {
        "id": rid, "title": req["title"], "stage": "plan", "stage_title": "Plan", "created": None,
        "type": "new_asset", "late_review": None,
        "created_by": "originator", "updated": None, "model": None,
        "model_name": "settled_amount_merchant_day_reconciliation", "layer": "mart", "built_model": None, "open_questions": 0,
        "open_flags": 0, "jira": None, "live": None, "archived": False, "waiting_for": None}
    v1 = cr.file_version(settings, D, rid, "intent", 1)["content"]
    assert v1.startswith("# Intent:")


def test_sensitive_columns_are_flagged(settings):
    req = cr.create_request(settings, D, "", "originator", story="FIN-102")
    req = cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    flag = next(f for f in req["flags"] if f["kind"] == "sensitive_columns")
    assert "paninfo.pan_token" in flag["text"] and flag["severity"] == "high"


def test_change_request_for_an_existing_model(settings):
    req = cr.create_request(settings, D, "Add the card scheme", "originator", model="card_transaction")
    assert req["model"] == "card_transaction" and req["model_name"] == "card_transaction"
    assert req["inputs"][0] == "card_transaction"
    assert cr.list_requests(settings, D, model="card_transaction")[0]["id"] == req["id"]
    assert cr.list_requests(settings, D, model="settlement_entry") == []
    with pytest.raises(Exception, match="not found"):
        cr.create_request(settings, D, "x", "originator", model="no_such_model")


def test_ai_analyst_and_design_agent(settings, monkeypatch):
    intent_md = request_agent.template("intent")["body"].replace("<outcome in a few words>", "Settled totals")
    spec_md = request_agent.template("spec")["body"].replace("<YYYY-MM-DD>", "2025-01-15")  # a made-up date
    replies = [json.dumps({"title": "Settled totals per merchant", "layer": "mart", "model_name": "Settled Totals",
                           "reply": "Got it.", "intent_markdown": intent_md,
                           "questions": [{"text": "Which currency?", "options": ["Settlement", "EUR"], "why": "Sums"}],
                           "assumptions": ["Inputs are loaded"], "inputs": ["adyen_settlement_detail", "made_up"]}),
               json.dumps({"spec_markdown": spec_md, "concerns": ["Fees may double count"]})]
    seen = []

    def complete(_llm, system, messages, max_tokens=0):
        seen.append((system, messages[-1]["content"]))
        return replies.pop(0)

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", complete)
    req = cr.create_request(settings, D, TEXT, "originator")
    assert req["title"] == "Settled totals per merchant" and req["drafter"] == "ai"
    assert req["model_name"] == "settled_totals" and req["inputs"] == ["adyen_settlement_detail"]  # unknown names dropped
    assert req["questions"][0]["text"] == "Which currency?" and req["files"]["intent"][0]["drafter"] == "ai"
    assert "## Problem" in seen[0][0] and "adyen_settlement_detail (adyen" in seen[0][0] and TEXT in seen[0][1]
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    assert any(f["kind"] == "agent_concern" and "double count" in f["text"] for f in req["flags"])
    assert "star_schema" in seen[1][0]  # the standards list reaches the design agent
    real = req["accepted"]["intent"]["time"][:10]
    assert f"- Intent: intent.md (accepted {real})" in req["current"]["spec"] and "2025-01-15" not in req["current"]["spec"]


def test_ai_reply_missing_headings_falls_back_to_rules(settings, monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: json.dumps({"intent_markdown": "# Intent\nshort"}))
    req = cr.create_request(settings, D, TEXT, "originator")
    assert req["drafter"] == "rules" and "misses headings" in req["messages"][-1]["notice"]


# API -----------------------------------------------------------------------------------------------------

def test_requests_api_round_trip(client):
    base = f"/api/domains/{D}/requests"
    assert client.get(base).json() == []
    req = client.post(base, json={"text": TEXT}).json()
    rid = req["id"]
    assert rid == "REQ-1" and req["stage"] == "capture"
    q = req["questions"][0]
    assert client.post(f"{base}/{rid}/questions/{q['id']}", json={"answer": q["options"][0]}).status_code == 200
    assert client.post(f"{base}/{rid}/messages", json={"text": "It feeds the morning check"}).status_code == 200
    assert client.post(f"{base}/{rid}/sources", json={"kind": "jira", "ref": "FIN-101"}).json()["sources"][0]["ref"] == "FIN-101"
    assert client.post(f"{base}/{rid}/sources", json={"kind": "upload", "name": "x.pdf", "text": "x"}).status_code == 409
    assert client.post(f"{base}/{rid}/accept").status_code == 409
    assert client.post(f"{base}/{rid}/submit").json()["stage"] == "intent_review"
    spec = client.post(f"{base}/{rid}/accept").json()
    assert spec["stage"] == "spec" and spec["flags"]
    for f in spec["flags"]:
        client.post(f"{base}/{rid}/flags/{f['id']}/resolve", json={"text": "ok"})
    assert client.post(f"{base}/{rid}/accept").json()["stage"] == "plan"
    assert client.get(f"{base}/{rid}/files/intent/1").json()["content"].startswith("# Intent")
    assert client.get(f"{base}/REQ-99").status_code == 404
    assert client.get(f"{base}/../etc").status_code == 404
    assert client.post(base, json={"text": "", "story": "FIN-999"}).status_code == 422
    assert client.delete(f"{base}/{rid}").json()["deleted"] is True
    assert client.get(base).json() == []
    assert [t["name"] for t in client.get("/api/request-templates").json()] == ["intent", "plan", "spec"]
    assert client.get("/api/work-items/stories?q=fee").json()[0]["key"] == "FIN-103"


def test_work_items_settings_api(client):
    assert client.get("/api/settings/work-items").json()["jira"]["mode"] == "mock"
    bad = client.put("/api/settings/work-items", json={"jira": {"mode": "mcp"}})
    assert bad.status_code == 422
    ok = client.put("/api/settings/work-items", json={"confluence": {"mode": "mcp", "server_url": "https://mcp.example.test"}})
    assert ok.json()["confluence"]["mode"] == "mcp"
    assert client.post("/api/settings/work-items/confluence/test").json()["ok"] is False
    assert client.post("/api/settings/work-items/nope/test").status_code == 404
    req = client.post(f"/api/domains/{D}/requests", json={"text": TEXT}).json()
    linked = client.post(f"/api/domains/{D}/requests/{req['id']}/sources", json={"kind": "confluence", "ref": "CONF-2001"})
    assert linked.status_code == 409 and "no MCP client yet" in linked.json()["detail"]


# Plan, build, verify, review and live (D136) ---------------------------------------------------------------

def _to_plan(settings, story="FIN-102"):
    req = cr.create_request(settings, D, "", "originator", story=story)
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "Kept the draft's choice", "owner")
    return cr.accept(settings, D, req["id"], "owner")


def test_plan_maps_every_acceptance_line_to_a_check(settings):
    req = _to_plan(settings)
    assert req["stage"] == "plan" and req["files"]["plan"][0]["actor_kind"] == "agent"
    from prism.core import request_delivery as rd
    lines = rd.acceptance_lines(req["current"]["spec"])
    checks = rd.parse_checks(req["current"]["plan"])
    assert [c["id"] for c in checks] == [line["id"] for line in lines]
    assert checks[0] == {"id": "A1", "text": checks[0]["text"], "how": "test", "check": "key_unique"}
    assert any(c["how"] == "person" for c in checks)
    for heading in request_agent._headings(request_agent.template("plan")["body"]):
        assert f"## {heading}" in req["current"]["plan"]


def test_parse_checks_reads_a_person_edit():
    from prism.core import request_delivery as rd
    md = ("# Plan: x\n\n## Steps\n1. a\n\n## Checks\n| # | Acceptance | How | Check |\n|---|---|---|---|\n"
          "| A1 | unique | test | `key_unique` |\n| A2 | no nulls | sql | `SELECT * FROM output WHERE amount IS NULL` |\n"
          "| A3 | on time | weird | look at the schedule |\n\n## Risks\n- none\n")
    assert rd.parse_checks(md) == [
        {"id": "A1", "text": "unique", "how": "test", "check": "key_unique"},
        {"id": "A2", "text": "no nulls", "how": "sql", "check": "SELECT * FROM output WHERE amount IS NULL"},
        {"id": "A3", "text": "on time", "how": "person", "check": "look at the schedule"}]


def test_build_verify_review_live(settings):
    req = _to_plan(settings)
    rid = req["id"]
    plan = req["current"]["plan"].replace(
        "| A4 |", "| A9 | amounts are present | sql | `SELECT * FROM output WHERE transaction_id IS NULL` |\n| A4 |")
    cr.edit_file(settings, D, rid, "plan", plan, "owner", note="added a query check")
    with pytest.raises(cr.RequestError, match="evidence the agent writes"):
        cr.edit_file(settings, D, rid, "build", "x", "owner")
    req = cr.accept(settings, D, rid, "owner")  # plan accepted: the agent builds at once
    assert req["stage"] == "build" and req["build"]["ok"], req["build"]
    model = req["build"]["model"]
    assert model == req["model_name"] and "A new model" in req["current"]["build"]
    from prism.core import modelling
    assert modelling.load_model(settings, D, model)[1] == "draft"
    req = accept_build(settings, D, rid, "owner")  # build ready: verify runs
    assert req["stage"] == "verify"
    results = {r["id"]: r for r in req["verify"]["results"]}
    assert results["A1"]["status"] == "passed" and results["A9"]["status"] == "passed"
    assert results["A9"]["message"] == "no rows break it"
    waiting = [r for r in results.values() if r["status"] == "not_observed"]
    assert waiting and "A person confirms" in req["accept_block"]
    assert "NOT OBSERVED" in req["current"]["test-record"]
    for r in waiting:
        req = cr.confirm_check(settings, D, rid, r["id"], "passed", "Looked at the output", "owner")
    assert req["can_accept"] and "Result: PASS" in req["current"]["test-record"]
    req = cr.accept(settings, D, rid, "owner")
    assert req["stage"] == "review" and "## Evidence" in req["current"]["review"]
    review_flags = [f for f in req["flags"] if f["stage"] == "review"]
    assert any("personal or card details" in f["text"] for f in review_flags)
    assert review_flags[0]["id"] == f"F{len([f for f in req['flags'] if f['stage'] != 'review']) + 1}"
    # The agent reviewed the build in Build; the engineer's decisions there come to Review already made (D168).
    assert all(f["resolved_by"] == "owner" and f["decided_in"] == "build" for f in review_flags)
    for f in review_flags:
        req = cr.resolve_flag(settings, D, rid, f["id"], "Token only, allowed", "steward")
    with pytest.raises(cr.RequestError, match="another person approves"):
        cr.accept(settings, D, rid, "originator")
    with pytest.raises(cr.RequestError, match="another person approves"):
        cr.accept(settings, D, rid, "owner")  # wrote a version of plan.md
    req = cr.accept(settings, D, rid, "steward")
    assert req["stage"] == "live" and req["live"]["version"] == 1
    assert modelling.load_model(settings, D, model)[1] == "published"
    assert set(req["durations"]) >= {"capture", "spec", "plan", "build", "verify", "review"}
    files = cr.request_files(settings, cr._load(settings, D, rid))
    folder = f"design/changes/{req['created'][:10]}-{model.replace('_', '-')}"
    assert set(files) == {f"{folder}/{n}.md" for n in cr.FILES}
    assert "added a query check" not in files[f"{folder}/plan.md"] and "A9" in files[f"{folder}/plan.md"]
    with pytest.raises(cr.RequestError, match="pull request was not opened"):
        cr.open_pull_request(settings, D, rid, "steward")  # no domain repo linked in tests


def _load_aps_inputs(settings, monkeypatch):
    """Load the APS objects the FIN-102 model reads from the sample database, so checks run on real rows (D164)."""
    from data.synthetic.sample_db import SAMPLE_URL
    from prism.core import catalog

    monkeypatch.setenv("PRISM_APS_URL", SAMPLE_URL)
    for name in ("paninfo", "onetimetransaction"):
        catalog.run_object(settings, catalog.load_object(settings, D, name))


def test_failing_check_blocks_and_send_back_rebuilds(settings, monkeypatch):
    _load_aps_inputs(settings, monkeypatch)
    req = _to_plan(settings)
    rid = req["id"]
    plan = req["current"]["plan"].replace(
        "| A1 |", "| A8 | never happens | sql | `SELECT * FROM output` |\n| A1 |")
    cr.edit_file(settings, D, rid, "plan", plan, "owner")
    cr.accept(settings, D, rid, "owner")
    req = accept_build(settings, D, rid, "owner")
    assert req["verify"]["sample_inputs"] == []
    a8 = next(r for r in req["verify"]["results"] if r["id"] == "A8")
    assert a8["status"] == "failed" and a8["failed_rows"] > 0 and "Lines fail: A8" in req["accept_block"]
    req = cr.send_back(settings, D, rid, "Filter the rows", "owner")
    assert req["stage"] == "build" and len(req["files"]["build"]) == 2
    assert "Failing lines: A8" in req["messages"][-2]["text"] or "Failing lines: A8" in req["timeline"][-3]["detail"]


def test_a_check_that_fails_on_sample_rows_waits_for_data(settings):
    """No input has loaded rows, so the build reads sample rows. A failure there says nothing about the real data:
    the line waits, says which objects to load, and asks for no fix (D164)."""
    req = _to_plan(settings)
    rid = req["id"]
    plan = req["current"]["plan"].replace(
        "| A1 |", "| A8 | never happens | sql | `SELECT * FROM output` |\n| A1 |")
    cr.edit_file(settings, D, rid, "plan", plan, "owner")
    req = cr.accept(settings, D, rid, "owner")
    report = req["build"]["report"]
    names = ", ".join(report["sample_inputs"])
    assert sorted(report["sample_inputs"]) == ["onetimetransaction", "paninfo"]  # read directly and through ct
    assert f"**Sample rows only.** {names} have no loaded rows" in req["current"]["build"]
    assert f"Load {names}" in req["messages"][-1]["text"]
    req = accept_build(settings, D, rid, "owner")
    v = req["verify"]
    assert v["sample_inputs"] == report["sample_inputs"]
    a8 = next(r for r in v["results"] if r["id"] == "A8")
    assert a8["status"] == "not_observed" and a8["on_sample"] and a8["sample_result"] == "failed"
    assert a8["message"].startswith("Not checked on real data yet.") and "rows break it" in a8["message"]
    assert "Lines fail" not in (req["accept_block"] or "")
    assert "## Sample rows only" in req["current"]["test-record"]
    assert "sample rows" in req["messages"][-1]["text"]
    a1 = next(r for r in v["results"] if r["id"] == "A1")
    assert a1["status"] == "passed" and a1["on_sample"]


def test_verify_sql_cannot_read_files(settings):
    import pyarrow as pa
    from prism.core import request_delivery as rd
    out = pa.table({"a": [1, 2]})
    assert rd._run_sql(out, "SELECT * FROM output WHERE a > 5")["status"] == "passed"
    assert rd._run_sql(out, "DELETE FROM output")["status"] == "error"
    blocked = rd._run_sql(out, "SELECT * FROM read_csv('/etc/passwd')")
    assert blocked["status"] == "error"


def test_change_request_builds_on_the_existing_model(settings):
    req = cr.create_request(settings, D, "Add one row per transaction check", "originator", model="card_transaction")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "ok", "owner")
    cr.accept(settings, D, req["id"], "owner")
    req = cr.accept(settings, D, req["id"], "owner")
    assert req["build"]["model"] == "card_transaction"
    from prism.core import modelling
    spec, status = modelling.load_model(settings, D, "card_transaction")
    assert status == "draft" and spec.owner  # fields the agent does not draft are kept
    published, _ = modelling.load_model(settings, D, "card_transaction", prefer_draft=False)
    assert spec.build.sql == published.build.sql  # the rule-based drafter never replaces working SQL
    assert "SQL is kept as it is" in req["build"]["notice"]
    tests = {t["name"]: t for t in req["build"]["report"]["tests"]}
    assert tests["key_not_null"]["status"] == "passed"  # model tests show their result even with no line
    assert tests["card_found"]["status"] in ("passed", "warned")


def test_new_stage_api(client):
    base = f"/api/domains/{D}/requests"
    rid = client.post(base, json={"text": "", "story": "FIN-102"}).json()["id"]
    client.post(f"{base}/{rid}/submit")
    req = client.post(f"{base}/{rid}/accept").json()
    for f in req["flags"]:
        client.post(f"{base}/{rid}/flags/{f['id']}/resolve", json={"text": "ok"})
    client.post(f"{base}/{rid}/accept")  # spec -> plan
    client.post(f"{base}/{rid}/accept")  # plan -> build
    rep = client.post(f"{base}/{rid}/report").json()
    assert rep["stage"] == "build" and rep["build"]["report"]["tests"]
    assert any(e["event"] == "report" for e in rep["timeline"])
    for f in [f for f in rep["flags"] if f["stage"] == "build" and not f["resolved_by"]]:
        client.post(f"{base}/{rid}/flags/{f['id']}/resolve", json={"text": "Checked with the data owner, it is safe"})
    req = client.post(f"{base}/{rid}/accept").json()  # build -> verify
    assert client.post(f"{base}/{rid}/report").status_code == 409
    assert req["stage"] == "verify"
    waiting = next(r for r in req["verify"]["results"] if r["status"] == "not_observed")
    ok = client.post(f"{base}/{rid}/checks/{waiting['id']}", json={"result": "passed", "note": "seen"}).json()
    assert next(r for r in ok["verify"]["results"] if r["id"] == waiting["id"])["status"] == "passed"
    assert client.post(f"{base}/{rid}/checks/A99", json={"result": "passed", "note": "x"}).status_code == 404
    assert client.post(f"{base}/{rid}/verify").json()["stage"] == "verify"
    assert client.post(f"{base}/{rid}/pull-request", json={}).status_code == 409


def test_a_request_parked_at_plan_before_this_slice_gets_its_plan(settings):
    req = _to_plan(settings)
    path = cr._dir(settings, D, req["id"]) / "request.json"
    import json as _json
    raw = _json.loads(path.read_text(encoding="utf-8"))
    raw["files"].pop("plan")
    path.write_text(_json.dumps(raw), encoding="utf-8")
    req = cr.get_request(settings, D, req["id"])
    assert not req["can_accept"] and "has not written plan.md" in req["accept_block"]
    req = cr.draft_stage(settings, D, req["id"], "owner")
    assert req["files"]["plan"] and req["can_accept"]
    with pytest.raises(cr.RequestError, match="already has its file"):
        cr.draft_stage(settings, D, req["id"], "owner")


# Build traceability: what changed, impact, tests ------------------------------------------------------------

def _edit_card_transaction(settings):
    from prism.core import modelling
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    data = spec.model_dump(exclude_none=True)
    data["build"]["sql"] = (data["build"]["sql"]
                            .replace("  pan.issuer_country\n", "  pan.issuer_country,\n  txn.amount AS gross_amount\n")
                            .replace("  txn.status,\n", "")
                            .replace("ELSE txn.amount END", "ELSE txn.amount * 2 END"))
    modelling.save_model(settings, D, data)
    reader = {"domain": D, "model": "card_summary", "layer": "mart", "key": ["merchant_account"],
              "inputs": [{"ref": "card_transaction", "alias": "ct", "kind": "model"}],
              "build": {"mode": "sql", "sql": "SELECT merchant_account, count(*) AS n, max(status) AS last_status "
                                              "FROM ct GROUP BY merchant_account"}}
    modelling.save_model(settings, D, reader)


def test_change_report_shows_diffs_rows_columns_impact_and_traced_tests(settings):
    _edit_card_transaction(settings)
    req = {"id": "REQ-9", "domain": D, "title": "Double the amount", "current": {}}
    checks = [{"id": "A1", "text": "one row per transaction", "how": "test", "check": "key_unique"},
              {"id": "A2", "text": "amounts are never null", "how": "sql",
               "check": "SELECT * FROM output WHERE signed_amount IS NULL"},
              {"id": "A3", "text": "no full card number", "how": "test", "check": "no_card_numbers"},
              {"id": "A4", "text": "ready by 06:00", "how": "person", "check": "look at the schedule"}]
    report = request_delivery.change_report(settings, req, "card_transaction", checks)
    assert report["error"] is None and not report["new"]
    assert any(line.startswith("-") and "txn.status" in line for line in report["sql_diff"])
    assert report["columns"]["added"] == ["gross_amount"] and report["columns"]["removed"] == ["status"]
    rows = report["rows"]
    assert rows["compared"] and rows["added"] == 0 and rows["removed"] == 0
    assert {"name": "signed_amount", "rows": rows["changed"]} in rows["changed_columns"] and rows["changed"] > 0
    reader = next(d for d in report["impact"]["downstream"] if d["name"] == "card_summary")
    assert reader["uses_removed"] == ["status"]
    tests = {t["name"]: t for t in report["tests"]}
    assert tests["key_unique"]["covers"] == ["A1"] and tests["key_unique"]["runs"] == "every Run locally"
    assert tests["key_unique"]["status"] == "passed"
    assert tests["no_card_numbers"]["kind"] == "request check" and tests["no_card_numbers"]["status"] == "passed"
    assert tests["A4"]["kind"] == "person" and tests["A4"]["status"] == "not_observed"
    md = request_delivery.build_markdown(settings, req, {"model": "card_transaction", "time": "t", "ok": True,
                                                         "drafter": None, "report": report})
    for heading in ("## What changed in the data", "## Impact", "## Tests for this build", "## SQL changes",
                    "## Spec changes"):
        assert heading in md
    assert "card_summary" in md and "uses removed columns status" in md


def test_plan_sql_checks_become_model_rules_that_run_on_every_local_run(settings):
    req = {"id": "REQ-9"}
    checks = [{"id": "A2", "text": "amounts are never null", "how": "sql",
               "check": "SELECT * FROM output WHERE signed_amount IS NULL"},
              {"id": "A3", "text": "two tables", "how": "sql", "check": "SELECT a.* FROM output a JOIN output b ON 1=1"}]
    rules = request_delivery.request_rules(req, checks)
    assert rules == [{"name": "req9_a2", "rule": "NOT (signed_amount IS NULL)", "status": "active",
                      "description": "REQ-9 A2: amounts are never null"}]
    spec = {"tests": {"generated": ["key_unique"], "business": [{"name": "req9_a1", "rule": "x"},
                                                                 {"name": "kept", "rule": "y"}]}}
    out = request_delivery._with_request_checks(spec, req, checks + [
        {"id": "A5", "text": "rows", "how": "test", "check": "row_counts"}])
    assert [r["name"] for r in out["tests"]["business"]] == ["kept", "req9_a2"]
    assert out["tests"]["generated"] == ["key_unique", "row_counts"]


def test_no_card_numbers_finds_a_full_card_number():
    import pyarrow as pa
    bad = pa.table({"pan_token": ["tok_1", "4111 1111 1111 1111"], "amount": [1, 2]})
    assert request_delivery._check_no_card_numbers(bad)["status"] == "failed"
    ok = pa.table({"pan_token": ["tok_1", "****1111"], "amount": [1, 2]})
    assert request_delivery._check_no_card_numbers(ok)["status"] == "passed"


def test_build_stage_carries_the_change_report(settings):
    req = _to_plan(settings)
    req = cr.accept(settings, D, req["id"], "owner")
    assert req["stage"] == "build"
    report = req["build"]["report"]
    assert report["tests"] and report["after"]["rows"] > 0
    assert any(t["covers"] for t in report["tests"])
    assert "## Tests for this build" in req["current"]["build"]
    assert [r["id"] for r in cr.list_requests(settings, D, model=req["build"]["model"])] == [req["id"]]


# Example tests for lines no machine checked yet ----------------------------------------------------------

def _to_verify_on_card_transaction(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", "originator", model="card_transaction")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "ok", "owner")
    cr.accept(settings, D, req["id"], "owner")  # spec -> plan
    cr.accept(settings, D, req["id"], "owner")  # plan -> build
    return accept_build(settings, D, req["id"], "owner")  # build -> verify


def test_agent_writes_example_tests_for_waiting_lines_and_they_observe_them(settings, monkeypatch):
    req = _to_verify_on_card_transaction(settings)
    assert req["stage"] == "verify"
    waiting = [r for r in req["verify"]["results"] if r["status"] == "not_observed"]
    assert waiting
    first, rest = waiting[0]["id"], [r["id"] for r in waiting[1:]]
    reply = {"examples": [{"name": "refund_is_negative", "description": "A refund of 25.50 gives -25.50.",
                           "covers": [first],
                           "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "refund", "amount": "25.50",
                                               "pan_id": None}]},
                           "expect": [{"transaction_id": 1, "signed_amount": "-25.50"}], "match": "exact"},
                          {"name": "broken", "covers": [first], "inputs": {"txn": [{"nope": 1}]},
                           "expect": [{"transaction_id": 1}]}],
             "skipped": [{"line": x, "why": "a schedule"} for x in rest]}
    seen = []
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda _l, system, messages, max_tokens=0: (seen.append(llm.text_of(messages[-1]["content"])),
                                                                                     json.dumps(reply))[1])
    req = cr.write_examples(settings, D, req["id"], "engineer")
    assert first in seen[0] and "Model SQL" in seen[0]
    line = next(r for r in req["verify"]["results"] if r["id"] == first)
    assert line["status"] == "passed" and "refund_is_negative" in line["message"]
    from prism.core import modelling
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    assert [e.name for e in spec.tests.examples] == ["refund_is_negative"]  # the broken one was dropped
    assert req["build"]["examples"]["written"] == ["refund_is_negative"]
    said = req["messages"][-1]
    assert "refund_is_negative" in said["text"] and "Dropped examples" in said["notice"]
    if rest:
        assert "a person confirms those" in said["text"]


def test_without_the_agent_no_examples_are_written_and_it_says_so(settings):
    req = _to_verify_on_card_transaction(settings)
    req = cr.write_examples(settings, D, req["id"], "engineer")
    assert req["stage"] == "verify" and "No example tests written" in req["messages"][-1]["notice"]


def test_lines_needing_examples_names_unknown_tests_and_waiting_lines(settings):
    from prism.core import modelling
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    checks = [{"id": "A1", "text": "t", "how": "test", "check": "key_unique"},
              {"id": "A2", "text": "t", "how": "test", "check": "fixture_merchant_total"},
              {"id": "A3", "text": "t", "how": "person", "check": "look"},
              {"id": "A4", "text": "t", "how": "person", "check": "look"}]
    results = [{"id": "A3", "status": "not_observed"}, {"id": "A4", "status": "passed", "by": "x"}]
    assert [c["id"] for c in request_delivery.lines_needing_examples(spec, checks, results)] == ["A2", "A3"]


def test_a_model_under_an_open_request_publishes_only_through_it(settings, client):
    from prism.core import domain_publish, modelling
    req = _to_verify_on_card_transaction(settings)
    with pytest.raises(modelling.ModelError, match=f"{req['id']} is changing card_transaction"):
        modelling.publish_model(settings, D, "card_transaction")
    with pytest.raises(domain_publish.PublishError, match="publishes when a person who did not write"):
        domain_publish.open_model_pull_request(settings, D, "card_transaction")
    assert modelling.model_detail(settings, D, "card_transaction")["publish_blocked"].startswith(req["id"])
    r = client.post(f"/api/domains/{D}/models/card_transaction/publish")
    assert r.status_code == 409 and req["id"] in r.json()["detail"]
    r = client.post(f"/api/domains/{D}/models/card_transaction/domain-repo/publish", json={})
    assert r.status_code == 409
    # the request's own approval still publishes
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "seen", "engineer")
    req = cr.accept(settings, D, req["id"], "engineer")  # verify -> review
    for f in [f for f in req["flags"] if f["stage"] == "review" and not f.get("resolved_by")]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "Token only, allowed in base", "steward")
    req = cr.accept(settings, D, req["id"], "steward")
    assert req["stage"] == "live" and req["live"]["version"] >= 1
    assert modelling.model_detail(settings, D, "card_transaction")["publish_blocked"] is None


# Review: queued changes, undo, one rebuild that keeps what still holds ---------------------------------------

def _to_review_on_card_transaction(settings):
    req = _to_verify_on_card_transaction(settings)
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at the schedule", "engineer")
    return cr.accept(settings, D, req["id"], "engineer")


def test_review_changes_are_queued_and_sent_to_build_in_one_rebuild(settings):
    from prism.core import modelling
    req = _to_review_on_card_transaction(settings)
    assert req["stage"] == "review"
    flags = [f for f in req["flags"] if f["stage"] == "review"]
    assert len(flags) >= 2
    a, b = flags[0], flags[1]
    builds = len(req["files"]["build"])
    req = cr.resolve_flag(settings, D, req["id"], a["id"], "drop pan_token", "steward", change=True)
    req = cr.resolve_flag(settings, D, req["id"], b["id"], "ok", "steward")
    assert req["stage"] == "review" and len(req["files"]["build"]) == builds  # nothing rebuilt yet
    assert req["accept_block"].startswith(f"Changes are queued on {a['id']}")
    # undo an accidental decision
    req = cr.reopen_flag(settings, D, req["id"], b["id"], "steward")
    assert not next(f for f in req["flags"] if f["id"] == b["id"])["resolved_by"]
    req = cr.resolve_flag(settings, D, req["id"], b["id"], "ok", "steward")
    with pytest.raises(cr.RequestError, match="earlier stage"):
        cr.reopen_flag(settings, D, req["id"], next(f for f in req["flags"] if f["stage"] == "spec")["id"], "steward")
    # an example from the first build survives the rebuild
    request_delivery.add_examples(settings, D, "card_transaction", [
        {"name": "refund_is_negative", "covers": [],
         "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "refund", "amount": "2.00"}]},
         "expect": [{"transaction_id": 1, "signed_amount": "-2.00"}]}])
    req = cr.send_back(settings, D, req["id"], "", "steward")  # no extra words: the queued changes are the note
    assert req["stage"] == "build" and len(req["files"]["build"]) == builds + 1
    note = [m for m in req["messages"] if m.get("kind") == "review_note"][-1]["text"]
    assert f"{a['id']} (" in note and "drop pan_token" in note
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    assert "refund_is_negative" in [e.name for e in spec.tests.examples]
    # the asked change was not made (no AI here), so that point is open again in Build for the engineer (D168)
    assert any(f["stage"] == "build" and not f.get("resolved_by") for f in req["flags"])
    # the person's confirmation of a person line is carried; it says so
    req = accept_build(settings, D, req["id"], "engineer")
    carried = [r for r in req["verify"]["results"] if r["how"] == "person"]
    assert carried and all(r["status"] == "passed" and "before the rebuild" in r["message"] for r in carried)


def test_send_back_without_words_or_queued_changes_is_refused(settings):
    req = _to_review_on_card_transaction(settings)
    with pytest.raises(cr.RequestError, match="empty"):
        cr.send_back(settings, D, req["id"], "  ", "steward")


def test_flag_change_and_reopen_api(settings, client):
    req = _to_review_on_card_transaction(settings)
    base = f"/api/domains/{D}/requests/{req['id']}"
    fid = next(f for f in req["flags"] if f["stage"] == "review")["id"]
    out = client.post(f"{base}/flags/{fid}/resolve", json={"text": "drop it", "change": True}).json()
    assert next(f for f in out["flags"] if f["id"] == fid)["change"] == "drop it"
    out = client.post(f"{base}/flags/{fid}/reopen").json()
    assert not next(f for f in out["flags"] if f["id"] == fid)["resolved_by"]
    assert client.post(f"{base}/flags/{fid}/reopen").status_code == 409
    earlier = next((f for f in out["flags"] if f["stage"] != "review" and f["resolved_by"]), None)
    assert earlier  # a decision that went with an accepted file is not undone here
    r = client.post(f"{base}/flags/{earlier['id']}/reopen")
    assert r.status_code == 409 and "earlier stage" in r.text


def test_a_high_review_finding_needs_a_written_override_that_the_evidence_names(settings):
    req = _to_review_on_card_transaction(settings)
    high = next(f for f in req["flags"] if f["stage"] == "review" and f["severity"] == "high")
    for lazy in ("ok", "Kept the draft's choice", "fine"):
        with pytest.raises(cr.RequestError, match="high finding"):
            cr.resolve_flag(settings, D, req["id"], high["id"], lazy, "steward")
    req = cr.resolve_flag(settings, D, req["id"], high["id"], "pan_token is a vault token, not a card number",
                          "steward")
    assert next(f for f in req["flags"] if f["id"] == high["id"])["resolution"].startswith("Override: pan_token")
    for f in [f for f in req["flags"] if f["stage"] == "review" and not f.get("resolved_by")]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "Rule stays a warning for now", "steward")
    assert [o["id"] for o in req["overrides"]] == [high["id"]]
    req = cr.accept(settings, D, req["id"], "steward")
    assert req["stage"] == "live" and req["live"]["overrides"] == [high["id"]]
    review = req["current"]["review"]
    assert "## Overrides" in review and f"| {high['id']} |" in review and "vault token" in review
    assert req["accepted"]["review"]["version"] == req["files"]["review"][-1]["version"]  # the approved version
    files = cr.request_files(settings, cr._load(settings, D, req["id"]))
    assert any("vault token" in text for path, text in files.items() if path.endswith("review.md"))
    listed = next(r for r in cr.list_requests(settings, D) if r["id"] == req["id"])
    assert listed["live"]["model"] == "card_transaction" and listed["live"]["by"] == "steward"


def test_a_person_cannot_pass_a_check_the_built_model_fails(settings):
    from prism.core import request_delivery as rd
    checks = [{"id": "A1", "text": "one row per key", "how": "test", "check": "key_unique"}]
    tests = {"key_unique": {"name": "key_unique", "status": "failed", "message": "3 duplicate keys"}}
    said = {"A1": {"result": "passed", "note": "looks fine", "by": "engineer", "time": "x"}}
    out = rd._run_checks(None, tests, checks, said)[0]
    assert out["status"] == "failed" and "fails on this build" in out["message"]
    # a person may still confirm a line a machine could not observe, or record a failure
    tests = {}
    assert rd._run_checks(None, tests, checks, said)[0]["status"] == "passed"
    # and the API refuses the override outright
    req = _to_verify_on_card_transaction(settings)
    r = cr._load(settings, D, req["id"])
    r["verify"]["results"][0] = {**r["verify"]["results"][0], "how": "test", "status": "failed", "message": "dupes"}
    cr._save(settings, r)
    line = r["verify"]["results"][0]["id"]
    with pytest.raises(cr.RequestError, match="cannot mark a failing check"):
        cr.confirm_check(settings, D, req["id"], line, "passed", "looked fine", "engineer")


def test_a_change_request_that_describes_another_layer_offers_a_new_model(settings, client):
    req = cr.create_request(settings, D, "Daily settled totals per merchant per day for finance.", "originator",
                            model="card_transaction")
    assert req["layer"] == "base" and req["target_hint"]["layer"] == "mart"  # the model's layer, with the hint
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    flag = next(f for f in req["flags"] if f["kind"] == "target_mismatch")
    assert flag["severity"] == "high" and "base model card_transaction" in flag["text"]
    with pytest.raises(cr.RequestError, match="build a new model instead"):
        cr.resolve_flag(settings, D, req["id"], flag["id"], "ok", "owner")
    out = client.post(f"/api/domains/{D}/requests/{req['id']}/new-model").json()
    assert out["model"] is None and out["layer"] == "mart" and out["model_name"]
    assert not any(f["kind"] == "target_mismatch" for f in out["flags"]) and out["stage"] == "spec"
    assert any(e["event"] == "target_changed" for e in out["timeline"])
    assert client.post(f"/api/domains/{D}/requests/{req['id']}/new-model").status_code == 409


def test_keeping_the_model_with_a_reason_does_not_raise_the_mismatch_again(settings):
    req = cr.create_request(settings, D, "Monthly totals look wrong in this model.", "originator",
                            model="card_transaction")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    flag = next(f for f in req["flags"] if f["kind"] == "target_mismatch")
    req = cr.resolve_flag(settings, D, req["id"], flag["id"], "The totals live in this base model", "owner")
    req = cr.send_back(settings, D, req["id"], "Mention the month-end cut-off.", "owner")
    assert not any(f["kind"] == "target_mismatch" and not f.get("resolved_by") for f in req["flags"])


def test_send_back_saves_when_a_failing_example_returned_timestamps(settings):
    """A failing worked example keeps sample output rows; with timestamp columns those rows held datetime values,
    and saving the request after Send back failed with "Object of type datetime is not JSON serializable"."""
    import json

    from prism.core import modelling
    req = _to_verify_on_card_transaction(settings)
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    out = modelling.preview(settings, D, spec.model_dump(exclude_none=True), limit=1)
    stamp = next(c["name"] for c in out["columns"] if "TIMESTAMP" in c["type"].upper())
    # an example that cannot match, so it fails and keeps the output rows as samples
    request_delivery.add_examples(settings, D, "card_transaction", [
        {"name": "never_matches", "covers": [],
         "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "sale", "amount": "2.00",
                             stamp: "2026-12-01T10:00:00"}]},
         "expect": [{"transaction_id": 999}]}])
    failing = modelling.run_example(settings, modelling.load_model(settings, D, "card_transaction")[0],
                                    modelling.load_model(settings, D, "card_transaction")[0].tests.examples[-1])
    actual = next(x["actual"] for x in failing["samples"] if "actual" in x)
    assert failing["status"] == "failed" and actual[stamp]
    json.dumps(failing)  # the samples are JSON values (ISO strings), not datetime objects
    req = cr.send_back(settings, D, req["id"], "Keep refunds negative.", "steward")
    assert req["stage"] == "build"
    req = cr.rerun_verify(settings, D, req["id"]) if req["stage"] == "verify" else cr.accept(settings, D, req["id"], "engineer")
    assert req["stage"] == "verify"


def test_saving_a_request_turns_dates_and_decimals_into_text(settings):
    """Saving is the last guard: a date, time or decimal that reaches a request (a check result, a build report)
    is written as text instead of failing the whole action."""
    import json
    from datetime import date, datetime, timezone
    from decimal import Decimal
    req = cr.create_request(settings, D, "Daily totals per merchant.", "engineer")
    req["extra_values"] = {"when": datetime(2026, 12, 1, 10, 0, tzinfo=timezone.utc), "day": date(2026, 12, 1),
                           "amount": Decimal("2.50")}
    cr._save(settings, req)
    saved = json.loads((cr._dir(settings, D, req["id"]) / "request.json").read_text(encoding="utf-8"))
    assert saved["extra_values"] == {"when": "2026-12-01T10:00:00+00:00", "day": "2026-12-01", "amount": "2.50"}


BLANK_LINE = {"id": "A9", "text": "Transactions without a card token still appear, with a blank token", "how": "person",
              "check": "look at the output"}


def test_waiting_lines_carry_a_hint_and_a_suggested_check_runs_on_inputs_and_output(settings):
    from prism.core import request_delivery as rd
    req = _to_verify_on_card_transaction(settings)
    waiting = [r for r in req["verify"]["results"] if r["status"] == "not_observed"]
    assert waiting and all(r.get("hint") for r in waiting)
    assert "timing" in next(r for r in waiting if "06:00" in r["text"])["hint"]
    # the rules see a blank-value line and compare the input with the output
    r = cr._load(settings, D, req["id"])
    out = rd.suggest_check(settings, cr._llm(settings, None), r, BLANK_LINE)
    assert out["drafter"] == "rules" and "unavailable" in out["notice"]
    assert "pan_token IS NULL" in out["query"] and "FROM card_transaction__new" in out["query"]  # the new build by its own name
    assert out["result"]["status"] == "passed" and out["note"].startswith("Ran the suggested check")
    assert rd.check_hint(BLANK_LINE, ["pan_token"]).startswith("Count the rows with a blank value (pan_token)")


def test_suggest_automate_and_back_to_a_person(settings, client):
    req = _to_verify_on_card_transaction(settings)
    line = next(r for r in req["verify"]["results"] if r["status"] == "not_observed")
    base = f"/api/domains/{D}/requests/{req['id']}"
    out = client.post(f"{base}/checks/{line['id']}/suggest").json()
    assert out["suggestions"][line["id"]]["help"]
    # a query that does not run is refused; one that runs is tried without recording
    assert client.post(f"{base}/checks/{line['id']}/automate", json={"sql": "SELECT * FROM nowhere"}).status_code == 409
    tried = client.post(f"{base}/check-query", json={"sql": "SELECT * FROM output WHERE transaction_id IS NULL"}).json()
    assert tried["status"] == "passed"
    out = client.post(f"{base}/checks/{line['id']}/automate",
                      json={"sql": "SELECT * FROM output WHERE transaction_id IS NULL"}).json()
    now = next(r for r in out["verify"]["results"] if r["id"] == line["id"])
    assert now["how"] == "sql" and now["status"] == "passed" and "query added by" in now["message"]
    assert line["id"] not in out.get("suggestions", {})
    assert any(e["event"] == "check_automated" for e in out["timeline"])
    out = client.post(f"{base}/checks/{line['id']}/manual").json()
    assert next(r for r in out["verify"]["results"] if r["id"] == line["id"])["status"] == "not_observed"
    assert client.post(f"{base}/checks/{line['id']}/manual").status_code == 409


def test_the_agent_suggests_a_check_and_a_broken_query_falls_back_to_the_rules(settings, monkeypatch):
    from prism.core import llm as llm_mod, request_delivery as rd
    req = _to_verify_on_card_transaction(settings)
    r = cr._load(settings, D, req["id"])
    monkeypatch.setattr(llm_mod, "status", lambda _llm: {"available": True, "reason": ""})
    replies = iter([
        '{"help": "Compare blank tokens.", "query": "SELECT * FROM output WHERE pan_token IS NULL AND 1 = 0", '
        '"why": "Rows only when a blank token is lost."}',
        '{"help": "Compare blank tokens.", "query": "SELECT * FROM missing_table", "why": "x"}',
        '{"help": "Compare blank tokens.", "query": "SELECT * FROM missing_table", "why": "x"}',
    ])
    seen = []
    monkeypatch.setattr(llm_mod, "complete", lambda _l, system, messages, **k: (seen.append(messages[-1]["content"]),
                                                                                next(replies))[1])
    out = rd.suggest_check(settings, cr._llm(settings, None), r, BLANK_LINE)
    assert out["drafter"] == "ai" and out["help"] == "Compare blank tokens." and out["result"]["status"] == "passed"
    out = rd.suggest_check(settings, cr._llm(settings, None), r, BLANK_LINE)
    # Grounding (D145): the unknown table goes back to the agent once, then the rules take over and say why.
    assert "missing_table" in seen[-1] and "does not match the tables" in seen[-1]
    assert "comes from the rules" in out["notice"] and "missing_table" in out["notice"]
    assert "pan_token IS NULL" in out["query"]


def _sentences(text):
    return [s for s in re.split(r"(?<=[.?!])\s+", text) if s.strip()]


def test_flags_say_in_plain_words_what_the_check_does_and_what_happens_now(settings):
    from prism.core import modelling
    req = _to_verify_on_card_transaction(settings)
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    data = spec.model_dump(exclude_none=True)
    data["tests"]["business"].append({"name": "card_number_is_masked", "rule": "pan_token IS NULL",
                                      "description": "Card numbers are hidden", "status": "to_confirm"})
    modelling.save_model(settings, D, data)
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at the schedule", "engineer")
    req = cr.accept(settings, D, req["id"], "engineer")
    rule_flag = next(f for f in req["flags"] if f.get("rule") == "card_number_is_masked")
    assert rule_flag["model"] == "card_transaction"
    text = rule_flag["text"]
    assert "Card numbers are hidden" in text and "warning" in text and "not in your request" in text
    for f in req["flags"]:
        if f.get("by") == "agent" or f["kind"] == "agent_concern":
            continue
        low = f["text"].lower()
        assert "still to confirm" not in low and "breach" not in low and "generated tests" not in low, f["text"]
        for s in _sentences(f["text"]):
            assert len(s.split()) <= 24, s


def test_review_findings_name_real_tables_and_carry_a_suggestion(settings, monkeypatch):
    from prism.core import modelling
    req = _to_verify_on_card_transaction(settings)
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    inp = spec.inputs[0]
    assert inp.alias != inp.ref
    reply = {"findings": [{"severity": "high", "text": f"Nothing removes duplicate `{inp.alias}` rows.",
                           "suggestion": f"Keep the latest {inp.alias} row per key."}], "summary": "ok"}
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: json.dumps(reply))
    old = cr._load(settings, D, req["id"])  # a request built before D168 has no review from Build: Review looks in full
    old.pop("build_review"), old.pop("review_base")
    cr._save(settings, old)
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at the schedule", "engineer")
    req = cr.accept(settings, D, req["id"], "engineer")
    agent = next(f for f in req["flags"] if f["stage"] == "review" and "duplicate" in f["text"])
    assert f"`{inp.ref}`" in agent["text"] and f"`{inp.alias}`" not in agent["text"]
    assert agent["suggestion"] == f"Keep the latest {inp.ref} row per key."  # alias "txn": 3 letters, a whole word
    sensitive = next(f for f in req["flags"] if f["stage"] == "review" and "personal or card" in f["text"])
    assert sensitive["suggestion"].startswith("Leave out")


def test_the_author_sees_review_as_read_only_and_cannot_decide_its_flags(settings):
    req = _to_review_on_card_transaction(settings)  # written by "originator"
    flag = next(f for f in req["flags"] if f["stage"] == "review")
    with pytest.raises(cr.RequestError, match="reviewer decides"):
        cr.resolve_flag(settings, D, req["id"], flag["id"], "fine for now, it is masked", "originator")
    with pytest.raises(cr.RequestError, match="reviewer decides"):
        cr.resolve_flag(settings, D, req["id"], flag["id"], "drop it", "originator", change=True)
    req = cr.resolve_flag(settings, D, req["id"], flag["id"], "pan_token is a vault token, not a card", "steward")
    with pytest.raises(cr.RequestError, match="reviewer decides"):
        cr.reopen_flag(settings, D, req["id"], flag["id"], "originator")
    mine = cr.for_viewer(cr.get_request(settings, D, req["id"]), "originator")
    assert mine["viewer_is_author"] is True and mine["can_accept"] is False
    assert mine["accept_block"].startswith("You wrote this request")
    theirs = cr.for_viewer(cr.get_request(settings, D, req["id"]), "steward")
    assert theirs["viewer_is_author"] is False


def test_the_request_page_knows_whether_the_signed_in_person_wrote_it(client):
    client.post("/api/auth/login", json={"username": "engineer", "password": "prism"})
    created = client.post(f"/api/domains/{D}/requests", json={"text": "Daily settled totals per merchant."}).json()
    assert created["viewer_is_author"] is True
    got = client.get(f"/api/domains/{D}/requests/{created['id']}").json()
    assert got["viewer_is_author"] is True


def test_yes_no_and_count_columns_are_not_personal_details():
    from prism.core import request_agent
    assert not request_agent.sensitive_name("has_bcmc_iban_bic")
    assert not request_agent.sensitive_name("is_email_verified")
    assert not request_agent.sensitive_name("iban_count")
    assert request_agent.sensitive_name("bcmc_iban_bic") and request_agent.sensitive_name("shopper_email")


def _send_review_back_and_return(settings, req):
    req = cr.send_back(settings, D, req["id"], "", "steward")
    assert req["stage"] == "build"
    req = accept_build(settings, D, req["id"], "owner")  # build -> verify
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at the schedule", "engineer")
    return cr.accept(settings, D, req["id"], "engineer")  # verify -> review


def test_a_second_review_keeps_decisions_on_unchanged_points_and_says_why_it_is_back(settings):
    req = _to_review_on_card_transaction(settings)
    review = [f for f in req["flags"] if f["stage"] == "review"]
    keep, change = review[0], review[1]
    first_ids = {f["id"] for f in review}
    req = cr.resolve_flag(settings, D, req["id"], keep["id"], "pan_token is a vault token, not a card number"
                          if keep["severity"] == "high" else "ok", "steward")
    req = cr.resolve_flag(settings, D, req["id"], change["id"], "drop pan_token", "steward", change=True)
    req = _send_review_back_and_return(settings, req)
    assert req["stage"] == "review"
    [round1] = req["review_rounds"]
    assert round1["by"] == "steward" and any("drop pan_token" in c for c in round1["changes"])
    again = [f for f in req["flags"] if f["stage"] == "review"]
    kept = next(f for f in again if f["text"] == keep["text"])
    assert kept["resolved_by"] == "steward" and kept["carried"] and not kept.get("new")
    assert not any(f.get("new") for f in again if f["text"] in {x["text"] for x in review})
    # the earlier round's flags stay readable, and new flags get new numbers
    assert {f["id"] for f in round1["flags"]} == first_ids
    assert not first_ids & {f["id"] for f in again}


def _live_request(settings):
    req = _to_review_on_card_transaction(settings)
    for f in [f for f in req["flags"] if f["stage"] == "review" and not f.get("resolved_by")]:
        reason = "pan_token is a vault token, not a card number" if f["severity"] == "high" else "ok"
        req = cr.resolve_flag(settings, D, req["id"], f["id"], reason, "steward")
    req = cr.accept(settings, D, req["id"], "steward")
    assert req["stage"] == "live"
    return req


def test_a_live_request_cannot_be_deleted_and_is_archived_instead(settings):
    from prism.core import activity
    req = _live_request(settings)
    plan = cr.delete_plan(settings, D, req["id"])
    assert plan["allowed"] is False and "live" in plan["reason"].lower()
    with pytest.raises(cr.RequestError, match="is live"):
        cr.delete_request(settings, D, req["id"], "steward")
    req = cr.archive_request(settings, D, req["id"], "steward")
    assert req["archived"]["by"] == "steward"
    row = next(r for r in cr.list_requests(settings, D) if r["id"] == req["id"])
    assert row["archived"] is True
    assert any(e["kind"] == "request_archived" for e in activity._recorded(settings))


def test_deleting_after_build_says_what_goes_and_can_keep_or_remove_the_model_draft(settings):
    from prism.core import modelling
    req = _to_verify_on_card_transaction(settings)
    plan = cr.delete_plan(settings, D, req["id"])
    assert plan["allowed"] is True and plan["model_draft"] == {"model": "card_transaction", "new": False}
    assert any("files" in line for line in plan["removes"])
    cr.delete_request(settings, D, req["id"], "steward", model_draft="keep")
    assert modelling.load_model(settings, D, "card_transaction")[1] == "draft"
    req = _to_verify_on_card_transaction(settings)
    cr.delete_request(settings, D, req["id"], "steward", model_draft="remove")
    assert modelling.load_model(settings, D, "card_transaction")[1] != "draft"
    assert req["id"] not in {r["id"] for r in cr.list_requests(settings, D)}
    from prism.core import activity
    gone = [e for e in activity._recorded(settings) if e["kind"] == "request_deleted"]
    assert len(gone) == 2 and "removed the model draft" in gone[-1]["message"]


def test_delete_asks_through_the_api_and_refuses_live(client, settings):
    req = _live_request(settings)
    assert client.get(f"/api/domains/{D}/requests/{req['id']}/delete-plan").json()["allowed"] is False
    assert client.delete(f"/api/domains/{D}/requests/{req['id']}").status_code == 409
    assert client.post(f"/api/domains/{D}/requests/{req['id']}/archive").json()["archived"]


# Roll back a Live request (D147) -------------------------------------------------------------------------------

def test_every_published_model_spec_is_kept_by_version(settings):
    from prism.core import modelling
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    first = spec.spec_version
    data = spec.model_dump(exclude_none=True)
    data["description"] = "Changed once"
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, "card_transaction")
    kept_before = modelling.model_version_spec(settings, D, "card_transaction", first)
    kept_now = modelling.model_version_spec(settings, D, "card_transaction", first + 1)
    assert kept_before is not None and kept_before.description == spec.description
    assert kept_now is not None and kept_now.description == "Changed once"


def test_a_live_request_rolls_back_through_a_new_request_with_the_old_spec(settings):
    from prism.core import modelling
    before, _ = modelling.load_model(settings, D, "card_transaction", prefer_draft=False)
    live = _live_request(settings)
    assert live["live"]["previous_version"] == before.spec_version
    assert cr.rollback_plan(settings, D, live["id"])["allowed"] is True
    with pytest.raises(cr.RequestError, match="why"):
        cr.rollback_request(settings, D, live["id"], " ", "originator")
    back = cr.rollback_request(settings, D, live["id"], "Refund totals went wrong in the daily report", "originator")
    assert back["stage"] == "build" and back["rollback"]["of"] == live["id"]
    assert back["rollback"]["to_version"] == before.spec_version
    assert {"intent", "spec", "plan", "build"} <= set(back["files"])
    draft, status = modelling.load_model(settings, D, "card_transaction")
    assert status == "draft" and draft.build.sql == before.build.sql
    original = cr.get_request(settings, D, live["id"])
    assert original["rolled_back_by"] == back["id"] and original["stage"] == "live"
    assert cr.rollback_plan(settings, D, live["id"])["allowed"] is False  # one roll back at a time
    # Verify, Review by someone else, Live: the old logic is published as a new version
    req = cr.accept(settings, D, back["id"], "originator")  # build -> verify
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "report shows the old logic", "steward")
    req = cr.accept(settings, D, req["id"], "originator")  # verify -> review; whoever accepts Verify built it (D167)
    for f in [f for f in req["flags"] if f["stage"] == "review" and not f.get("resolved_by")]:
        reason = "pan_token is a vault token, not a card number" if f["severity"] == "high" else "ok"
        req = cr.resolve_flag(settings, D, req["id"], f["id"], reason, "steward")
    with pytest.raises(cr.RequestError, match="another person"):
        cr.accept(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "steward")
    assert req["stage"] == "live"
    now, _ = modelling.load_model(settings, D, "card_transaction", prefer_draft=False)
    assert now.build.sql == before.build.sql and now.spec_version > live["live"]["version"]


def test_a_new_model_or_an_unkept_version_cannot_be_rolled_back(settings):
    req = _live_request(settings)
    path = cr._dir(settings, D, req["id"]) / "request.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    data["live"]["previous_version"] = 99
    path.write_text(json.dumps(data), encoding="utf-8")
    plan = cr.rollback_plan(settings, D, req["id"])
    assert plan["allowed"] is False and "did not keep version 99" in plan["reason"]
    data["live"]["previous_version"] = None
    data["model"] = None
    path.write_text(json.dumps(data), encoding="utf-8")
    assert "new model" in cr.rollback_plan(settings, D, req["id"])["reason"]


def test_deleting_a_roll_back_frees_the_original_request(settings):
    live = _live_request(settings)
    back = cr.rollback_request(settings, D, live["id"], "refund totals went wrong", "originator")
    assert cr.get_request(settings, D, live["id"])["rolled_back_by"] == back["id"]
    cr.delete_request(settings, D, back["id"], "originator", model_draft="remove")
    original = cr.get_request(settings, D, live["id"])
    assert not original.get("rolled_back_by")
    assert original["timeline"][-1]["event"] == "rollback_deleted"
    assert cr.rollback_plan(settings, D, live["id"])["allowed"] is True



# Who accepts each stage -------------------------------------------------------------------------------------------

def test_the_person_who_started_a_request_does_not_accept_its_intent_or_spec(settings):
    req = cr.create_request(settings, D, TEXT, "originator")
    rid = req["id"]
    req = cr.submit_intent(settings, D, rid, "originator")
    seen = cr.for_viewer(cr.get_request(settings, D, rid), "originator")
    assert seen["viewer_waits"] is True and seen["can_accept"] is False
    assert "someone else accepts intent.md" in seen["accept_block"]
    assert cr.for_viewer(cr.get_request(settings, D, rid), "owner")["viewer_waits"] is False
    req = cr.accept(settings, D, rid, "owner")
    assert req["stage"] == "spec"
    seen = cr.for_viewer(req, "originator")
    assert seen["viewer_waits"] is True and "someone else accepts spec.md" in seen["accept_block"]
    flag = req["flags"][0]
    with pytest.raises(cr.RequestError, match="someone else decides"):
        cr.resolve_flag(settings, D, rid, flag["id"], "ok", "originator")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, rid, f["id"], "ok", "owner")
    with pytest.raises(cr.RequestError, match="someone else accepts spec.md"):
        cr.accept(settings, D, rid, "originator")
    req = cr.accept(settings, D, rid, "owner")
    assert req["stage"] == "plan"
    assert cr.for_viewer(req, "originator")["viewer_waits"] is False  # a data engineer may accept the plan


def test_spec_changes_queue_and_go_to_the_agent_in_one_redraft(settings):
    req = cr.create_request(settings, D, "", "originator", story="FIN-102")
    rid = req["id"]
    cr.submit_intent(settings, D, rid, "originator")
    req = cr.accept(settings, D, rid, "owner")
    sensitive = next(f for f in req["flags"] if f["kind"] == "sensitive_columns")
    other = next(f for f in req["flags"] if f["id"] != sensitive["id"])
    req = cr.resolve_flag(settings, D, rid, sensitive["id"], "mask every personal column", "owner", change=True)
    req = cr.resolve_flag(settings, D, rid, other["id"], "say which table is the full list", "owner", change=True)
    assert len(req["files"]["spec"]) == 1  # nothing redrafted yet
    assert "Send queued changes to the agent" in req["accept_block"]
    req = cr.send_back(settings, D, rid, "", "owner")
    assert len(req["files"]["spec"]) == 2  # one redraft for both changes
    note = req["messages"][-2]["text"] if req["messages"][-1]["role"] == "agent" else req["messages"][-1]["text"]
    assert "mask every personal column" in note and "say which table is the full list" in note
    # The personal columns are still in the inputs, so the rule raises the point again; the change sent for it is
    # carried, not asked again.
    again = next(f for f in req["flags"] if f["kind"] == "sensitive_columns")
    assert again["resolved_by"] == "owner" and again["sent"] is True
    assert again["resolution"] == "Change sent to the agent: mask every personal column"


def test_a_new_model_is_never_its_own_input(settings, monkeypatch):
    intent_md = request_agent.template("intent")["body"]
    reply = {"title": "Card tokens for disputes", "layer": "base", "model_name": "card_transaction_disputes",
             "reply": "Got it.", "intent_markdown": intent_md, "questions": [], "assumptions": [],
             "inputs": ["card_transaction_disputes", "card_transaction"]}
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: json.dumps(reply))
    monkeypatch.setattr(request_agent, "domain_catalog", lambda s, d: [
        {"ref": "card_transaction", "kind": "model", "layer": "base", "data": "synthetic", "columns": []},
        {"ref": "card_transaction_disputes", "kind": "model", "layer": "base", "data": "preview", "columns": []}])
    req = cr.create_request(settings, D, "Card transactions with the card token, for disputes.", "originator")
    assert req["model_name"] == "card_transaction_disputes"
    assert req["inputs"] == ["card_transaction"]


# Verify reads the version live now -------------------------------------------------------------------------------

def test_verify_names_the_new_build_and_reads_the_version_live_now(settings):
    from prism.core import modelling
    req = _to_verify_on_card_transaction(settings)
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    built = request_delivery._build_output(settings, spec)
    tables = request_delivery.check_tables(settings, spec, built)
    assert {"card_transaction__new", "card_transaction__published"} <= set(tables)
    # A check can read the version live now, here in PRISM, with no AWS
    r = request_delivery.try_check(settings, req, "SELECT * FROM card_transaction__published p "
                                                  "ANTI JOIN card_transaction__new n USING (transaction_id)")
    assert r["status"] == "passed"
    # The shown SQL names the new build, and a shown check still becomes a model rule
    assert request_delivery.show_sql("SELECT * FROM output WHERE amount < 0", "card_transaction") == \
        "SELECT * FROM card_transaction__new WHERE amount < 0"
    rules = request_delivery.request_rules(req, [{"id": "A9", "text": "x", "how": "sql",
                                                  "check": "SELECT * FROM card_transaction__new WHERE amount < 0"}])
    assert rules[0]["rule"] == "NOT (amount < 0)"


def test_same_columns_as_the_live_version_is_checked_by_prism_not_a_person(settings):
    from prism.core import modelling
    _to_verify_on_card_transaction(settings)
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    built = request_delivery._build_output(settings, spec)
    tables = request_delivery.check_tables(settings, spec, built)
    line = {"id": "A3", "text": "The old and new tables have the same column names in the same order",
            "how": "person", "check": "compare the tables"}
    [r] = request_delivery._run_checks(built["output"], {}, [line], {}, tables)
    assert r["status"] == "passed" and "compared the columns" in r["message"]
    narrower = built["output"].drop_columns([built["output"].schema.names[1]])
    [r] = request_delivery._run_checks(narrower, {}, [line], {}, {**tables, "card_transaction__new": narrower})
    assert r["status"] == "failed" and r["failed_rows"] >= 1


# The spec follows the accepted intent and today's catalog (D160) ---------------------------------------------

ADYEN_TEXT = ("Build a base table adyen_payment_event. One row for each Adyen payment and each Adyen refund. "
              "Use adyen_settlement_detail and adyen_new_report.")


def _late_object(monkeypatch):
    """adyen_new_report is onboarded after the request is written: the catalog has it only once `loaded` is set."""
    real = request_agent.domain_catalog
    state = {"loaded": False}

    def catalog(settings, domain):
        items = real(settings, domain)
        if state["loaded"]:
            items = items + [{"ref": "adyen_new_report", "kind": "object", "system": "adyen", "connector": "file_csv",
                              "group": None, "description": "", "key": ["psp_reference"], "data": "datalake",
                              "columns": [{"name": "psp_reference", "type": "string", "description": ""}]}]
        return items

    monkeypatch.setattr(request_agent, "domain_catalog", catalog)
    return state


def test_spec_uses_the_stewards_title_and_model_name(settings):
    req = cr.create_request(settings, D, ADYEN_TEXT, "originator")
    rid = req["id"]
    first = req["model_name"]
    assert f"- Model: {first}" in req["current"]["intent"]  # the intent names the table, so it can be corrected
    cr.submit_intent(settings, D, rid, "originator")
    edited = re.sub(r"^# Intent: .*", "# Intent: Payment gateway base from three Adyen files", req["current"]["intent"],
                    count=1, flags=re.M).replace(f"- Model: {first}", "- Model: payment_gateway_base")
    req = cr.edit_file(settings, D, rid, "intent", edited, "steward", note="Target table name changed")
    assert req["title"] == "Payment gateway base from three Adyen files" and req["model_name"] == "payment_gateway_base"
    req = cr.accept(settings, D, rid, "steward")
    assert req["current"]["spec"].startswith("# Spec: Payment gateway base from three Adyen files")
    assert "- Model: payment_gateway_base" in req["current"]["spec"]
    assert first not in req["current"]["spec"]
    req = cr.get_request(settings, D, rid)
    assert req["title"] == "Payment gateway base from three Adyen files"  # the list shows it too


def test_intent_model_name_without_a_model_line():
    before = "# Intent: x\n\n## Problem\nBuild a base table adyen_payment_event from adyen_settlement_detail.\n"
    after = "# Intent: x\n\n## Problem\nBuild a base table payment_gateway_base from adyen_settlement_detail.\n"
    assert request_agent.intent_model(before, after, "adyen_payment_event", {"adyen_settlement_detail"}) == \
        "payment_gateway_base"
    assert request_agent.intent_model(before, before, "adyen_payment_event") is None  # kept
    two = after.replace("from", "and other_new_name from")
    assert request_agent.intent_model(before, two, "adyen_payment_event") is None  # not sure which: keep it
    assert request_agent.intent_model(before, after + "- Model: my_model\n", "adyen_payment_event") == "my_model"
    assert request_agent.intent_title("# Intent: Payments base\n") == "Payments base"
    assert request_agent.intent_title("# Intent: <outcome in a few words>") is None


def test_old_request_takes_the_accepted_intent_edit_on_redraft(settings):
    """A request accepted before D160 still has the agent's title; the spec redraft takes the steward's version."""
    req = cr.create_request(settings, D, ADYEN_TEXT, "originator")
    rid = req["id"]
    cr.submit_intent(settings, D, rid, "originator")
    stored = cr._load(settings, D, rid)  # written by the old template: no "- Model:" line
    draft = cr._read_file(settings, stored, "intent")
    draft = re.sub(r"^- Model: .*\n", "", draft, flags=re.M).replace(stored["model_name"], "adyen_payment_event")
    (cr._dir(settings, D, rid) / "intent.v1.md").write_text(draft, encoding="utf-8")
    edited = draft.replace("# Intent: ", "# Intent: Steward title, was ", 1).replace("adyen_payment_event",
                                                                                     "payment_gateway_base")
    cr.edit_file(settings, D, rid, "intent", edited, "steward")
    stored = cr._load(settings, D, rid)  # what PRISM kept before D160: the agent's title and name
    stored.update(title="One row per Adyen payment and refund", title_from="agent", model_name="adyen_payment_event")
    stored.pop("model_from", None)
    cr._save(settings, stored)
    req = cr.accept(settings, D, rid, "steward")
    assert req["title"].startswith("Steward title") and req["model_name"] == "payment_gateway_base"
    assert req["current"]["spec"].startswith("# Spec: Steward title")


def test_spec_looks_at_the_catalog_again(settings, monkeypatch):
    state = _late_object(monkeypatch)
    req = cr.create_request(settings, D, ADYEN_TEXT, "originator")
    rid = req["id"]
    assert "adyen_new_report" not in req["inputs"]
    stored = cr._load(settings, D, rid)
    stored["questions"] = [
        {"id": "Q1", "topic": None, "text": "`adyen_new_report` is not in the catalog. How will it be provided?",
         "options": ["Upload it", "Wait"], "why": "", "answer": None, "answered_by": None, "time": None},
        {"id": "Q2", "topic": None, "text": "Two records of one event can have the same latest `booking_date`. "
         "Which record should win?", "options": [], "why": "", "answer": None, "answered_by": None, "time": None}]
    cr._save(settings, stored)
    cr.submit_intent(settings, D, rid, "originator")
    state["loaded"] = True  # the object is onboarded while the intent waits for review
    req = cr.accept(settings, D, rid, "steward")
    q1, q2 = req["questions"]
    assert q1["answered_by"] == "PRISM" and "adyen_new_report is there now" in q1["answer"]
    assert q2["answer"] is None
    assert "adyen_new_report" in req["inputs"] and "adyen_settlement_detail" in req["inputs"]
    open_flags = [f for f in req["flags"] if f["kind"] == "open_question"]
    assert [f["key"] for f in open_flags] == ["Q2"]  # one flag per question still open, none for Q1
    assert "adyen_new_report" in req["messages"][-1]["text"] and "closed Q1" in req["messages"][-1]["text"]
    # The reviewer's answer on the flag goes back to the question, and undo takes it away again.
    flag = open_flags[0]
    req = cr.resolve_flag(settings, D, rid, flag["id"], "The later status wins", "steward")
    assert req["questions"][1]["answer"] == "The later status wins"
    req = cr.reopen_flag(settings, D, rid, flag["id"], "steward")
    assert req["questions"][1]["answer"] is None
    req = cr.resolve_flag(settings, D, rid, flag["id"], "Kept as it is", "steward")
    assert req["questions"][1]["answer"] is None  # keeping the draft is not an answer


def test_ai_spec_gets_prisms_facts_and_does_not_repeat_open_questions(settings, monkeypatch):
    spec_md = request_agent.template("spec")["body"].replace("<outcome in a few words>", "Old title from the chat")
    spec_md = spec_md.replace("<snake_case model name>", "adyen_payment_event")
    seen = []
    concerns = ["Please choose the tie-break rule when two records of one event share the latest `booking_date`.",
                "Fees may double count."]

    def complete(_llm, system, messages, max_tokens=0):
        seen.append(messages[-1]["content"])
        return json.dumps({"spec_markdown": spec_md, "concerns": concerns})

    req = cr.create_request(settings, D, ADYEN_TEXT, "originator")
    rid = req["id"]
    stored = cr._load(settings, D, rid)
    stored["questions"] = [{"id": "Q1", "topic": None, "text": "Two records of one event can have the same latest "
                            "`booking_date`. Which record should win?", "options": [], "why": "", "answer": None,
                            "answered_by": None, "time": None}]
    cr._save(settings, stored)
    cr.submit_intent(settings, D, rid, "originator")
    edited = re.sub(r"^- Model: .*", "- Model: payment_gateway_base", req["current"]["intent"], flags=re.M)
    cr.edit_file(settings, D, rid, "intent", edited, "steward")
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", complete)
    req = cr.accept(settings, D, rid, "steward")
    assert "Model name: payment_gateway_base" in seen[0] and "Open questions (PRISM flags each one" in seen[0]
    assert "accepted by steward" in seen[0]
    spec = req["current"]["spec"]
    assert spec.startswith(f"# Spec: {req['title']}") and "- Model: payment_gateway_base" in spec
    texts = [f["text"] for f in req["flags"]]
    assert "Fees may double count." in texts and not any("tie-break" in t for t in texts)
    assert sum(1 for f in req["flags"] if f["kind"] == "open_question") == 1


def test_rebuild_takes_todays_inputs_and_the_corrected_name(settings):
    """REQ-5 reached Build with an input that is gone and the agent's old name: the build saved nothing."""
    req = cr.create_request(settings, D, ADYEN_TEXT, "originator")
    rid = req["id"]
    cr.submit_intent(settings, D, rid, "originator")
    req = cr.accept(settings, D, rid, "steward")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, rid, f["id"], "Kept as it is", "steward")
    req = cr.accept(settings, D, rid, "steward")  # spec accepted, plan drafted
    stored = cr._load(settings, D, rid)
    stored.update(inputs=["adyen_received_payments_report"], model_name="payment_gateway_base", model_from="person")
    cr._save(settings, stored)
    from prism.core import request_delivery
    real = request_delivery.build_model
    names = []

    def build(settings_, llm_, req_, note=None, checks=None, **_k):
        names.append((req_.get("built_model"), list(req_["inputs"])))
        return real(settings_, llm_, req_, note, checks)

    monkeypatch = pytest.MonkeyPatch()
    monkeypatch.setattr(request_delivery, "build_model", build)
    try:
        req = cr.accept(settings, D, rid, "steward")  # plan accepted: the agent builds
    finally:
        monkeypatch.undo()
    assert names[0] == (None, ["adyen_settlement_detail"])  # the gone input left out, the named one kept
    assert req["build"]["ok"], req["build"]
    assert req["build"]["model"] == "payment_gateway_base" and req["inputs"] == ["adyen_settlement_detail"]
    assert "adyen_received_payments_report is not in the catalog any more" in req["messages"][-1]["text"]
    # A failed build's name does not stick: the next build uses the name in the accepted intent.
    stored = cr._load(settings, D, rid)
    stored.update(built_model="adyen_payment_event", model_name="payment_gateway_event")
    cr._save(settings, stored)
    req = cr.send_back(settings, D, rid, "Rebuild please", "steward")
    assert req["build"]["model"] == "payment_gateway_event"


def test_mark_build_ready_is_off_while_the_build_made_no_model(settings):
    req = cr.create_request(settings, D, ADYEN_TEXT, "originator")
    rid = req["id"]
    cr.submit_intent(settings, D, rid, "originator")
    req = cr.accept(settings, D, rid, "steward")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, rid, f["id"], "Kept as it is", "steward")
    cr.accept(settings, D, rid, "steward")
    stored = cr._load(settings, D, rid)
    stored["inputs"], stored["sources"], stored["messages"] = [], [], []  # nothing to build from
    cr._save(settings, stored)
    req = cr.accept(settings, D, rid, "steward")  # plan accepted: the build fails
    assert req["stage"] == "build" and not req["build"]["ok"]
    assert not req["can_accept"] and req["accept_block"].startswith("The build made no model (The request names no")
    with pytest.raises(cr.RequestError, match="made no model"):
        cr.accept(settings, D, rid, "originator")
