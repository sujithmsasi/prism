"""The changes a person asks a build for, one point each (D208).

A build can be asked for several changes at once: the review points a person queued (F24, F25 ...), the failed Verify
lines they sent (A3 ...) and their own words. `point` and `own_words` hold one of them each, `note` writes them as the
text the agent gets, one after the other, and `with_answers` puts each answer of the agent on its point.

Builds made before D208 kept only that text, with every change in one long line. `split` reads it back into points for
`old_rows`, `old_note` and `old_file`, so an old request shows the same list as a new one. Nothing saved is changed by
reading it, and a new build is never read back from its text.
"""

from __future__ import annotations

import re
from typing import Any

RESULT = {"yes": "Made", "already": "Already in place", "no": "Not made", "unknown": "Not sure"}
NOT_USED = "This was not made, because the AI gave no answer that PRISM could use."
SQL_KEPT = " The SQL was not changed."
NOT_SAID = "The agent did not say what it did. Check the SQL changes below."
FAILING = "Failing lines: "
STILL_MISSING = "These asked changes are still not in the model:"
HEADING = "## Changes you asked for"


def _sentence(text: str) -> str:
    """The text with one full stop at its end. Line breaks stay: a person may paste a list or SQL."""
    text = re.sub(r"(?<!\.)\.\.$", ".", (text or "").strip())
    return text if not text or text[-1] in ".!?" else f"{text}."


def point(number: str, problem: str | None, change: str) -> dict[str, Any]:
    """One asked change with its number, the problem it is about, and the fix that is asked for."""
    return {"id": number, "problem": " ".join((problem or "").split()) or None, "change": _sentence(change)}


def own_words(text: str) -> dict[str, Any]:
    """What a person wrote in the note, as they wrote it."""
    return {"id": None, "problem": None, "change": text.strip()}


def _line(p: dict[str, Any]) -> str:
    if not p["id"]:
        return p["change"]
    return f"{p['id']} ({p['problem']}): {p['change']}" if p["problem"] else f"{p['id']}: {p['change']}"


def note(points: list[dict[str, Any]]) -> str:
    """The points as one text, each starting on its own line."""
    return "\n".join(_line(p) for p in points)


# The agent's answers ------------------------------------------------------------------------------------------

_NUMBERS = re.compile(r"\W*[FA]\d+\b(?:(?:\s*[,&]\s*|\s+and\s+)[FA]\d+\b)*")


def _about(said: dict[str, Any], p: dict[str, Any], numbers: set[str]) -> bool:
    """Whether an answer is about this point: it starts with the point's number, or it has the same words."""
    start = _NUMBERS.match(said["change"])
    named = set(re.findall(r"[FA]\d+", start.group(0))) & numbers if start else set()
    if named:
        return p["id"] in named
    a, b = (" ".join(re.sub(r"[^\w\s]", " ", x["change"].lower()).split()) for x in (said, p))
    return bool(a) and a == b


def with_answers(asked: list[dict[str, Any]], said: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per asked change, with what the agent says it did. The agent names a point by its number, else by the
    same words. A change it does not answer is Not sure, never left out."""
    points = [p for p in asked if p["id"]]
    own = [p for p in asked if not p["id"]]
    numbers = {p["id"] for p in points}
    if not points:  # only a person's words: the agent splits them into changes itself
        return [{"id": None, "problem": None, **c} for c in said] or \
            [{**p, "done": "unknown", "how": NOT_SAID} for p in own]
    out, used = [], set()
    for p in points:
        answers = [(i, c) for i, c in enumerate(said) if _about(c, p, numbers)]
        used |= {i for i, _ in answers}
        # Two answers for one point: it is only made when both parts are.
        worst = next((d for d in ("no", "unknown", "yes", "already") if any(c["done"] == d for _, c in answers)), "unknown")
        hows = dict.fromkeys(c["how"] for _, c in answers if c.get("how"))
        out.append({**p, "done": worst, "how": " ".join(hows) if answers else NOT_SAID})
    left = [{"id": None, "problem": None, **c} for i, c in enumerate(said) if i not in used]
    if own and not left:
        left = [{**p, "done": "unknown", "how": NOT_SAID} for p in own]
    return left + out if own else out + left


# Builds made before D208 --------------------------------------------------------------------------------------

# What builds before D207 said when the AI gave no answer, also when it only wrote too much.
_OLD_NOT_USED = "The AI is not working, so this was not made. Simple rules cannot follow a note."
_START = re.compile(r"(?<!\S)(?:(F\d+) (?=\()|(A\d+): )")
# The line Verify adds for the agent, in its own form: "Failing lines: A3 (what failed); A4 (what failed)."
_TAIL = re.compile(rf"\s*(?:{re.escape(FAILING)}A\d+ \((?:(?!{re.escape(FAILING)}).)*\)\.|{re.escape(STILL_MISSING)}.*)\s*\Z",
                   re.S)


def _problem_end(text: str, start: int) -> int | None:
    """Where the bracket opened at `start` closes, when a colon follows it. When it never closes (a bracket left open
    inside the problem), the first "): " before the next point counts."""
    depth = 0
    for i in range(start, len(text)):
        depth += (text[i] == "(") - (text[i] == ")")
        if depth == 0:
            return i if text.startswith(":", i + 1) else None
    following = re.compile(r"[.!?]\s+F\d+ \(").search(text, start)
    at = text.find("): ", start, following.start() if following else len(text))
    return at if at >= 0 else None


def split(text: str) -> list[dict[str, Any]]:
    """The points in the text of an old build, in order. Words before the first numbered point are the person's own.
    What PRISM added for the agent (the failing lines) is left out."""
    text = _TAIL.sub("", text or "") or text or ""
    starts: list[tuple[int, int, str, str | None]] = []  # where a point starts, where its fix starts, number, problem
    at = 0
    while m := _START.search(text, at):
        at = m.end()
        before = text[:m.start()].rstrip(" ")
        new_sentence = not before or before[-1] in ".!?\n"
        if m.group(1):
            end = _problem_end(text, m.end())
            # A person's own words may have no full stop, so the first point can start in the middle of a line. Later
            # ones cannot: "do the same as F25 (the id column): ..." is part of a fix.
            if end is None or not (new_sentence or not starts):
                continue
            starts.append((m.start(), end + 2, m.group(1), text[m.end() + 1:end]))
            at = end + 2
        elif new_sentence or text.startswith(f"Change the model so that {m.group(2)} holds", m.end()):
            # "see A8: ..." inside a sentence is not a new one either, but PRISM's own words for a failed line are
            starts.append((m.start(), m.end(), m.group(2), None))
    own = text[:starts[0][0]] if starts else text
    out = [own_words(own)] if own.strip() else []
    for i, (_, begin, number, problem) in enumerate(starts):
        stop = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        out.append(point(number, problem, text[begin:stop]))
    return out


def old_note(text: str) -> str:
    """The text of an old note with every numbered point on its own line."""
    points = split(text)
    if len(points) < 2:
        return text
    tail = _TAIL.search(text)
    return note(points) + (f"\n{tail.group(0).strip()}" if tail else "")


def old_rows(changes: list[dict[str, Any]], sql_kept: bool = False) -> list[dict[str, Any]]:
    """The rows of an old build, with every numbered point on its own row. It had one row for all of them, with one
    result, which is true for each."""
    out = []
    for c in changes:
        how = c.get("how") or ""
        if how == _OLD_NOT_USED:
            how = NOT_USED + (SQL_KEPT if sql_kept else "")
        out += [{**c, **p, "how": how} for p in split(str(c.get("change") or ""))]
    return out


def kept_sql(said: str) -> bool:
    """Whether the words of a build made before D207 say that its SQL was left alone."""
    return "SQL is kept as it is" in said or "model is kept as it was" in said


# build.md ----------------------------------------------------------------------------------------------------

def _cell(text: Any) -> str:
    return " ".join(str(text or "").replace("|", "/").split())


def table(changes: list[dict[str, Any]]) -> list[str]:
    """The table of asked changes in build.md. The number and problem columns are there when a change has them."""
    if any(c.get("id") for c in changes):
        out = ["| No. | Problem | Fix asked for | Result | What the agent says |", "|---|---|---|---|---|"]
        return out + [f"| {_cell(c.get('id'))} | {_cell(c.get('problem'))} | {_cell(c['change'])} | "
                      f"{RESULT.get(c['done'], c['done'])} | {_cell(c.get('how'))} |" for c in changes]
    return ["| Change asked for | Result | What the agent says |", "|---|---|---|"] + [
        f"| {_cell(c['change'])} | {RESULT.get(c['done'], c['done'])} | {_cell(c.get('how'))} |" for c in changes]


def old_file(text: str) -> str:
    """build.md as a person reads it: the table of a file written before D208 (it
    has other column names) gets one row per point."""
    head, found, rest = text.partition(f"{HEADING}\n\n| Change | Result | What the agent says |\n|---|---|---|\n")
    if not found:
        return text
    body = rest.split("\n")
    n = next((i for i, line in enumerate(body) if not line.startswith("|")), len(body))
    done = {label: key for key, label in RESULT.items()}
    changes = []
    for line in body[:n]:
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != 3:
            return text
        changes.append({"change": cells[0], "done": done.get(cells[1], cells[1]), "how": cells[2]})
    points = old_rows(changes, kept_sql(head))
    return "\n".join([head + HEADING, "", *table(points), *body[n:]])
