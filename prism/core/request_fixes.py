"""Fix with agent: for a failed acceptance line in Verify, say in plain words what is wrong and what the agent
will do, as one or more options, before anything changes.

An option either changes the check (Verify runs again, the model is not touched) or changes the model (the note
waits in a queue; one rebuild takes every queued note). A model change needs the AI agent: when it is not working,
those options say why and cannot be picked. Core only plans here; change_requests applies the option a person picks.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from typing import Any

from prism.core import ai_review, modelling
from prism.core.config import Settings

# Column names that say the value is a reference number or an id, not a card number
REFERENCE = re.compile(r"(^|_)(ref|reference|id|psp|number|no|code|key|sequence|batch)($|_)")
CARD_WORDS = re.compile(r"(^|_)(card|pan|cc)($|_)")
PERSONAL_WORDS = re.compile(r"\b(personal|unmasked|email|phone|name)\b", re.I)
KEPT = "Lines you already confirmed by hand stay confirmed."


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def _names(cols: list[str]) -> str:
    return ", ".join(cols[:-1]) + f" and {cols[-1]}" if len(cols) > 1 else cols[0]


def _is_reference(col: str) -> bool:
    low = col.lower()
    return bool(REFERENCE.search(low)) and not CARD_WORDS.search(low)


def _option(oid: str, title: str, kind: str, steps: list[str], action: dict[str, Any], *,
            recommended: bool = False, warning: str | None = None, also: list[str] | None = None) -> dict[str, Any]:
    return {"id": oid, "title": title, "kind": kind, "steps": steps, "action": action, "recommended": recommended,
            "warning": warning, "also_fixes": also or []}


def _rebuild(note: str, steps: list[str], title: str, recommended: bool = False) -> dict[str, Any]:
    return _option("rebuild", title, "model",
                   steps + ["The model is built again and every check runs again.", KEPT],
                   {"type": "rebuild", "note": note}, recommended=recommended)


def _card_options(req: dict[str, Any], line: dict[str, Any], results: list[dict[str, Any]]
                  ) -> tuple[str, list[str], list]:
    hits: dict[str, int] = line.get("card_hits") or {}
    cols = sorted(hits)
    if not cols:
        return line["message"], [], []
    problem = "These columns have values that look like card numbers (13 to 19 digits that pass the card check digit):"
    findings = [f"{c}: {n} {'value' if n == 1 else 'values'}" for c, n in sorted(hits.items())]
    same = [r["id"] for r in results if r["id"] != line["id"] and r["status"] == "failed"
            and r.get("how") == "test" and r.get("check") == "no_card_numbers"]
    refs = [c for c in cols if _is_reference(c)]
    options = []
    personal_line = bool(PERSONAL_WORDS.search(line.get("text") or ""))
    if personal_line:
        options.append(_option(
            "own_check", f"Give {line['id']} its own check for personal columns", "check",
            [f"{line['id']} stops using the card number check (another line still runs it).",
             f"{line['id']} is checked by a new test: every column with a personal name (email, phone, card number, "
             "a person's name) must be blank or masked, like ****1234.",
             "Verify runs again. Nothing in the model changes."],
            {"type": "own_check", "line": line["id"], "check": "no_unmasked_personal_columns"},
            recommended=True))
    if refs:
        options.append(_option(
            "not_card_columns", "These are reference numbers, not card numbers", "check",
            [f"Tell the card number check that {_names(refs)} {'holds' if len(refs) == 1 else 'hold'} reference "
             "numbers (ids from the payment system), so it does not count them.",
             "Every other column is still checked. The check result names the columns left out, and the timeline says who chose it.",
             "Verify runs again. Nothing in the model changes."],
            {"type": "not_card_columns", "columns": refs},
            recommended=not personal_line and len(refs) == len(cols),
            warning="Pick this only if these columns can never hold a real card number.",
            also=same))
    mask_note = (f"Mask {_names(cols)} in the output so only the last 4 digits show (for example ************1234). "
                 f"Keep the column names.")
    options.append(_rebuild(mask_note,
                             [f"The agent changes the model so {_names(cols)} {'shows' if len(cols) == 1 else 'show'} only the "
                              "last 4 digits."],
                             "Hide these values in the model",
                             recommended=not options or not any(o["recommended"] for o in options)))
    for o in options:
        if o["kind"] == "model":
            o["also_fixes"] = same
    return problem, findings, options


def _personal_options(line: dict[str, Any]) -> tuple[str, list[str], list]:
    open_values: dict[str, int] = line.get("personal_open") or {}
    cols = sorted(open_values)
    if not cols:
        return line["message"], [], []
    problem = "These columns show personal details without a mask:"
    findings = [f"{c}: {n} {'value' if n == 1 else 'values'}" for c, n in sorted(open_values.items())]
    return problem, findings, [
        _rebuild(f"Mask {_names(cols)} in the output (show only the last 4 characters, the rest as *).",
                 [f"The agent changes the model so {_names(cols)} {'shows' if len(cols) == 1 else 'show'} only the "
                  "last 4 characters."],
                 "Mask these columns in the model", recommended=True),
        _rebuild(f"Remove {_names(cols)} from the output; no reader of this model needs them.",
                 [f"The agent removes {_names(cols)} from the model output."],
                 "Remove these columns from the output") | {"id": "remove"},
    ]


def _input_with(settings: Settings, domain: str, spec, column: str) -> tuple[str, str] | None:
    for inp in spec.inputs:
        try:
            names = modelling._input_schema(settings, domain, inp).names
        except Exception:  # noqa: BLE001 - an input that cannot be read is just not a candidate
            continue
        if column in names:
            return inp.alias, inp.ref
    return None


def _missing_column_options(settings: Settings, req: dict[str, Any], line: dict[str, Any]
                            ) -> tuple[str, list[str], list]:
    cols = list(line.get("missing_columns") or [])
    problem = f"The worked example for {line['id']} expects columns that the model output does not have:"
    findings = [f"{c} is missing" for c in cols]
    model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
    source: dict[str, tuple[str, str] | None] = {}
    try:
        spec, _ = modelling.load_model(settings, req["domain"], model)
        source = {c: _input_with(settings, req["domain"], spec, c) for c in cols}
    except Exception:  # noqa: BLE001 - without the spec the note just names the columns
        pass
    notes, steps = [], []
    for c in cols:
        found = source.get(c)
        if found:
            alias, ref = found
            notes.append(f"Add column {c} to the output, taken from input {alias} ({ref}). Rows with no match in "
                         f"{alias} stay in the output with {c} left blank.")
            steps.append(f"The agent adds {c} to the model, taken from {ref}. Rows that have no match there stay "
                         f"in the output, with {c} left blank.")
        else:
            notes.append(f"Add column {c} to the output.")
            steps.append(f"The agent adds {c} to the model output (no input has a column with this name, so it "
                         "works out where it comes from).")
    options = [_rebuild(" ".join(notes) + f" This is what {line['id']} needs: {line['text']}", steps,
                        f"Add {_names(cols)} to the model", recommended=True)]
    if line.get("example"):
        options.append(_option(
            "drop_example_columns", f"Take {_names(cols)} out of the worked example", "check",
            [f"The worked example {line['example']} stops expecting {_names(cols)}.",
             "Verify runs again. Nothing in the model changes."],
            {"type": "drop_example_columns", "example": line["example"], "columns": cols},
            warning=f"Pick this only if {line['id']} does not need {_names(cols)}. Otherwise the check no longer "
                    "tests what the line asks for."))
    return problem, findings, options


def _broken_example_options(line: dict[str, Any]) -> tuple[str, list[str], list]:
    reason = str(line.get("message") or "").split("cannot run: ", 1)[-1]
    problem = (f"The worked example for {line['id']} cannot run, so it tells nothing about the model yet. "
               "The problem is in the example, not in the model:")
    return problem, [reason], [_option(
        "remove_example", "Remove the broken example", "check",
        [f"The worked example {line['example']} is taken off the model.",
         f"{line['id']} then waits for a check again. Press Write example tests for a new example, or check it "
         "yourself.",
         "Nothing in the model changes."],
        {"type": "remove_example", "example": line["example"]}, recommended=True)]


def _model_key(settings: Settings, req: dict[str, Any]) -> list[str]:
    model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
    try:
        spec, _ = modelling.load_model(settings, req["domain"], model)
    except Exception:  # noqa: BLE001 - without the spec the check list just does not name the key
        return []
    return list(spec.key)


OWN = "Tell the agent in your own words"


def _own_option() -> dict[str, Any]:
    return _option("own", OWN, "model",
                   ["You write what is wrong and what you want, in your own words.",
                    "The agent changes the model from your words.",
                    "The model is built again and every check runs again.", KEPT],
                   {"type": "rebuild", "note": ""})


def plan(settings: Settings, req: dict[str, Any], line: dict[str, Any], ai_down: str | None = None
         ) -> dict[str, Any]:
    """What is wrong with a failed line and the options to fix it, the recommended one first. Model changes need
    the AI agent: with `ai_down` (why it is not working) they are shown but blocked, and a check option that works
    without it is suggested instead."""
    results = (req.get("verify") or {}).get("results") or []
    problem, findings, options = "", [], []
    if line.get("card_hits"):
        problem, findings, options = _card_options(req, line, results)
    elif line.get("personal_open"):
        problem, findings, options = _personal_options(line)
    elif line.get("missing_columns"):
        problem, findings, options = _missing_column_options(settings, req, line)
    elif line.get("example_broken") and line.get("example"):
        problem, findings, options = _broken_example_options(line)
    if not options:
        problem = f"{line['id']} does not hold on the new model. What Verify saw:"
        findings = [part.strip() for part in str(line.get("message") or "").split(";") if part.strip()]
        options = [_rebuild(f"Change the model so that {line['id']} holds: {line['text']}. What Verify saw: "
                            f"{line['message']}.",
                            [f"The agent changes the model so that this holds: {line['text']}"],
                            "Change the model", recommended=True)]
    options.append(_own_option())
    if ai_down:
        for o in options:
            if o["kind"] == "model":
                o["blocked"] = ("The AI is not working, so the agent cannot change the model now. "
                                f"{ai_down} You can also change the model yourself on the Models page.")
                o["recommended"] = False
        usable = [o for o in options if not o.get("blocked")]
        if usable and not any(o["recommended"] for o in usable):
            usable[0]["recommended"] = True
    key = _model_key(settings, req)
    for o in options:  # how sure each option is, and what a person checks before picking it (D153)
        o.update(ai_review.fix_review(o, line, key))
    options.sort(key=lambda o: not o["recommended"])
    return {"line": line["id"], "problem": problem, "findings": findings, "options": options, "ai_down": ai_down,
            "time": _now()}
