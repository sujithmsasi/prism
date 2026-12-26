"""Knowledge notes (D221): plain text files, a person approves them, and only approved notes reach the AI."""

from datetime import UTC, date, datetime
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


def today():
    return datetime.now(UTC).date().isoformat()


def notes_file(settings, name):
    path = settings.warehouse / "_prism" / "knowledge" / "notes" / "payments" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    return path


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
    assert ids(knowledge.search(settings, "entry", every_state=True)) == [ROW_ID]


@pytest.mark.parametrize("status", ["status: draft\n", ""])
def test_a_file_put_in_the_notes_folder_without_approval_is_never_used(settings, monkeypatch, status):
    """A2. A file that somebody copied into the folder by hand."""
    notes_file(settings, "copied_in.md").write_text(
        f"---\ntitle: Copied in\n{status}source:\n  title: Nobody\n---\nEach entry is a payment.\n", encoding="utf-8")
    assert knowledge.search(settings, "entry") == []
    assert knowledge.search(settings, "entry", every_state=True) == []
    seen = knowledge.overview(settings)
    assert seen["notes"] == [] and seen["unreadable"] == ["payments/copied_in.md"]
    with pytest.raises(knowledge.NoNote):
        knowledge.view(settings, "payments/copied_in")
    _, results, _ = _ask(settings, monkeypatch, _tool("search_knowledge", query="entry"),
                         _tool("read_note", id="payments/copied_in"))
    assert "no approved note" in results[0]["content"] and results[1]["is_error"] is True


def test_approving_writes_who_and_when_and_a_day_to_check_again(settings):
    seen = approved(settings)
    note = seen["note"]
    assert seen["draft"] is None and note["status"] == "approved"
    assert (note["approved_by"], note["written_by"]) == ("Asha", "Ravi")
    assert note["approved_at"][:10] == today()
    assert note["check_again_after"] > today() and note["check_again"] is False
    hit = knowledge.search(settings, "what is one row of the report")[0]
    assert (hit["id"], hit["title"], hit["source"], hit["hash"]) == (ROW_ID, ROW["title"], SOURCE, note["hash"])
    assert "journal entry" in hit["excerpt"]


def test_a_change_to_an_approved_note_waits_as_a_draft(settings):
    """A6 and A7."""
    first = approved(settings)["note"]
    seen = knowledge.save_draft(settings, {**ROW, "text": "Each line is one entry. A payment can have several."}, ROW_ID, "Ravi")
    assert seen["note"]["text"] == ROW["text"] and seen["draft"]["text"].startswith("Each line is one entry")
    assert knowledge.search(settings, "many")[0]["hash"] == first["hash"]
    row = next(n for n in knowledge.overview(settings)["notes"] if n["id"] == ROW_ID)
    assert row["status"] == "approved" and row["change_waiting"] is True
    after = knowledge.approve(settings, ROW_ID, "Asha")["note"]
    assert after["text"].startswith("Each line is one entry") and after["hash"] != first["hash"]
    assert knowledge.search(settings, "many") == [] and ids(knowledge.search(settings, "several")) == [ROW_ID]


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
    assert knowledge.search(settings, "entry") == []
    assert [h["status"] for h in knowledge.search(settings, "entry", every_state=True)] == ["retired"]  # the page alone
    with pytest.raises(KnowledgeError, match="retired already"):
        knowledge.retire(settings, ROW_ID, "Again.", "Asha")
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


@pytest.mark.parametrize("fields", [
    "title: Bad day\nstatus: approved\nsource:\n  read_on: 2026-13-45",       # not a day
    "title: [not closed\nstatus: approved",                                    # not YAML
    "- a list\n- not fields",
])
def test_a_wrong_file_does_not_stop_the_page_or_the_search(settings, fields):
    approved(settings)
    notes_file(settings, "wrong.md").write_text(f"---\n{fields}\n---\nAn entry.\n", encoding="utf-8")
    notes_file(settings, "bytes.md").write_bytes(b"---\ntitle: caf\xe9\nstatus: approved\n---\nAn entry.\n")
    assert knowledge.overview(settings)["unreadable"] == ["payments/bytes.md", "payments/wrong.md"]
    assert ids(knowledge.search(settings, "entry")) == [ROW_ID]


def test_a_file_written_by_hand_is_read_with_care(settings):
    """One name in place of a list, a day as the source, and a link that is not https."""
    notes_file(settings, "by_hand.md").write_text(
        "---\ntitle: By hand\nstatus: approved\napplies_to:\n  systems: Adyen\n  objects: 5\n  columns: {a: 1}\n"
        "terms: shared/payout\nsource:\n  title: 2026-12-26\n  link: 'javascript:alert(1)'\n---\nA payout.\n",
        encoding="utf-8")
    note = knowledge.view(settings, "payments/by_hand")["note"]
    assert note["applies_to"] == {"systems": ["adyen"], "objects": ["5"], "columns": []}
    assert note["terms"] == ["shared/payout"]
    assert note["source"] == {"title": "2026-12-26", "link": None, "read_on": None}
    assert ids(knowledge.search(settings, systems=["adyen"])) == ["payments/by_hand"]


def test_a_folder_from_a_variable_that_is_not_set_is_refused(tmp_path, settings, monkeypatch):
    import dataclasses
    monkeypatch.delenv("PRISM_NOTES_FOLDER", raising=False)
    there = dataclasses.replace(settings, knowledge={"folder": "${PRISM_NOTES_FOLDER}"})
    with pytest.raises(KnowledgeError, match="a variable that is not set"):
        knowledge.overview(there)
    monkeypatch.setenv("PRISM_NOTES_FOLDER", str(tmp_path / "kept"))
    assert knowledge.overview(there)["folder"] == {"path": str(tmp_path / "kept"), "kept": True}


def test_a_draft_that_changed_after_it_was_read_is_not_approved(settings):
    read = draft(settings)["draft"]["hash"]
    knowledge.save_draft(settings, {**ROW, "text": "Each line is one payment."}, ROW_ID, "Ravi")
    with pytest.raises(KnowledgeError, match="changed after you opened it"):
        knowledge.approve(settings, ROW_ID, "Asha", seen=read)
    assert knowledge.view(settings, ROW_ID)["note"] is None
    now = knowledge.view(settings, ROW_ID)["draft"]["hash"]
    assert knowledge.approve(settings, ROW_ID, "Asha", seen=now)["note"]["status"] == "approved"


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


def test_a_note_about_the_object_comes_before_a_note_with_more_of_the_words(settings):
    """A12."""
    approved(settings, text="Read the type of each line.")
    approved(settings, title="Payout entry of a payout batch", text="A payout entry closes the payout batch. Entry, payout, batch.",
             applies_to={"systems": [], "objects": [], "columns": []})
    hits = ids(knowledge.search(settings, "payout entry batch", objects=["adyen_settlement_detail"]))
    assert hits == [ROW_ID, "payments/payout_entry_of_a_payout_batch"]
    assert ids(knowledge.search(settings, "payout entry batch"))[0] == "payments/payout_entry_of_a_payout_batch"


def test_a_word_fits_a_whole_word_or_one_part_of_a_name(settings):
    approved(settings, title="Fees are debits", text="A fee row is a debit. The feed has many rows.",
             applies_to={"systems": [], "objects": [], "columns": ["journal_type"]})
    found = lambda text: bool(knowledge.search(settings, text))  # noqa: E731
    assert found("fee") and found("fees") and found("debit") and found("journal") and found("journal_type")
    assert not found("deb") and not found("jour") and not found("feeding")


def test_search_gives_the_best_notes_first_and_not_too_many(settings):
    for n in range(8):
        approved(settings, title=f"Fee row {n}", text="A fee row is a debit." + (" Fee fee." if n == 3 else ""))
    hits = knowledge.search(settings, "fee", limit=5)
    assert len(hits) == 5 and hits[0]["title"] == "Fee row 3"
    assert len(knowledge.search(settings, "fee", limit=500)) == 8 and knowledge.MAX_HITS == 50


# Starter notes -----------------------------------------------------------------------------------------------------

def test_the_starter_notes_for_payments_arrive_as_drafts(settings):
    """A1."""
    before = knowledge.overview(settings)["starter"]
    assert before == [{"area": "payments", "title": "Payments", "notes": 10, "added": 0}]
    seen = knowledge.add_starter(settings, "payments")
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
    again = knowledge.add_starter(settings, "payments")
    assert again["counts"]["draft"] == 10 and knowledge.view(settings, ROW_ID)["draft"]["text"] == "My own words."
    with pytest.raises(KnowledgeError, match="no starter notes"):
        knowledge.add_starter(settings, "gardening")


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
