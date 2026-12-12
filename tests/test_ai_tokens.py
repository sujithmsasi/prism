"""Fewer AI tokens (D151): a small model for light steps, cached request context, and leaner prompts."""

import types

import pytest

from prism.core import ai_log, context_budget, llm, settings_store
from prism.core import request_delivery as rd

D = "finance_accounting"
MARK = {"type": "ephemeral"}


@pytest.fixture(autouse=True)
def _fresh():
    ai_log.clear_memory()
    llm._LIGHT_FAILED.clear()
    yield
    llm._LIGHT_FAILED.clear()


def _ok(text="OK"):
    return types.SimpleNamespace(stop_reason="end_turn", content=[types.SimpleNamespace(type="text", text=text)],
                                 usage=types.SimpleNamespace(input_tokens=10, output_tokens=2))


def _client(monkeypatch, replies, sent):
    class Messages:
        def create(self, **p):
            sent.append(p)
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "_client", lambda _l: types.SimpleNamespace(messages=Messages()))


# A model per step ----------------------------------------------------------------------------------------------

def test_light_steps_use_the_small_model_and_the_rest_the_main_one():
    s = llm.LLMSettings(model_id="claude-opus-5-5", light_model_id="claude-haiku-5-5")
    assert llm.model_for(s, "suggest_check") == "claude-haiku-5-5"
    assert llm.model_for(s, "review") == "claude-haiku-5-5"
    assert llm.model_for(s, "spec") == "claude-opus-5-5" and llm.model_for(s, "model_draft") == "claude-opus-5-5"
    assert llm.model_for(llm.LLMSettings(light_model_id=None), "review") == llm.DEFAULT_MODELS["anthropic"]


def test_the_step_asking_picks_the_model_and_the_log_names_it(monkeypatch, tmp_path):
    sent = []
    _client(monkeypatch, [_ok(), _ok()], sent)
    s = llm.LLMSettings(light_model_id="claude-haiku-5-5", log_dir=tmp_path)
    with ai_log.scope(feature="review"):
        llm.complete(s, "Review.", [{"role": "user", "content": "x"}])
    with ai_log.scope(feature="spec"):
        llm.complete(s, "Spec.", [{"role": "user", "content": "x"}])
    assert [p["model"] for p in sent] == ["claude-haiku-5-5", "claude-opus-5-5"]
    assert {c["model"] for c in ai_log.calls(tmp_path)} == {"claude-haiku-5-5", "claude-opus-5-5"}


def test_a_small_model_that_fails_hands_the_step_to_the_main_model(monkeypatch):
    anthropic = pytest.importorskip("anthropic")
    httpx = pytest.importorskip("httpx")
    body = {"type": "error", "error": {"type": "not_found_error", "message": "model: claude-haiku-5-5"}}
    missing = anthropic.NotFoundError(message="404", body=body, response=httpx.Response(
        404, json=body, request=httpx.Request("POST", "https://api.example/v1/messages")))
    sent = []
    _client(monkeypatch, [missing, _ok(), _ok()], sent)
    s = llm.LLMSettings(light_model_id="claude-haiku-5-5")
    with ai_log.scope(feature="review"):
        assert llm.complete(s, "Review.", [{"role": "user", "content": "x"}]) == "OK"
        llm.complete(s, "Review.", [{"role": "user", "content": "x"}])
    assert [p["model"] for p in sent] == ["claude-haiku-5-5", "claude-opus-5-5", "claude-opus-5-5"]  # not tried again


def test_settings_choose_the_small_model_and_its_steps(settings):
    view = settings_store.llm_view(settings)
    assert view["fields"]["light_model_id"]["effective"] == "claude-haiku-5-5"
    assert view["fields"]["light_steps"]["effective"] == "suggest_check,review"
    assert {s["id"] for s in view["steps"]} >= {"spec", "suggest_check", "review"}
    settings_store.save_llm(settings, {"light_model_id": "claude-sonnet-5-5", "light_steps": ["intent", "review"]})
    cfg = llm.load_llm_settings(settings)
    assert cfg.light_model_id == "claude-sonnet-5-5" and cfg.light_steps == ("intent", "review")
    settings_store.save_llm(settings, {"light_model_id": "none"})
    assert llm.load_llm_settings(settings).light_model_id is None
    with pytest.raises(settings_store.SettingsError):
        settings_store.save_llm(settings, {"light_steps": "everything"})


# Cached context --------------------------------------------------------------------------------------------------

def test_caller_marks_stay_and_a_retry_marks_its_last_block():
    first = [{"role": "user", "content": [llm.cached("context"), {"type": "text", "text": "line A1"}]}]
    assert llm.prepared_messages(first) == first
    retry = first + [{"role": "assistant", "content": "{}"}, {"role": "user", "content": "Fix it."}]
    out = llm.prepared_messages(retry)
    assert out[0]["content"][0]["cache_control"] == MARK
    assert out[-1]["content"] == [{"type": "text", "text": "Fix it.", "cache_control": MARK}]
    assert "cache_control" not in str(llm.prepared_messages(retry, cache=False))
    many = [{"role": "user", "content": [llm.cached(str(i))]} for i in range(4)]
    assert str(llm.prepared_messages(many)).count("cache_control") == llm.MAX_MESSAGE_MARKS


def test_every_suggested_check_reads_the_same_cached_model_context(settings, monkeypatch):
    from tests.test_request_fixes import _to_verify
    req = _to_verify(settings)
    seen = []
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda _l, system, messages, max_tokens=0: (
        seen.append(messages[0]["content"]), '{"help": "Look.", "query": null, "why": null}')[1])
    for line in req["verify"]["results"][:2]:
        rd.suggest_check(settings, llm.LLMSettings(), req, line)
    assert len(seen) == 2 and seen[0][0] == seen[1][0] and seen[0][0]["cache_control"] == MARK
    assert seen[0][1]["text"].startswith("Acceptance line") and seen[0][1] != seen[1][1]
    context = seen[0][0]["text"]
    assert "load_timestamp" not in context.split("Inputs")[1].split("Model SQL")[0]  # only what the model reads


# Leaner prompts ----------------------------------------------------------------------------------------------

def test_an_input_is_sent_as_typed_names_and_a_row_table():
    item = {"alias": "txn", "object": "onetimetransaction", "description": None, "key": ["transaction_id"],
            "columns": [{"name": "transaction_id", "type": "bigint", "description": None},
                        {"name": "pan_id", "type": "bigint", "description": "Card, see paninfo"}],
            "rows": [{"transaction_id": 1, "pan_id": 7}, {"transaction_id": 2, "pan_id": None}]}
    out = context_budget.compact_input(item)
    assert out["columns"] == ["transaction_id bigint", "pan_id bigint (Card, see paninfo)"]
    assert out["sample"] == {"columns": ["transaction_id", "pan_id"], "rows": [[1, 7], [2, None]]}
    assert "description" not in out
    assert len(context_budget.json_text(out)) < len(context_budget.json_text(item))


def test_build_prompt_leaves_out_parts_that_do_not_shape_the_sql():
    md = ("# Spec: x\n\n- Status: draft\n\n## Design\nkeep me\n\n## Risks and rollback\ndrop me\n\n"
          "## Acceptance\n| A1 |\n\n## Not in this spec\n- later")
    out = context_budget.sections(md, rd.SPEC_NOT_FOR_BUILD)
    assert out == "# Spec: x\n## Design\nkeep me\n\n## Acceptance\n| A1 |"


def test_the_model_agent_caches_its_first_message(settings, monkeypatch):
    from prism.core import model_agent
    sent = []
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})

    def complete(_l, system, messages, max_tokens=0):
        sent.append(messages)
        raise llm.LLMUnavailable("stop")

    monkeypatch.setattr(llm, "complete", complete)
    model_agent.draft_model(settings, llm.LLMSettings(), D, "lines", "base",
                            [{"ref": "onetimetransaction", "alias": "txn", "kind": "object"}], "conform_and_join", "x")
    block = sent[0][0]["content"][0]
    assert block["cache_control"] == MARK and '"sample":{"columns"' in block["text"]
