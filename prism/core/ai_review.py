"""How far to trust an AI suggestion, and what a person checks before accepting it (D153).

Every AI suggestion PRISM shows (an AI object draft, an assistant spec proposal, a Fix with agent option) carries:
- a confidence level, high, medium or low, with short reasons. The level comes from facts PRISM can check
  (did the key match what the sample shows, how many rows were checked, did the model need retries, what did the
  assistant read before proposing). The model may also rate itself, but its own rating can only lower the level,
  never raise it. Low means a person must look closely before accepting.
- a short "check these things" list: key columns, load pattern and personal or card columns, plus any business
  rules still to confirm. Accepting needs every item ticked, and the API refuses an accept without the ticks, so
  the list cannot be skipped by calling the API directly.

Core only describes and checks here; the callers (catalog, assistant, change_requests) decide when to ask.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from prism.core.spec import ObjectSpec
from prism.core.types import parse_type

LEVELS = ("low", "medium", "high")
MIN_ROWS = 20  # fewer sample rows than this and a key or type can look right by chance
MAX_REASONS = 4

LOAD_MODE = {
    "incremental_file": "each file has only new or changed rows",
    "full_file": "each file has all the rows",
}
HISTORY = {
    "scd2": "the datalake keeps every old version of a row",
    "append": "the datalake keeps every row that lands, as it came",
}


class ReviewNotDone(ValueError):
    """An accept came without every item of the check list ticked."""


# Confidence ------------------------------------------------------------------------------------------------

def signal(level: str, reason: str) -> tuple[str, str]:
    if level not in LEVELS:
        raise ValueError(f"level must be one of {', '.join(LEVELS)}")
    return level, reason


def combine(signals: Iterable[tuple[str, str]]) -> dict[str, Any]:
    """The lowest level among the signals, with the reasons that set it first."""
    found = [(lvl, r.strip()) for lvl, r in signals if r and r.strip()]
    if not found:
        return {"level": "medium", "reasons": ["PRISM had nothing to check this against."], "needs_review": False}
    level = min((lvl for lvl, _ in found), key=LEVELS.index)
    ordered = sorted(found, key=lambda s: LEVELS.index(s[0]))
    reasons: list[str] = []
    for _, r in ordered:
        if r not in reasons:
            reasons.append(r)
    return {"level": level, "reasons": reasons[:MAX_REASONS], "needs_review": level == "low"}


def model_signal(value: Any, reason: Any = None) -> tuple[str, str] | None:
    """The model's own rating, from {"level", "reason"} or a level and a reason. None when it gave none.
    A high self-rating adds no reason: only PRISM's own checks can make a suggestion high."""
    if isinstance(value, dict):
        value, reason = value.get("level"), value.get("reason")
    level = str(value or "").strip().lower()
    if level not in LEVELS:
        return None
    text = " ".join(str(reason or "").split())[:200]
    if level == "high":
        return None
    return level, (f"The AI itself is not sure: {text}" if text else "The AI itself is not sure about this.")


def _names(items: list[str]) -> str:
    return ", ".join(items[:-1]) + f" and {items[-1]}" if len(items) > 1 else (items[0] if items else "")


def draft_confidence(spec: dict[str, Any], profile: dict[str, Any], rows_checked: int, tries: int,
                     own: tuple[str, str] | None = None) -> dict[str, Any]:
    """Confidence in an AI object draft that already passed every check against the sample."""
    sources = {c["name"]: c["source"] for c in spec.get("columns") or []}
    key_headers = [sources.get(k, k) for k in spec.get("key") or []]
    candidate = list(profile.get("candidate_key") or [])
    signals = []
    if sorted(key_headers) == sorted(candidate):
        signals.append(signal("high", f"The key ({_names(spec['key'])}) is the column set that is filled and unique "
                                      "in the sample."))
    else:
        signals.append(signal("medium", f"The key ({_names(spec.get('key') or [])}) was picked from column names. "
                                        f"The sample points to {_names(candidate) or 'no column'} instead."))
    if rows_checked < MIN_ROWS:
        signals.append(signal("medium", f"Only {rows_checked} sample rows were checked, so a key or type can look "
                                        "right by chance."))
    else:
        signals.append(signal("high", f"Types, required columns, patterns and the key hold on all {rows_checked} "
                                      "sample rows."))
    if tries > 1:
        signals.append(signal("medium", f"The first answer had mistakes. It passed the checks on try {tries}."))
    profiled = {c["header"]: c["type"] for c in profile.get("columns") or []}
    changed = [c["name"] for c in spec.get("columns") or []
               if c.get("source") in profiled and _family(c.get("type")) != _family(profiled[c["source"]])]
    if changed:
        signals.append(signal("medium", f"The type of {_names(changed[:3])}{' and others' if len(changed) > 3 else ''} "
                                        "is not what the sample shows. Check it."))
    if own:
        signals.append(own)
    return combine(signals)


def _family(type_name: Any) -> str:
    try:
        return parse_type(str(type_name))[0]
    except ValueError:
        return str(type_name)


READ_DATA = {"query_data", "check_requirement", "get_run_log", "list_runs", "list_schema_changes"}


def proposal_confidence(change: dict[str, Any], tools_used: list[str], *, read_spec: bool,
                        own: tuple[str, str] | None = None) -> dict[str, Any]:
    """Confidence in an assistant spec proposal, from the change kind and what the assistant read first."""
    signals = []
    if change.get("kind") == "breaking":
        signals.append(signal("low", "This change can break tables and reports that read this object."))
    else:
        signals.append(signal("high", "Tables and reports that read this object keep working."))
    if not read_spec:
        signals.append(signal("medium", "The assistant did not read the live spec before writing this."))
    if READ_DATA & set(tools_used):
        signals.append(signal("high", "Based on the data or run logs the assistant read."))
    else:
        signals.append(signal("medium", "Based on the spec only. The assistant did not look at any data."))
    if own:
        signals.append(own)
    return combine(signals)


# What a person checks --------------------------------------------------------------------------------------

def _item(item_id: str, label: str, text: str, changed: bool = False) -> dict[str, Any]:
    return {"id": item_id, "label": label, "text": text, "changed": changed}


def sensitive_columns(spec: ObjectSpec) -> list[str]:
    from prism.core.request_agent import sensitive_name  # request_agent imports ai_draft, which imports this

    return [c.name for c in spec.columns if sensitive_name(c.name)]


def load_pattern(spec: ObjectSpec) -> str:
    if spec.source.connector == "cdc":
        how = "each file has changes from the source (new, changed and deleted rows)"
    elif spec.source.connector == "rest_api":
        how = ("each run asks the API for new and changed rows" if spec.source.extract == "incremental"
               else "each run asks the API for all the rows")
    else:
        how = LOAD_MODE.get(spec.load_mode, spec.load_mode)
    parts = [how, HISTORY.get(spec.datalake.history, spec.datalake.history)]
    if spec.base.enabled:
        keeps = "only the latest value" if spec.base.history == "scd1" else "every old version"
        parts.append(f"a base table keeps {keeps} of each row")
    return " ".join(f"{p[0].upper()}{p[1:]}." for p in parts)


def spec_checklist(spec: ObjectSpec, live: ObjectSpec | None = None) -> list[dict[str, Any]]:
    """What a person checks before accepting an AI object spec. With `live`, items that differ are marked."""
    items = [
        _item("key", "Key columns",
              f"{_names(spec.key)}. Check that these pick out exactly one row.",
              changed=live is not None and list(live.key) != list(spec.key)),
        _item("load", "Load pattern",
              f"{load_pattern(spec)} Check that this is how the source sends data.",
              changed=live is not None and load_pattern(live) != load_pattern(spec)),
    ]
    personal = sensitive_columns(spec)
    if personal:
        text = f"{_names(personal)}. Check that each one is needed, and is masked where it should be."
    else:
        text = "No column name looks personal. Check that no column holds personal or card details anyway."
    items.append(_item("sensitive", "Personal or card columns", text,
                       changed=live is not None and set(sensitive_columns(live)) != set(personal)))
    to_confirm = [t.name for t in spec.tests.business if t.status == "to_confirm"]
    if to_confirm:
        items.append(_item("rules", "Rules to confirm",
                           f"{_names(to_confirm)}. These were checked on sample rows only. Check that each "
                           "is true for all data."))
    return items


def require_ticks(items: list[dict[str, Any]], checked: Iterable[str] | None) -> list[str]:
    """The ids ticked, or ReviewNotDone naming the items still open."""
    ticked = set(checked or [])
    open_items = [i["label"] for i in items if i["id"] not in ticked]
    if open_items:
        raise ReviewNotDone(f"Tick each item under Check these things first. Still open: {_names(open_items)}.")
    return [i["id"] for i in items]


# Fix with agent ---------------------------------------------------------------------------------------------

def fix_review(option: dict[str, Any], line: dict[str, Any], model_key: list[str] | None = None) -> dict[str, Any]:
    """Confidence and the check list for one Fix with agent option."""
    action = option.get("action") or {}
    kind = action.get("type")
    line_id = line.get("id", "this line")
    key = _names(list(model_key or []))
    keep_key = _item("key", "Key columns",
                     f"The change must not touch the key columns{f' ({key})' if key else ''}.")
    keep_masked = _item("sensitive", "Personal or card columns", "Personal and card columns must stay masked.")
    keep_load = _item("load", "Load pattern", "How the model writes its rows (all again, or only changes) "
                                              "must stay the same.")
    if kind == "own_check":
        conf = combine([signal("high", "A fixed PRISM check does this. No AI guess is involved.")])
        checks = [_item("scope", "What the line asks",
                        f"The new check covers what {line_id} asks for: {line.get('text') or line_id}")]
    elif kind == "not_card_columns":
        cols = _names(list(action.get("columns") or []))
        conf = combine([signal("medium", f"Guessed from the column names ({cols}). PRISM cannot see where "
                                         "the values come from.")])
        checks = [_item("sensitive", "Personal or card columns", f"{cols} never hold a real card number.")]
    elif kind == "remove_example":
        conf = combine([signal("high", "The example itself is broken. Taking it off changes no data.")])
        checks = [_item("scope", "What the line asks",
                        f"{line_id} will need a new check, or a person checks it by hand.")]
    elif kind == "drop_example_columns":
        cols = _names(list(action.get("columns") or []))
        conf = combine([signal("low", "After this the check tests less than before.")])
        checks = [_item("scope", "What the line asks", f"{line_id} does not need {cols}.")]
    elif option.get("id") == "own":
        conf = combine([signal("medium", "The agent follows your words. Every check runs again after the build.")])
        checks = [keep_key, keep_load, keep_masked]
    elif line.get("missing_columns") and "taken from input" not in str(action.get("note")):
        conf = combine([signal("low", "No input has a column with this name. The agent has to guess where it "
                                      "comes from.")])
        checks = [keep_key, keep_load, keep_masked]
    elif line.get("card_hits") or line.get("personal_open") or line.get("missing_columns"):
        conf = combine([signal("medium", "PRISM found the exact columns. The agent writes the new model code, "
                                         "and every check runs again after the build.")])
        checks = [keep_key, keep_load, keep_masked]
    else:
        conf = combine([signal("low", "The agent works out the change only from what failed. Read the result "
                                      "closely after the build.")])
        checks = [keep_key, keep_load, keep_masked]
    return {"confidence": conf, "checks": checks}
