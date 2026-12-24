"""Requests: a model a person fixed on the Models page goes on without a new agent build (D206)."""

import json

import pytest

from prism.core import change_requests as cr
from prism.core import llm, modelling, request_delivery
from tests.request_helpers import decide_build_flags

D = "finance_accounting"
MODEL = "card_transaction"


@pytest.fixture(autouse=True)
def no_llm(monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})


def _to_build(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts; one row per transaction; ready by "
                                         "06:00 UTC.", "originator", model=MODEL)
    cr.submit_intent(settings, D, req["id"], "originator")
    req = cr.accept(settings, D, req["id"], "owner")
    for f in req["flags"]:
        req = cr.resolve_flag(settings, D, req["id"], f["id"], "ok", "owner")
    cr.accept(settings, D, req["id"], "owner")
    return cr.accept(settings, D, req["id"], "owner")


def _text(settings):
    return modelling.dump_model(modelling.load_model(settings, D, MODEL)[0])


def _edit(settings, column="settled_flag"):
    """What a person does on the Models page: change the SQL and save."""
    data = modelling.load_model(settings, D, MODEL)[0].model_dump(exclude_none=True)
    data["build"]["sql"] = data["build"]["sql"].replace("SELECT", f"SELECT TRUE AS {column},", 1)
    modelling.save_model_from_client(settings, D, data)
    return _text(settings)


def _point(settings, req_id, fid, text, **more):
    """An open point the agent raised in its review of the build."""
    req = cr._load(settings, D, req_id)
    req["flags"].append({"id": fid, "stage": "build", "kind": "review_finding", "severity": "medium", "text": text,
                         "suggestion": "Change it.", "resolved_by": None, "resolution": None, "resolved_time": None,
                         **more})
    req["build_review"]["findings"].append({"severity": "medium", "text": text, "by": "agent"})
    cr._save(settings, req)


def _ai(monkeypatch, reply):
    seen = []
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})

    def answer(_l, system, messages, **_k):
        seen.append((system, messages[-1]["content"]))
        return reply if isinstance(reply, str) else json.dumps(reply)
    monkeypatch.setattr(llm, "complete", answer)
    return seen


def _flag(req, fid):
    return next(f for f in req["flags"] if f["id"] == fid)


def _no_build(monkeypatch):
    monkeypatch.setattr(request_delivery, "build_model", lambda *_a, **_k: pytest.fail("an agent build ran"))


def test_a_saved_model_goes_into_the_request_and_on_to_verify_with_no_agent_build(settings, monkeypatch):
    req = _to_build(settings)
    assert req["saved_model"] == {"changed": False, "edited": False}
    mine = _edit(settings)
    assert cr.get_request(settings, D, req["id"])["saved_model"] == {"changed": True, "edited": True}
    _no_build(monkeypatch)
    req = cr.use_saved_model(settings, D, req["id"], "owner")
    assert req["stage"] == "build" and req["saved_model"] == {"changed": False, "edited": True}
    assert "settled_flag" in req["build"]["report"]["columns"]["added"]
    assert "No agent build ran" in req["messages"][-1]["text"]
    assert req["files"]["build"][-1]["author"] == "owner"  # the edit is a person's version, so owner cannot approve it
    decide_build_flags(settings, D, req["id"], "owner")
    req = cr.accept(settings, D, req["id"], "owner")
    assert req["stage"] == "verify" and "settled_flag" in req["verify"]["columns"]
    assert _text(settings) == mine


def test_at_verify_the_checks_run_again_on_the_saved_model(settings, monkeypatch):
    req = _to_build(settings)
    decide_build_flags(settings, D, req["id"], "owner")
    req = cr.accept(settings, D, req["id"], "owner")
    assert req["saved_model"] == {"changed": False, "edited": False}
    _edit(settings)
    assert cr.get_request(settings, D, req["id"])["saved_model"]["changed"] is True
    _no_build(monkeypatch)
    req = cr.use_saved_model(settings, D, req["id"], "owner")
    assert req["stage"] == "verify" and "settled_flag" in req["verify"]["columns"]
    assert req["saved_model"] == {"changed": False, "edited": True}


def test_at_any_other_stage_it_is_refused(settings):
    req = cr.create_request(settings, D, "Refunds show as negative amounts.", "originator", model=MODEL)
    with pytest.raises(cr.RequestError, match="Build or Verify"):
        cr.use_saved_model(settings, D, req["id"], "originator")


def test_refresh_closes_the_point_the_edit_fixed_and_keeps_the_other(settings, monkeypatch):
    req = _to_build(settings)
    _point(settings, req["id"], "F90", "The output has no `settled_flag`.")
    _point(settings, req["id"], "F91", "`merchant_id` has no check.")
    _edit(settings)
    seen = _ai(monkeypatch, {"findings": [{"severity": "high", "text": "`settled_flag` is always true.",
                                           "suggestion": "Work it out."}], "summary": "s",
                             "points": [{"id": "F90", "fixed": True, "why": "The SQL gives `settled_flag` now."},
                                        {"id": "F91", "fixed": False, "why": "Still no check."}]})
    req = cr.refresh_report(settings, D, req["id"], "owner")
    fixed, still = _flag(req, "F90"), _flag(req, "F91")
    assert fixed["closed"] and fixed["resolved_by"] == "PRISM" and "The SQL gives" in fixed["resolution"]
    assert not still["resolved_by"]
    assert "Open points" in seen[0][1] and "F91" in seen[0][1]
    new = [f for f in req["flags"] if f["text"] == "`settled_flag` is always true."]
    assert len(new) == 1 and not new[0]["resolved_by"]  # the edit itself is looked at once, too
    assert len({f["id"] for f in req["flags"]}) == len(req["flags"])
    assert "1 point is fixed" in req["messages"][-1]["text"]
    cr.refresh_report(settings, D, req["id"], "owner")
    assert len(seen) == 1  # nothing changed since: no second AI call


def test_a_point_no_changed_line_is_about_stays_open(settings, monkeypatch):
    req = _to_build(settings)
    _point(settings, req["id"], "F91", "`merchant_id` has no check.")
    _edit(settings)
    _ai(monkeypatch, {"findings": [], "points": [{"id": "F91", "fixed": True, "why": "Looks fine."}]})
    req = cr.refresh_report(settings, D, req["id"], "owner")
    assert not _flag(req, "F91")["resolved_by"]


@pytest.mark.parametrize("answer", [None, "not json"])
def test_with_no_ai_answer_every_agent_point_stays_open_and_refresh_asks_again_later(settings, monkeypatch, answer):
    req = _to_build(settings)
    _point(settings, req["id"], "F90", "The output has no `settled_flag`.")
    _edit(settings)
    if answer:
        _ai(monkeypatch, answer)
    req = cr.refresh_report(settings, D, req["id"], "owner")
    assert not _flag(req, "F90")["resolved_by"]
    assert "could not look at the open points" in req["messages"][-1]["text"]
    _ai(monkeypatch, {"findings": [], "points": [{"id": "F90", "fixed": True, "why": "`settled_flag` is there."}]})
    assert _flag(cr.refresh_report(settings, D, req["id"], "owner"), "F90")["closed"]


def test_a_rule_point_closes_when_its_check_is_gone_and_opens_again_when_it_is_back(settings):
    req = _to_build(settings)
    rule = next(f for f in req["flags"] if f["stage"] == "build" and f.get("rule"))
    data = modelling.load_model(settings, D, MODEL)[0].model_dump(exclude_none=True)
    without = json.loads(json.dumps(data, default=str))
    without["tests"]["business"] = [r for r in without["tests"]["business"] if r["name"] != rule["rule"]]
    modelling.save_model_from_client(settings, D, without)
    req = cr.refresh_report(settings, D, req["id"], "owner")
    assert _flag(req, rule["id"])["closed"]
    modelling.save_model_from_client(settings, D, data)
    req = cr.refresh_report(settings, D, req["id"], "owner")
    assert not _flag(req, rule["id"])["resolved_by"] and not _flag(req, rule["id"]).get("closed")


def test_a_queued_change_the_edit_already_made_leaves_the_queue(settings, monkeypatch):
    req = _to_build(settings)
    _point(settings, req["id"], "F90", "The output has no `settled_flag`.")
    req = cr.use_suggestion(settings, D, req["id"], "F90", "owner")
    assert req["queued_build"] is True and "queued on F90" in req["accept_block"]
    _edit(settings)
    _ai(monkeypatch, {"findings": [], "points": [{"id": "F90", "fixed": True, "why": "`settled_flag` is there."}]})
    req = cr.refresh_report(settings, D, req["id"], "owner")
    assert _flag(req, "F90")["closed"] and not _flag(req, "F90").get("change")
    assert req["queued_build"] is False and "queued" not in (req["accept_block"] or "")


def test_what_a_person_decided_is_not_touched(settings, monkeypatch):
    req = _to_build(settings)
    _point(settings, req["id"], "F90", "The output has no `settled_flag`.")
    cr.resolve_flag(settings, D, req["id"], "F90", "Not needed", "owner")
    _edit(settings)
    seen = _ai(monkeypatch, {"findings": [], "points": [{"id": "F90", "fixed": True, "why": "`settled_flag`"}]})
    req = cr.refresh_report(settings, D, req["id"], "owner")
    assert _flag(req, "F90")["resolution"] == "Not needed" and not _flag(req, "F90").get("closed")
    assert "Open points" not in seen[0][1]


def test_a_closed_point_can_be_opened_again_and_the_reviewer_sees_it(settings, monkeypatch):
    req = _to_build(settings)
    _point(settings, req["id"], "F90", "The output has no `settled_flag`.")
    _edit(settings)
    _ai(monkeypatch, {"findings": [], "points": [{"id": "F90", "fixed": True, "why": "`settled_flag` is there."}]})
    cr.refresh_report(settings, D, req["id"], "owner")
    req = cr.reopen_flag(settings, D, req["id"], "F90", "owner")
    assert not _flag(req, "F90")["resolved_by"] and not _flag(req, "F90").get("closed")
    raw = cr._load(settings, D, req["id"])
    _flag(raw, "F90").update(closed=True, resolved_by="PRISM", resolution="Fixed in your saved model.")
    cr._save(settings, raw)
    decide_build_flags(settings, D, req["id"], "owner")
    req = cr.accept(settings, D, req["id"], "owner")
    for line in req["verify"]["results"]:
        if line["status"] != "passed":
            req = cr.confirm_check(settings, D, req["id"], line["id"], "passed", "looked at it", "owner")
    req = cr.accept(settings, D, req["id"], "owner")
    said = [f["text"] for f in req["review"]["findings"] if "PRISM closed" in f["text"]]
    assert len(said) == 1 and "settled_flag" in said[0]


def _agent(settings, monkeypatch, columns):
    """build_model stand-in: each call saves a model with the next column, as the agent's build does."""
    calls = []

    def fake(_s, _l, _r, note=None, checks=None):
        calls.append(note)
        column = columns[min(len(calls), len(columns)) - 1]
        data = modelling.load_model(settings, D, MODEL)[0].model_dump(exclude_none=True)
        if column:
            data["build"]["sql"] = f"SELECT *, 1 AS {column} FROM ({data['build']['sql'].replace('TRUE AS settled_flag,', '')})"
        modelling.save_model(settings, D, data)
        return {"ok": True, "model": MODEL, "drafter": "ai", "notice": None, "time": "t", "error": None,
                "changes": [{"change": "x", "done": "no" if len(calls) < len(columns) else "yes"}], "yaml": _text(settings)}
    monkeypatch.setattr(request_delivery, "build_model", fake)
    return calls


@pytest.mark.parametrize("columns", [["one"], ["one", "two"]])
def test_an_agent_build_keeps_the_model_it_replaces(settings, monkeypatch, columns):
    req = _to_build(settings)
    mine = _edit(settings)
    calls = _agent(settings, monkeypatch, columns)
    req = cr.send_back(settings, D, req["id"], "Add x", "owner")
    assert len(calls) == len(columns) and "settled_flag" not in _text(settings)
    kept = modelling.model_detail(settings, D, MODEL)["earlier"]
    assert modelling.dump_model(modelling.ModelSpec.model_validate(kept)) == mine  # not the first of two tries
    assert req["build"]["kept_earlier"] is True and req["saved_model"] == {"changed": False, "edited": False}
    assert "Bring it back" in req["messages"][-1]["text"]


def test_a_build_that_leaves_the_sql_alone_does_not_replace_an_older_copy(settings, monkeypatch):
    req = _to_build(settings)
    _edit(settings)
    _agent(settings, monkeypatch, [None])
    req = cr.send_back(settings, D, req["id"], "Add x", "owner")
    assert modelling.model_detail(settings, D, MODEL)["earlier"] is None and not req["build"].get("kept_earlier")
    assert req["saved_model"] == {"changed": False, "edited": True}  # still a person's SQL: ask again next time


def test_when_the_ai_answer_was_not_used_the_page_says_nothing_was_changed(settings, monkeypatch):
    req = _to_build(settings)
    mine = _edit(settings)
    sql = modelling.load_model(settings, D, MODEL)[0].build.sql
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})

    def cut(*_a, **_k):
        raise llm.LLMUnavailable("The AI's answer for Build the model was longer than the 8,000 tokens allowed, so it "
                                 "was cut and not used.")
    monkeypatch.setattr(llm, "complete", cut)
    req = cr.send_back(settings, D, req["id"], "Add a column x", "owner")
    assert modelling.load_model(settings, D, MODEL)[0].build.sql == sql and "settled_flag" in mine
    assert req["build"]["sql_kept"] is True and "longer than the 8,000 tokens" in req["build"]["ai_down"]
    how = req["build"]["changes"][0]["how"]
    assert "was not changed" in how and "not working" not in how
    said = req["messages"][-1]["text"]
    assert "did not change the SQL" in said and "I changed model" not in said
    assert req["saved_model"] == {"changed": False, "edited": True}
    _edit(settings, "second_flag")
    req = cr.refresh_report(settings, D, req["id"], "owner")
    assert not req["build"].get("ai_down") and not req["build"].get("sql_kept")  # that was about the last agent build


def test_only_the_named_engineer_refreshes(settings, monkeypatch):
    req = _to_build(settings)
    raw = cr._load(settings, D, req["id"])
    raw["assignees"] = {"engineer": {"user": "owner", "by": "steward", "time": "t"}}
    cr._save(settings, raw)
    with pytest.raises(cr.RequestError):
        cr.refresh_report(settings, D, req["id"], "someone else")
