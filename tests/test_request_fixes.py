"""Fix with agent on failed Verify lines (D143): plain options before anything changes, card-number false alarms
on reference columns, a separate personal-column check, and columns a worked example expects."""

import json

import pyarrow as pa
import pytest

from prism.core import change_requests as cr
from prism.core import request_delivery, request_fixes
from tests.request_helpers import accept_build

D = "finance_accounting"
TICKED = ["key", "load", "sensitive", "scope", "rules"]  # every check list item id (D153)


def _to_verify(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", "originator", model="card_transaction")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "ok", "owner")
    cr.accept(settings, D, req["id"], "owner")  # spec -> plan
    cr.accept(settings, D, req["id"], "owner")  # plan -> build
    return accept_build(settings, D, req["id"], "owner")  # build -> verify


def _set_result(settings, req_id, line_id, **result):
    """Put a failed line on the stored Verify results, as a build would."""
    path = cr._dir(settings, D, req_id) / "request.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    for r in data["verify"]["results"]:
        if r["id"] == line_id:
            r.update(result)
    path.write_text(json.dumps(data), encoding="utf-8")


# The checks ----------------------------------------------------------------------------------------------------

def test_card_number_check_needs_the_card_check_digit():
    ref = "8815236402817364"  # 16 digits, fails the card check digit: a payment reference, not a card
    assert not request_delivery.looks_like_card_number(ref)
    assert request_delivery.looks_like_card_number("4111 1111 1111 1111")
    out = pa.table({"psp_reference": [ref], "pan_token": ["tok_1"]})
    assert request_delivery._check_no_card_numbers(out)["status"] == "passed"


def test_card_number_check_leaves_out_columns_marked_as_reference_numbers():
    out = pa.table({"network_transaction_reference": ["4111111111111111"], "note": ["x"]})
    failed = request_delivery._check_no_card_numbers(out)
    assert failed["status"] == "failed" and failed["card_hits"] == {"network_transaction_reference": 1}
    assert failed["message"] == "network_transaction_reference has 1 value that looks like a card number"
    ok = request_delivery._check_no_card_numbers(out, ["network_transaction_reference"])
    assert ok["status"] == "passed" and "network_transaction_reference" in ok["message"]


def test_personal_column_check_wants_blank_or_masked_values():
    out = pa.table({"shopper_email": ["a@example.com", "****@example.com", None],
                    "merchant_name": ["Shop One", "Shop Two", "x"], "pan_token": ["tok_1", "tok_2", "tok_3"]})
    r = request_delivery._check_personal_columns(out)
    assert r["status"] == "failed" and r["personal_open"] == {"shopper_email": 1}
    masked = pa.table({"shopper_email": ["****@example.com", None], "merchant_name": ["Shop", "Shop"]})
    assert request_delivery._check_personal_columns(masked)["status"] == "passed"
    assert request_delivery._check_personal_columns(pa.table({"amount": [1]}))["message"] == \
        "no column has a personal name"


def test_plan_lines_about_personal_columns_get_their_own_check():
    assert request_delivery._rule_check({"then": "no personal column appears unmasked"}) == \
        ("test", "no_unmasked_personal_columns")
    assert request_delivery._rule_check({"then": "the full card number never appears"}) == ("test", "no_card_numbers")


# The plan the person sees --------------------------------------------------------------------------------------

def _card_line(line_id, text):
    return {"id": line_id, "text": text, "how": "test", "check": "no_card_numbers", "status": "failed",
            "message": "x", "card_hits": {"risk_profile_reference": 11, "network_transaction_reference": 3}}


def test_reference_columns_that_look_like_card_numbers_offer_to_fix_the_check_first(settings):
    a3 = _card_line("A3", "The full card number never appears")
    req = {"domain": D, "verify": {"results": [a3, _card_line("A5", "no full card number appears unmasked")]}}
    plan = request_fixes.plan(settings, req, a3)
    first = plan["options"][0]
    assert first["id"] == "not_card_columns" and first["recommended"] and first["kind"] == "check"
    assert first["action"]["columns"] == ["network_transaction_reference", "risk_profile_reference"]
    assert first["also_fixes"] == ["A5"] and first["warning"]
    assert first["steps"][-1] == "Verify runs again. Nothing in the model changes."
    hide = next(o for o in plan["options"] if o["kind"] == "model")
    assert "last 4 digits" in hide["action"]["note"] and not hide["recommended"]
    assert plan["findings"] == ["network_transaction_reference: 3 values", "risk_profile_reference: 11 values"]


def test_a_personal_data_line_on_the_card_check_is_offered_its_own_check(settings):
    a5 = _card_line("A5", "no full card number or personal column appears unmasked")
    plan = request_fixes.plan(settings, {"domain": D, "verify": {"results": [a5]}}, a5)
    assert plan["options"][0]["id"] == "own_check"
    assert plan["options"][0]["action"] == {"type": "own_check", "line": "A5", "check": "no_unmasked_personal_columns"}


def test_a_card_column_is_never_offered_as_a_reference_number(settings):
    line = {**_card_line("A3", "card number never appears"), "card_hits": {"card_number": 2}}
    plan = request_fixes.plan(settings, {"domain": D, "verify": {"results": [line]}}, line)
    assert [o["id"] for o in plan["options"]] == ["rebuild", "own"] and plan["options"][0]["recommended"]


def test_plain_words_in_every_option(settings):
    for line in (_card_line("A3", "card number never appears"),
                 {"id": "A6", "text": "x", "how": "person", "status": "failed", "message": "it broke"}):
        plan = request_fixes.plan(settings, {"domain": D, "verify": {"results": [line]}}, line)
        words = " ".join([plan["problem"]] + [s for o in plan["options"] for s in o["steps"] + [o["title"]]]).lower()
        for jargon in ("left join", "null", "sql", "select "):
            assert jargon not in words


# Applying a fix ------------------------------------------------------------------------------------------------

def test_fix_plan_changes_nothing_until_an_option_is_picked(settings):
    req = _to_verify(settings)
    line = req["verify"]["results"][0]["id"]
    with pytest.raises(cr.RequestError, match="nothing to fix"):
        cr.fix_plan(settings, D, req["id"], line, "steward")
    _set_result(settings, req["id"], line, status="failed", how="test", check="no_card_numbers",
                text="The full card number never appears", card_hits={"risk_profile_reference": 11})
    before = cr.get_request(settings, D, req["id"])
    req = cr.fix_plan(settings, D, req["id"], line, "steward")
    assert req["fixes"][line]["options"][0]["id"] == "not_card_columns"
    assert req["stage"] == "verify" and req.get("card_check") is None
    assert len(req["timeline"]) == len(before["timeline"])
    with pytest.raises(cr.RequestError, match="Press Fix with agent again"):
        cr.apply_fix(settings, D, req["id"], line, "nope", "steward", checked=TICKED)


def test_marking_reference_columns_changes_the_check_and_runs_verify_again(settings):
    req = _to_verify(settings)
    line = req["verify"]["results"][0]["id"]
    _set_result(settings, req["id"], line, status="failed", how="test", check="no_card_numbers",
                text="The full card number never appears", card_hits={"risk_profile_reference": 11})
    cr.fix_plan(settings, D, req["id"], line, "steward")
    req = cr.apply_fix(settings, D, req["id"], line, "not_card_columns", "steward", checked=TICKED)
    assert req["stage"] == "verify" and "fixes" not in req
    assert req["card_check"]["not_card_columns"] == ["risk_profile_reference"] and req["card_check"]["by"] == "steward"
    assert any(e.get("event") == "fixed_check" for e in req["timeline"])
    checks = cr._plan_checks(settings, cr._with_current(settings, cr._load(settings, D, req["id"])))
    assert all(c.get("not_card_columns") == ["risk_profile_reference"] for c in checks
               if c["check"] == "no_card_numbers")


def test_own_check_gives_the_line_the_personal_column_test(settings):
    req = _to_verify(settings)
    line = req["verify"]["results"][0]["id"]
    _set_result(settings, req["id"], line, status="failed", how="test", check="no_card_numbers",
                text="no full card number or personal column appears unmasked",
                card_hits={"risk_profile_reference": 11})
    cr.fix_plan(settings, D, req["id"], line, "steward")
    req = cr.apply_fix(settings, D, req["id"], line, "own_check", "steward", checked=TICKED)
    r = next(x for x in req["verify"]["results"] if x["id"] == line)
    assert r["how"] == "test" and r["check"] == "no_unmasked_personal_columns" and r["status"] == "passed"


def _ai_on(monkeypatch):
    """The AI looks set up for planning; an actual call (the rebuild) is refused, as without a network."""
    from prism.core import llm

    def refuse(*_a, **_k):
        raise llm.LLMUnavailable("no network in tests")
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", refuse)


def _with_missing_column(settings):
    req = _to_verify(settings)
    line = next(r["id"] for r in req["verify"]["results"] if r["status"] == "not_observed")
    request_delivery.add_examples(settings, D, "card_transaction", [
        {"name": "keeps_rows_without_a_token", "covers": [line],
         "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "sale", "amount": "2.00"}]},
         "expect": [{"transaction_id": 1, "card_token": None}]}])
    req = cr.rerun_verify(settings, D, req["id"], "steward")
    r = next(x for x in req["verify"]["results"] if x["id"] == line)
    assert r["status"] == "failed" and r["missing_columns"] == ["card_token"]
    return req, line


def test_model_fixes_wait_in_a_queue_and_go_to_build_as_one_rebuild(settings, monkeypatch):
    _ai_on(monkeypatch)
    req, line = _with_missing_column(settings)
    other = next(r["id"] for r in req["verify"]["results"] if r["id"] != line)
    _set_result(settings, req["id"], other, status="failed", message="something is off")
    req = cr.fix_plan(settings, D, req["id"], line, "steward")
    option = req["fixes"][line]["options"][0]
    assert option["kind"] == "model" and option["recommended"] and "card_token" in option["title"]
    assert req["fixes"][line]["findings"] == ["card_token is missing"]
    req = cr.apply_fix(settings, D, req["id"], line, option["id"], "steward", checked=TICKED)
    assert req["stage"] == "verify" and req["queued_fixes"][line]["note"].startswith("Add column card_token")
    assert next(r for r in req["verify"]["results"] if r["id"] == other)["status"] == "failed"  # still shown
    req = cr.fix_plan(settings, D, req["id"], other, "steward")
    with pytest.raises(cr.RequestError, match="Your words"):
        cr.apply_fix(settings, D, req["id"], other, "own", "steward", checked=TICKED, text=" ")
    req = cr.apply_fix(settings, D, req["id"], other, "own", "steward", checked=TICKED, text="Keep refunds negative.")
    assert set(req["queued_fixes"]) == {line, other}
    req = cr.unqueue_fix(settings, D, req["id"], other, "steward")
    assert set(req["queued_fixes"]) == {line}
    req = cr.send_back(settings, D, req["id"], "", "steward")
    assert req["stage"] == "build" and "queued_fixes" not in req
    note = [m for m in req["messages"] if m.get("kind") == "review_note"][-1]["text"]
    assert note.startswith(f"{line}: Add column card_token") and "Keep refunds negative" not in note


def test_without_the_ai_model_fixes_are_blocked_and_a_check_fix_is_suggested(settings):
    req, line = _with_missing_column(settings)
    req = cr.fix_plan(settings, D, req["id"], line, "steward")
    plan = req["fixes"][line]
    assert plan["ai_down"]
    first = plan["options"][0]
    assert first["id"] == "drop_example_columns" and first["recommended"] and first["warning"]
    blocked = [o for o in plan["options"] if o.get("blocked")]
    assert {o["id"] for o in blocked} == {"rebuild", "own"}
    assert "The AI is not working" in blocked[0]["blocked"]
    with pytest.raises(cr.RequestError, match="The AI is not working"):
        cr.apply_fix(settings, D, req["id"], line, "rebuild", "steward", checked=TICKED)
    req = cr.apply_fix(settings, D, req["id"], line, "drop_example_columns", "steward", checked=TICKED)
    assert next(r for r in req["verify"]["results"] if r["id"] == line)["status"] == "passed"


def test_a_rebuild_note_without_the_ai_keeps_the_new_model_and_says_so(settings):
    from prism.core import modelling
    req = cr.create_request(settings, D, "Daily settled totals per merchant.", "originator")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "Keep it as drafted for now", "owner")
    cr.accept(settings, D, req["id"], "owner")
    req = cr.accept(settings, D, req["id"], "owner")  # plan -> build
    if not req.get("built_model"):
        pytest.skip("this request did not build a new model")
    model = req["built_model"]
    before = modelling.load_model(settings, D, model)[0].build.sql
    req = cr.send_back(settings, D, req["id"], "Add a column card_token.", "steward")
    assert "the changes you asked for were not made. The model is kept as it was." in req["build"]["notice"]
    assert req["build"]["ai_down"]
    assert modelling.load_model(settings, D, model)[0].build.sql == before


def test_a_rejected_key_is_remembered_until_a_call_works(monkeypatch):
    from prism.core import llm
    s = llm.LLMSettings(provider="anthropic", model_id="m")
    llm._REJECTED[("anthropic", "m")] = "The AI service did not accept the key."
    assert llm.last_rejection(s) == "The AI service did not accept the key."
    llm._REJECTED.clear()
    assert llm.last_rejection(s) is None


def test_old_results_without_details_are_checked_again_before_a_plan(settings):
    req = _to_verify(settings)
    line = req["verify"]["results"][0]["id"]
    _set_result(settings, req["id"], line, status="failed", how="test", check="no_card_numbers",
                message="risk_profile_reference: 11 values look like full card numbers")
    req = cr.fix_plan(settings, D, req["id"], line, "steward")
    assert next(r for r in req["verify"]["results"] if r["id"] == line)["status"] == "passed"
    assert line not in (req.get("fixes") or {})


def test_fix_routes(settings):
    from fastapi.testclient import TestClient

    from prism.api.app import create_app
    req = _to_verify(settings)
    line = req["verify"]["results"][0]["id"]
    _set_result(settings, req["id"], line, status="failed", how="test", check="no_card_numbers",
                text="card number never appears", card_hits={"risk_profile_reference": 1})
    client = TestClient(create_app(settings, web_dist=settings.root / "no-dist"))
    base = f"/api/domains/{D}/requests/{req['id']}/checks/{line}"
    r = client.post(f"{base}/fix-plan")
    assert r.status_code == 200 and r.json()["fixes"][line]["options"]
    r = client.post(f"{base}/fix", json={"option": "not_card_columns", "text": None, "checked": TICKED})
    assert r.status_code == 200 and r.json()["card_check"]["not_card_columns"] == ["risk_profile_reference"]
    assert client.post(f"{base}/fix", json={"option": "not_card_columns"}).status_code == 409



def test_undo_puts_the_plans_check_back(settings):
    req = _to_verify(settings)
    line = req["verify"]["results"][0]["id"]
    plan_check = req["verify"]["results"][0]["check"]
    _set_result(settings, req["id"], line, status="failed", how="test", check="no_card_numbers",
                text="no personal column appears unmasked", card_hits={"risk_profile_reference": 11})
    cr.fix_plan(settings, D, req["id"], line, "steward")
    cr.apply_fix(settings, D, req["id"], line, "own_check", "steward", checked=TICKED)
    req = cr.manual_check(settings, D, req["id"], line, "steward")
    assert next(x for x in req["verify"]["results"] if x["id"] == line)["check"] == plan_check


def test_a_model_input_has_the_columns_a_run_writes():
    import pyarrow as pa
    from prism.core import modelling
    schema = pa.schema([pa.field("transaction_id", pa.int64())])

    class Spec:
        load = None
    out = modelling._with_written_columns(schema, Spec())
    assert out.names == ["transaction_id", "key_hash", "created_ts", "updated_ts"]


def test_example_errors_are_said_plainly():
    from prism.core import modelling
    text = modelling._plain_example_error('Binder Error: Values list "ct" does not have a column named "updated_ts"')
    assert text == "the model reads column updated_ts from input ct, and the example's rows for it do not have it"


def test_a_broken_example_offers_to_remove_it_not_to_change_the_model(settings):
    req = _to_verify(settings)
    line = next(r["id"] for r in req["verify"]["results"] if r["status"] == "not_observed")
    request_delivery.add_examples(settings, D, "card_transaction", [
        {"name": "reads_a_missing_input", "covers": [line], "inputs": {"nope": [{"x": 1}]},
         "expect": [{"transaction_id": 1}]}])
    req = cr.rerun_verify(settings, D, req["id"], "steward")
    r = next(x for x in req["verify"]["results"] if x["id"] == line)
    assert r["status"] == "failed" and r["example_broken"]
    req = cr.fix_plan(settings, D, req["id"], line, "steward")
    plan = req["fixes"][line]
    assert plan["options"][0]["id"] == "remove_example" and plan["options"][0]["kind"] == "check"
    assert "not in the model" in plan["problem"]
    assert not any(o["id"] == "rebuild" for o in plan["options"])
    req = cr.apply_fix(settings, D, req["id"], line, "remove_example", "steward", checked=TICKED)
    assert next(x for x in req["verify"]["results"] if x["id"] == line)["status"] == "not_observed"


def _new_model_in_build(settings):
    req = cr.create_request(settings, D, "Daily settled totals per merchant.", "originator")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "Keep it as drafted for now", "owner")
    cr.accept(settings, D, req["id"], "owner")
    req = cr.accept(settings, D, req["id"], "owner")  # plan -> build
    if not req.get("built_model"):
        pytest.skip("this request did not build a new model")
    return req


def test_a_rebuild_shows_the_agent_the_earlier_draft_and_records_what_it_did_with_each_change(settings, monkeypatch):
    from prism.core import llm, modelling
    req = _new_model_in_build(settings)
    from prism.core.model_spec import model_sql
    earlier = modelling.load_model(settings, D, req["built_model"])[0]
    prompts = []

    def reply(_l, system, messages, max_tokens=0):
        prompts.append(llm.text_of(messages[0]["content"]))
        return json.dumps({"requirements": ["one row per key"], "sql": model_sql(earlier), "key": list(earlier.key),
                           "description": "Daily totals", "business_rules": [], "rationale": ["kept"],
                           "changes": [{"change": "cast created_at as timestamp_ntz", "done": "already",
                                        "how": "CAST AS TIMESTAMP has no time zone; Spark runs it as TIMESTAMP_NTZ."}]})

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", reply)
    req = cr.send_back(settings, D, req["id"], "cast created_at as timestamp_ntz", "steward")
    build_prompt = next(p for p in prompts if "Fix this in the new draft" in p or "Changes to make" in p)
    from prism.core.model_spec import model_sql
    sql = model_sql(earlier)
    assert "Your earlier draft" in build_prompt and sql.splitlines()[1] in build_prompt
    assert req["build"]["changes"] == [{"id": None, "problem": None, "change": "cast created_at as timestamp_ntz",
                                        "done": "already", "how": "CAST AS TIMESTAMP has no time zone; Spark runs it as TIMESTAMP_NTZ."}]
    assert "Already in place" in req["current"]["build"] and "TIMESTAMP_NTZ" in req["current"]["build"]


def test_without_the_ai_every_asked_change_is_recorded_as_not_made(settings):
    req = _new_model_in_build(settings)
    req = cr.send_back(settings, D, req["id"], "Add a column card_token.", "steward")
    [change] = req["build"]["changes"]
    assert change["done"] == "no" and change["change"] == "Add a column card_token." and "AI" in change["how"]


def test_the_modelling_agent_knows_timestamp_has_no_time_zone():
    from prism.core import model_agent
    assert "TIMESTAMP_NTZ" in model_agent.SYSTEM_PROMPT and '"changes"' in model_agent.SYSTEM_PROMPT


def test_a_rebuild_keeps_the_checks_already_decided_instead_of_renaming_them(settings, monkeypatch):
    from prism.core import llm, modelling
    from prism.core.model_spec import model_sql
    req = _to_verify(settings)
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    data = spec.model_dump(exclude_none=True)
    data["tests"]["business"] = [{"name": "psp_reference_not_blank", "rule": "transaction_id IS NOT NULL",
                                  "description": "Every row has a reference", "status": "active"}]
    modelling.save_model(settings, D, data)
    reply = {"requirements": ["one row per transaction"], "sql": model_sql(spec), "key": list(spec.key),
             "description": "Transactions", "rationale": ["kept"], "changes": [],
             "business_rules": [{"name": "psp_reference_present", "rule": "transaction_id IS NOT NULL",
                                 "description": "Same check, new name"},
                                {"name": "amount_is_set", "rule": "transaction_id > 0", "description": "New"}]}
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: json.dumps(reply))
    cr.send_back(settings, D, req["id"], "keep refunds", "steward")
    rules = {r.name: r for r in modelling.load_model(settings, D, "card_transaction")[0].tests.business}
    assert rules["psp_reference_not_blank"].status == "active"  # kept, with the status a person chose
    assert "psp_reference_present" not in rules  # the same check under a new name is not added again
    assert "amount_is_set" in rules


def test_a_rebuild_says_which_older_checks_use_columns_it_no_longer_has(settings, monkeypatch):
    """D201: the checks stay for a person to decide, and the build names them."""
    from prism.core import llm, modelling
    req = _new_model_in_build(settings)
    name = req["built_model"]
    data = modelling.load_model(settings, D, name)[0].model_dump(exclude_none=True)
    alias, key = data["inputs"][0]["alias"], data["key"][0]
    data["tests"]["business"] = [{"name": "old_net", "rule": "net_total >= 0", "status": "active"},
                                 {"name": "key_is_set", "rule": f"{key} IS NOT NULL", "status": "active"}]
    data["tests"]["examples"] = [{"name": "old_example", "inputs": {alias: []}, "expect": [{"net_total": 1}]}]
    modelling.save_model(settings, D, data)
    reply = {"requirements": [], "sql": modelling.model_sql(modelling.load_model(settings, D, name)[0]), "key": [key],
             "description": "Redrafted", "rationale": [], "changes": [], "business_rules": []}
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: json.dumps(reply))
    req = cr.send_back(settings, D, req["id"], "say it better", "steward")
    assert ("These older checks use columns that this build does not have: old_net, old_example."
            in req["build"]["notice"])
    after = modelling.load_model(settings, D, name)[0].tests
    assert "old_net" in [r.name for r in after.business] and [e.name for e in after.examples] == ["old_example"]
    # With no AI the earlier SQL is kept, and the agent's preview is not of that SQL, so nothing is said.
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})
    req = cr.send_back(settings, D, req["id"], "once more", "steward")
    assert "older checks" not in (req["build"]["notice"] or "")


def test_a_rule_with_a_missing_column_is_not_offered_the_fixes_of_a_worked_example():
    line = {"id": "A1", "check": "old_net", "how": "sql", "expected": "x", "line": "x"}
    result = {"name": "old_net", "status": "error", "message": "the table has no column net_total",
              "missing_columns": ["net_total"], "samples": []}
    assert "missing_columns" not in request_delivery._from_test(line, {**result, "kind": "business"})
    assert request_delivery._from_test(line, {**result, "kind": "example"})["missing_columns"] == ["net_total"]


def test_a_rebuild_of_a_new_model_keeps_the_owner_and_speed_set_on_the_draft(settings, monkeypatch):
    from prism.core import llm, modelling
    from prism.core.model_spec import model_sql
    req = _new_model_in_build(settings)
    name = req["built_model"]
    spec = modelling.load_model(settings, D, name)[0]
    modelling.save_model(settings, D, {**spec.model_dump(exclude_none=True), "owner": "Card team",
                                       "freshness_tier": "intraday", "refresh": {"every": "20 minutes"}})
    reply = {"requirements": [], "sql": model_sql(spec), "key": list(spec.key), "description": "Redrafted",
             "rationale": [], "changes": [], "business_rules": []}
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda *_a, **_k: json.dumps(reply))
    cr.send_back(settings, D, req["id"], "say it better", "steward")
    after = modelling.load_model(settings, D, name)[0]
    assert (after.owner, after.freshness_tier, after.refresh.every) == ("Card team", "intraday", "20 minutes")
    assert after.description == "Redrafted"  # the rest is the new draft


def test_a_change_the_agent_says_it_made_but_is_not_in_the_model_is_reported_as_not_made(settings, monkeypatch):
    from prism.core import llm, modelling
    from prism.core.model_spec import model_sql
    req = _new_model_in_build(settings)
    earlier = modelling.load_model(settings, D, req["built_model"])[0]
    prompts = []

    def reply(_l, system, messages, max_tokens=0):
        prompts.append(llm.text_of(messages[0]["content"]))
        return json.dumps({"requirements": ["one row per key"], "sql": model_sql(earlier), "key": list(earlier.key),
                           "description": "Daily totals", "business_rules": [], "rationale": ["kept"],
                           "changes": [{"change": "Add `has_bcmc_iban_bic` as a boolean", "done": "yes",
                                        "how": "Added it."},
                                       {"change": "Remove the unused input `old_preview`", "done": "yes",
                                        "how": "Removed it."}]})

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", reply)
    req = cr.send_back(settings, D, req["id"], "Add `has_bcmc_iban_bic` as a boolean. Remove the unused input "
                                               "`old_preview`.", "steward")
    build_prompt = next(p for p in prompts if "Changes to make" in p)
    assert "Do not add new checks" in build_prompt  # the agent keeps the checks it has unless a change asks
    added, removed = req["build"]["changes"]
    assert added["done"] == "no" and "has_bcmc_iban_bic" in added["how"] and "not in the new model" in added["how"]
    assert removed["done"] == "yes"  # a removal is not looked for in the model


def test_a_later_review_links_a_finding_to_the_change_asked_before_and_groups_new_agent_checks():
    last = [{"id": "F14", "kind": "review_finding", "text": "has_bcmc_iban_bic is missing.",
             "change": "Add `has_bcmc_iban_bic` from `adyen_payment_base` as a boolean"},
            {"id": "F13", "kind": "review_finding", "key": "rule:card_found", "rule": "card_found",
             "text": "The check card_found ...", "resolution": "Kept it as a warning", "resolved_by": "steward"}]
    changes = [{"change": "Add `has_bcmc_iban_bic` from `adyen_payment_base` as a boolean", "done": "no",
                "how": "The agent said it made this, but `has_bcmc_iban_bic` is not in the new model."}]
    findings = [
        {"severity": "high", "text": "The spec lists `has_bcmc_iban_bic` as an output column, but the SQL does not "
                                     "produce it.", "by": "agent"},
        {"severity": "medium", "rule": "card_found", "key": "rule:card_found", "text": "The check card_found ...",
         "agent_rule": True},
        {"severity": "medium", "rule": "card_token_is_a_token", "key": "rule:card_token_is_a_token",
         "text": "The check card_token_is_a_token makes sure: the token is not a card number. The agent added it.",
         "agent_rule": True},
        {"severity": "medium", "rule": "payment_columns_blank", "key": "rule:payment_columns_blank",
         "text": "The check payment_columns_blank makes sure: blank Adyen columns. The agent added it.",
         "agent_rule": True},
    ]
    out = cr._later_round(findings, last, changes)
    linked = out[0]
    assert linked["asked_before"] == "F14"
    assert linked["asked_result"] == "Not made: The agent said it made this, but `has_bcmc_iban_bic` is not in the new model."
    assert any(f.get("rule") == "card_found" for f in out)  # seen last round: stays as it was, its decision carries
    grouped = [f for f in out if f.get("key", "").startswith("rule:added:")]
    assert len(grouped) == 1 and len(out) == 3
    assert "2 new checks" in grouped[0]["text"] and "card_token_is_a_token" in grouped[0]["text"]
    assert grouped[0]["rules"] == ["card_token_is_a_token", "payment_columns_blank"]
