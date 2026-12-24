"""The agent rewrites checks whose columns are gone, and PRISM judges each answer (D202)."""

import json

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import check_rewrite, llm, modelling

D = "finance_accounting"
ROW = {"transaction_id": 1, "transaction_type": "sale", "amount": 5}


def _rule(name, rule, status="active"):
    return {"name": name, "rule": rule, "status": status, "description": f"About {name}."}


def _model(settings, rules=(), examples=()):
    data = modelling.load_model(settings, D, "card_transaction")[0].model_dump(exclude_none=True)
    data["tests"] = {"generated": ["key_unique"], "business": list(rules), "examples": list(examples)}
    return data


def _answer(name, rule, columns, how="Changed.", **more):
    return {"name": name, "rule": rule, "columns": columns, "how": how, **more}


@pytest.fixture
def agent(monkeypatch):
    """A stand-in AI: `say` lists its answers, `asked` keeps what it was sent."""
    class Agent:
        def __init__(self):
            self.answers, self.asked = [], []

        def say(self, *answers):
            self.answers += [json.dumps({"rules": a} if isinstance(a, list) else a) for a in answers]

        def complete(self, _llm, _system, messages, max_tokens=None):
            self.asked.append(llm.text_of(messages[-1]["content"]))
            return self.answers.pop(0)

    a = Agent()
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", a.complete)
    return a


def _levels(out):
    return {i["name"]: i["confidence"]["level"] for i in out["items"]}


def test_only_checks_that_cannot_run_are_sent_and_each_one_comes_back(settings, agent):
    data = _model(settings, [
        _rule("payment_known", "payment_ref IS NOT NULL"),
        _rule("fees_known", "total_fees >= 0", "to_confirm"),
        _rule("fails_but_runs", "signed_amount > 1000000"),
        _rule("good", "transaction_id IS NOT NULL"),
    ])
    agent.say([_answer("payment_known", "psp_reference IS NOT NULL", {"payment_ref": "psp_reference"},
                       description="Every row has a payment."),
               _answer("fees_known", None, {}, "The table has no fees."),
               _answer("fails_but_runs", "TRUE", {})])
    out = check_rewrite.rewrite(settings, D, data)
    sent = json.loads(agent.asked[0])
    assert [r["name"] for r in sent["rules"]] == ["payment_known", "fees_known"]  # A2: a check that runs stays here
    assert len(agent.asked) == 1 and out["left"] == [] and out["notice"] is None
    new, gone = out["items"]
    assert new["before"]["rule"] == "payment_ref IS NOT NULL"
    assert new["after"] == {"name": "payment_known", "rule": "psp_reference IS NOT NULL", "status": "active",
                            "description": "Every row has a payment."}
    assert new["columns"] == {"payment_ref": ["psp_reference"]} and new["result"]["status"] == "passed"
    assert new["confidence"]["level"] == "high" and new["pick"]
    assert gone["after"] is None and gone["how"] == "The table has no fees."
    assert gone["confidence"]["level"] == "low" and not gone["pick"]


def test_a_wrong_answer_goes_back_with_the_reason_and_is_left_out_if_it_stays_wrong(settings, agent):
    data = _model(settings, [_rule(n, f"{c} IS NOT NULL") for n, c in
                             (("a", "a1"), ("b", "b1"), ("c", "c1"), ("d", "d1"), ("e", "e1"), ("f", "f1"), ("g", "g1"))])
    good = _answer("g", "status IS NOT NULL", {"g1": "status"})
    bad = [_answer("a", "nope IS NOT NULL", {"a1": "nope"}),
           _answer("b", "status IS NOT NULL OR 1 = 1", {"b1": "status"}),
           _answer("c", "status IS NOT NULL", {}),
           _answer("d", "status IN (SELECT status FROM txn)", {"d1": "status"}),
           _answer("e", "status + 1 > transaction_ts", {"e1": "status"}),
           _answer("f", "status IS NOT NULL", {"f1": "status"}, how="")]
    agent.say([good, *bad], bad, [bad[0], _answer("c", "card_scheme IS NOT NULL", {"c1": "card_scheme"})])
    out = check_rewrite.rewrite(settings, D, data)
    first = agent.asked[1]
    assert "a: there is no column nope" in first
    assert "b: the rule gives the same answer for every row" in first
    assert "c: say what takes the place of c1" in first
    assert "d: the rule must be one condition, with no query inside" in first
    assert "e: rule does not run" in first
    assert "f: say in \"how\" what changed" in first and "g:" not in first
    assert [i["name"] for i in out["items"]] == ["c", "g"] and _levels(out) == {"c": "medium", "g": "high"}
    left = {x["name"]: x["why"] for x in out["left"]}
    assert set(left) == {"a", "b", "d", "e", "f"} and left["a"] == "there is no column nope"
    assert left["b"] == "there is no answer for this check"


def test_a_new_check_that_fails_is_shown_and_not_sent_back(settings, agent):
    data = _model(settings, [_rule("big", "net_amount > 1000000")])
    agent.say([_answer("big", "signed_amount > 1000000", {"net_amount": "signed_amount"})])
    out = check_rewrite.rewrite(settings, D, data)
    [item] = out["items"]
    assert len(agent.asked) == 1 and item["result"]["status"] == "failed" and "rows break the rule" in item["result"]["message"]
    assert item["confidence"]["level"] == "medium" and not item["pick"]


def test_prism_says_which_part_and_which_values_a_rewrite_loses(settings, agent):
    data = _model(settings, [_rule("refund", "NOT (kind = 'refund' AND batch = 9001 AND fee IS NULL)")])
    agent.say([_answer("refund", "NOT (transaction_type = 'chargeback' AND psp_reference IS NULL)",
                       {"kind": "transaction_type", "batch": None, "fee": "psp_reference"})])
    [item] = check_rewrite.rewrite(settings, D, data)["items"]
    why = " ".join(item["confidence"]["reasons"])
    assert item["confidence"]["level"] == "low" and not item["pick"]
    assert "No column takes the place of batch. This part is no longer checked." in why
    assert "no longer has these values: refund, 9001." in why and "not in the old check: chargeback." in why


def test_only_a_check_with_new_names_and_nothing_else_changed_is_ticked(settings, agent):
    data = _model(settings, [_rule("same", "NOT is_back OR Net < 100000"), _rule("made", "net > -100000"),
                             _rule("narrow", "ref = 'P1' OR net > -100000")])
    agent.say([_answer("same", "not (is_new) or signed_amount<100000", {"is_back": "is_new", "net": "signed_amount"}),
               _answer("made", "signed_amount + 0 > -100000", {"net": "signed_amount"}),
               _answer("narrow", "psp_reference = 'P1' OR status IS NULL OR signed_amount > -100000",
                       {"ref": "psp_reference", "net": "signed_amount"})])
    data["build"]["sql"] = data["build"]["sql"].replace("txn.status,", "txn.status, txn.amount > 0 AS is_new,")
    items = {i["name"]: i for i in check_rewrite.rewrite(settings, D, data)["items"]}
    assert {n: (i["confidence"]["level"], i["pick"]) for n, i in items.items()} == {
        "same": ("high", True), "made": ("medium", False), "narrow": ("medium", False)}
    assert items["made"]["result"]["status"] == "passed"
    assert "changed more than the column names" in items["made"]["confidence"]["reasons"][0]
    assert "The new check also looks at status, which the old one did not." in items["narrow"]["confidence"]["reasons"]


def test_a_rewrite_that_repeats_another_check_only_removes_the_old_one(settings, agent):
    data = _model(settings, [_rule("have", "psp_reference IS NOT NULL"), _rule("old1", "ref1 IS NOT NULL"),
                             _rule("old2", "ref2 IS NOT NULL"), _rule("old3", "ref3 IS NOT NULL")])
    agent.say([_answer("old1", "PSP_REFERENCE is not null", {"ref1": "psp_reference"}),
               _answer("old2", "status IS NOT NULL", {"ref2": "status"}),
               _answer("old3", "status IS NOT NULL", {"ref3": "status"})])
    items = {i["name"]: i for i in check_rewrite.rewrite(settings, D, data)["items"]}
    assert items["old1"]["after"] is None and items["old1"]["how"] == "The rule have already checks this for the new columns."
    assert items["old2"]["after"] and items["old3"]["after"] is None and "The new check old2 checks the same." in items["old3"]["how"]
    assert not items["old3"]["pick"]


def test_a_worked_example_gets_new_names_and_keeps_every_value(settings, agent):
    old = {"name": "sale", "covers": ["A1"], "written_by": "person", "read_by": "Asha", "request": "REQ-5", "match": "contains",
           "inputs": {"txn": [{**ROW, "kind": "x", "old_type": "sale"}]},
           "expect": [{"transaction_id": 1, "net_amount": 5, "is_settled": True}]}
    old["inputs"]["txn"][0].pop("transaction_type")
    lost = {"name": "fees", "inputs": {"txn": [ROW]}, "expect": [{"total_fees": 2}]}
    fine = {"name": "fails_but_runs", "inputs": {"txn": [ROW]}, "expect": [{"transaction_id": 9}]}
    data = _model(settings, examples=[old, lost, fine])
    agent.say({"examples": [
        {"name": "sale", "expect": {"net_amount": "signed_amount", "is_settled": None},
         "inputs": {"txn.kind": None, "txn.old_type": "transaction_type"}, "how": "New names."},
        {"name": "fees", "expect": {"total_fees": None}, "how": "No fees."}]})
    out = check_rewrite.rewrite(settings, D, data)
    sent = json.loads(agent.asked[0])
    assert [e["name"] for e in sent["examples"]] == ["sale", "fees"]
    assert sent["examples"][0]["missing_input_columns"] == ["txn.kind", "txn.old_type"]
    assert "transaction_type" in sent["input_columns"]["txn"]
    sale, fees = out["items"]
    assert sale["after"]["expect"] == [{"transaction_id": 1, "signed_amount": 5}]
    assert sale["after"]["inputs"] == {"txn": [ROW]}
    assert "read_by" not in sale["after"] and "written_by" not in sale["after"]  # a person reads it again (D162)
    assert sale["after"]["covers"] == ["A1"] and sale["after"]["request"] == "REQ-5"
    assert sale["result"]["status"] == "passed"
    assert "No column takes the place of is_settled, txn.kind." in sale["confidence"]["reasons"][0] and not sale["pick"]
    assert fees["after"] is None


def test_an_example_whose_values_would_clash_goes_back(settings, agent):
    data = _model(settings, examples=[{"name": "x", "inputs": {"txn": [ROW]}, "expect": [{"signed_amount": 5, "net": 4}]}])
    clash = {"examples": [{"name": "x", "expect": {"net": "signed_amount"}, "how": "Same."}]}
    agent.say(clash, clash, {"examples": [{"name": "x", "keep": False, "how": "Not useful."}]})
    out = check_rewrite.rewrite(settings, D, data)
    assert "net cannot become signed_amount" in agent.asked[1] and out["items"][0]["after"] is None


def test_the_agent_sees_the_earlier_sql_that_had_the_columns(settings, agent):
    before = _model(settings)
    before["build"] = {"mode": "sql", "sql": "SELECT txn.transaction_id, txn.amount * 2 AS double_amount FROM txn"}
    modelling.save_model_from_client(settings, D, _model(settings), earlier=before)
    agent.say([_answer("twice", "signed_amount >= 0", {"double_amount": "signed_amount"})])
    check_rewrite.rewrite(settings, D, _model(settings, [_rule("twice", "double_amount >= 0")]))
    sent = json.loads(agent.asked[0])
    assert "AS double_amount" in sent["earlier_sql"] and "AS signed_amount" in sent["sql_now"]
    assert len(sent["sample_rows"]) == 5


def test_values_hidden_from_the_ai_are_not_written_into_a_check(settings, agent):
    data = _model(settings, [_rule("mail", "buyer <> 'asha@example.com'")])
    agent.say(*[[_answer("mail", "status <> '[hidden]'", {"buyer": "status"})]] * 3)
    out = check_rewrite.rewrite(settings, D, data)
    assert "asha@example.com" not in agent.asked[0]
    assert out["items"] == [] and "Change this check by hand" in out["left"][0]["why"]


def test_without_an_ai_connection_the_reason_is_said_and_nothing_changes(settings, monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})
    data = _model(settings, [_rule("a", "a1 > 0")])
    assert check_rewrite.rewrite(settings, D, data) | {"model": None} == {
        "items": [], "left": [], "model": None, "notice": "The AI is not available: No API key."}
    assert "nothing to rewrite" in check_rewrite.rewrite(settings, D, _model(settings))["notice"]


def test_a_call_that_fails_half_way_keeps_what_was_done(settings, agent, monkeypatch):
    data = _model(settings, [_rule("a", "a1 IS NOT NULL"), _rule("b", "b1 IS NOT NULL")])
    agent.say([_answer("a", "status IS NOT NULL", {"a1": "status"})])

    def complete(*args, **kwargs):
        if not agent.answers:
            raise llm.LLMUnavailable("No answer in time.")
        return agent.complete(*args, **kwargs)

    monkeypatch.setattr(llm, "complete", complete)
    out = check_rewrite.rewrite(settings, D, data)
    assert [i["name"] for i in out["items"]] == ["a"] and [x["name"] for x in out["left"]] == ["b"]
    assert out["notice"] == "The AI stopped before it was done: No answer in time."


def test_the_api_returns_the_rewrites_and_refuses_a_model_that_does_not_build(settings, agent, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    url = f"/api/domains/{D}/models/rewrite-checks"
    agent.say([_answer("a", "status IS NOT NULL", {"a1": "status"})])
    data = _model(settings, [_rule("a", "a1 IS NOT NULL")])
    assert client.post(url, json={"spec": data}).json()["items"][0]["after"]["rule"] == "status IS NOT NULL"
    data["build"] = {"mode": "sql", "sql": "SELECT nope FROM txn"}
    refused = client.post(url, json={"spec": data})
    assert refused.status_code == 409 and "must build before" in refused.json()["detail"]


def test_a_rewrite_that_checks_nothing_is_never_ticked(settings, agent):
    data = _model(settings, [_rule("order", "net <= gross"), _rule("either", "kind = 'a' OR kind2 <> 'a'"),
                             _rule("two", "net > -100000 AND gross > -100000")])
    agent.say(*[[_answer("order", "signed_amount <= signed_amount", {"net": "signed_amount", "gross": "signed_amount"}),
                 _answer("either", "status = 'a' OR (status <> 'a')", {"kind": "status", "kind2": "status"}),
                 _answer("two", "signed_amount > -100000 AND signed_amount > -100000",
                         {"net": "signed_amount", "gross": "signed_amount"})]] * 3)
    out = check_rewrite.rewrite(settings, D, data)
    assert "order: the rule gives the same answer for every row" in agent.asked[1]
    assert "either: the rule gives the same answer for every row" in agent.asked[1]
    [two] = out["items"]
    assert (two["confidence"]["level"], two["pick"]) == ("medium", False)
    assert "The columns gross, net are now one column, signed_amount." in two["confidence"]["reasons"][0]


def test_a_removal_says_what_is_lost_and_a_warning_never_replaces_a_stopping_check(settings, agent):
    data = _model(settings, [_rule("have", "signed_amount > -100000", "to_confirm"),
                             _rule("stops", "batch = 9 AND net > -100000"), _rule("warns", "batch = 9 AND net > -100000", "to_confirm"),
                             _rule("known1", "ref1 IS NOT NULL", "to_confirm"), _rule("known2", "ref2 IS NOT NULL")])
    lost = {"batch": None, "net": "signed_amount"}
    agent.say([_answer("stops", "signed_amount > -100000", lost), _answer("warns", "signed_amount > -100000", lost),
               _answer("known1", "status IS NOT NULL", {"ref1": "status"}), _answer("known2", "status IS NOT NULL", {"ref2": "status"})])
    items = {i["name"]: i for i in check_rewrite.rewrite(settings, D, data)["items"]}
    assert items["stops"]["after"]["status"] == "active"  # the check that is there only warns
    warns = items["warns"]
    assert warns["after"] is None and warns["confidence"]["level"] == "low"
    assert "No column takes the place of batch. This part is no longer checked." in warns["confidence"]["reasons"]
    assert items["known2"]["after"] and items["known1"]["after"] is None  # the one that stops the run stays
    assert items["known1"]["how"] == "The new check known2 checks the same. Remove this one only if you use known2."


def test_table_values_are_hidden_in_everything_the_ai_gets(settings, agent):
    data = _model(settings, [_rule("who", "customer_name = 'Asha Rao' OR passport LIKE 'K1234567%'"), _rule("kind", "kind = 'refund'"),
                             _rule("cast", "old_name IS NOT NULL")])
    data["build"]["sql"] = data["build"]["sql"].replace(
        "txn.status,", "txn.status, 'Vikram Das' AS customer_name, 'Meera Iyer' AS note_text,")
    bad = [_answer("cast", "CAST(note_text AS INT) > 0", {"old_name": "note_text"})]
    agent.say(bad, bad, bad)
    out = check_rewrite.rewrite(settings, D, data)
    first = json.loads(agent.asked[0])
    assert not [v for v in ("Asha Rao", "K1234567", "Vikram Das") if any(v in a for a in agent.asked)]
    assert [r["rule"] for r in first["rules"]][1] == "kind = 'refund'"  # a value that is not personal stays
    assert "Meera Iyer" in agent.asked[0] and "cast: rule does not run" in agent.asked[1]
    assert {x["name"] for x in out["left"]} == {"who", "kind", "cast"}


def test_an_engine_message_does_not_carry_a_value_the_ai_has_not_seen():
    seen = 'columns: note_text; you wrote CAST(note_text AS INT) = 77777'
    said = check_rewrite._for_ai("Can't convert string 'Meera Iyer' to INT32 from \"note_text\": 77777, 1234567", seen)
    assert said == "Can't convert string '[hidden]' to INT32 from \"note_text\": 77777, [hidden]"


def test_a_hidden_value_inside_a_longer_one_is_refused(settings, agent):
    data = _model(settings, [_rule("mail", "buyer NOT LIKE '%asha@example.com%'")])
    agent.say(*[[_answer("mail", "status NOT LIKE '%[hidden]%'", {"buyer": "status"})]] * 3)
    out = check_rewrite.rewrite(settings, D, data)
    assert out["items"] == [] and "Change this check by hand" in out["left"][0]["why"]
