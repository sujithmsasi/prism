"""The changes a person asks a build for, one point each (D208).

A build can be asked for several changes at once: the review points a person queued (F24, F25 ...), the failed Verify
lines they sent (A3 ...) and their own words. `point` writes one of them on one line, `split` reads such a text back
into points, and `rows` gives each point its own result. Builds made before D208 hold every change in one long line;
`rows`, `build_file` and `lines` read those too, so an old request shows the same list as a new one. Nothing saved is
changed by reading it.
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

# What builds before D207 said when the AI gave no answer, also when it only wrote too much.
_OLD_NOT_USED = "The AI is not working, so this was not made. Simple rules cannot follow a note."
_START = re.compile(r"(?<!\S)(?:(F\d+) (?=\()|(A\d+): )")
_TAIL = re.compile(rf"\s*(?:{re.escape(FAILING)}|{re.escape(STILL_MISSING)}).*\Z", re.S)
_OWN_ID = re.compile(r"\W*([FA]\d+)\b[\s:.)\-]*")


def _sentence(text: str) -> str:
    """One line that ends with one full stop."""
    text = re.sub(r"(?<!\.)\.\.$", ".", " ".join((text or "").split()))
    return text if not text or text[-1] in ".!?" else f"{text}."


def point(number: str, problem: str | None, change: str) -> str:
    """One asked change on one line: its number, the problem it is about, and the fix that is asked for."""
    about = " ".join((problem or "").split())
    return f"{number} ({about}): {_sentence(change)}" if about else f"{number}: {_sentence(change)}"


def _problem_end(text: str, start: int) -> int | None:
    """Where the problem's closing bracket is, when a colon follows it. A bracket left open inside the problem falls
    back to the first "): "."""
    depth = 0
    for i in range(start, len(text)):
        depth += (text[i] == "(") - (text[i] == ")")
        if depth == 0:
            if text.startswith(":", i + 1):
                return i
            break
    at = text.find("): ", start)
    return at if at >= 0 else None


def split(text: str) -> list[dict[str, Any]]:
    """The points in a note: {"id", "problem", "change"}, in order. Words before the first numbered point are the
    person's own, with no number. What PRISM adds for the agent (the failing lines) is left out."""
    text = _TAIL.sub("", text or "") or text or ""
    starts: list[tuple[int, int, str, str | None]] = []  # where a point starts, where its fix starts, number, problem
    at = 0
    while m := _START.search(text, at):
        at = m.end()
        before = text[:m.start()].rstrip(" ")
        if m.group(1):
            end = _problem_end(text, m.end())
            if end is None:
                continue
            starts.append((m.start(), end + 2, m.group(1), text[m.end() + 1:end].strip()))
            at = end + 2
        elif not before or before[-1] in ".!?\n":  # "see A8: ..." inside a sentence is not a new point
            starts.append((m.start(), m.end(), m.group(2), None))
    out = []
    own = text[:starts[0][0]] if starts else text
    if own.strip():
        out.append({"id": None, "problem": None, "change": own.strip()})
    for i, (_, begin, number, problem) in enumerate(starts):
        stop = starts[i + 1][0] if i + 1 < len(starts) else len(text)
        out.append({"id": number, "problem": problem, "change": _sentence(text[begin:stop])})
    return out


def lines(text: str) -> str:
    """The same note with every numbered point on its own line."""
    points = split(text)
    if not any(p["id"] for p in points):
        return text
    tail = _TAIL.search(text)
    return "\n".join([point(p["id"], p["problem"], p["change"]) if p["id"] else p["change"] for p in points]
                     + ([tail.group(0).strip()] if tail else []))


def _same(asked: dict[str, Any], said: dict[str, Any]) -> bool:
    a, b = (" ".join(re.sub(r"[^\w\s]", " ", x["change"].lower()).split()) for x in (asked, said))
    return bool(a) and a == b


def with_answers(note: str, said: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """One row per asked change, with what the agent says it did. The agent names a point by its number; without a
    number, by the same words. A numbered point it does not name is Not sure, never left out."""
    asked = [p for p in split(note) if p["id"]]
    if not asked:
        return said
    left = [dict(c) for c in said]
    out = []
    for p in asked:
        def about(c: dict[str, Any], p: dict[str, Any] = p) -> bool:
            named = _OWN_ID.match(c["change"])
            return named.group(1) == p["id"] if named else _same(p, c)
        answers = [c for c in left if about(c)]
        left = [c for c in left if c not in answers]
        if not answers:
            out.append({**p, "done": "unknown", "how": NOT_SAID})
            continue
        # Two answers for one point: it is only made when both parts are.
        worst = next((c for d in ("no", "unknown", "yes", "already") for c in answers if c["done"] == d), answers[0])
        out.append({**p, "done": worst["done"], "how": " ".join(dict.fromkeys(c["how"] for c in answers if c.get("how")))})
    return out + left


def rows(changes: list[dict[str, Any]], sql_kept: bool = False) -> list[dict[str, Any]]:
    """The rows of a saved build, with every numbered point on its own row. A build made before D208 has one row for
    all of them, with one result, which is true for each."""
    out = []
    for c in changes:
        how = c.get("how") or ""
        if how == _OLD_NOT_USED:
            how = NOT_USED + (SQL_KEPT if sql_kept else "")
        c = {**c, "how": how}
        points = [] if c.get("id") else split(str(c.get("change") or ""))
        out += [{**c, **p} for p in points] if any(p["id"] for p in points) else [c]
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
    return ["| Change | Result | What the agent says |", "|---|---|---|"] + [
        f"| {_cell(c['change'])} | {RESULT.get(c['done'], c['done'])} | {_cell(c.get('how'))} |" for c in changes]


def build_file(text: str) -> str:
    """build.md as a person reads it: the table of a file written before D208 gets one row per point."""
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
    split_rows = rows(changes, kept_sql(head))
    return "\n".join([head + HEADING, "", *table(split_rows), *body[n:]])
