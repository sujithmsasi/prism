"""Knowledge notes (D225): short notes on how the business and a source system work, that a person approves.

A note is one text file: a block of fields at the top, then the text. A person can read it without PRISM. Its id is
`<area>/<name>`, made from the first title, and it never changes. A note says how something works. The meaning of a term
stays in the glossary (D195), and a note names the term by its id.

A note is a draft, approved or retired:

- A draft is in `<warehouse>/_prism/knowledge/drafts`. Nobody but the Knowledge page reads it.
- An approved note is in the folder named in config, or `<warehouse>/_prism/knowledge/notes`. Only these reach the AI.
- A change to an approved note is a draft with the same id. The approved text stays in use until a person approves it.
- A retired note stays in the folder, so it can be read. Only the Knowledge page finds it.
- A file in the notes folder that does not say approved or retired is not a note. The page lists it as not readable.

The search reads the files each time. Notes that name the system, object or column asked about come first, then the
words count. A word fits a whole word of the note, or one part of a name: journal fits journal_type. There is no index
and no database.
"""

from __future__ import annotations

import calendar
import collections
import hashlib
import json
import os
import re
import threading
from datetime import UTC, date, datetime
from pathlib import Path
from typing import Any

import yaml

from prism.core import catalog, spec_io
from prism.core.config import Settings

KINDS = ("industry", "company", "learned", "technology")
STATES = ("draft", "approved", "retired")
LINKS = ("systems", "objects", "columns")  # what a note is about
MAX_TITLE = 120
MAX_TEXT = 4000
MAX_HITS = 50
CHECK_AGAIN_MONTHS = 6
STARTER = Path(__file__).parent / "knowledge_starter"
STARTER_AUTHOR = "PRISM starter notes"

_ID = re.compile(r"[a-z][a-z0-9_]*/[a-z0-9][a-z0-9_]*")
_AREA = re.compile(r"[a-z][a-z0-9_]*")
_TERM = re.compile(r"[a-z0-9_]+/[a-z0-9_]+")
_WORD = re.compile(r"[a-z0-9_]{2,}")
_STOP = {"the", "and", "for", "how", "what", "does", "can", "is", "to", "of", "in", "on", "a", "an", "do", "my",
         "with", "it", "this", "that", "be", "are", "or", "use", "why", "when", "which", "i", "me", "you", "we",
         "work", "works", "get", "about", "there", "should", "would", "could", "need", "want", "set", "up"}
_lock = threading.Lock()


class KnowledgeError(ValueError):
    """A change that PRISM does not accept. The message says what to do."""


class NoNote(KnowledgeError, catalog.NotFound):
    """There is no such note, or no such draft."""


# Words ------------------------------------------------------------------------------------------------------------

def words(query: str) -> list[str]:
    """The words of a question that say what it is about, in small letters."""
    return [w for w in _WORD.findall(query.lower()) if w not in _STOP]


def excerpt(body: str, terms: list[str], limit: int) -> str:
    """The first paragraph that has one of the words, cut at the end of a word."""
    prose = re.sub(r"```.*?(```|$)", " ", body, flags=re.S)
    paras = [x.strip() for x in re.split(r"\n\s*\n", prose) if x.strip()]
    para = next((x for x in paras if any(t in x.lower() for t in terms)), paras[0] if paras else "")
    para = " ".join(para.split())
    return para if len(para) <= limit else para[:limit].rsplit(" ", 1)[0] + " …"


def _stem(word: str) -> str:
    return word[:-1] if len(word) > 3 and word.endswith("s") else word


def _bag(text: str) -> collections.Counter[str]:
    """How often each word is in a text. A name such as journal_type counts as itself and as each of its parts."""
    bag: collections.Counter[str] = collections.Counter()
    for word in _WORD.findall(text.lower()):
        for part in {word, *word.split("_")}:
            if len(part) > 1:
                bag[_stem(part)] += 1
    return bag


def _name(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).lower()).strip("_")


# The files --------------------------------------------------------------------------------------------------------

def notes_folder(settings: Settings) -> Path:
    """Where approved and retired notes are kept."""
    folder = settings.knowledge.get("folder")
    if not folder:
        return settings.warehouse / "_prism" / "knowledge" / "notes"
    named = os.path.expandvars(str(folder))
    if "$" in named:
        raise KnowledgeError(f"The notes folder in config names a variable that is not set: {named}. "
                             "Set the variable, or write the folder itself")
    path = Path(named)
    return path if path.is_absolute() else settings.root / path


def _drafts_folder(settings: Settings) -> Path:
    return settings.warehouse / "_prism" / "knowledge" / "drafts"


def _file(folder: Path, note_id: str) -> Path:
    return folder / f"{note_id}.md"


def _parse(text: str) -> dict[str, Any] | None:
    """The fields and the text of one file, or nothing when it has no block of fields at the top."""
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text.replace("\r\n", "\n"), re.S)
    if not match:
        return None
    try:
        meta = spec_io.safe_load(match.group(1))
    except (yaml.YAMLError, ValueError):  # a date such as 2026-13-45 is a ValueError
        return None
    return {**meta, "text": match.group(2).strip()} if isinstance(meta, dict) else None


def _day(value: Any) -> str | None:
    return value.isoformat() if isinstance(value, date) else (str(value) if value else None)


def _list(value: Any) -> list[Any]:
    """A list as a person may have written it by hand: one name alone is a list of one."""
    if isinstance(value, (list, tuple)):
        return [v for v in value if isinstance(v, (str, int, float, date))]
    return [value] if isinstance(value, (str, int, float)) and not isinstance(value, bool) else []


def _clean(raw: dict[str, Any], note_id: str, today: date) -> dict[str, Any]:
    """One note as every caller gets it. A file that a person wrote by hand may miss fields."""
    about = raw.get("applies_to") if isinstance(raw.get("applies_to"), dict) else {}
    source = raw.get("source") if isinstance(raw.get("source"), dict) else {}
    link = str(source.get("link") or "").strip()
    note = {
        "id": note_id, "area": note_id.split("/")[0], "title": str(raw.get("title") or note_id),
        "kind": raw.get("kind") if raw.get("kind") in KINDS else "industry", "text": str(raw.get("text") or ""),
        "applies_to": {k: _names(_list(about.get(k))) for k in LINKS},
        "terms": [str(t) for t in _list(raw.get("terms"))],
        # a link that is not https is dropped: the page makes a link of it, and a file can be written by hand
        "source": {"title": _day(source.get("title")), "link": link if link.startswith("https://") else None,
                   "read_on": _day(source.get("read_on"))},
        "status": raw.get("status") if raw.get("status") in STATES else "draft",
        **{k: _day(raw.get(k)) for k in ("written_by", "written_at", "approved_by", "approved_at", "check_again_after",
                                         "retired_by", "retired_at", "retire_reason")},
    }
    note["hash"] = _hash(note)
    note["check_again"] = bool(note["status"] == "approved" and note["check_again_after"]
                               and note["check_again_after"] < today.isoformat())
    return note


def _hash(note: dict[str, Any]) -> str:
    """Changes when what the note says changes, and not when a person approves it again."""
    said = {k: note[k] for k in ("title", "text", "applies_to", "terms", "source")}
    return hashlib.sha256(json.dumps(said, sort_keys=True).encode()).hexdigest()[:12]


def _write(path: Path, note: dict[str, Any]) -> None:
    meta = {k: v for k, v in note.items() if k not in ("text", "hash", "check_again", "area") and v is not None}
    head = yaml.safe_dump(meta, sort_keys=False, allow_unicode=True, width=1000)
    path.parent.mkdir(parents=True, exist_ok=True)
    fresh = path.with_suffix(".tmp")
    fresh.write_text(f"---\n{head}---\n{note['text']}\n", encoding="utf-8", newline="\n")
    fresh.replace(path)


def _read(path: Path, note_id: str, today: date, kept: bool) -> dict[str, Any] | None:
    """One file as a note, or nothing when it cannot be one. A file that a person wrote by hand can be wrong in many
    ways, and one wrong file must not stop the page or the search.

    `kept` is the notes folder. A file there counts only when it says approved or retired. So a file that somebody
    copied in without approval is never in use."""
    try:
        raw = _parse(path.read_text(encoding="utf-8")) if _ID.fullmatch(note_id) else None
        note = _clean(raw, note_id, today) if raw else None
    except (OSError, ValueError, TypeError):  # not UTF-8 is a ValueError
        return None
    if note and kept and (raw or {}).get("status") not in ("approved", "retired"):
        return None
    if note and not kept:
        note["status"] = "draft"
    return note


def _read_folder(folder: Path, today: date, kept: bool) -> tuple[dict[str, dict[str, Any]], list[str]]:
    notes: dict[str, dict[str, Any]] = {}
    unreadable: list[str] = []
    for path in sorted(folder.glob("*/*.md")) if folder.is_dir() else []:
        note_id = f"{path.parent.name}/{path.stem}"
        note = _read(path, note_id, today, kept)
        if note is None:
            unreadable.append(f"{path.parent.name}/{path.name}")
        else:
            notes[note_id] = note
    return notes, unreadable


def _one(folder: Path, note_id: str, today: date, kept: bool) -> dict[str, Any] | None:
    path = _file(folder, note_id)
    return _read(path, note_id, today, kept) if path.is_file() else None


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _today() -> date:
    """The day in UTC, the same clock as every time PRISM writes."""
    return datetime.now(UTC).date()


# Reading ----------------------------------------------------------------------------------------------------------

def view(settings: Settings, note_id: str, today: date | None = None) -> dict[str, Any]:
    """One note: the approved or retired text, and the draft that waits, if there is one."""
    today = today or _today()
    note = draft = None
    if _ID.fullmatch(note_id or ""):
        note = _one(notes_folder(settings), note_id, today, kept=True)
        draft = _one(_drafts_folder(settings), note_id, today, kept=False)
    if not note and not draft:
        raise NoNote(f"There is no note {note_id}")
    return {"id": note_id, "note": note, "draft": draft}


def overview(settings: Settings, today: date | None = None) -> dict[str, Any]:
    """Every note without its text, the counts, where the notes are kept and the starter notes."""
    today = today or _today()
    kept, unreadable = _read_folder(notes_folder(settings), today, kept=True)
    drafts, _ = _read_folder(_drafts_folder(settings), today, kept=False)
    rows = []
    for note_id in sorted({*kept, *drafts}):
        note = kept.get(note_id) or drafts[note_id]
        rows.append({**{k: v for k, v in note.items() if k != "text"}, "change_waiting": note_id in kept and note_id in drafts})
    rows.sort(key=lambda r: (r["area"], r["title"].lower()))
    return {
        "notes": rows,
        "counts": {state: sum(1 for r in rows if r["status"] == state) for state in ("approved", "draft", "retired")},
        "limits": {"title": MAX_TITLE, "text": MAX_TEXT},
        "kinds": list(KINDS), "areas": sorted({r["area"] for r in rows}), "unreadable": unreadable,
        "folder": {"path": str(notes_folder(settings)), "kept": bool(settings.knowledge.get("folder"))},
        "starter": [{"area": area, "title": area.replace("_", " ").capitalize(), "notes": len(files),
                     "added": sum(1 for f in files if f"{area}/{f.stem}" in kept or f"{area}/{f.stem}" in drafts)}
                    for area, files in _starter_files().items()],
    }


def search(settings: Settings, query: str = "", *, systems: Any = (), objects: Any = (), columns: Any = (),
           limit: int = 5, every_state: bool = False) -> list[dict[str, Any]]:
    """The notes that fit, best first. Only approved notes. The Knowledge page alone asks for `every_state`, and then
    drafts and retired notes are found too.

    A note about the system, object or column asked about comes before every note that is not. After that the words
    count, and a word in the title counts more."""
    terms = words(query)
    stems = list(dict.fromkeys(_stem(t) for t in terms))
    about = {"systems": set(_names(_list(systems))), "objects": set(_names(_list(objects))),
             "columns": set(_names(_list(columns)))}
    if not stems and not any(about.values()):
        return []
    today = _today()
    notes, _ = _read_folder(notes_folder(settings), today, kept=True)
    if every_state:
        waiting, _ = _read_folder(_drafts_folder(settings), today, kept=False)
        notes = {**waiting, **notes}
    hits = []
    for note in notes.values():
        if note["status"] != "approved" and not every_state:
            continue
        linked = sum(len(about[k] & set(note["applies_to"][k])) for k in LINKS)
        title = _bag(note["title"])
        body = _bag(" ".join([note["text"], note["source"]["title"] or "", *(n for k in LINKS for n in note["applies_to"][k])]))
        matched = sum(1 for t in stems if t in title or t in body)
        if not linked and not matched:
            continue
        score = matched * 10 + sum(4 * (t in title) + min(body[t], 3) for t in stems)
        hits.append((-linked, -score, note["id"], note))
    hits.sort(key=lambda h: h[:3])
    return [{**{k: note[k] for k in ("id", "title", "area", "kind", "status", "applies_to", "source", "hash",
                                      "approved_by", "approved_at", "check_again")},
             "excerpt": excerpt(note["text"], terms, 320)} for *_, note in hits[:max(1, min(int(limit), MAX_HITS))]]


# Writing ----------------------------------------------------------------------------------------------------------

def _text(value: Any) -> str:
    return str(value or "").replace("\r\n", "\n").strip()


def _names(values: Any) -> list[str]:
    return list(dict.fromkeys(n for v in values or [] if (n := _name(v))))


def _checked(values: dict[str, Any]) -> dict[str, Any]:
    """What a person typed, as a note. Refuses what cannot be a note, in plain words."""
    title, text = " ".join(_text(values.get("title")).split()), _text(values.get("text"))
    if not title:
        raise KnowledgeError("Write a title for the note")
    if len(title) > MAX_TITLE:
        raise KnowledgeError(f"The title is too long. Keep it within {MAX_TITLE} letters")
    if not text:
        raise KnowledgeError("Write the note before you save it")
    if len(text) > MAX_TEXT:
        raise KnowledgeError(f"The note is too long. Keep it within {MAX_TEXT:,} letters, or make two notes")
    kind = values.get("kind") or "industry"
    if kind not in KINDS:
        raise KnowledgeError(f"The kind of a note is one of {', '.join(KINDS)}")
    terms = list(dict.fromkeys(_text(t) for t in values.get("terms") or [] if _text(t)))
    if any(not _TERM.fullmatch(t) for t in terms):
        raise KnowledgeError("A term id looks like finance_accounting/merchant_number. Copy it from the Glossary page")
    source = values.get("source") or {}
    link, read_on = _text(source.get("link")) or None, _text(source.get("read_on")) or None
    if link and not link.startswith("https://"):
        raise KnowledgeError("A link starts with https://")
    if read_on:
        try:
            date.fromisoformat(read_on)
        except ValueError:
            raise KnowledgeError("Write the date as 2026-12-26") from None
    about = values.get("applies_to") or {}
    return {"title": title, "kind": kind, "applies_to": {k: _names(about.get(k)) for k in LINKS}, "terms": terms,
            "source": {"title": _text(source.get("title")) or None, "link": link, "read_on": read_on}, "text": text}


def save_draft(settings: Settings, values: dict[str, Any], note_id: str | None = None, who: str | None = None
               ) -> dict[str, Any]:
    """Write a new note as a draft, or a change to a note. The note in use stays as it is."""
    given = _checked(values)
    with _lock:
        if note_id is None:
            area = _text(values.get("area"))
            if not _AREA.fullmatch(area):
                raise KnowledgeError("The area is one short name in small letters, such as payments")
            note_id = f"{area}/{_name(given['title'])[:60].strip('_')}"
            if not _ID.fullmatch(note_id):
                raise KnowledgeError("Write a title with letters or numbers in it")
            if _file(_drafts_folder(settings), note_id).exists() or _file(notes_folder(settings), note_id).exists():
                raise KnowledgeError("A note has this title already. Open that note, or choose another title")
            before = None
        else:
            before = view(settings, note_id)["draft"]
        draft = {"id": note_id, **given, "status": "draft", "written_by": who or (before or {}).get("written_by"),
                 "written_at": _now()}
        _write(_file(_drafts_folder(settings), note_id), draft)
    return view(settings, note_id)


def discard(settings: Settings, note_id: str) -> dict[str, Any]:
    """Throw away a draft. The approved note, if there is one, stays."""
    with _lock:
        seen = view(settings, note_id)
        if not seen["draft"]:
            raise NoNote(f"The note {note_id} has no draft")
        _file(_drafts_folder(settings), note_id).unlink()
    return {"id": note_id, "note": seen["note"], "draft": None}


def _months_later(day: date, months: int) -> date:
    index = day.month - 1 + months
    year, month = day.year + index // 12, index % 12 + 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))


def approve(settings: Settings, note_id: str, who: str | None, seen: str | None = None) -> dict[str, Any]:
    """A person approves the draft. From now on the search and the AI use this text.

    `seen` is the hash of the draft that the person read. When the draft changed after that, nothing is approved."""
    with _lock:
        draft = view(settings, note_id)["draft"]
        if not draft:
            raise NoNote(f"The note {note_id} has no draft to approve")
        if not who:
            raise KnowledgeError("Sign in before you approve a note")
        if seen and seen != draft["hash"]:
            raise KnowledgeError("The draft changed after you opened it. Read it again, then approve it")
        if not draft["source"]["title"]:
            raise KnowledgeError("Write where this comes from before you approve it")
        months = int(settings.knowledge.get("check_again_months") or CHECK_AGAIN_MONTHS)
        note = {**draft, "status": "approved", "approved_by": who, "approved_at": _now(),
                "check_again_after": _months_later(_today(), months).isoformat(),
                "retired_by": None, "retired_at": None, "retire_reason": None}
        _write(_file(notes_folder(settings), note_id), note)
        _file(_drafts_folder(settings), note_id).unlink()
    return view(settings, note_id)


def retire(settings: Settings, note_id: str, reason: str | None, who: str | None) -> dict[str, Any]:
    """Take a note out of use. It stays in the folder with the reason, and no search finds it."""
    with _lock:
        note = view(settings, note_id)["note"]
        if note and note["status"] == "retired":
            raise KnowledgeError("This note is retired already")
        if not note:
            raise KnowledgeError("This note is not approved, so it is not in use. Discard its draft instead")
        if not who:
            raise KnowledgeError("Sign in before you retire a note")
        if not _text(reason):
            raise KnowledgeError("Write why the note is retired")
        _write(_file(notes_folder(settings), note_id),
               {**note, "status": "retired", "retired_by": who, "retired_at": _now(), "retire_reason": _text(reason)})
    return view(settings, note_id)


# Starter notes ----------------------------------------------------------------------------------------------------

def _starter_files() -> dict[str, list[Path]]:
    """The notes that come with PRISM, by area. They hold facts of public formats only."""
    return {folder.name: sorted(folder.glob("*.md")) for folder in sorted(STARTER.iterdir()) if folder.is_dir()}


def add_starter(settings: Settings, area: str) -> dict[str, Any]:
    """Put the starter notes of one area in as drafts. A note that is there already is left alone."""
    files = _starter_files().get(area)
    if not files:
        raise KnowledgeError(f"PRISM has no starter notes for {area}")
    today = _today()
    with _lock:
        for path in files:
            note_id = f"{area}/{path.stem}"
            if _file(_drafts_folder(settings), note_id).exists() or _file(notes_folder(settings), note_id).exists():
                continue
            raw = _parse(path.read_text(encoding="utf-8")) or {}
            note = _clean({**raw, "status": "draft", "written_by": STARTER_AUTHOR, "written_at": _now()}, note_id, today)
            _write(_file(_drafts_folder(settings), note_id), note)
    return overview(settings)
