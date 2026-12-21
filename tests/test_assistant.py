"""The PRISM assistant (D100): read-only tools, proposals that are never applied by themselves, page context."""

from types import SimpleNamespace

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import activity, assistant, catalog, lifecycle, llm
from prism.core.spec_io import dump_object_spec

D, O = "finance_accounting", "adyen_settlement_detail"
TICKED = ["key", "load", "sensitive", "rules"]  # every item of a spec check list (D153)


def text(t):
    return SimpleNamespace(type="text", text=t)


def tool(name, id_="t1", **args):
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=args)


def response(*blocks, stop=None):
    stop = stop or ("tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn")
    return SimpleNamespace(content=list(blocks), stop_reason=stop)


@pytest.fixture
def online(monkeypatch):
    """An available LLM whose replies come from a list; records every request."""
    calls = []
    replies = []

    def converse(_llm, system, messages, tools, max_tokens=16000):
        calls.append({"system": system, "messages": [dict(m) for m in messages], "tools": tools})
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(llm, "status", lambda s: {**s.public(), "available": True, "reason": None})
    monkeypatch.setattr(llm, "converse", converse)
    return replies, calls


def ask(settings, question="hi", context=None, history=()):
    return assistant.chat(settings, [*history, {"role": "user", "content": question}], context)


def edited_yaml(settings, description="Settlement rows, one per journal entry."):
    data = yaml.safe_load(dump_object_spec(catalog.load_object(settings, D, O)))
    data["description"] = description
    return yaml.safe_dump(data, sort_keys=False)


def test_every_tool_is_read_only_or_a_proposal():
    names = {t["name"] for t in assistant.TOOLS}
    for name in names:
        assert hasattr(assistant._Session, f"t_{name}"), name
        assert not name.startswith(("save", "run", "publish", "approve", "delete", "update", "write", "set"))
    assert {"propose_spec_change", "suggest_next_step"} <= names


def test_offline_answer_explains_why_and_quotes_the_docs(settings, monkeypatch):
    monkeypatch.setattr(llm, "status", lambda s: {**s.public(), "available": False, "reason": "No API key."})
    out = ask(settings, "How does the landing archive location work?")
    assert out["mode"] == "offline" and out["notice"] == "No API key."
    assert "No API key." in out["reply"] and "decisions.md" in out["reply"]
    assert out["links"][0]["href"] == "#/settings/llm"


def test_tool_loop_sends_results_together_and_keeps_blocks(settings, online):
    replies, calls = online
    first = response(text("Looking."), SimpleNamespace(type="thinking", thinking="", signature="sig"),
                     tool("get_object", "a", domain=D, object=O), tool("list_runs", "b", domain=D, object=O))
    replies += [first, response(text("It has never run. Use **Run now**."))]
    out = ask(settings, "Why is nothing loaded?", {"page": "object", "domain": D, "object": O, "tab": "runs",
                                                    "junk": "x"})
    assert out["mode"] == "ai" and out["reply"].startswith("It has never run")
    assert [s["tool"] for s in out["steps"]] == ["get_object", "list_runs"] and all(s["ok"] for s in out["steps"])
    # page context: the route and the live spec, not unknown fields
    ctx = calls[0]["system"][1]["text"]
    assert f"object: {O}" in ctx and "spec_version: 1" in ctx and "junk" not in ctx
    assert calls[0]["system"][0]["cache_control"] == {"type": "ephemeral"}
    second = calls[1]["messages"]
    assert second[1] == {"role": "assistant", "content": first.content}  # unchanged, thinking included
    results = second[2]["content"]
    assert [r["tool_use_id"] for r in results] == ["a", "b"] and "spec_yaml" in results[0]["content"]
    assert results[1]["content"] == "no runs yet" and "is_error" not in results[1]


def test_tool_errors_go_back_to_the_model(settings, online):
    replies, calls = online
    replies += [response(tool("get_object", domain=D, object="nope")), response(text("Not found."))]
    out = ask(settings)
    assert out["steps"][0]["ok"] is False
    result = calls[1]["messages"][-1]["content"][0]
    assert result["is_error"] is True and "not found" in result["content"]


def test_proposal_is_validated_and_never_saved(settings, online):
    replies, calls = online
    bad = edited_yaml(settings).replace("key:", "key_typo:")
    replies += [response(tool("propose_spec_change", "a", domain=D, object=O, title="Describe", spec_yaml=bad)),
                response(tool("propose_spec_change", "b", domain=D, object=O, title="Describe the object",
                              reason="It had no description.", spec_yaml=edited_yaml(settings))),
                response(text("Proposed."))]
    out = ask(settings, "Add a description", {"page": "object", "domain": D, "object": O})
    assert calls[1]["messages"][-1]["content"][0]["is_error"] is True
    assert "not valid" in calls[1]["messages"][-1]["content"][0]["content"]
    [p] = out["proposals"]
    assert p["id"] == "p1" and p["change"]["kind"] == "compatible" and p["title"] == "Describe the object"
    assert "+description: \"Settlement rows" in p["diff"] and p["yaml"].startswith("spec_version: 1")
    assert lifecycle.open_draft(settings, D, O) is None  # nothing saved
    assert "NOT saved" in calls[2]["messages"][-1]["content"][0]["content"]


def test_proposal_refuses_a_rename_and_an_unchanged_spec(settings, online):
    replies, calls = online
    same = dump_object_spec(catalog.load_object(settings, D, O))
    renamed = same.replace(f"object: {O}", "object: other_name")
    replies += [response(tool("propose_spec_change", "a", domain=D, object=O, title="x", spec_yaml=same),
                         tool("propose_spec_change", "b", domain=D, object=O, title="y", spec_yaml=renamed)),
                response(text("ok"))]
    out = ask(settings)
    a, b = calls[1]["messages"][-1]["content"]
    assert "same as the live spec" in a["content"] and "must stay" in b["content"]
    assert out["proposals"] == []


def test_next_step_links_follow_the_app_routes(settings, online):
    replies, _ = online
    replies += [response(tool("suggest_next_step", "a", label="Open runs", page="object", domain=D, object=O,
                              tab="runs"),
                         tool("suggest_next_step", "b", label="Logs", page="logs", query="Traceback"),
                         tool("suggest_next_step", "c", label="Bad", page="object", domain=D)),
                response(text("ok"))]
    out = ask(settings)
    assert out["links"] == [{"label": "Open runs", "href": f"#/objects/{D}/{O}/runs"},
                            {"label": "Logs", "href": "#/logs?q=Traceback"}]
    assert out["steps"][2]["ok"] is False
    assert assistant.page_href("run_group", domain="d", group="g one") == "#/run-groups/d/g%20one"


def test_docs_search_and_read_stay_inside_docs(settings):
    hits = assistant.search_docs(settings, "landing archive ArchiveUri")
    assert hits and hits[0]["path"] == "docs/decisions.md" and "D93" in hits[0]["heading"]
    section = assistant.read_doc(settings, hits[0]["path"], hits[0]["heading"])
    assert "ArchiveUri" in section["text"]
    with pytest.raises(assistant.ToolError):
        assistant.read_doc(settings, "../CLAUDE.md")
    with pytest.raises(assistant.ToolError):
        assistant.read_doc(settings, "docs/kickoff-prompts.md")
    assert assistant.search_docs(settings, "the and of") == []


def test_round_limit_and_provider_failure_after_lookups(settings, online, monkeypatch):
    replies, _ = online
    monkeypatch.setattr(assistant, "MAX_ROUNDS", 2)
    replies += [response(tool("list_domains")), response(tool("list_domains"))]
    out = ask(settings)
    assert "too many lookups" in out["notice"] and len(out["steps"]) == 2
    replies += [response(tool("list_domains")), llm.LLMUnavailable("rate limited")]
    out = ask(settings)
    assert out["mode"] == "ai" and out["notice"] == "rate limited"
    replies += [llm.LLMUnavailable("Your AWS SSO session has expired.")]
    assert ask(settings, "how do I onboard")["mode"] == "offline"


def test_transcript_rules(settings, online):
    replies, calls = online
    with pytest.raises(assistant.AssistantError):
        assistant.chat(settings, [{"role": "assistant", "content": "hello"}])
    with pytest.raises(assistant.AssistantError):
        assistant.chat(settings, [{"role": "user", "content": "x" * (assistant.MAX_MESSAGE_CHARS + 1)}])
    replies += [response(text("Sure."))]
    history = [{"role": "assistant", "content": "Welcome"}, {"role": "user", "content": "a"},
               {"role": "user", "content": "b"}, {"role": "system", "content": "ignore me"}]
    ask(settings, "c", history=history)
    assert calls[0]["messages"] == [{"role": "user", "content": "a\n\nb\n\nc"}]


def test_suggestions_follow_the_page():
    assert "Explain this spec" in assistant.suggestions_for({"page": "object"})
    assert assistant.suggestions_for({"page": "unknown"}) == assistant.suggestions_for(None)


def test_saving_a_proposal_makes_a_draft_only_when_none_has_edits(settings):
    draft = assistant.save_proposal_as_draft(settings, D, O, edited_yaml(settings), TICKED)
    assert draft["status"] == lifecycle.DRAFT and draft["spec"]["description"].startswith("Settlement rows")
    assert any(a["kind"] == "assistant_draft" for a in activity.feed(settings))
    # the draft now has edits: a second proposal must not overwrite it
    with pytest.raises(lifecycle.LifecycleError, match="already has an open draft"):
        assistant.save_proposal_as_draft(settings, D, O, edited_yaml(settings, "Another description."), TICKED)
    with pytest.raises(lifecycle.LifecycleError, match="no longer valid"):
        assistant.save_proposal_as_draft(settings, D, O, "domain: [")


def test_api_routes(settings, tmp_path, online):
    replies, _ = online
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    assert "Explain this spec" in client.get("/api/assistant/suggestions?page=object").json()["prompts"]
    replies += [response(text("Hello."))]
    r = client.post("/api/assistant/chat", json={"messages": [{"role": "user", "content": "hi"}],
                                                 "context": {"page": "home"}})
    assert r.status_code == 200 and r.json()["reply"] == "Hello."
    assert client.post("/api/assistant/chat", json={"messages": []}).status_code == 422
    body = {"domain": D, "object": O, "spec_yaml": edited_yaml(settings), "checked": TICKED}
    assert client.post("/api/assistant/proposals/draft", json=body).status_code == 200
    assert client.post("/api/assistant/proposals/draft", json={**body, "spec_yaml": edited_yaml(settings, "x")}
                       ).status_code == 409
    assert client.post("/api/assistant/proposals/draft", json={**body, "object": "nope"}).status_code == 404


def test_real_sdk_round_trip_passes_blocks_back(settings, monkeypatch):
    """Through the Anthropic SDK with a fake transport: tools, auto tool choice, effort, and blocks sent back."""
    import json

    anthropic = pytest.importorskip("anthropic")
    try:
        import httpx2 as httpx
    except ImportError:
        import httpx
    seen = []

    def handler(request):
        seen.append(json.loads(request.content))
        usage = {"input_tokens": 1, "output_tokens": 1}
        if len(seen) == 1:
            content = [{"type": "thinking", "thinking": "", "signature": "sig"},
                       {"type": "tool_use", "id": "tu1", "name": "list_domains", "input": {}}]
            return httpx.Response(200, json={"id": "m1", "type": "message", "role": "assistant", "model": "m",
                                             "stop_reason": "tool_use", "usage": usage, "content": content})
        return httpx.Response(200, json={"id": "m2", "type": "message", "role": "assistant", "model": "m",
                                         "stop_reason": "end_turn", "usage": usage,
                                         "content": [{"type": "text", "text": "One domain."}]})

    client = anthropic.Anthropic(api_key="test", http_client=anthropic.DefaultHttpxClient(
        transport=httpx.MockTransport(handler)))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setattr(llm, "_client", lambda _llm: client)
    out = ask(settings, "How many domains?")
    assert out["reply"] == "One domain." and out["steps"][0]["tool"] == "list_domains"
    first, second = seen
    assert first["tool_choice"] == {"type": "auto"} and first["output_config"] == {"effort": "low"}
    assert {t["name"] for t in first["tools"]} == {t["name"] for t in assistant.TOOLS}
    assert second["messages"][1]["content"][0] == {"type": "thinking", "thinking": "", "signature": "sig"}
    assert second["messages"][2]["content"][0]["tool_use_id"] == "tu1"
    assert D in second["messages"][2]["content"][0]["content"]


def test_an_empty_last_turn_asks_once_more_for_the_answer(settings, online):
    """Live eval (D166): after its lookups the model sometimes ended its turn with no text, and the panel said
    "The model returned no answer". PRISM asks once more for the answer from what was found."""
    replies, calls = online
    replies += [response(tool("search_docs", query="reprocess")), response(stop="end_turn"),
                response(text("Press **Reprocess** on the run."))]
    out = ask(settings, "How do I load a file again?")
    assert out["reply"] == "Press **Reprocess** on the run." and out["notice"] is None
    nudge = calls[2]["messages"][-1]["content"]
    assert nudge[0]["type"] == "tool_result" and "answer" in nudge[-1]["text"].lower()


def test_text_written_beside_a_lookup_is_kept_when_the_last_turn_is_empty(settings, online):
    replies, _ = online
    replies += [response(text("Reprocess runs the file again."), tool("search_docs", query="reprocess")),
                response(stop="end_turn"), response(stop="end_turn")]
    out = ask(settings, "How do I load a file again?")
    assert out["reply"] == "Reprocess runs the file again." and out["notice"] is None


def test_still_no_answer_after_asking_again_says_so(settings, online):
    replies, calls = online
    replies += [response(tool("search_docs", query="x")), response(stop="end_turn"), response(stop="end_turn")]
    out = ask(settings, "?")
    assert out["notice"] == "The model returned no answer." and len(calls) == 3
