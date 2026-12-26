"""Token limits per kind of AI call and Bedrock limit use on the AI use page (D163). Bedrock holds input +
max_tokens against the tokens-per-minute limit when a call starts, and on the invoke endpoint each output token of
a Claude 5.x model uses 10 tokens of it, so PRISM asks for what each step needs and shows the limit it used."""

from __future__ import annotations

import pytest

from prism.core import ai_log, llm
from test_ai_use import _fake_client, _response


@pytest.fixture(autouse=True)
def _fresh_log():
    ai_log.clear_memory()
    yield
    ai_log.clear_memory()


def _call(monkeypatch, tmp_path, cfg, feature, *, usage=None, stop="end_turn", max_tokens=None):
    sent = []
    _fake_client(monkeypatch, [_response(usage=usage, stop=stop)], sent)
    with ai_log.scope(feature=feature):
        try:
            llm.complete(cfg, "Role.", [{"role": "user", "content": "hi"}], max_tokens=max_tokens)
        except llm.LLMUnavailable as exc:
            return sent[0], ai_log.calls(tmp_path)[-1], str(exc)
    return sent[0], ai_log.calls(tmp_path)[-1], None


def test_each_feature_asks_for_its_own_output_limit(monkeypatch, tmp_path):  # A1
    cfg = llm.LLMSettings(log_dir=tmp_path)
    for feature, want in (("suggest_check", 1500), ("review", 4000), ("model_draft", 16000), ("plan", 6000),
                          ("object_draft", 12000), ("assistant", 16000), ("something_new", llm.DEFAULT_OUTPUT_LIMIT)):
        sent, call, _ = _call(monkeypatch, tmp_path, cfg, feature)
        assert sent["max_tokens"] == want and call["max_tokens"] == want, feature
    # only two steps ask for 16,000: the assistant (thinking and tool calls share it) and a model build, which writes
    # the whole SQL again (D208); every other step asks for less
    assert [f for f, n in llm.OUTPUT_LIMITS.items() if n >= 16000] == ["model_draft", "assistant"]
    sent, _, _ = _call(monkeypatch, tmp_path, cfg, "review", max_tokens=321)
    assert sent["max_tokens"] == 321  # a caller that names a limit keeps it


def test_config_changes_one_features_limit(settings, tmp_path, monkeypatch):  # A2
    (tmp_path / "config.yaml").write_text(
        "llm:\n  output_limits:\n    review: 2500\n    plan: nonsense\n    spec: -5\n"
        "  burndown:\n    my-model: 3\n", encoding="utf-8")
    cfg = llm.load_llm_settings(settings)
    assert cfg.output_limits == {"review": 2500} and cfg.burndown == {"my-model": 3.0}
    assert llm.output_limit(cfg, "review") == 2500 and llm.output_limit(cfg, "plan") == 6000


def test_an_answer_cut_at_its_limit_is_not_used_and_says_what_to_change(monkeypatch, tmp_path):  # A3
    cfg = llm.LLMSettings(log_dir=tmp_path)
    _, call, error = _call(monkeypatch, tmp_path, cfg, "review", stop="max_tokens")
    assert error == ("The AI's answer for Review was longer than the 4,000 tokens allowed, so it was cut and not "
                     "used. To allow more, set llm.output_limits.review in config.yaml, then try again.")
    assert call["stop_reason"] == "max_tokens"
    assert ai_log.totals(ai_log.calls(tmp_path))["cut_short"] == 1


def test_bedrock_invoke_counts_output_at_the_burndown_rate(monkeypatch, tmp_path):  # A4
    cfg = llm.LLMSettings(log_dir=tmp_path, provider="bedrock", model_id="anthropic.claude-sonnet-5-5",
                          bedrock_api="invoke", light_model_id=None)
    _, call, _ = _call(monkeypatch, tmp_path, cfg, "review",
                       usage={"in": 3000, "out": 1000, "read": 4000, "write": 1000})
    assert call["endpoint"] == "invoke" and call["burndown"] == 10
    assert call["quota_tokens"] == 3000 + 1000 + 1000 * 10  # cache reads do not count
    assert call["reserved_tokens"] == 3000 + 1000 + 4000  # held when the call starts: input + writes + max_tokens


def test_bedrock_mantle_and_the_anthropic_api_have_no_burndown(monkeypatch, tmp_path):  # A5
    mantle = llm.LLMSettings(log_dir=tmp_path, provider="bedrock", model_id="anthropic.claude-sonnet-5-5",
                             bedrock_api="mantle", light_model_id=None)
    _, call, _ = _call(monkeypatch, tmp_path, mantle, "review", usage={"in": 3000, "out": 1000})
    assert call["quota_tokens"] is None and call["burndown"] is None and call["reserved_tokens"] == 7000
    _, call, _ = _call(monkeypatch, tmp_path, llm.LLMSettings(log_dir=tmp_path), "review")
    assert call["endpoint"] is None and call["quota_tokens"] is None and call["reserved_tokens"] is None


def test_burndown_rates_by_model_and_config_wins():  # A6
    assert ai_log.burndown_of("us.anthropic.claude-opus-5-5-20261001-v1:0") == 10
    assert ai_log.burndown_of("anthropic.claude-haiku-5-5") == 10
    assert ai_log.burndown_of("anthropic.claude-sonnet-4-20250514-v1:0") == 5
    assert ai_log.burndown_of("anthropic.claude-unknown-9") is None
    assert ai_log.burndown_of("anthropic.claude-unknown-9", {"claude-unknown-9": 2}) == 2
    use = ai_log.quota_use("bedrock", "invoke", "anthropic.claude-unknown-9", {"input_tokens": 10}, 100)
    assert use == {"quota_tokens": None, "reserved_tokens": 110, "burndown": None}  # not known: not guessed


def test_totals_sum_limit_use_and_the_largest_hold(monkeypatch, tmp_path):  # A7
    cfg = llm.LLMSettings(log_dir=tmp_path, provider="bedrock", model_id="anthropic.claude-opus-5-5",
                          bedrock_api="invoke", light_model_id=None)
    _call(monkeypatch, tmp_path, cfg, "review", usage={"in": 100, "out": 10})
    _call(monkeypatch, tmp_path, cfg, "model_draft", usage={"in": 200, "out": 20})
    t = ai_log.totals(ai_log.calls(tmp_path))
    assert t["quota_tokens"] == (100 + 100) + (200 + 200) and t["quota_calls"] == 2 and t["bedrock_calls"] == 2
    assert t["reserved_max"] == 200 + 16000 and t["cut_short"] == 0 and t["quota_unknown"] == 0
    empty = ai_log.totals([])
    assert empty["quota_tokens"] is None and empty["reserved_max"] is None


def test_invoke_calls_with_an_unknown_rate_are_counted_apart_from_mantle(monkeypatch, tmp_path):  # A7
    unknown = llm.LLMSettings(log_dir=tmp_path, provider="bedrock", model_id="anthropic.claude-new-9",
                              bedrock_api="invoke", light_model_id=None)
    mantle = llm.LLMSettings(log_dir=tmp_path, provider="bedrock", model_id="anthropic.claude-opus-5-5",
                             bedrock_api="mantle", light_model_id=None)
    _call(monkeypatch, tmp_path, unknown, "review")
    _call(monkeypatch, tmp_path, mantle, "review")
    t = ai_log.totals(ai_log.calls(tmp_path))
    assert t["bedrock_calls"] == 2 and t["quota_unknown"] == 1 and t["quota_tokens"] is None


def test_a_cut_answer_outside_any_step_names_no_setting(monkeypatch, tmp_path):  # A3
    sent = []
    _fake_client(monkeypatch, [_response(stop="max_tokens")], sent)
    with pytest.raises(llm.LLMUnavailable, match="for this step .* Try again with a smaller ask"):
        llm.complete(llm.LLMSettings(log_dir=tmp_path), "Role.", [{"role": "user", "content": "hi"}])


def test_a_failed_bedrock_call_records_no_limit_use(monkeypatch, tmp_path):  # A8
    cfg = llm.LLMSettings(log_dir=tmp_path, provider="bedrock", model_id="anthropic.claude-opus-5-5",
                          bedrock_api="invoke", light_model_id=None)
    _fake_client(monkeypatch, [RuntimeError("boom")], [])
    with ai_log.scope(feature="review"), pytest.raises(llm.LLMUnavailable):
        llm.complete(cfg, "Role.", [{"role": "user", "content": "hi"}])
    call = ai_log.calls(tmp_path)[-1]
    assert call["status"] == "error" and call["quota_tokens"] == 0 and call["max_tokens"] == 4000


def test_a_call_that_may_write_more_may_also_take_longer(monkeypatch, tmp_path):  # D208
    cfg = llm.LLMSettings(log_dir=tmp_path, timeout_seconds=120)
    for feature, want in (("review", 120), ("spec", 120), ("model_draft", 240), ("assistant", 240)):
        sent, _, _ = _call(monkeypatch, tmp_path, cfg, feature)
        assert sent["timeout"] == want, feature


def test_an_answer_that_came_is_told_apart_from_a_connection_that_fails(monkeypatch, tmp_path):  # D208
    cfg = llm.LLMSettings(log_dir=tmp_path)
    _, _, cut = _call(monkeypatch, tmp_path, cfg, "model_draft", stop="max_tokens")
    _, _, declined = _call(monkeypatch, tmp_path, cfg, "model_draft", stop="refusal")
    assert "16,000 tokens" in cut and llm.answered(cut) and llm.answered(declined)
    assert not llm.answered("Could not reach the provider (network error or timeout).") and not llm.answered(None)
