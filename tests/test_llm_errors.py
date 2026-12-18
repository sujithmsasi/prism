"""The provider's own reason reaches the person when a call fails, and a request the model does not support is
sent again without the part it refused."""

import types

import pytest

from prism.core import llm

anthropic = pytest.importorskip("anthropic")
httpx = pytest.importorskip("httpx")


def _error(status, message, cls=None):
    body = {"type": "error", "error": {"type": "invalid_request_error", "message": message}, "request_id": "req_1"}
    response = httpx.Response(status, json=body, request=httpx.Request("POST", "https://api.example/v1/messages"))
    cls = cls or {400: anthropic.BadRequestError, 403: anthropic.PermissionDeniedError}[status]
    return cls(message=f"Error code: {status} - {body}", response=response, body=body)


def _client(monkeypatch, replies, sent):
    class Messages:
        def create(self, **params):
            sent.append(params)
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "_client", lambda _l: types.SimpleNamespace(messages=Messages()))


def _ok():
    return types.SimpleNamespace(stop_reason="end_turn", content=[types.SimpleNamespace(type="text", text="OK")],
                                 usage=types.SimpleNamespace(input_tokens=1, output_tokens=1))


@pytest.fixture(autouse=True)
def _clear():
    llm._REJECTED.clear()
    yield
    llm._REJECTED.clear()


def test_no_credit_is_said_plainly_and_remembered(monkeypatch):
    _client(monkeypatch, [_error(400, "Your credit balance is too low to access the Anthropic API. Please go to "
                                      "Plans & Billing to upgrade or purchase credits.")], [])
    s = llm.LLMSettings(provider="anthropic", model_id="claude-opus-5-5")
    with pytest.raises(llm.LLMUnavailable) as err:
        llm.complete(s, "Test.", [{"role": "user", "content": "hi"}])
    assert "no credit left" in str(err.value) and "Plans and Billing" in str(err.value)
    assert llm.last_rejection(s) == str(err.value)


def test_any_other_refusal_shows_the_providers_own_reason(monkeypatch):
    _client(monkeypatch, [_error(400, "max_tokens: must be at least 1")], [])
    with pytest.raises(llm.LLMUnavailable) as err:
        llm.complete(llm.LLMSettings(), "Test.", [{"role": "user", "content": "hi"}])
    assert str(err.value) == "The AI service refused the call (error 400). It said: max_tokens: must be at least 1"


def test_no_access_to_the_model_is_not_called_a_bad_key(monkeypatch):
    _client(monkeypatch, [_error(403, "Your organization does not have access to this model.")], [])
    with pytest.raises(llm.LLMUnavailable) as err:
        llm.complete(llm.LLMSettings(), "Test.", [{"role": "user", "content": "hi"}])
    assert "does not have access to this model" in str(err.value) and "key" not in str(err.value)


def test_a_refused_cache_mark_or_effort_is_dropped_and_the_call_sent_again(monkeypatch):
    sent = []
    _client(monkeypatch, [_error(400, "system.0.cache_control: Extra inputs are not permitted"),
                          _error(400, "output_config.effort: this model does not support effort"), _ok()], sent)
    assert llm.complete(llm.LLMSettings(), "Test.", [{"role": "user", "content": "hi"}]) == "OK"
    assert "cache_control" in str(sent[0]["system"])
    assert "cache_control" not in str(sent[1]["system"]) and "output_config" in sent[1]
    assert "output_config" not in sent[2] and "cache_control" not in str(sent[2])


def test_the_connection_test_leaves_room_for_the_reply(settings, monkeypatch):
    from prism.core import settings_store
    seen = {}
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-test-0000000000")
    from prism.core import ai_log
    monkeypatch.setattr(llm, "complete", lambda cfg, *a, **k: (
        seen.update(k, limit=k.get("max_tokens") or llm.output_limit(cfg, ai_log.current_scope().get("feature"))),
        "OK")[1])
    out = settings_store.run_connection_test(settings, {"provider": "anthropic"}, record=False)
    assert out["ok"] and seen["limit"] >= 1024  # the limit now comes from the feature table (D163)
