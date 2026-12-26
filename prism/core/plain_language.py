"""Plain language for every word PRISM shows a person (D142).

PRISM's readers include business users, stewards and engineers, many of whom read English as a second language.
So text on screen, error messages and the agent's replies use short sentences and common words, and a data term
is either replaced with everyday words or explained the first time it appears.

This module holds the one list of hard words and the rules, so three places agree:
- `WRITING_RULES` is added to the system prompt of every LLM call (`prism.core.llm`), so agent replies, questions,
  flags and check descriptions follow the same standard as the screens.
- `check_text` finds long sentences and hard words; `scripts/plain_language.py` runs it over the UI and the error
  messages, and `tests/test_plain_language.py` keeps the count from growing.
- `.claude/skills/plain-language/SKILL.md` tells anyone writing text how to apply it.

Standard library only, so the checker runs without the app's dependencies.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

MAX_WORDS = 20  # longest sentence allowed; aim for 15

# A hard word and the everyday words to use instead. Matched as whole words, ignoring case. A term is allowed
# when an explanation in brackets follows it straight away, "SCD2 (keeps every old version of a row)", or when
# it is itself the bracketed name after plain words, "Keep rows with no match (left join)".
_DATA_JARGON: dict[str, str] = {
    # data and engineering terms with a plain alternative (WRITING_RULES lists these for the AI)
    "left join": "keep every row from the first table, even with no match",
    "right join": "keep every row from the second table, even with no match",
    "inner join": "keep only rows that match in both tables",
    "outer join": "keep rows from both tables, matched or not",
    "full join": "keep rows from both tables, matched or not",
    "cross join": "pair every row with every other row",
    "null": "blank (empty)",
    "nulls": "blanks (empty values)",
    "non-null": "not blank",
    "nullable": "can be blank",
    "scd1": "keeps only the latest value",
    "scd2": "keeps every old version of a row",
    "scd type 2": "keeps every old version of a row",
    "upsert": "add or update",
    "upserts": "adds or updates",
    "idempotent": "safe to run again",
    "cardinality": "how many rows match",
    "grain": "one row per ...",
    "dedupe": "remove repeated rows",
    "deduplicate": "remove repeated rows",
    "deduplicated": "repeated rows removed",
    "predicate": "condition",
    "payload": "data sent",
    "serialize": "save",
    "serializable": "can be saved",
    "traceback": "error details",
    "stack trace": "error details",
    "boolean": "yes or no",
    "regex": "text pattern",
    "enum": "list of allowed values",
    "schema drift": "change in the columns",
    "coalesce": "use the first value that is not blank",
    "materialize": "save as a table",
    "materialized": "saved as a table",
    "orchestrator": "scheduler",
    "ingest": "load",
    "ingested": "loaded",
    "hydrate": "fill in",
    "hallucinate": "make up",
}
DATA_TERMS: tuple[str, ...] = tuple(_DATA_JARGON)
JARGON: dict[str, str] = {
    **_DATA_JARGON,
    # formal or business English with a simpler word
    "utilize": "use",
    "utilise": "use",
    "leverage": "use",
    "prior to": "before",
    "in order to": "to",
    "facilitate": "help",
    "subsequently": "later",
    "commence": "start",
    "terminate": "stop",
    "aforementioned": "this",
    "whilst": "while",
    "henceforth": "from now on",
    "e.g.": "for example",
    "i.e.": "that is",
    "heads-up": "note",
    "out of the box": "by default",
    "under the hood": "inside",
    "ballpark": "rough",
    # Indian English uses British spelling
    "color": "colour",
    "colors": "colours",
    "behavior": "behaviour",
    "favorite": "favourite",
    "canceled": "cancelled",
    "canceling": "cancelling",
    "analyze": "analyse",
    "analyzed": "analysed",
    "organize": "organise",
}

WRITING_RULES = """\
How to write any text a person will read (answers, questions, notes, flags, check descriptions, reasons):
- Use simple English that anyone can follow, including readers who are not data experts and readers in India.
- Keep sentences short: one idea each, about 15 words and never more than 20. Split a longer sentence in two. \
A bullet point counts as a sentence. Prefer the active voice: "PRISM loads the file".
- Use common words. Say "blank" for null, "keep payments that have no card" for a left join, "keeps every \
old version" for SCD2, "add or update" for upsert. If a data term must stay, explain it in brackets the first \
time: "grain (one row per payment)".
- These data words are hard for most readers: {data_terms}. Use the plain words instead. If one must stay, \
explain it in brackets straight after it.
- Use British spelling, as in India: colour, organise, cancelled, analyse.
- Say what happened, why, and what to do next. Name the button the person should press.
- Keep column names, table names, file names, ids and code exactly as they are; put them in backticks.
- Do not use idioms, slang or "e.g."/"i.e."; write "for example" and "that is".
""".format(data_terms=", ".join(DATA_TERMS))


@dataclass(frozen=True)
class Problem:
    kind: str  # "long" | "word"
    text: str  # the sentence or the hard word
    hint: str  # what to do instead

    def __str__(self) -> str:
        if self.kind == "long":
            return f"long sentence ({self.hint}): {self.text}"
        return f"hard word '{self.text}': say '{self.hint}' or explain it in brackets"


_TERM_PATTERNS = [
    (term, plain, re.compile(r"(?<![\w.(-])" + re.escape(term) + r"(?![\w-])(?!\s*\()", re.I))
    for term, plain in sorted(JARGON.items(), key=lambda kv: -len(kv[0]))
]
# A sentence ends at . ! or ?, at a blank line, or where a list item starts on a new line.
_SENTENCE_END = re.compile(r"(?<=[.!?])\s+|\n\s*\n|\n(?=\s*(?:[-*\u2022]|\d+[.)])\s)")
_CODE = re.compile(r"`[^`]*`")
_WORD = re.compile(r"[A-Za-z0-9]")


def words(sentence: str) -> int:
    return sum(1 for token in sentence.split() if _WORD.search(token))


def sentences(text: str) -> list[str]:
    return [s.strip() for s in _SENTENCE_END.split(text) if s.strip()]


def check_text(text: str, max_words: int = MAX_WORDS) -> list[Problem]:
    """Long sentences and hard words in one piece of text a person will read. Text in backticks is code and
    is skipped; a hard word followed by an explanation in brackets is allowed."""
    problems: list[Problem] = []
    for sentence in sentences(text):
        n = words(sentence)
        if n > max_words:
            problems.append(Problem("long", sentence, f"{n} words, keep it under {max_words}"))
    prose = _CODE.sub(" ", text)
    seen: set[str] = set()
    for term, plain, pattern in _TERM_PATTERNS:
        if pattern.search(prose) and not any(term in longer for longer in seen):
            seen.add(term)
            problems.append(Problem("word", term, plain))
    return problems


def with_writing_rules(system):
    """The system prompt with WRITING_RULES added once. Accepts the plain string or the list-of-blocks form."""
    if system is None or system == "":
        return WRITING_RULES
    if isinstance(system, str):
        return system if WRITING_RULES in system else f"{system.rstrip()}\n\n{WRITING_RULES}"
    blocks = list(system)
    if any(isinstance(b, dict) and WRITING_RULES in str(b.get("text", "")) for b in blocks):
        return blocks
    return [*blocks, {"type": "text", "text": WRITING_RULES}]
