"""A request's lines are decided by its own worked examples, and a failing example says what differs (D173).

Seen on a request that changed a published model: examples an earlier request wrote for its own lines A3 and A4
were read as this request's A3 and A4 (same ids, other lines), so Verify failed lines the build had made, and Fix
with agent asked to undo the build. The failure showed raw JSON rows that nobody could compare by eye.
"""

import json

import pytest

from prism.core import change_requests as cr
from prism.core import llm, modelling, request_delivery
from prism.core.model_spec import ModelSpec
from tests.test_requests import _to_verify_on_card_transaction

D = "finance_accounting"
SALE = {"txn": [{"transaction_id": 1, "transaction_type": "sale", "amount": 5}]}


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})


def _set_examples(settings, examples):
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    data = spec.model_dump(exclude_none=True)
    data["tests"]["examples"] = examples
    modelling.save_model(settings, D, data)


def _waiting_line(req):
    return next(r for r in req["verify"]["results"] if r["status"] == "not_observed" and not r.get("by"))["id"]


# Plain comparison --------------------------------------------------------------------------------------------

def test_a_failing_example_names_the_columns_that_differ_from_the_closest_row(settings):
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    data = spec.model_dump(exclude_none=True)
    data["tests"]["examples"] = [
        {"name": "wrong_amount", "inputs": SALE, "expect": [{"transaction_id": 1, "signed_amount": 6}]},
        {"name": "two_rows", "match": "exact",
         "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "sale", "amount": 5},
                            {"transaction_id": 2, "transaction_type": "sale", "amount": 7}]},
         "expect": [{"transaction_id": 1, "signed_amount": 5}]},
    ]
    spec = ModelSpec.model_validate(data)
    results = {r["name"]: r for r in (modelling.run_example(settings, spec, ex) for ex in spec.tests.examples)}
    wrong = results["wrong_amount"]
    assert wrong["status"] == "failed"
    assert wrong["compare"] == [{"expected": {"transaction_id": 1, "signed_amount": 6},
                                 "closest": wrong["compare"][0]["closest"],
                                 "differs": [{"column": "signed_amount", "expected": 6, "actual": "5.00"}],
                                 "same": 1}]
    assert "signed_amount (expected 6, got 5.00)" in wrong["message"]
    assert wrong["tested_columns"] == ["transaction_id", "signed_amount"]
    rows = results["two_rows"]
    [extra] = rows["compare"]
    assert rows["status"] == "failed" and extra["expected"] is None and extra["closest"]["transaction_id"] == 2
    assert rows["message"] == "1 row is extra; the example expects exactly 1 row, and the model gave 2"


def _run(settings, expect, amounts, match="contains"):
    data = modelling.load_model(settings, D, "card_transaction")[0].model_dump(exclude_none=True)
    data["tests"]["examples"] = [{"name": "x", "match": match, "expect": expect, "inputs": {"txn": [
        {"transaction_id": i, "transaction_type": "sale", "amount": a} for i, a in amounts]}}]
    spec = ModelSpec.model_validate(data)
    return modelling.run_example(settings, spec, spec.tests.examples[0])


def test_each_output_row_stands_beside_one_expected_row_and_the_rest_are_missing_or_extra(settings):
    """D203: the second expected row is like no row, so it is missing and not compared with a row already used."""
    expect = [{"transaction_id": 1, "signed_amount": 50}, {"transaction_id": 9, "signed_amount": 90},
              {"transaction_id": 2, "signed_amount": 7}]
    given = [(1, 5), (2, 7), (3, 8), (4, 9)]
    out = _run(settings, expect, given, "exact")
    said = [(c["expected"] and c["expected"]["transaction_id"], c["closest"] and c["closest"]["transaction_id"],
             [d["column"] for d in c["differs"]]) for c in out["compare"]]
    assert said == [(1, 1, ["signed_amount"]), (9, None, []), (None, 3, []), (None, 4, [])]
    assert out["message"] == ("1 expected row has wrong values: signed_amount (expected 50, got 5.00); 1 expected row is "
                              "missing: transaction_id 9, signed_amount 90; 2 rows are extra; the example expects exactly 3 rows, and the model gave 4")
    assert out["failed_rows"] == 2
    # not "exactly these rows": rows too many are no mistake
    assert [c["expected"]["transaction_id"] for c in _run(settings, expect, given)["compare"]] == [1, 9]
    assert _run(settings, expect[2:], given)["status"] == "passed"
    none = _run(settings, expect[:1], [])
    assert none["message"] == "1 expected row is missing: transaction_id 1, signed_amount 50; the model gave no rows" and none["compare"][0]["closest"] is None
    # the key decides which rows belong together, in any order, and not the values that are equal by chance
    want = [{"transaction_id": 1, "signed_amount": 5}, {"transaction_id": 2, "signed_amount": 7}]
    for given in ([(2, 5), (1, 7)], [(1, 7), (2, 5)]):
        swapped = _run(settings, want, given, "exact")
        assert [[d["column"] for d in c["differs"]] for c in swapped["compare"]] == [["signed_amount"], ["signed_amount"]]
    # an expected row that is met is not shown as wrong, and every row too many is counted
    twice = _run(settings, [want[0], want[0], {"transaction_id": 9, "signed_amount": 9}], [(1, 5), (1, 7)])
    assert [c["expected"]["transaction_id"] for c in twice["compare"]] == [9] and twice["failed_rows"] == 1
    many = _run(settings, want[:1], [(i, 5) for i in range(1, 9)], "exact")
    assert len(many["compare"]) == 5 and many["compare_rows"] == 7 and "7 rows are extra" in many["message"]
    line = request_delivery._from_test({"id": "A1", "check": "x"}, many)
    assert line["tested_columns"] == ["transaction_id", "signed_amount"] and line["compare_rows"] == 7
    # one row on each side: they belong together, though no value is equal
    alone = _run(settings, [{"signed_amount": 6}], [(1, 5)])["compare"]
    assert [d["column"] for d in alone[0]["differs"]] == ["signed_amount"]


# Whose example decides a line ----------------------------------------------------------------------------------

def test_an_example_another_request_wrote_runs_but_does_not_decide_this_requests_line(settings):
    req = _to_verify_on_card_transaction(settings)
    line = _waiting_line(req)
    _set_examples(settings, [{"name": "earlier_rule", "request": "REQ-99", "covers": [line], "inputs": SALE,
                              "expect": [{"transaction_id": 1, "signed_amount": 6}]}])
    req = cr.rerun_verify(settings, D, req["id"], "owner")
    r = next(x for x in req["verify"]["results"] if x["id"] == line)
    assert r["status"] == "not_observed", r  # not FAIL on another request's rule
    assert "earlier_rule" not in r["message"]
    assert next(t for t in req["verify"]["tests"] if t["name"] == "earlier_rule")["status"] == "failed"  # it still runs


def test_an_unmarked_example_already_on_the_published_model_belongs_to_earlier_work(settings):
    line_ids = [r["id"] for r in _to_verify_on_card_transaction(settings)["verify"]["results"]]
    cr.delete_request(settings, D, "REQ-1", "owner", model_draft="remove")
    _set_examples(settings, [{"name": "earlier_rule", "covers": list(line_ids), "inputs": SALE,
                              "expect": [{"transaction_id": 1, "signed_amount": 6}]}])
    modelling.publish_model(settings, D, "card_transaction")
    req = _to_verify_on_card_transaction(settings)
    assert not [r for r in req["verify"]["results"] if "earlier_rule" in str(r.get("message"))]
    report_tests = req["build"]["report"]["tests"]
    earlier = next(t for t in report_tests if t["name"] == "earlier_rule")
    assert earlier["covers"] == [] and earlier["earlier"] is True


def test_examples_the_agent_writes_are_marked_with_the_request_and_never_replace_earlier_ones(settings, monkeypatch):
    req = _to_verify_on_card_transaction(settings)
    line = _waiting_line(req)
    _set_examples(settings, [{"name": "refund_is_negative", "request": "REQ-99", "covers": ["A1"], "inputs": SALE,
                              "expect": [{"transaction_id": 1, "signed_amount": 5}]}])
    reply = {"examples": [{"name": "refund_is_negative", "description": "A refund of 25.50 gives -25.50.",
                           "covers": [line],
                           "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "refund", "amount": "25.50",
                                               "pan_id": None}]},
                           "expect": [{"transaction_id": 1, "signed_amount": "-25.50"}], "match": "exact"}],
             "skipped": []}
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda _l, system, messages, max_tokens=0: json.dumps(reply))
    req = cr.write_examples(settings, D, req["id"], "owner")
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    by_name = {e.name: e for e in spec.tests.examples}
    ours = f"refund_is_negative_{req['id'].lower().replace('-', '_')}"
    assert by_name["refund_is_negative"].request == "REQ-99" and by_name["refund_is_negative"].covers == ["A1"]
    assert by_name[ours].request == req["id"] and by_name[ours].covers == [line]
    r = next(x for x in req["verify"]["results"] if x["id"] == line)
    assert r["status"] == "passed" and ours in r["message"]


def test_lines_needing_examples_ignores_covers_from_other_requests(settings):
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    data = spec.model_dump(exclude_none=True)
    data["tests"]["examples"] = [{"name": "earlier_rule", "request": "REQ-99", "covers": ["A3"], "inputs": SALE,
                                  "expect": [{"transaction_id": 1}]}]
    spec = request_delivery.scoped_examples(ModelSpec.model_validate(data), "REQ-1", published=None)
    checks = [{"id": "A3", "text": "t", "how": "person", "check": "look"}]
    results = [{"id": "A3", "status": "not_observed"}]
    assert [c["id"] for c in request_delivery.lines_needing_examples(spec, checks, results)] == ["A3"]
