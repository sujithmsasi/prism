"""Requests: capture, intent review and spec for model work, and the Jira/Confluence mock (D134)."""

import json

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import change_requests as cr
from prism.core import llm, request_agent, settings_store, work_items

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
    assert {q["topic"] for q in req["questions"]} == {"timing", "history"}  # grain and reader are in the words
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
    req = cr.accept(settings, D, rid, "originator")
    assert req["accepted"]["intent"]["self_accepted"] is True
    assert any("self-accept" in e["detail"] for e in req["timeline"])
    assert req["stage"] == "spec" and req["current"]["spec"]
    for heading in request_agent._headings(request_agent.template("spec")["body"]):
        assert f"## {heading}" in req["current"]["spec"]
    assert "star_schema" in req["current"]["spec"]  # the standard it applied is cited
    kinds = {f["kind"] for f in req["flags"]}
    assert {"synthetic_only", "open_questions"} <= kinds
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
        "created_by": "originator", "updated": None, "model": None,
        "model_name": "settled_amount_merchant_day_reconciliation", "layer": "mart", "open_questions": 2,
        "open_flags": 0, "jira": None}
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
    spec_md = request_agent.template("spec")["body"]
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
    assert len(client.get("/api/request-templates").json()) == 2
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
