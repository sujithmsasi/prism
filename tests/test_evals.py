"""AI evals (D166): the golden set, the stand-in AI, scoring, recording and comparison."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
import yaml

from prism.core import ai_log, evals, llm
from prism.core.evals import Check, Script

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def _fresh_log():
    ai_log.clear_memory()
    yield
    ai_log.clear_memory()


def _golden(tmp_path: Path, *ids: str, edit=None) -> Path:
    """A golden folder with copies of some repo cases, optionally changed by `edit(case_dict)`."""
    folder = tmp_path / "golden"
    folder.mkdir(exist_ok=True)
    for cid in ids:
        data = yaml.safe_load((evals.GOLDEN_DIR / f"{cid}.yaml").read_text(encoding="utf-8"))
        if edit:
            edit(data)
        (folder / f"{cid}.yaml").write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")
    return folder


# Golden set ---------------------------------------------------------------------------------------------------

def test_golden_set_covers_every_ai_feature_and_loads():
    cases = evals.load_cases()
    assert {c.feature for c in cases} == set(evals.FEATURES)
    assert len({c.id for c in cases}) == len(cases) >= 8
    for c in cases:
        assert 0 < c.min_score <= 1 and c.title
        if c.feature == "assistant":
            assert c.stub, f"{c.id}: an assistant case needs a stand-in conversation"


def test_load_cases_refuses_bad_files(tmp_path):
    folder = tmp_path / "g"
    folder.mkdir()
    (folder / "x.yaml").write_text("id: y\nfeature: assistant\ntitle: t\ninput: {}\nexpect: {}\n")
    with pytest.raises(evals.EvalError, match="must match the file name"):
        evals.load_cases(folder)
    (folder / "x.yaml").write_text("id: x\nfeature: poetry\ntitle: t\ninput: {}\nexpect: {}\n")
    with pytest.raises(evals.EvalError, match="unknown feature"):
        evals.load_cases(folder)
    with pytest.raises(evals.EvalError, match="no golden case named nope"):
        evals.load_cases(ids=["nope"])


def test_score_is_the_weighted_mean_and_a_failed_gate_makes_it_zero():
    assert evals.score_of([Check("a", 1.0, 3), Check("b", 0.0, 1)]) == 0.75
    assert evals.score_of([Check("used", 0.0, 0, gate=True), Check("a", 1.0, 3)]) == 0.0
    assert evals.score_of([Check("used", 1.0, 0, gate=True)]) == 1.0


def test_rows_match_compares_rows_as_multisets_and_counts_extra_rows():
    ref = [{"a": 1, "b": "x"}, {"a": 1, "b": "x"}, {"a": 2, "b": None}]
    assert evals.rows_match(ref, ref, ["a", "b"]) == 1.0
    assert evals.rows_match(ref[:2], ref, ["a", "b"]) == pytest.approx(2 / 3)
    assert evals.rows_match(ref + [{"a": 9, "b": "y"}], ref, ["a", "b"]) == 0.75
    from decimal import Decimal
    assert evals.rows_match([{"a": Decimal("2.50")}], [{"a": 2.5}], ["a"]) == 1.0


# The whole golden set with the stand-in AI -----------------------------------------------------------------------

def test_the_golden_set_passes_with_the_stand_in_ai(settings):
    out = evals.run(settings, record=False)
    failing = {c["id"]: [k for k in c["checks"] if k["score"] < 1] for c in out["cases"] if c["score"] < 1}
    assert not failing, failing
    assert out["result"] == "PASS" and out["mode"] == "stub" and out["provider"] == evals.STUB_PROVIDER
    assert out["usage"]["calls"] >= len(out["cases"])
    assert set(out["prompts"]) == set(evals.FEATURES)
    # the throwaway workspace leaves the repo's specs and the test's warehouse alone
    assert not (settings.warehouse / "_prism").exists()


# Wrong answers score lower --------------------------------------------------------------------------------------

def _bad_draft(monkeypatch, change):
    real = evals._draft_stub

    def bad(case, base):
        reply = json.loads(real(case, base)[0])
        change(reply["spec"])
        return [json.dumps(reply)]

    monkeypatch.setattr(evals, "_draft_stub", bad)


def test_a_draft_with_a_wrong_key_and_text_amounts_falls_below_the_floor(settings, monkeypatch):
    def change(spec):
        spec["key"] = ["merchant_account", "payout_reference"]
        spec["tests"]["business"] = []
        for c in spec["columns"]:
            if c["name"] in ("gross_amount", "fee_amount", "net_amount", "batch_number", "payout_date"):
                c["type"] = "string"
    _bad_draft(monkeypatch, change)
    out = evals.run(settings, case_ids=["draft-demo-payouts"], record=False)
    case = out["cases"][0]
    checks = {k["name"]: k for k in case["checks"]}
    assert case["drafter"] == "ai"  # PRISM's own checks let it through: only the eval sees it is wrong
    assert checks["key"]["score"] == 0.5
    assert checks["types"]["score"] == 0.5 and "Gross Amount" in checks["types"]["detail"]
    assert checks["business rule"]["score"] == 0
    assert case["status"] == "below floor" and out["result"] == "FAIL"


def test_a_draft_the_ai_could_not_make_scores_zero(settings, monkeypatch):
    monkeypatch.setattr(evals, "_draft_stub", lambda case, base: ["not json", "still not json", "no"])
    out = evals.run(settings, case_ids=["draft-demo-payouts"], record=False)
    case = out["cases"][0]
    assert case["score"] == 0 and case["drafter"] == "rules" and case["tries"] == [3]
    assert case["checks"][0]["name"] == "AI answer used" and "did not validate" in case["checks"][0]["detail"]


def test_a_fix_that_changes_nothing_does_not_make_the_line_hold(settings, tmp_path):
    def keep_bug(data):
        bad = {"requirements": ["x"], "sql": data["input"]["earlier_sql"], "key": ["transaction_id"],
               "description": "d", "business_rules": [], "rationale": ["r"], "changes": []}
        data["stub"] = [json.dumps(bad)]
    golden = _golden(tmp_path, "fix-card-currency-case", edit=keep_bug)
    out = evals.run(settings, golden=golden, record=False)
    checks = {k["name"]: k for k in out["cases"][0]["checks"]}
    assert checks["failed line now holds"]["score"] == 0 and "still break A5" in checks["failed line now holds"]["detail"]
    assert checks["says what it changed"]["score"] == 0
    assert checks["same rows as the known good model"]["score"] < 1
    assert out["cases"][0]["status"] == "below floor"


def test_a_model_with_a_wrong_join_has_fewer_matching_rows(settings, tmp_path):
    def inner_join(data):
        reply = {"requirements": ["x"], "key": ["transaction_id"], "description": "d", "business_rules": [],
                 "rationale": ["r"], "changes": [],
                 "sql": "SELECT txn.transaction_id, txn.transaction_ts, txn.merchant_account, txn.psp_reference, "
                        "txn.transaction_type, txn.currency_code, txn.amount AS signed_amount, txn.status, "
                        "pan.pan_token, pan.card_scheme, pan.issuer_country FROM txn "
                        "JOIN pan ON pan.pan_id = txn.pan_id WHERE txn.amount > 1000"}
        data["stub"] = [json.dumps(reply)]
    golden = _golden(tmp_path, "build-card-transaction", edit=inner_join)
    out = evals.run(settings, golden=golden, record=False)
    checks = {k["name"]: k for k in out["cases"][0]["checks"]}
    assert checks["row count"]["score"] == 0
    assert checks["same rows as the known good model"]["score"] < 0.8
    assert out["cases"][0]["score"] < 0.8


def test_an_assistant_answer_without_the_facts_or_tools_scores_lower(settings, tmp_path):
    def vague(data):
        data["stub"] = [{"text": "Several objects come from that system, such as paninfo."}]
    golden = _golden(tmp_path, "ask-bank-gateway-objects", edit=vague)
    out = evals.run(settings, golden=golden, record=False)
    checks = {k["name"]: k for k in out["cases"][0]["checks"]}
    assert checks["looked it up"]["score"] == 0
    assert checks["facts in the answer"]["score"] == 0
    assert checks["no wrong claims"]["score"] == 0 and "paninfo" in checks["no wrong claims"]["detail"]
    assert out["cases"][0]["status"] == "below floor"


def test_a_proposal_that_changes_another_column_is_marked(settings, tmp_path):
    def two_changes(data):
        call = data["stub"][1]["tools"][0]
        call["input"]["spec_yaml"]["from_live"]["set"] = {"required": True}
        data["stub"][1]["tools"][0]["input"]["spec_yaml"]["from_live"]["column"] = "merchant_reference"
    golden = _golden(tmp_path, "ask-propose-required", edit=two_changes)
    out = evals.run(settings, golden=golden, record=False)
    checks = {k["name"]: k for k in out["cases"][0]["checks"]}
    assert checks["proposes the change"]["score"] == 0
    assert checks["leaves other columns alone"]["score"] == 0 and "merchant_reference" in checks["leaves other columns alone"]["detail"]
    assert checks["read the spec first"]["score"] == 1


# Recording and comparing runs ------------------------------------------------------------------------------------

def test_runs_are_recorded_beside_the_ai_use_log_and_a_drop_is_marked_worse(settings, tmp_path, monkeypatch):
    golden = _golden(tmp_path, "ask-reprocess")
    first = evals.run(settings, golden=golden)
    log_dir = ai_log.log_dir(settings)
    assert Path(first["file"]) == log_dir / evals.RESULTS_FILE and first["compared_with"] is None

    def worse(data):
        data["stub"] = [{"tools": [{"name": "search_docs", "input": {"query": "reprocess"}}]},
                        {"text": "Delete the file and land it again. Then run the object."}]
    golden = _golden(tmp_path, "ask-reprocess", edit=worse)
    monkeypatch.setattr(evals, "prompt_fingerprints",
                        lambda: {**first["prompts"], "assistant": "changed000"})
    second = evals.run(settings, golden=golden)
    case = second["cases"][0]
    assert second["compared_with"]["id"] == first["id"]
    assert case["previous"] == first["cases"][0]["score"] and case["change"] < -evals.TOLERANCE and case["worse"]
    assert second["prompts_changed"] == ["assistant"]
    assert second["result"] in ("WORSE", "FAIL")
    runs = evals.history(log_dir)
    assert [r["id"] for r in runs] == [second["id"], first["id"]]
    assert evals.view(settings)["runs"][0]["id"] == second["id"]
    with pytest.raises(evals.EvalError, match="no recorded eval run"):
        evals.run(settings, golden=golden, against="missing", record=False)


def test_eval_calls_stay_off_the_ai_use_totals(settings, tmp_path):
    golden = _golden(tmp_path, "ask-object-key")
    out = evals.run(settings, golden=golden, record=False)
    assert ai_log.calls(None) == []  # people's AI use only
    mine = ai_log.calls(None, eval_run=out["id"])
    assert len(mine) == 2 and {c["eval_case"] for c in mine} == {"ask-object-key"}
    assert {c["feature"] for c in mine} == {"assistant"} and mine[0]["provider"] == evals.STUB_PROVIDER
    assert len(ai_log.calls(None, eval_run="*")) == 2


def test_a_live_run_needs_a_working_ai_connection(settings, monkeypatch):
    monkeypatch.setattr(llm, "status", lambda cfg: {"available": False, "reason": "No API key."})
    with pytest.raises(evals.EvalError, match="No API key"):
        evals.run(settings, live=True, record=False)


def test_repeat_averages_the_scores(settings, tmp_path):
    golden = _golden(tmp_path, "ask-reprocess")
    out = evals.run(settings, golden=golden, repeat=2, record=False)
    assert out["repeat"] == 2 and len(out["cases"][0]["scores"]) == 2


# The stand-in AI in the LLM module -------------------------------------------------------------------------------

def test_stubbed_answers_every_call_and_logs_it(settings):
    cfg = evals.stub_settings()
    script = Script(["hello"])
    with llm.stubbed(script), ai_log.scope(feature="review"):
        assert llm.status(cfg)["available"]
        assert llm.complete(cfg, "Be brief.", [{"role": "user", "content": "hi"}]) == "hello"
        with pytest.raises(llm.LLMUnavailable, match="no more answers"):
            llm.complete(cfg, "Be brief.", [{"role": "user", "content": "again"}])
    # the plain-English rules and the output limit reach the provider as usual
    sent = script.calls[0]
    assert any("plain" in b["text"].lower() for b in sent["system"]) and sent["max_tokens"] == llm.OUTPUT_LIMITS["review"]
    assert [c["status"] for c in ai_log.calls(None)] == ["ok", "error"]
    assert not llm.status(cfg)["available"]  # outside the block the stand-in is gone


# Command line and verify -----------------------------------------------------------------------------------------

def test_cli_eval_exit_codes(capsys):
    from prism import cli

    assert cli.main(["eval", "--no-record", "--case", "ask-reprocess"]) == 0
    assert "RESULT: PASS" in capsys.readouterr().out
    assert cli.main(["eval", "--no-record", "--case", "nope"]) == 2
    assert "no golden case named nope" in capsys.readouterr().err


def test_cli_eval_fails_when_a_case_is_below_its_floor(monkeypatch, capsys):
    from prism import cli

    real = evals.run

    def low(settings, **kw):
        out = real(settings, **kw)
        out["cases"][0].update(status="below floor")
        out["result"] = "FAIL"
        return out

    monkeypatch.setattr(evals, "run", low)
    assert cli.main(["eval", "--no-record", "--case", "ask-reprocess"]) == 1


def test_verify_reads_the_eval_summary():
    import sys

    sys.path.insert(0, str(REPO / "scripts"))
    import verify

    text = "PASS  a  1.00\nBELOW FLOOR  b  0.10 (floor 0.80)\nScore 0.55 over 2 cases; 4 AI calls; 1s\nRESULT: FAIL\n"
    assert verify.eval_counts(text) == "2 golden cases, score 0.55, 1 below floor"
    assert verify.eval_counts("Score 1.00 over 1 case; 2 AI calls") == "1 golden cases, score 1.00"
    assert verify.eval_counts("nothing") == ""


def test_api_lists_eval_runs(settings, tmp_path):
    from fastapi.testclient import TestClient

    from prism.api.app import create_app

    evals.run(settings, golden=_golden(tmp_path, "ask-reprocess"))
    client = TestClient(create_app(settings))
    body = client.get("/api/ai-evals").json()
    assert body["runs"][0]["cases"][0]["id"] == "ask-reprocess"
    assert body["features"]["fix_with_agent"] == "Fix with agent" and body["cases"] >= 8


# After the first live run (D174) ----------------------------------------------------------------------------------

def test_a_timestamp_without_a_time_zone_is_the_same_utc_value():
    from datetime import UTC, datetime, timedelta, timezone

    aware = datetime(2026, 1, 10, 17, 40, tzinfo=UTC)
    assert evals.rows_match([{"t": datetime(2026, 1, 10, 17, 40)}], [{"t": aware}], ["t"]) == 1.0
    ist = aware.astimezone(timezone(timedelta(hours=5, minutes=30)))
    assert evals.rows_match([{"t": ist}], [{"t": aware}], ["t"]) == 1.0
    assert evals.rows_match([{"t": datetime(2026, 1, 10, 18, 40)}], [{"t": aware}], ["t"]) == 0.0


def test_a_row_mismatch_names_the_columns_that_differ(settings, tmp_path):
    def as_text(data):
        from prism.core.config import load_settings
        from prism.core import modelling
        from prism.core.model_spec import model_sql

        sql = model_sql(modelling.load_model(load_settings(), "finance_accounting", "settlement_entry")[0])
        sql = sql.replace("sd.payment_method AS payment_method", "UPPER(sd.payment_method) AS payment_method")
        data["stub"] = [json.dumps({"requirements": ["x"], "sql": sql, "key": data["input"].get("key") or
                                    ["merchant_account", "batch_number", "journal_type", "psp_reference",
                                     "modification_reference"], "description": "d", "business_rules": [],
                                    "rationale": ["r"], "changes": []})]
    out = evals.run(settings, golden=_golden(tmp_path, "build-settlement-entry", edit=as_text), record=False)
    check = next(k for k in out["cases"][0]["checks"] if k["name"] == "same rows as the known good model")
    assert check["score"] == 0 and check["detail"].endswith("values differ in payment_method")


def test_aliases_accept_other_names_a_reviewer_would(settings, monkeypatch):
    def renamed(spec):
        for c in spec["columns"]:
            if c["name"] == "gross_debit":
                c["name"] = "gross_debit_amount"
            if c["name"] == "markup":
                c["name"] = "markup_fee"
    _bad_draft(monkeypatch, renamed)
    out = evals.run(settings, case_ids=["draft-adyen-settlement"], record=False)
    names = next(k for k in out["cases"][0]["checks"] if k["name"] == "column names")
    assert "gross_debit_amount" not in names["detail"] and "markup_fee" in names["detail"]


def test_repeats_keep_the_weakest_runs_checks_and_the_report_shows_each_score(settings, monkeypatch):
    real, seen = evals.run_assistant, []

    def flaky(ws, llm_cfg, case, script):
        checks, info = real(ws, llm_cfg, case, script)
        seen.append(1)
        if len(seen) == 2:
            checks = [Check("AI answered", 0.0, 0, "The model returned no answer.", gate=True)]
        return checks, info

    monkeypatch.setitem(evals.RUNNERS, "assistant", flaky)
    out = evals.run(settings, case_ids=["ask-reprocess"], repeat=3, record=False)
    case = out["cases"][0]
    assert case["scores"] == [1.0, 0.0, 1.0] and case["score"] == pytest.approx(0.667, abs=0.001)
    assert case["checks"][0]["detail"] == "The model returned no answer."
    text = evals.report_text(out)
    assert "[1.00, 0.00, 1.00]" in text and "lowest of the 3 runs" in text


def test_floors_note_the_live_run_they_came_from():
    for c in evals.load_cases():
        raw = (evals.GOLDEN_DIR / c.path).read_text(encoding="utf-8")
        assert "First live run" in raw, c.id
        assert 0.7 <= c.min_score <= 0.9, c.id


# After the second live run ------------------------------------------------------------------------------------------

def test_rows_from_a_preview_compare_timestamps_and_amounts_by_value():
    # modelling.preview gives timestamps as ISO text and amounts as Decimal text, so the values arrive as strings.
    aware, naive = "2026-01-10T17:40:00+00:00", "2026-01-10T17:40:00"
    assert evals.rows_match([{"t": naive}], [{"t": aware}], ["t"]) == 1.0
    assert evals.rows_match([{"t": "2026-01-10T23:10:00+05:30"}], [{"t": aware}], ["t"]) == 1.0
    assert evals.rows_match([{"t": "2026-01-10T18:40:00"}], [{"t": aware}], ["t"]) == 0.0
    assert evals.rows_match([{"a": 12.5}], [{"a": "12.50"}], ["a"]) == 1.0
    assert evals.rows_match([{"a": "-3.10"}], [{"a": -3.1}], ["a"]) == 1.0
    # Text that only looks like a number keeps its form: a code with a leading zero is not the number.
    assert evals.rows_match([{"c": "0012"}], [{"c": "12"}], ["c"]) == 0.0
    assert evals.rows_match([{"c": "2026-01-10"}], [{"c": "2026-01-10"}], ["c"]) == 1.0


def test_a_model_that_casts_the_timestamp_to_timestamp_still_has_the_same_rows(settings, tmp_path):
    def cast(data):
        from prism.core import modelling
        from prism.core.config import load_settings
        from prism.core.model_spec import model_sql

        sql = model_sql(modelling.load_model(load_settings(), "finance_accounting", "card_transaction")[0])
        sql = sql.replace("txn.transaction_ts,", "CAST(txn.transaction_ts AS TIMESTAMP) AS transaction_ts,", 1)
        sql = sql.replace("THEN -txn.amount ELSE txn.amount END",
                          "THEN -CAST(txn.amount AS DOUBLE) ELSE CAST(txn.amount AS DOUBLE) END", 1)
        data["stub"] = [json.dumps({"requirements": ["x"], "sql": sql, "key": ["transaction_id"],
                                    "description": "d", "business_rules": [], "rationale": ["r"],
                                    "changes": []})]
    out = evals.run(settings, golden=_golden(tmp_path, "build-card-transaction", edit=cast), record=False)
    check = next(k for k in out["cases"][0]["checks"] if k["name"] == "same rows as the known good model")
    assert check["score"] == 1.0, check


# After the baseline live run: the AI gaps it showed --------------------------------------------------------------

def test_the_drafting_rules_allow_a_key_part_that_is_blank_on_some_rows_and_avoid_times():
    # The reviewed Adyen key has psp_reference, blank on fee and payout rows; the AI swapped it for a timestamp.
    from prism.core import ai_draft

    rules = " ".join(ai_draft.SYSTEM_PROMPT.split())
    assert "Key columns must be required" not in rules
    assert "every key column must have no blanks" not in rules
    assert "blank key part" in rules and "date or time column" in rules


def test_the_assistant_reads_the_spec_before_it_proposes_even_on_an_object_page():
    from prism.core import assistant

    rules = " ".join(assistant.SYSTEM_PROMPT.split())
    assert "call get_object first, even when the page context shows the spec" in rules
    tool = next(t for t in assistant.TOOLS if t["name"] == "propose_spec_change")
    assert "get_object" in tool["description"]


def test_the_writing_rules_name_every_data_term_and_aim_for_15_words():
    from prism.core import plain_language as pl

    for term in ("left join", "grain", "coalesce", "null", "scd2", "upsert", "dedupe"):
        assert term in pl.WRITING_RULES
    assert "15 words" in pl.WRITING_RULES and "utilize" not in pl.WRITING_RULES
