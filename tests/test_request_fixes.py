"""Fix with agent on failed Verify lines (D143): plain options before anything changes, card-number false alarms
on reference columns, a separate personal-column check, and columns a worked example expects."""

import json

import pyarrow as pa
import pytest

from prism.core import change_requests as cr
from prism.core import request_delivery, request_fixes

D = "finance_accounting"


def _to_verify(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", "originator", model="card_transaction")
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "ok", "owner")
    cr.accept(settings, D, req["id"], "owner")  # spec -> plan
    cr.accept(settings, D, req["id"], "owner")  # plan -> build
    return cr.accept(settings, D, req["id"], "owner")  # build -> verify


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
    assert "14 values" in plan["problem"]


def test_a_personal_data_line_on_the_card_check_is_offered_its_own_check(settings):
    a5 = _card_line("A5", "no full card number or personal column appears unmasked")
    plan = request_fixes.plan(settings, {"domain": D, "verify": {"results": [a5]}}, a5)
    assert plan["options"][0]["id"] == "own_check"
    assert plan["options"][0]["action"] == {"type": "own_check", "line": "A5", "check": "no_unmasked_personal_columns"}


def test_a_card_column_is_never_offered_as_a_reference_number(settings):
    line = {**_card_line("A3", "card number never appears"), "card_hits": {"card_number": 2}}
    plan = request_fixes.plan(settings, {"domain": D, "verify": {"results": [line]}}, line)
    assert [o["id"] for o in plan["options"]] == ["rebuild"] and plan["options"][0]["recommended"]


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
    with pytest.raises(cr.RequestError, match="press Fix with agent again"):
        cr.apply_fix(settings, D, req["id"], line, "nope", "steward")


def test_marking_reference_columns_changes_the_check_and_runs_verify_again(settings):
    req = _to_verify(settings)
    line = req["verify"]["results"][0]["id"]
    _set_result(settings, req["id"], line, status="failed", how="test", check="no_card_numbers",
                text="The full card number never appears", card_hits={"risk_profile_reference": 11})
    cr.fix_plan(settings, D, req["id"], line, "steward")
    req = cr.apply_fix(settings, D, req["id"], line, "not_card_columns", "steward")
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
    req = cr.apply_fix(settings, D, req["id"], line, "own_check", "steward")
    r = next(x for x in req["verify"]["results"] if x["id"] == line)
    assert r["how"] == "test" and r["check"] == "no_unmasked_personal_columns" and r["status"] == "passed"


def test_missing_column_fix_rebuilds_with_a_note_naming_where_the_column_comes_from(settings):
    req = _to_verify(settings)
    line = next(r["id"] for r in req["verify"]["results"] if r["status"] == "not_observed")
    request_delivery.add_examples(settings, D, "card_transaction", [
        {"name": "keeps_rows_without_a_token", "covers": [line],
         "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "sale", "amount": "2.00"}]},
         "expect": [{"transaction_id": 1, "card_token": None}]}])
    req = cr.rerun_verify(settings, D, req["id"], "steward")
    r = next(x for x in req["verify"]["results"] if x["id"] == line)
    assert r["status"] == "failed" and r["missing_columns"] == ["card_token"]
    req = cr.fix_plan(settings, D, req["id"], line, "steward")
    option = req["fixes"][line]["options"][0]
    assert option["kind"] == "model" and option["recommended"] and "card_token" in option["title"]
    assert "Add column card_token" in option["action"]["note"]
    req = cr.apply_fix(settings, D, req["id"], line, option["id"], "steward")
    assert req["stage"] == "build"
    assert any(m.get("kind") == "review_note" and "Add column card_token" in m["text"] for m in req["messages"])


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
    r = client.post(f"{base}/fix", json={"option": "not_card_columns"})
    assert r.status_code == 200 and r.json()["card_check"]["not_card_columns"] == ["risk_profile_reference"]
    assert client.post(f"{base}/fix", json={"option": "not_card_columns"}).status_code == 409



def test_undo_puts_the_plans_check_back(settings):
    req = _to_verify(settings)
    line = req["verify"]["results"][0]["id"]
    plan_check = req["verify"]["results"][0]["check"]
    _set_result(settings, req["id"], line, status="failed", how="test", check="no_card_numbers",
                text="no personal column appears unmasked", card_hits={"risk_profile_reference": 11})
    cr.fix_plan(settings, D, req["id"], line, "steward")
    cr.apply_fix(settings, D, req["id"], line, "own_check", "steward")
    req = cr.manual_check(settings, D, req["id"], line, "steward")
    assert next(x for x in req["verify"]["results"] if x["id"] == line)["check"] == plan_check
