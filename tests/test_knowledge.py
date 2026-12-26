"""Knowledge notes (D221): plain text files, a person approves them, and only approved notes reach the AI."""

from datetime import date
from types import SimpleNamespace

import pytest
import yaml

from prism.cli import main
from prism.core import assistant, knowledge, llm
from prism.core.config import Settings
from prism.core.knowledge import KnowledgeError

SOURCE = {"title": "Adyen settlement details report", "link": "https://docs.adyen.com/reporting", "read_on": "2026-12-26"}
ROW = {
    "title": "One row is one entry, not one payment", "area": "payments", "kind": "industry",
    "text": "Each line of the report is one journal entry. One payment can have many entries.",
    "applies_to": {"systems": ["adyen"], "objects": ["adyen_settlement_detail"], "columns": ["journal_type"]},
    "source": SOURCE,
}
ROW_ID = "payments/one_row_is_one_entry_not_one_payment"


def draft(settings, **over):
    return knowledge.save_draft(settings, {**ROW, **over}, who="Ravi")


def approved(settings, **over):
    return knowledge.approve(settings, draft(settings, **over)["id"], "Asha")


def ids(hits):
    return [h["id"] for h in hits]


# Writing and approving ---------------------------------------------------------------------------------------------

def test_a_new_note_is_a_draft_with_an_id_from_its_title(settings):
    seen = draft(settings)
    assert seen["id"] == ROW_ID and seen["note"] is None
    assert seen["draft"]["status"] == "draft" and seen["draft"]["written_by"] == "Ravi"
    assert seen["draft"]["text"] == ROW["text"] and seen["draft"]["source"] == SOURCE


def test_a_draft_is_not_found_when_only_approved_notes_are_asked(settings):
    """A2."""
    draft(settings)
    assert knowledge.search(settings, "entry") == []
    assert ids(knowledge.search(settings, "entry", drafts=True)) == [ROW_ID]


def test_approving_writes_who_and_when_and_a_day_to_check_again(settings):
    seen = approved(settings)
    note = seen["note"]
    assert seen["draft"] is None and note["status"] == "approved"
    assert (note["approved_by"], note["written_by"]) == ("Asha", "Ravi")
    assert note["approved_at"][:10] == date.today().isoformat()
    assert note["check_again_after"] > date.today().isoformat() and note["check_again"] is False
    hit = knowledge.search(settings, "what is one row of the report")[0]
    assert (hit["id"], hit["title"], hit["source"], hit["hash"]) == (ROW_ID, ROW["title"], SOURCE, note["hash"])
    assert "journal entry" in hit["excerpt"]


def test_a_change_to_an_approved_note_waits_as_a_draft(settings):
    """A6 and A7."""
    first = approved(settings)["note"]
    seen = knowledge.save_draft(settings, {**ROW, "text": "Each line is one entry. A payment can have several."}, ROW_ID, "Ravi")
    assert seen["note"]["text"] == ROW["text"] and seen["draft"]["text"].startswith("Each line is one entry")
    assert knowledge.search(settings, "journal")[0]["hash"] == first["hash"]
    row = next(n for n in knowledge.overview(settings)["notes"] if n["id"] == ROW_ID)
    assert row["status"] == "approved" and row["change_waiting"] is True
    after = knowledge.approve(settings, ROW_ID, "Asha")["note"]
    assert after["text"].startswith("Each line is one entry") and after["hash"] != first["hash"]
    assert knowledge.search(settings, "journal") == [] and ids(knowledge.search(settings, "several")) == [ROW_ID]


def test_the_id_stays_when_the_title_changes(settings):
    approved(settings)
    knowledge.save_draft(settings, {**ROW, "title": "A row is an entry"}, ROW_ID, "Ravi")
    assert knowledge.approve(settings, ROW_ID, "Asha")["note"]["title"] == "A row is an entry"
    assert [n["id"] for n in knowledge.overview(settings)["notes"]] == [ROW_ID]


def test_a_second_note_with_the_same_title_is_refused(settings):
    draft(settings)
    with pytest.raises(KnowledgeError, match="has this title already"):
        draft(settings)


def test_a_draft_can_be_discarded_and_the_approved_note_stays(settings):
    approved(settings)
    knowledge.save_draft(settings, {**ROW, "text": "Wrong."}, ROW_ID, "Ravi")
    seen = knowledge.discard(settings, ROW_ID)
    assert seen["draft"] is None and seen["note"]["text"] == ROW["text"]
    with pytest.raises(KnowledgeError, match="no draft"):
        knowledge.discard(settings, ROW_ID)


def test_approval_needs_a_person_and_a_source(settings):
    """A9 and A13."""
    draft(settings, source={"title": "", "link": None, "read_on": None})
    with pytest.raises(KnowledgeError, match="Sign in before you approve a note"):
        knowledge.approve(settings, ROW_ID, None)
    with pytest.raises(KnowledgeError, match="Write where this comes from before you approve it"):
        knowledge.approve(settings, ROW_ID, "Asha")


@pytest.mark.parametrize("change, message", [
    ({"title": " "}, "Write a title"),
    ({"text": ""}, "Write the note"),
    ({"text": "x" * 4001}, "4,000 letters"),
    ({"kind": "rumour"}, "kind of a note is one of"),
    ({"area": "../secrets"}, "area"),
    ({"terms": ["Merchant Number"]}, "term id looks like"),
    ({"source": {**SOURCE, "link": "ftp://files"}}, "link starts with https://"),
    ({"source": {**SOURCE, "read_on": "yesterday"}}, "date"),
])
def test_a_note_that_is_not_complete_is_refused(settings, change, message):
    with pytest.raises(KnowledgeError, match=message):
        draft(settings, **change)
    assert knowledge.overview(settings)["notes"] == []


def test_a_retired_note_is_kept_and_not_found(settings):
    """A8."""
    approved(settings)
    with pytest.raises(KnowledgeError, match="Write why"):
        knowledge.retire(settings, ROW_ID, " ", "Asha")
    note = knowledge.retire(settings, ROW_ID, "The report changed.", "Asha")["note"]
    assert (note["status"], note["retire_reason"], note["retired_by"]) == ("retired", "The report changed.", "Asha")
    assert knowledge.search(settings, "entry", drafts=True) == []
    assert knowledge.overview(settings)["counts"] == {"approved": 0, "draft": 0, "retired": 1}
    # It comes back as a draft, and a person approves it again
    knowledge.save_draft(settings, ROW, ROW_ID, "Ravi")
    assert knowledge.approve(settings, ROW_ID, "Asha")["note"]["status"] == "approved"


def test_only_an_approved_note_can_be_retired(settings):
    draft(settings)
    with pytest.raises(KnowledgeError, match="not approved"):
        knowledge.retire(settings, ROW_ID, "Wrong.", "Asha")


# The files ---------------------------------------------------------------------------------------------------------

def test_a_note_is_a_text_file_a_person_can_read(settings):
    approved(settings, terms=["finance_accounting/journal_entry"])
    path = settings.warehouse / "_prism" / "knowledge" / "notes" / "payments" / "one_row_is_one_entry_not_one_payment.md"
    head, text = path.read_text(encoding="utf-8").split("\n---\n", 1)
    meta = yaml.safe_load(head.removeprefix("---\n"))
    assert text.strip() == ROW["text"] and "\r" not in path.read_bytes().decode()
    assert meta["id"] == ROW_ID and meta["status"] == "approved" and meta["approved_by"] == "Asha"
    assert meta["applies_to"]["systems"] == ["adyen"] and meta["terms"] == ["finance_accounting/journal_entry"]
    assert meta["source"]["link"] == SOURCE["link"]


def test_approved_notes_go_to_the_folder_in_config(tmp_path, settings):
    """A10."""
    kept = Settings(root=settings.root, landing=settings.landing, warehouse=settings.warehouse, specs=settings.specs,
                    knowledge={"folder": str(tmp_path / "company-notes")})
    approved(kept)
    assert (tmp_path / "company-notes" / "payments" / "one_row_is_one_entry_not_one_payment.md").is_file()
    assert not list((settings.warehouse / "_prism" / "knowledge").rglob("*.md"))
    seen = knowledge.overview(kept)["folder"]
    assert seen == {"path": str(tmp_path / "company-notes"), "kept": True}
    assert knowledge.overview(settings)["folder"]["kept"] is False


def test_a_file_that_cannot_be_read_is_shown_and_skipped(settings):
    approved(settings)
    bad = settings.warehouse / "_prism" / "knowledge" / "notes" / "payments" / "broken.md"
    bad.write_text("no block at the top", encoding="utf-8")
    seen = knowledge.overview(settings)
    assert [n["id"] for n in seen["notes"]] == [ROW_ID]
    assert seen["unreadable"] == ["payments/broken.md"]
    assert ids(knowledge.search(settings, "entry")) == [ROW_ID]


def test_a_note_past_its_day_is_marked_check_again(settings):
    approved(settings)
    row = knowledge.overview(settings, today=date(2030, 1, 1))["notes"][0]
    assert row["check_again"] is True
    assert ids(knowledge.search(settings, "entry")) == [ROW_ID]  # it is still used until a person looks


# Search ------------------------------------------------------------------------------------------------------------

def test_notes_about_the_system_or_column_come_first(settings):
    """A12."""
    approved(settings)
    approved(settings, title="Entries of other reports", text="An entry in the payment accounting report is one entry too.",
             applies_to={"systems": ["other_gateway"], "objects": [], "columns": []})
    assert ids(knowledge.search(settings, systems=["adyen"])) == [ROW_ID]
    assert ids(knowledge.search(settings, "entry", systems=["adyen"]))[0] == ROW_ID
    assert ids(knowledge.search(settings, columns=["Journal_Type"])) == [ROW_ID]
    assert knowledge.search(settings) == [] and knowledge.search(settings, "the and of") == []


def test_search_gives_the_best_notes_first_and_not_too_many(settings):
    for n in range(8):
        approved(settings, title=f"Fee row {n}", text="A fee row is a debit." + (" Fee fee." if n == 3 else ""))
    hits = knowledge.search(settings, "fee", limit=5)
    assert len(hits) == 5 and hits[0]["title"] == "Fee row 3"


# Starter notes -----------------------------------------------------------------------------------------------------

def test_the_starter_notes_for_payments_arrive_as_drafts(settings):
    """A1."""
    before = knowledge.overview(settings)["starter"]
    assert before == [{"area": "payments", "title": "Payments", "notes": 10, "added": 0}]
    seen = knowledge.add_starter(settings, "payments", "Ravi")
    assert seen["counts"] == {"approved": 0, "draft": 10, "retired": 0}
    assert seen["starter"][0]["added"] == 10
    assert ROW_ID in [n["id"] for n in seen["notes"]]
    for row in seen["notes"]:
        note = knowledge.view(settings, row["id"])["draft"]
        assert note["written_by"] == "PRISM starter notes" and note["source"]["link"].startswith("https://docs.adyen.com/")
        assert note["applies_to"]["systems"] == ["adyen"] and 40 < len(note["text"]) <= 900
    assert knowledge.search(settings, "entry") == []
    # Adding them again changes nothing, and a note a person already works on is left alone
    knowledge.save_draft(settings, {**ROW, "text": "My own words."}, ROW_ID, "Asha")
    again = knowledge.add_starter(settings, "payments", "Ravi")
    assert again["counts"]["draft"] == 10 and knowledge.view(settings, ROW_ID)["draft"]["text"] == "My own words."
    with pytest.raises(KnowledgeError, match="no starter notes"):
        knowledge.add_starter(settings, "gardening", "Ravi")


# Ask PRISM and the command line -------------------------------------------------------------------------------------

def _text(t):
    return SimpleNamespace(type="text", text=t)


def _tool(name, **args):
    return SimpleNamespace(type="tool_use", id="t1", name=name, input=args)


def _reply(*blocks):
    return SimpleNamespace(content=list(blocks), stop_reason="tool_use" if blocks[0].type == "tool_use" else "end_turn")


def _ask(settings, monkeypatch, *tools):
    calls, replies = [], [*[_reply(t) for t in tools], _reply(_text("Done."))]

    def converse(_llm, system, messages, tools, max_tokens=16000):
        calls.append({"system": system, "messages": [dict(m) for m in messages]})
        return replies.pop(0)

    monkeypatch.setattr(llm, "status", lambda s: {**s.public(), "available": True, "reason": None})
    monkeypatch.setattr(llm, "converse", converse)
    out = assistant.chat(settings, [{"role": "user", "content": "What is one row of the settlement report?"}], None)
    return out, [c["messages"][-1]["content"][0] for c in calls[1:]], calls[0]["system"][0]["text"]


def test_ask_prism_gets_only_approved_notes(settings, monkeypatch):
    """A5."""
    draft(settings)
    out, results, prompt = _ask(settings, monkeypatch, _tool("search_knowledge", query="one row settlement report"))
    assert "no approved note" in results[0]["content"] and out["steps"][0]["label"] == "Searched the knowledge notes"
    assert "search_knowledge" in prompt and "no approved note" in prompt
    note = knowledge.approve(settings, ROW_ID, "Asha")["note"]
    _, results, _ = _ask(settings, monkeypatch, _tool("search_knowledge", query="one row settlement report", system="adyen"),
                         _tool("read_note", id=ROW_ID))
    for part in (ROW_ID, ROW["title"], SOURCE["link"], note["hash"]):
        assert part in results[0]["content"], part
    assert ROW["text"] in results[1]["content"] and "Asha" in results[1]["content"]


def test_ask_prism_cannot_read_a_draft(settings, monkeypatch):
    draft(settings)
    _, results, _ = _ask(settings, monkeypatch, _tool("read_note", id=ROW_ID))
    assert results[0]["is_error"] is True and "no approved note" in results[0]["content"]


def test_the_command_line_searches_the_notes(settings, monkeypatch, capsys):
    """A11."""
    monkeypatch.setattr("prism.cli.load_settings", lambda *a, **k: settings)
    approved(settings)
    draft(settings, title="Fee rows", text="A fee row is a debit.")
    assert main(["knowledge", "search", "entry"]) == 0
    out = capsys.readouterr().out
    assert ROW_ID in out and ROW["title"] in out and SOURCE["link"] in out
    assert main(["knowledge", "search", "nothing like this"]) == 1 and "No approved note" in capsys.readouterr().out
    assert main(["knowledge", "list"]) == 0
    out = capsys.readouterr().out
    assert f"approved  {ROW_ID}" in out and "draft     payments/fee_rows" in out
