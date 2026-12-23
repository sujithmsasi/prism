"""The agent that drafts the glossary of a table (D195, A7 and A8). The AI is a stand-in here."""

import json

import pytest
from test_glossary import ACTIVITY, D, TXN, rules, save

from prism.core import catalog, glossary, glossary_agent, llm, term_names

GOOD = {"column": "total_signed_amount", "description": "All payments of the merchant less its refunds.",
        "calculation": "The sum of the amount. A refund counts as minus.", "cde": True, "reason": "It is paid to the merchant.",
        "term": {"name": "Merchant Net Payment Amount", "definition": "The money a merchant took in, after refunds.",
                 "example": "Payments of 500 and a refund of 100 give 400.", "synonyms": ["Net Sales"], "owner": "Somebody"},
        "owner": "Somebody", "level": "Tier 1", "classification": "public"}


@pytest.fixture
def ai(monkeypatch):
    """Give the answers of the AI in order. Returns the calls that were made."""
    def use(*replies):
        calls, left = [], list(replies)

        def complete(_llm, system, messages, max_tokens=None):
            calls.append({"system": system, "messages": json.loads(json.dumps(messages))})
            reply = left.pop(0) if left else replies[-1]
            if isinstance(reply, Exception):
                raise reply
            return reply if isinstance(reply, str) else json.dumps({"columns": reply})

        monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
        monkeypatch.setattr(llm, "complete", complete)
        return calls
    return use


def test_a_draft_is_kept_without_the_facts_the_agent_may_not_give(settings, ai):
    calls = ai([GOOD])
    out = glossary_agent.draft(settings, D, ACTIVITY)
    assert out["drafted"] == {"columns": ["total_signed_amount"], "drafter": "ai", "notice": None} and len(calls) == 1
    got = rules(settings, ACTIVITY, "total_signed_amount")
    assert got["description"]["by"] == "agent" and got["cde"]["reason"] == "It is paid to the merchant."
    assert got["level"]["value"] is None and got["classification"]["value"] != "public"
    term = glossary.overview(settings, D)["terms"][0]
    assert (term["name"], term["status"], term["owner"], term["synonyms"]) == ("Merchant Net Payment Amount", "draft", None, ["Net Sales"])


def test_an_unknown_column_and_a_bad_name_go_back_to_the_agent(settings, ai):
    bad = {**GOOD, "term": {"name": "Net Pmt Amt", "definition": "x y z"}}
    calls = ai([bad, {"column": "nothing", "description": "x"}], [GOOD])
    out = glossary_agent.draft(settings, D, ACTIVITY)
    asked = calls[1]["messages"][-1]["content"]
    assert "'nothing' is not a column" in asked and "Write Pmt in full" in asked and "End the name with Amount" in asked
    assert out["drafted"]["notice"] is None and out["drafted"]["columns"] == ["total_signed_amount"]


def test_what_stays_wrong_after_three_tries_is_left_out(settings, ai):
    calls = ai([{**GOOD, "term": {"name": "Amount", "definition": "Amount"}}])
    out = glossary_agent.draft(settings, D, ACTIVITY)
    assert len(calls) == glossary_agent.MAX_TRIES and "left out" in out["drafted"]["notice"]
    got = rules(settings, ACTIVITY, "total_signed_amount")
    assert got["description"]["by"] == "agent" and got["term"]["value"] is None


def test_the_ai_gets_no_table_values(settings, ai):
    """A8: with data loaded, no value of a row is in what is sent."""
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    catalog.run_object(settings, spec, sample="clean")
    with catalog.engine_session(settings) as engine:
        rows = engine.read_table(spec, "datalake")
    calls = ai([])
    glossary_agent.draft(settings, D, f"{D}.adyen_settlement_detail@datalake")
    sent = json.dumps(calls)
    values = {str(r[c]) for r in rows for c in ("psp_reference", "merchant_account", "merchant_reference", "gross_credit")}
    assert calls and len(values) > 10 and not [v for v in values if len(v) > 3 and v in sent]


def test_only_what_is_missing_is_asked_for(settings, ai):
    glossary.save_column(settings, D, ACTIVITY, "transactions", {"description": "Payments.", "calculation": "A count."})
    calls = ai([GOOD])
    glossary_agent.draft(settings, D, ACTIVITY)
    facts = json.loads(calls[0]["messages"][0]["content"][0]["text"])
    asked = {c["column"]: c["write"] for c in facts["columns"]}
    assert "transactions" not in asked and "transactions" in facts["other_columns"]
    assert asked["total_signed_amount"][:2] == ["description", "calculation"] and "record_hash" not in asked


def test_a_table_with_everything_asks_nothing(settings, ai):
    table = save(settings, "ids", "SELECT status FROM src", "status")
    glossary.save_column(settings, D, TXN, "status", {"description": "Where the payment stands."})
    calls = ai([GOOD])
    out = glossary_agent.draft(settings, D, table)
    assert not calls and "nothing to draft" in out["drafted"]["notice"]


def test_a_wide_table_is_asked_in_parts(settings, ai, monkeypatch):
    monkeypatch.setattr(glossary_agent, "PART", 4)
    calls = ai([])
    glossary_agent.draft(settings, D, ACTIVITY)
    parts = [[c["column"] for c in json.loads(x["messages"][0]["content"][0]["text"])["columns"]] for x in calls]
    assert len(parts) > 1 and all(len(p) <= 4 for p in parts)


def test_without_an_ai_connection_prism_drafts_the_names(settings, monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})
    glossary.save_column(settings, D, TXN, "merchant_account", {"cde": True})
    out = glossary_agent.draft(settings, D, ACTIVITY)
    assert out["drafted"]["drafter"] == "rules" and "No API key" in out["drafted"]["notice"]
    term = next(t for t in glossary.overview(settings, D)["terms"] if t["name"] == term_names.from_column("merchant_account"))
    assert term["definition"] is None and term["status"] == "draft"
    glossary.accept(settings, D, ACTIVITY)  # a term with no definition stays a draft
    assert glossary.overview(settings, D)["terms"][0]["status"] == "draft"


def test_an_ai_that_fails_half_way_keeps_what_it_wrote(settings, ai, monkeypatch):
    monkeypatch.setattr(glossary_agent, "PART", 3)
    ai([GOOD], llm.LLMUnavailable("The limit is reached."))
    out = glossary_agent.draft(settings, D, ACTIVITY)
    assert out["drafted"]["columns"] == ["total_signed_amount"] and "The limit is reached" in out["drafted"]["notice"]


def test_one_bad_field_does_not_lose_the_other_drafts(settings, ai):
    """Text that is too long, or of the wrong kind, goes back to the agent. The good fields are kept."""
    bad = {**GOOD, "calculation": "x" * 2001, "description": ["a", "list"], "term": {**GOOD["term"], "synonyms": "MID"}}
    calls = ai([bad])
    out = glossary_agent.draft(settings, D, ACTIVITY)
    asked = calls[1]["messages"][-1]["content"]
    assert "calculation is too long" in asked and "description must be text" in asked and "synonyms must be a list" in asked
    got = rules(settings, ACTIVITY, "total_signed_amount")
    assert got["cde"]["by"] == "agent" and got["term"]["value"] is None and "left out" in out["drafted"]["notice"]


@pytest.mark.parametrize("term", [{"use": ["x"]}, {"name": {"a": 1}, "definition": "x"}, {"name": "Merchant Number", "definition": "x" * 2001}])
def test_a_term_of_the_wrong_kind_is_not_kept(settings, ai, term):
    ai([{**GOOD, "term": term}])
    glossary_agent.draft(settings, D, ACTIVITY)
    assert glossary.overview(settings, D)["terms"] == []
