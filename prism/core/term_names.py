"""The naming rules of a business term (D195, `skills/business-glossary`): which rule a name breaks, and a better name."""

from __future__ import annotations

import re

MAX_WORDS = 6
SMALL_WORDS = {"and", "or"}
# The last word of a name, when it is one of these, has one standard form.
LAST_WORDS = {"identifier": "Number", "num": "Number", "no": "Number", "nbr": "Number", "id": "Number", "flag": "Indicator",
              "ind": "Indicator", "desc": "Description", "pct": "Percentage", "percent": "Percentage", "amt": "Amount",
              "dt": "Date"}
SHORT_FORMS = {"acct": "Account", "addr": "Address", "amt": "Amount", "avg": "Average", "bal": "Balance", "ccy": "Currency",
               "cd": "Code", "ctry": "Country", "curr": "Currency", "cust": "Customer", "desc": "Description",
               "dt": "Date", "eff": "Effective", "exp": "Expiration", "freq": "Frequency", "id": "Number",
               "ind": "Indicator", "loc": "Location", "max": "Highest", "mbr": "Member", "merch": "Merchant",
               "min": "Lowest", "mth": "Month", "nbr": "Number", "no": "Number", "num": "Number", "pct": "Percentage",
               "pmt": "Payment", "prod": "Product", "qty": "Quantity", "ref": "Reference", "stl": "Settlement",
               "tot": "Total", "trans": "Transaction", "ts": "Time", "txn": "Transaction", "typ": "Type",
               "xfer": "Transfer", "yr": "Year"}
SYMBOLS = {"%": "Percentage", "#": "Number", "&": "and"}
# Words that need another word to say which one is meant.
GENERAL = {"account", "amount", "code", "date", "description", "indicator", "name", "number", "percentage", "status",
           "time", "total", "type", "value"}


def words_of(column: str) -> list[str]:
    """The words of a column name, with short forms written in full."""
    parts = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", column)
    return [SHORT_FORMS.get(w.lower(), w.capitalize()) for w in re.split(r"[^A-Za-z0-9]+", parts) if w]


def from_column(column: str) -> str:
    return better(" ".join(words_of(column)))


def better(name: str) -> str:
    """The name with what a rule can correct: symbols, spaces, short forms, capitals and the last word."""
    for symbol, word in SYMBOLS.items():
        name = name.replace(symbol, f" {word} ")
    words = [w for part in re.split(r"[^A-Za-z0-9]+", name) for w in _camel(part) if w]
    out = [w.lower() if w.lower() in SMALL_WORDS and i else SHORT_FORMS.get(w.lower(), w[0].upper() + w[1:])
           for i, w in enumerate(words)]
    if out and words[-1].lower() in LAST_WORDS:
        out[-1] = LAST_WORDS[words[-1].lower()]
    return " ".join(out)


def _camel(word: str) -> list[str]:
    return re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", word).split()


def key(name: str) -> str:
    """How a name is compared with others: Merchant No and Merchant Number are the same."""
    return better(name).lower()


def problems(name: str, others: dict[str, str] | None = None) -> list[dict[str, str]]:
    """The rules the name breaks, each with what to do. `others`: names and synonyms in use -> the term they are of."""
    text = name.strip()
    words = text.split()
    if not words:
        return [{"rule": "name", "message": "Write a name for the term."}]
    out = []

    def add(rule: str, message: str) -> None:
        out.append({"rule": rule, "message": message})

    letters = [re.sub(r"[^A-Za-z0-9]", "", w) for w in words]
    if re.search(r"[^A-Za-z0-9 ]", text) or "  " in name or name != text:
        add("symbols", "Use words only, with one space between them. Write Percentage for %, and Number for #.")
    if any(re.search(r"[a-z][A-Z]", w) for w in letters):
        add("camel_case", "Put a space between the words.")
    if any(re.fullmatch(r"[A-Z][A-Z0-9]+", w) for w in letters):
        add("acronym", "Write the full words. Keep the short name as a synonym.")
    if any(w and w[0].islower() and w not in SMALL_WORDS for w in letters):
        add("capitals", "Start each word with a capital letter.")
    short = [w for w in letters[:-1] if w.lower() in SHORT_FORMS]
    if letters[-1].lower() in LAST_WORDS:
        add("last_word", f"End the name with {LAST_WORDS[letters[-1].lower()]}, not {words[-1]}.")
    elif letters[-1].lower() in SHORT_FORMS:
        short.append(letters[-1])
    if short:
        add("short_form", f"Write {', '.join(short)} in full.")
    if len(words) > MAX_WORDS:
        add("long", f"Use {MAX_WORDS} words or fewer. Put the detail in the definition.")
    if all(w.lower() in GENERAL for w in better(text).split()):
        add("general", "Say which one is meant, for example Merchant Account Type.")
    used = (others or {}).get(key(text))
    if used:
        add("in_use", f"The term {used} has this name already. Use that term again.")
    return out


def check(name: str, others: dict[str, str] | None = None) -> dict[str, object]:
    found = problems(name, others)
    suggestion = better(name)
    return {"name": name, "problems": found, "better": suggestion if found and suggestion != name else None}
