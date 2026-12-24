"""Each change a person asks a build for is its own row, with its own result (D208): on the request page, in build.md
and in the note the agent gets, also for builds made before."""

from __future__ import annotations

import json

import pytest

from prism.core import asked_changes, change_requests as cr, llm, model_agent, modelling, request_delivery
from tests.test_request_one_review import _to_build
from tests.test_requests import _to_review_on_card_transaction

D = "finance_accounting"
MODEL = "card_transaction"
OLD = ("F24 (The model drops `time_zone` (both copies). So `created_at_utc` has no kept zone.): Keep each `time_zone`, "
       "because no value may be lost.. F25 (Checks `a_ok` and `b_ok` use `a`. They will fail to run.): remove these "
       "columns. F26 (A8 is still not met: `_utc` columns are blank.): Add a zone conversion..")
OLD_HOW = "The AI is not working, so this was not made. Simple rules cannot follow a note."


def test_an_old_line_with_every_point_is_read_as_one_point_each():
    f24, f25, f26 = asked_changes.split(OLD)
    assert f24 == {"id": "F24", "problem": "The model drops `time_zone` (both copies). So `created_at_utc` has no kept zone.",
                   "change": "Keep each `time_zone`, because no value may be lost."}
    assert f25["id"] == "F25" and f25["change"] == "remove these columns."
    assert f26["problem"] == "A8 is still not met: `_utc` columns are blank." and f26["change"] == "Add a zone conversion."


def test_own_words_verify_lines_and_failing_lines_are_told_apart():
    own, a3, a4 = asked_changes.split("Use the new names. A3: Change the model so that A3 holds: see A8: it is blank. "
                                      "A4: Mask `x`.. Failing lines: A3 (2 rows); A4 (1 row).")
    assert own == {"id": None, "problem": None, "change": "Use the new names."}
    assert a3["id"] == "A3" and a3["change"].endswith("see A8: it is blank.")
    assert a4 == {"id": "A4", "problem": None, "change": "Mask `x`."}


@pytest.mark.parametrize("text", ["Add a column x", "Look at A8: it is blank", "F24 is wrong (see F25)",
                                  "Failing lines: A3 is not right", "One.\n\nTwo (F2 (a) and b).",
                                  "Do F8 (the checks) first."])
def test_plain_words_stay_one_change_as_they_were_written(text):
    assert asked_changes.split(text) == [{"id": None, "problem": None, "change": text}]
    assert asked_changes.old_note(text) == text


@pytest.mark.parametrize("own,fix", [("Do F8 (the checks) first.", "Do the same as F8 (the id column): keep both names"),
                                     ("Please fix these. Failing lines: A3 and A4.", "Add a note. Failing lines: keep them"),
                                     ("No full stop here", "Do it")])
def test_words_that_name_another_point_do_not_take_over_a_point_of_an_old_build(own, fix):
    old = f"{own} F7 (The output (all of it) is wide.): {fix}. F8 (`m` has no check.): Add one.."
    assert [(p["id"], p["change"]) for p in asked_changes.split(old)] == [
        (None, own), ("F7", f"{fix}."), ("F8", "Add one.")]


def test_a_verify_line_after_words_with_no_full_stop_is_found_by_prisms_own_words():
    old = "A7: `x` can be blank A8: Change the model so that A8 holds: One row per key."
    assert [(p["id"], p["change"][:15]) for p in asked_changes.split(old)] == [("A7", "`x` can be blan"), ("A8", "Change the mode")]


def test_a_bracket_left_open_in_an_old_problem_does_not_swallow_the_next_point():
    assert [p["id"] for p in asked_changes.split("F1 (a ( b): Do it.. F2 (c): And this.")] == ["F1", "F2"]


def test_a_point_ends_with_one_full_stop_and_keeps_its_line_breaks():
    p = asked_changes.point("F2", "Zone (UTC) is\nlost.", "Use:\n- `a` -- first\n- `b`")
    assert p == {"id": "F2", "problem": "Zone (UTC) is lost.", "change": "Use:\n- `a` -- first\n- `b`."}
    assert asked_changes.note([asked_changes.own_words(" Hello "), p]).startswith("Hello\nF2 (Zone (UTC) is lost.): Use:\n- `a`")
    assert [asked_changes.point("F2", "p", t)["change"] for t in ("Do it.", "Do it..", "Do it", "Why?")] == \
        ["Do it.", "Do it.", "Do it.", "Why?"]


ASKED = [asked_changes.own_words("Be quick."), *asked_changes.split(OLD)]


def test_the_agents_answers_go_to_their_points_and_a_point_without_one_is_not_sure():
    said = [{"change": "F25: remove the columns", "done": "yes", "how": "Removed."},
            {"change": "Keep each `time_zone`, because no value may be lost", "done": "no", "how": "No room."},
            {"change": "Something else", "done": "yes", "how": "Extra."}]
    other, f24, f25, f26 = asked_changes.with_answers(ASKED, said)
    assert (f24["id"], f24["done"], f24["how"]) == ("F24", "no", "No room.")
    assert (f25["done"], f25["change"]) == ("yes", "remove these columns.")
    assert f26["done"] == "unknown" and "did not say" in f26["how"]
    assert other["how"] == "Extra." and other["id"] is None


def test_one_answer_can_name_two_points_and_own_words_without_an_answer_are_not_sure():
    said = [{"change": "F24, F25: both", "done": "yes", "how": "Done."}, {"change": "F26", "done": "yes", "how": "a"},
            {"change": "F26: the rest", "done": "no", "how": "b"}]
    own, f24, f25, f26 = asked_changes.with_answers(ASKED, said)
    assert own["change"] == "Be quick." and own["done"] == "unknown"
    assert f24["done"] == f25["done"] == "yes" and (f26["done"], f26["how"]) == ("no", "a b")


def test_every_point_keeps_its_answer_when_there_are_many():
    said = model_agent._changes({"changes": [{"change": f"F{n}", "done": "yes", "how": "ok"} for n in range(1, 41)]})
    asked = [asked_changes.point(f"F{n}", "p", "Do it") for n in range(1, 41)]
    assert all(r["done"] == "yes" for r in asked_changes.with_answers(asked, said))


def _queue_two(settings):
    req = _to_review_on_card_transaction(settings)
    a, b = [f for f in req["flags"] if f["stage"] == "review"][:2]
    cr.resolve_flag(settings, D, req["id"], a["id"], "Rename `x` to `y`.", "steward", change=True)
    cr.resolve_flag(settings, D, req["id"], b["id"], "Drop pan_token", "steward", change=True)
    return req, a, b


def test_without_an_ai_answer_every_queued_point_is_its_own_row(settings):
    req, a, b = _queue_two(settings)
    req = cr.send_back(settings, D, req["id"], f"Do {b['id']} (the names) first", "steward")
    own, one, two = req["build"]["changes"]
    assert own["change"] == f"Do {b['id']} (the names) first" and [one["id"], two["id"]] == [a["id"], b["id"]]
    assert one["change"] == "Rename `x` to `y`." and two["change"] == "Drop pan_token."
    assert one["problem"] == " ".join(a["text"].split()) and one["done"] == two["done"] == "no"
    note = [m for m in req["messages"] if m.get("kind") == "review_note"][-1]["text"]
    assert len(note.split("\n")) == 3 and ".." not in note
    md = req["current"]["build"]
    assert "| No. | Problem | Fix asked for | Result | What the agent says |" in md
    assert f"\n| {a['id']} | " in md and f"\n| {b['id']} | " in md
    assert "Showing the rule-based suggestion" not in req["build"]["notice"]


def test_an_old_build_and_its_file_read_like_a_new_one_and_stay_as_saved(settings):
    req, *_ = _queue_two(settings)
    req = cr.send_back(settings, D, req["id"], "", "steward")
    raw = cr._load(settings, D, req["id"])
    too_long = ("The AI's answer for Build the model was longer than the 8,000 tokens allowed, so it was cut and not "
                "used.")
    raw["build"].update(changes=[{"change": OLD, "done": "no", "how": OLD_HOW}], ai_down=too_long, notice="AI draft "
                        f"unavailable: {too_long} Without the AI agent the model's SQL is kept as it is and only the "
                        "request's tests are added.")
    for k in ("sql_kept", "ai_answered", "by_point"):
        raw["build"].pop(k)
    message = next(m for m in raw["messages"] if m.get("kind") == "review_note")
    message.pop("by_point")
    message["text"] = OLD
    cr._save(settings, raw)
    version = req["files"]["build"][-1]["version"]
    path = cr._dir(settings, D, req["id"]) / f"build.v{version}.md"
    old_file = ("# Build: x\n\n- Note: the model's SQL is kept as it is\n\n## Changes you asked for\n\n"
                "| Change | Result | What the agent says |\n|---|---|---|\n"
                f"| {OLD} | Not made | {OLD_HOW} |\n\n## What changed in the data\n- Rows: 1\n")
    path.write_text(old_file, encoding="utf-8")

    req = cr.get_request(settings, D, req["id"])
    assert [c["id"] for c in req["build"]["changes"]] == ["F24", "F25", "F26"]
    assert all("not working" not in c["how"] and "was not changed" in c["how"] for c in req["build"]["changes"])
    assert req["build"]["sql_kept"] is True and req["build"]["ai_answered"] is True
    assert next(m for m in req["messages"] if m.get("kind") == "review_note")["text"].count("\n") == 2
    for md in (req["current"]["build"], cr.file_version(settings, D, req["id"], "build", version)["content"]):
        assert "| F25 | Checks `a_ok` and `b_ok` use `a`. They will fail to run. | remove these columns. | Not made |" in md
        assert md.endswith("|\n\n## What changed in the data\n- Rows: 1\n") and ".." not in md
        assert asked_changes.old_file(md) == md
    assert path.read_text(encoding="utf-8") == old_file
    assert cr._load(settings, D, req["id"])["build"]["changes"][0]["change"] == OLD


def test_the_agent_gets_the_points_on_lines_and_is_asked_to_name_the_number(settings, monkeypatch):
    req, a, b = _queue_two(settings)
    spec = modelling.load_model(settings, D, MODEL)[0]
    prompts = []

    def reply(_l, system, messages, max_tokens=0):
        prompts.append(llm.text_of(messages[0]["content"]))
        return json.dumps({"requirements": ["r"], "sql": spec.build.sql, "key": list(spec.key), "description": "d",
                           "business_rules": [], "rationale": ["kept"],
                           "changes": [{"change": f"{a['id']}: renamed to `signed_amount`", "done": "already",
                                        "how": "It is there."}]})
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", reply)
    req = cr.send_back(settings, D, req["id"], "", "steward")
    asked = next(p for p in prompts if "Changes to make" in p)
    assert f"\n{b['id']} (" in asked and "start its \"change\" with that number" in asked
    done = {c["id"]: c for c in req["build"]["changes"]}
    # the old name in the asked fix is rightly gone from the SQL, so the answer stands
    assert (done[a["id"]]["done"], done[a["id"]]["change"]) == ("already", "Rename `x` to `y`.")
    assert done[b["id"]]["done"] == "unknown"


def test_a_second_try_without_an_answer_keeps_the_first_try_and_its_results(settings, monkeypatch):
    req = _to_build(settings)
    yaml_now = modelling.dump_model(modelling.load_model(settings, D, MODEL)[0])
    calls = []

    def fake(_s, _l, r, note=None, checks=None, **_k):
        calls.append(note)
        first = len(calls) == 1
        return {"ok": True, "model": MODEL, "drafter": "ai" if first else "rules", "notice": None, "time": "t",
                "error": None, "yaml": yaml_now, "sql_kept": not first,
                "changes": [{"change": "one", "done": "yes" if first else "no", "how": ""},
                            {"change": "two", "done": "no", "how": ""}]}
    monkeypatch.setattr(request_delivery, "build_model", fake)
    req = cr.send_back(settings, D, req["id"], "one and two", "owner")
    assert len(calls) == 2 and [c["done"] for c in req["build"]["changes"]] == ["yes", "no"]
    assert req["build"]["drafter"] == "ai" and not req["build"]["sql_kept"]
