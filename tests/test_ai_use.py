"""Leaner, grounded agent (D145): prompt caching, the AI action log, grounding checks and the context budget."""

import json
import types

import pytest

from prism.core import ai_log, context_budget, grounding, llm, modelling
from prism.core import change_requests as cr
from prism.core import request_delivery as rd
from prism.core.plain_language import WRITING_RULES

D = "finance_accounting"
MARK = {"type": "ephemeral"}


@pytest.fixture(autouse=True)
def _fresh_log():
    ai_log.clear_memory()
    yield
    ai_log.clear_memory()


def _response(text="OK", usage=None, stop="end_turn"):
    usage = usage or {}
    return types.SimpleNamespace(
        stop_reason=stop, content=[types.SimpleNamespace(type="text", text=text)],
        usage=types.SimpleNamespace(input_tokens=usage.get("in", 100), output_tokens=usage.get("out", 20),
                                    cache_read_input_tokens=usage.get("read", 0),
                                    cache_creation_input_tokens=usage.get("write", 0)))


def _fake_client(monkeypatch, replies, sent):
    """A provider stand-in: records what PRISM sends and answers with the given responses in turn."""
    class Messages:
        def create(self, **params):
            sent.append(params)
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "_client", lambda _l: types.SimpleNamespace(messages=Messages()))


# Prompt caching -------------------------------------------------------------------------------------------

def test_the_fixed_prompt_carries_one_cache_mark_and_the_rules_once():
    blocks = llm.prepared_system("You are the test agent.")
    assert blocks == [{"type": "text", "text": "You are the test agent."},
                      {"type": "text", "text": WRITING_RULES, "cache_control": MARK}]
    assert llm.prepared_system(blocks) == blocks  # again: still one copy of the rules, one mark


def test_a_changing_block_stays_after_the_cache_mark():
    # The assistant marks its fixed prompt and adds today's date and the page after it.
    system = [{"type": "text", "text": "Fixed role.", "cache_control": MARK}, {"type": "text", "text": "Today is X."}]
    blocks = llm.prepared_system(system)
    assert [b["text"] for b in blocks] == ["Fixed role.", WRITING_RULES, "Today is X."]
    assert [bool(b.get("cache_control")) for b in blocks] == [False, True, False]


def test_caching_can_be_switched_off():
    assert not any(b.get("cache_control") for b in llm.prepared_system("Role.", cache=False))


def test_a_tool_loop_reads_the_conversation_so_far_from_the_cache():
    convo = [{"role": "user", "content": "How many domains?"},
             {"role": "assistant", "content": [{"type": "tool_use", "id": "t1", "name": "x", "input": {}}]},
             {"role": "user", "content": [{"type": "tool_result", "tool_use_id": "t1", "content": "1",
                                           "cache_control": MARK},
                                          {"type": "tool_result", "tool_use_id": "t2", "content": "2"}]}]
    out = llm._cache_tail(convo)
    marks = [b for m in out if isinstance(m["content"], list) for b in m["content"] if b.get("cache_control")]
    assert marks == [out[-1]["content"][-1]]  # only the last block, the earlier mark is gone
    assert "cache_control" in convo[2]["content"][0]  # the caller's list is not changed
    assert llm._cache_tail([{"role": "user", "content": "hi"}])[0]["content"] == [
        {"type": "text", "text": "hi", "cache_control": MARK}]


def test_the_cache_mark_skips_thinking_blocks():
    convo = [{"role": "assistant", "content": [{"type": "text", "text": "Plan."},
                                               {"type": "thinking", "thinking": "", "signature": "s"}]}]
    out = llm._cache_tail(convo)[0]["content"]
    assert out[0].get("cache_control") == MARK and "cache_control" not in out[1]


def test_converse_sends_the_cache_marks(monkeypatch):
    sent = []
    _fake_client(monkeypatch, [_response()], sent)
    llm.converse(llm.LLMSettings(), "Role.", [{"role": "user", "content": "hi"}], tools=[])
    params = sent[0]
    assert params["system"][-1]["cache_control"] == MARK
    assert params["messages"][-1]["content"][-1]["cache_control"] == MARK


def test_settings_read_cache_switch_prices_and_log_folder(settings, tmp_path):
    (tmp_path / "config.yaml").write_text("llm:\n  prompt_cache: false\n  prices:\n"
                                          "    my-model: {input: 1, output: 2}\n", encoding="utf-8")
    cfg = llm.load_llm_settings(settings)
    assert cfg.prompt_cache is False and cfg.prices == {"my-model": {"input": 1, "output": 2}}
    assert cfg.log_dir == tmp_path / "logs"  # the app log's folder (PRISM_LOG_DIR in tests)
    assert llm.load_llm_settings(settings).log_dir == ai_log.log_dir(settings)


# AI action log --------------------------------------------------------------------------------------------

def test_every_call_is_logged_with_tokens_cache_cost_and_scope(monkeypatch, tmp_path):
    sent = []
    _fake_client(monkeypatch, [_response(usage={"in": 1000, "out": 500, "read": 9000, "write": 2000})], sent)
    cfg = llm.LLMSettings(log_dir=tmp_path)
    with ai_log.scope(request="fin/REQ-1", stage="plan"), ai_log.scope(feature="plan"):
        assert llm.complete(cfg, "Role.", [{"role": "user", "content": "hi"}]) == "OK"
        ai_log.result("used")
    [call] = ai_log.calls(tmp_path)
    assert call["feature"] == "plan" and call["request"] == "fin/REQ-1" and call["stage"] == "plan"
    assert (call["input_tokens"], call["output_tokens"], call["cache_read_tokens"], call["cache_write_tokens"]) == \
        (1000, 500, 9000, 2000)
    # claude-opus-5-5: $4 in, $20 out, $0.20 cache read, cache write 1.25 x $4, per million tokens
    assert call["cost_usd"] == pytest.approx((1000 * 4 + 500 * 20 + 9000 * 0.2 + 2000 * 5) / 1e6)
    assert call["status"] == "ok" and call["result"] == "used" and call["latency_ms"] >= 0
    line = (tmp_path / ai_log.FILE_NAME).read_text(encoding="utf-8")
    assert "Role." not in line and "hi" not in json.loads(line.splitlines()[0]).values()  # no prompt text kept


def test_a_failed_call_is_logged_without_cost(monkeypatch, tmp_path):
    anthropic = pytest.importorskip("anthropic")  # fakes an SDK error type

    sent = []
    _fake_client(monkeypatch, [anthropic.APIConnectionError(request=None)], sent)
    with ai_log.scope(feature="review"), pytest.raises(llm.LLMUnavailable):
        llm.complete(llm.LLMSettings(log_dir=tmp_path), "Role.", [{"role": "user", "content": "hi"}])
    [call] = ai_log.calls(tmp_path)
    assert call["status"] == "error" and call["cost_usd"] is None and "Could not reach" in call["error"]


def test_prices_cover_bedrock_ids_and_config_wins():
    assert ai_log.model_key("us.anthropic.claude-opus-5-5") == "claude-opus-5-5"
    assert ai_log.price_of("anthropic.claude-sonnet-5-5")["input"] == 2.0
    assert ai_log.price_of("my-model") is None
    assert ai_log.estimate_cost("my-model", {"input_tokens": 10}) is None
    assert ai_log.model_key("us.anthropic.claude-opus-5-5-20261001-v1:0") == "claude-opus-5-5"
    assert ai_log.price_of("anthropic.claude-sonnet-5-5-v1:0")["input"] == 2.0
    custom = {"anthropic.claude-opus-5-5": {"input": 1, "output": 1}}
    assert ai_log.estimate_cost("anthropic.claude-opus-5-5", {"input_tokens": 1_000_000}, custom) == 1.0


def test_logged_reasons_carry_no_data_values(tmp_path):
    with ai_log.scope(feature="object_draft"):
        ai_log.record_call(tmp_path, provider="anthropic", model="claude-opus-5-5", started=0.0, usage={}, status="ok")
        ai_log.result("dropped", "card_no: sample value '4111 1111 1111' does not parse; "
                                 'Could not convert string "abc" to INT64; account 12345678')
    line = (tmp_path / ai_log.FILE_NAME).read_text()
    assert "4111" not in line and "abc" not in line and "12345678" not in line
    assert "card_no: sample value" in line  # the reason itself stays


def test_the_log_file_moves_aside_when_it_grows(tmp_path, monkeypatch):
    monkeypatch.setattr(ai_log, "ROTATE_BYTES", 200)
    for _ in range(5):
        ai_log.record_call(tmp_path, provider="anthropic", model="claude-opus-5-5", started=0.0, usage={}, status="ok")
    assert (tmp_path / "ai-calls.1.jsonl").exists()
    assert (tmp_path / ai_log.FILE_NAME).stat().st_size < 600


def test_a_person_accepting_or_sending_back_settles_earlier_calls(tmp_path):
    def call(stage):
        with ai_log.scope(feature="plan", request="fin/REQ-1", stage=stage):
            ai_log.record_call(tmp_path, provider="anthropic", model="claude-opus-5-5", started=0, status="ok",
                               usage={"input_tokens": 10, "output_tokens": 5})

    call("plan")
    ai_log.outcome(tmp_path, "fin/REQ-1", "plan", "sent back", "owner")
    call("plan")
    ai_log.outcome(tmp_path, "fin/REQ-1", "plan", "accepted", "owner")
    call("build")
    calls = ai_log.calls(tmp_path, request="fin/REQ-1")
    assert [c["outcome"] for c in calls] == ["sent back", "accepted", None]
    summary = ai_log.summary(tmp_path)
    assert summary["totals"]["calls"] == 3 and summary["totals"]["accepted"] == 1
    assert summary["totals"]["sent_back"] == 1 and summary["features"][0]["feature"] == "plan"
    assert summary["calls"][0]["stage"] == "build"  # newest first
    with pytest.raises(ValueError):
        ai_log.outcome(tmp_path, "fin/REQ-1", "plan", "maybe")


def test_request_calls_are_tagged_and_totalled_on_the_request(settings, monkeypatch):
    # The agent answers with something that is not the JSON asked for: each stage falls back to the rules,
    # and every call still counts against the request.
    sent = []
    _fake_client(monkeypatch, [_response("not json") for _ in range(20)], sent)
    req = cr.create_request(settings, D, "Refunds show as negative amounts.", "originator", model="card_transaction")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")  # intent accepted; the agent drafts the spec
    calls = ai_log.calls(ai_log.log_dir(settings), request=f"{D}/{req['id']}")
    assert {c["stage"] for c in calls} >= {"intent", "spec"}
    intent = [c for c in calls if c["stage"] == "intent"]
    assert intent and all(c["outcome"] == "accepted" and c["result"] == "dropped" for c in intent)
    assert req["ai_use"]["calls"] == len(calls) and req["ai_use"]["input_tokens"] == 100 * len(calls)
    page = cr.get_request(settings, D, req["id"])
    assert page["ai_use"]["accepted"] == len(intent)


def test_api_lists_ai_use(settings, tmp_path):
    from fastapi.testclient import TestClient

    from prism.api.app import create_app

    with ai_log.scope(feature="assistant"):
        ai_log.record_call(ai_log.log_dir(settings), provider="anthropic", model="claude-opus-5-5", started=0,
                           status="ok", usage={"input_tokens": 10, "output_tokens": 5})
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    body = client.get("/api/ai-use", params={"feature": "assistant"}).json()
    assert body["totals"]["calls"] == 1 and body["calls"][0]["feature"] == "assistant"
    assert client.get("/api/ai-use", params={"feature": "review"}).json()["totals"]["calls"] == 0


# Grounding ------------------------------------------------------------------------------------------------

INPUTS = {"payments": ["payment_id", "amount", "merchant_id", "updated_ts", "created_ts"],
          "merchants": ["merchant_id", "merchant_name"]}
LATEST = ("WITH latest AS (SELECT p.*, ROW_NUMBER() OVER (PARTITION BY payment_id ORDER BY p.updated_ts DESC) AS rn "
          "FROM payments p) SELECT l.payment_id, l.amount, m.merchant_name AS merchant FROM latest l "
          "LEFT JOIN merchants m ON l.merchant_id = m.merchant_id WHERE rn = 1 AND :min_amount < 5")


def test_a_query_that_names_real_tables_and_columns_passes():
    assert grounding.sql_problems(LATEST, INPUTS) == []
    lam = "SELECT list_filter([1, 2], x -> x > 1) AS kept, u.v FROM payments, UNNEST([1]) AS u(v)"
    assert grounding.sql_problems(lam, INPUTS) == []
    assert grounding.sql_problems("this is not sql (((", INPUTS) == []  # running it gives the real error


def test_unknown_tables_and_columns_are_named_plainly():
    found = grounding.sql_problems("SELECT o.amount2, bogus FROM output o JOIN fees f ON o.x = f.y",
                                   {"output": ["amount", "x"]})
    assert "reads tables that do not exist here: fees" in found[0] and "may read only: output" in found[0]
    assert any("the output does not have: amount2, bogus" in f for f in found)
    assert grounding.table_problems("SELECT * FROM output JOIN payments USING (id)", ["output"]) == [
        "The query reads tables that do not exist here: payments. It may read only: output."]
    assert grounding.table_problems("WITH x AS (SELECT * FROM output) SELECT * FROM x", ["output"]) == []


def test_columns_read_and_the_columns_an_example_must_give():
    assert grounding.columns_read(LATEST, INPUTS) == {"payments": ["payment_id", "amount", "merchant_id", "updated_ts"],
                                                      "merchants": ["merchant_id", "merchant_name"]}
    # Logic columns always; a passed-through column only when the expected rows check its output.
    assert grounding.columns_needed(LATEST, INPUTS) == {"payments": ["payment_id", "merchant_id", "updated_ts"],
                                                        "merchants": ["merchant_id"]}
    assert grounding.columns_needed(LATEST, INPUTS, ["merchant"])["merchants"] == ["merchant_id", "merchant_name"]


def test_a_name_is_traced_to_its_own_input_through_ctes():
    # updated_ts is on both inputs; ordering by it inside a CTE over payments must not ask merchants for it.
    both = {"payments": ["payment_id", "merchant_id", "updated_ts"], "merchants": ["merchant_id", "updated_ts"]}
    sql = ("WITH p AS (SELECT payment_id, merchant_id FROM payments ORDER BY updated_ts) "
           "SELECT p.payment_id FROM p JOIN merchants m ON p.merchant_id = m.merchant_id")
    assert grounding.columns_needed(sql, both) == {"payments": ["merchant_id", "updated_ts"],
                                                   "merchants": ["merchant_id"]}
    # A CTE column used in the outer logic is followed back to its input.
    sql = "WITH p AS (SELECT payment_id, updated_ts AS ts FROM payments) SELECT payment_id FROM p WHERE ts > 1"
    assert grounding.columns_needed(sql, both) == {"payments": ["updated_ts"]}


def test_using_join_keys_count_on_both_sides():
    sql = "SELECT p.payment_id, m.merchant_name FROM payments p JOIN merchants m USING (merchant_id)"
    assert grounding.columns_needed(sql, INPUTS) == {"payments": ["merchant_id"], "merchants": ["merchant_id"]}
    assert grounding.sql_problems("SELECT * FROM range(5)", INPUTS) == []  # a table function is not a table


def test_an_example_that_leaves_out_a_column_the_model_reads_is_caught():
    # The real bug: a worked example left out updated_ts, which the model orders by, so the result was wrong.
    example = {"name": "latest_wins", "inputs": {"payments": [
        {"payment_id": 1, "amount": "5.00", "merchant_id": 1},
        {"payment_id": 1, "amount": "7.00", "merchant_id": 1}]}, "expect": [{"payment_id": 1, "amount": "7.00"}]}
    found = grounding.example_problems(example, INPUTS, ["payment_id", "amount", "merchant"], LATEST)
    assert found == ["latest_wins: row 1 of payments leaves out updated_ts, which the model reads. Give every column "
                     "the model reads in every row; write null for a blank on purpose."]
    for row in example["inputs"]["payments"]:
        row["updated_ts"] = None  # a blank on purpose is fine
    assert grounding.example_problems(example, INPUTS, ["payment_id", "amount", "merchant"], LATEST) == []


def test_an_example_with_made_up_names_is_caught():
    example = {"name": "ex", "inputs": {"refunds": [{"a": 1}], "payments": [{"colour": "red"}]},
               "expect": [{"fee": 1}]}
    found = grounding.example_problems(example, INPUTS, ["payment_id"], "SELECT payment_id FROM payments")
    assert any("no input called refunds" in f for f in found)
    assert any("input payments has no column colour" in f for f in found)
    assert any("output has no column fee" in f for f in found)


def test_a_model_key_and_rules_must_name_output_columns():
    found = grounding.model_problems(["payment_id", "fee"], [{"name": "positive", "rule": "total >= 0 AND fee > 0"}],
                                     ["payment_id", "total"])
    assert found[0].startswith("The key names columns the SQL does not give: fee.")
    assert "Rule positive names columns that the output does not have: fee." in found[1]


def test_worked_examples_go_back_to_the_agent_until_their_names_match(settings, monkeypatch):
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    lines = [{"id": "A1", "text": "Refunds show as negative amounts", "how": "test", "check": "refund_is_negative"}]
    bad = {"name": "refund_is_negative", "covers": ["A1"],
           "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "refund", "amount": "25.50"}]},
           "expect": [{"transaction_id": 1, "signed_amount": "-25.50"}], "match": "exact"}
    good = {**bad, "inputs": {"txn": [{**bad["inputs"]["txn"][0], "pan_id": None}]}}
    replies = [json.dumps({"examples": [bad]}), json.dumps({"examples": [good]})]
    seen = []

    def complete(_llm, system, messages, max_tokens=0):
        seen.append(messages)
        return replies.pop(0)

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", complete)
    out = rd.draft_examples(settings, llm.LLMSettings(), spec, lines)
    assert [e["name"] for e in out["examples"]] == ["refund_is_negative"] and out["notice"] is None
    first, second = llm.text_of(seen[0][0]["content"]), seen[1][-1]["content"]
    listed = first.split("Inputs:")[1].split("Output columns")[0]
    assert "columns the model reads" in listed and "load_timestamp" not in listed  # only what the SQL reads
    assert "Output columns: transaction_id" in first
    assert "leaves out pan_id, which the model reads" in second


def test_examples_still_wrong_after_two_corrections_are_dropped_and_said(settings, monkeypatch):
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    lines = [{"id": "A1", "text": "x", "how": "test", "check": "made_up"}]
    wrong = {"name": "made_up", "covers": ["A1"], "inputs": {"txn": [{"nope": 1}]}, "expect": [{"fee": 1}]}
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    calls = []
    monkeypatch.setattr(llm, "complete", lambda *a, **k: (calls.append(1), json.dumps({"examples": [wrong]}))[1])
    out = rd.draft_examples(settings, llm.LLMSettings(), spec, lines)
    assert out["examples"] == [] and len(calls) == rd.EXAMPLE_TRIES
    assert "input txn has no column nope" in out["notice"] and "output has no column fee" in out["notice"]


def test_a_later_failure_keeps_the_earlier_dropped_examples(settings, monkeypatch):
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    lines = [{"id": "A1", "text": "x", "how": "test", "check": "refund_is_negative"}]
    good = {"name": "refund_is_negative", "covers": ["A1"],
            "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "refund", "amount": "25.50", "pan_id": None}]},
            "expect": [{"transaction_id": 1, "signed_amount": "-25.50"}], "match": "exact"}
    wrong = {"name": "made_up", "covers": ["A1"], "inputs": {"txn": [{"nope": 1}]}, "expect": [{"fee": 1}]}
    replies = [json.dumps({"examples": [good, wrong]}), llm.LLMUnavailable("timed out")]

    def complete(*_a, **_k):
        reply = replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", complete)
    out = rd.draft_examples(settings, llm.LLMSettings(), spec, lines)
    assert [e["name"] for e in out["examples"]] == ["refund_is_negative"]
    assert "input txn has no column nope" in out["notice"]


# Context budget -------------------------------------------------------------------------------------------

def test_sample_rows_leave_out_audit_columns_cut_long_values_and_fit_the_budget(settings):
    audit = context_budget.audit_columns(settings)
    assert {"batch_id", "record_hash", "updated_ts", "etl_business_date"} <= audit
    rows = {"txn": [{"id": i, "note": "x" * 500, "batch_id": "b1", "updated_ts": "t"} for i in range(5)]}
    out = context_budget.sample_rows(rows, drop=audit, keep={"updated_ts"})
    assert set(out["txn"][0]) == {"id", "note", "updated_ts"}  # named in the prompt, so kept
    assert len(out["txn"][0]["note"]) == context_budget.MAX_VALUE_CHARS
    small = context_budget.sample_rows(rows, budget=200)
    assert len(small["txn"]) == 1  # fewer rows until it fits, never none


def test_catalog_lines_put_focus_objects_first_with_every_column():
    items = [{"ref": f"t{i}", "system": "aps", "data": "datalake",
              "columns": [{"name": f"c{j}", "type": "string"} for j in range(30)]} for i in range(50)]
    text = context_budget.catalog_lines(items, focus={"t7"}, budget=2000)
    lines = text.splitlines()
    assert lines[0].startswith("- t7 (aps, data: datalake), all columns: c0 string") and "c29 string" in lines[0]
    assert "c11, and 18 more" not in lines[1] and "and 18 more" in lines[1]
    assert lines[-1].startswith("- Also loaded (columns not shown here): ")
    assert len(text) < 2000 + len(lines[0]) + len(lines[-1])
    assert context_budget.json_text({"a": [1, 2]}) == '{"a":[1,2]}'
