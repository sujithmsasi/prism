"""AI spec drafter: the model improves the rule-based draft from the profile and a few sample rows (D29).

The model only proposes. Core pins what the person already chose (domain, object, source system, owner,
connector, location, file pattern), checks that every source header is kept exactly once, validates the
result with the Pydantic spec models, and retries with the errors (at most three tries). When no key is
set or every try fails, the caller gets the rule-based draft back with a notice saying why.

Sensitive values never go to the model as they are (D154): the guard labels each column from the starting
draft, its header and the profiled rows, and masks or hides sample rows and profile examples of flagged columns.
A retry message that quotes a failing value is scrubbed the same way. The model may raise a column's label,
never lower it.
"""

from __future__ import annotations

import copy
import csv
import io
import json
import re
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from prism.core import ai_log, ai_review, llm as llm_mod, sensitive_data
from prism.core.onboard import GENERATED_TESTS
from prism.core.rules import NAMED_TESTS, compile_rule, failing_rows
from prism.core.spec import ObjectSpec
from prism.core.types import ParseError, parse_value

MAX_TRIES = 3
SAMPLE_ROWS = 15
PINNED_TOP = ("spec_version", "domain", "object", "owner", "freshness_tier", "load_mode", "schema_change")
PINNED_SOURCE = ("system", "connector", "location", "file_pattern")

SYSTEM_PROMPT = """You are the onboarding assistant of PRISM, a declarative data platform. A data engineer has \
uploaded a synthetic sample CSV of a new source object. You draft its PRISM object spec; the engineer reviews \
and approves it in a form editor, so be accurate rather than creative.

You receive the column profile, a few sample rows, and a rule-based starting draft. Values of sensitive \
columns are masked before they reach you: letters show as x or X, digits as 9, and [hidden] means the value is \
not shared. Treat a masked value as its real format, never as data. Improve the draft:
- columns[].name: a clear business-friendly snake_case name (lowercase letters, digits, underscores; starts \
with a letter). Keep names short and standard for finance data (for example payout_reference, gross_amount, \
currency_code). Names must be unique.
- columns[].source: copy the header text exactly. Keep every column, once each, in the file's order.
- columns[].type: one of string, int, bigint, boolean, date, timestamp, or decimal(p,s). Money amounts are \
decimal (use decimal(18,2) unless the data needs more scale). Never pick a type the profile's examples would \
not parse as; identifiers with leading zeros stay string. Prefer the profiled type when unsure.
- columns[].required: true only when the column has no blanks in the profile and the business needs it \
(keys, amounts, currency, dates). Key columns are required unless they are blank on some rows (see key).
- columns[].pattern: a regular expression only where the format is a clear standard, for example \
^[A-Z]{3}$ for ISO currency codes. Otherwise null. Patterns must match every example value.
- columns[].description: one short plain-English sentence on what the column holds.
- columns[].time_zone_from: always null.
- columns[].classification: keep the starting draft's sensitivity label. You may give a column that holds \
personal, card or bank details a higher label from the same list, never a lower one.
- key: the column names that together identify one row. Start from the profile's candidate key, then prefer \
a business key made of identifiers: references, ids, numbers, codes and record types. Do not put a date or time \
column or an amount in the key unless no identifiers make rows unique. A reference that is blank on some kinds \
of row (for example fee or payout rows) can stay in the key: PRISM reads a blank key part as empty text. Leave \
that column not required and say so in key_description. The combination must be unique in the sample.
- key_description, description: one or two sentences each.
- datalake.history: always scd2 (the platform standard).
- base.history: scd1 unless rows describe changing state that needs history; base.dedupe: exact_duplicates.
- tests.generated: a subset of key_unique, key_not_null, required_not_null, types_parse, patterns, row_counts \
(normally all of them).
- tests.business: up to three rules, each a condition every row must meet, written over the spec's column \
names (not the headers). The engine runs them on every load. Use only: column names, numbers, 'strings', NULL, \
+ - * /, = != < <= > >=, AND, OR, NOT, IS [NOT] NULL, [NOT] IN (...), BETWEEN x AND y, LIKE 'pat%', and the \
functions ABS, ROUND, COALESCE, UPPER, LOWER, LENGTH, TRIM. Examples: "net_amount = gross_amount - fee_amount", \
"payout_status IN ('Paid', 'Failed', 'Pending')", "gross_amount >= 0". No aggregates, subqueries or joins. \
Only propose a rule every sample row meets. Each has name (snake_case), rule, description and status "to_confirm".

Reply with one JSON object and nothing else, shaped as:
{"spec": <the complete object spec, same keys as the starting draft>,
 "rationale": [<3 to 6 short sentences a reviewer reads: why this key, notable types, patterns and tests>],
 "confidence": {"level": "high" | "medium" | "low", "reason": <one short sentence: what you are least sure of>}}
Rate confidence honestly: low when the key or a type is a guess the sample cannot confirm."""


def read_sample_rows(path: str | Path, limit: int = SAMPLE_ROWS) -> list[dict[str, str]]:
    text = Path(path).read_text(encoding="utf-8-sig")
    rows = []
    for row in csv.DictReader(io.StringIO(text)):
        if any((v or "").strip() for v in row.values()):
            rows.append({k: (v or "") for k, v in row.items() if k is not None})
        if len(rows) >= limit:
            break
    return rows


def _profile_for_prompt(profile: dict[str, Any], guard: sensitive_data.Guard | None = None) -> dict[str, Any]:
    columns = []
    for c in profile["columns"]:
        item = {k: c[k] for k in ("header", "type", "nulls", "distinct", "examples", "max_length", "pattern")}
        if guard is not None:
            item["examples"] = [guard.value(c["header"], v) for v in item["examples"] or []]
        columns.append(item)
    return {"rows_profiled": profile["rows"], "candidate_key_headers": profile["candidate_key"], "columns": columns}


def build_user_message(profile: dict[str, Any], rows: list[dict[str, str]], base_draft: dict[str, Any],
                       guard: sensitive_data.Guard | None = None) -> str:
    """The first message. With a guard, rows and profile examples of flagged columns are masked (D154)."""
    shown = guard.rows(rows) if guard is not None else rows
    return (
        "Column profile:\n" + json.dumps(_profile_for_prompt(profile, guard), indent=1)
        + f"\n\nFirst {len(rows)} sample rows:\n" + json.dumps(shown, indent=1)
        + "\n\nRule-based starting draft:\n" + json.dumps(base_draft, indent=1)
    )


def label_columns(base_draft: dict[str, Any], guard: sensitive_data.Guard,
                  rows: list[dict[str, str]]) -> dict[str, Any]:
    """The draft with a sensitivity label on every column the guard flags by name or values (D154). A label
    already on a column stays; the guard learns it."""
    out = copy.deepcopy(base_draft)
    for c in out["columns"]:
        if c.get("classification"):
            guard.known[c["source"].lower()] = c["classification"]
    labels = guard.classify([c["source"] for c in out["columns"]], rows)
    guard.rows(rows)  # learn every flagged value, so a check message that quotes one can be scrubbed
    proposed = guard.proposed_labels()
    for c in out["columns"]:
        if not c.get("classification") and c["source"] in proposed:
            c["classification"] = labels[c["source"]]
    return out


def keep_labels(spec: dict[str, Any], base_draft: dict[str, Any], scheme: sensitive_data.Scheme) -> dict[str, Any]:
    """The model may raise a column's label, never lower or drop it, and only to a label of the scheme."""
    base = {c["source"]: c.get("classification") for c in base_draft["columns"]}
    for c in spec["columns"]:
        theirs = c.get("classification")
        if theirs not in scheme.labels:
            theirs = None
        c["classification"] = scheme.stricter(base.get(c["source"]), theirs)
        if c["classification"] is None:
            c.pop("classification", None)
    return spec


def extract_json(text: str) -> dict[str, Any]:
    """The reply's JSON object, tolerating a code fence or a sentence around it."""
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", text, re.S)
    candidate = fenced.group(1) if fenced else text[text.find("{"): text.rfind("}") + 1]
    if not candidate:
        raise ValueError("the reply has no JSON object")
    data = json.loads(candidate)
    if not isinstance(data, dict):
        raise ValueError("the reply is not a JSON object")
    return data


def merge_proposal(proposal: dict[str, Any], base_draft: dict[str, Any], headers: list[str]) -> dict[str, Any]:
    """Pin what the person chose, keep only known keys, and check the headers; raises ValueError."""
    spec = proposal.get("spec", proposal)
    if not isinstance(spec, dict):
        raise ValueError("spec must be a JSON object")
    out = copy.deepcopy(base_draft)
    for key in ("description", "key", "key_description", "base", "tests", "columns"):
        if key in spec:
            out[key] = spec[key]
    for key in PINNED_TOP:
        out[key] = base_draft[key]
    source = dict(base_draft["source"])
    if isinstance(spec.get("source"), dict) and spec["source"].get("description"):
        source["description"] = spec["source"]["description"]
    out["source"] = source
    if isinstance(out.get("base"), dict):  # the 1:1 base table is the user's choice, never the model's (D71)
        out["base"] = {**out["base"], "enabled": bool((base_draft.get("base") or {}).get("enabled", False))}
    columns = out.get("columns")
    if not isinstance(columns, list) or not all(isinstance(c, dict) for c in columns):
        raise ValueError("columns must be a list of objects")
    got = [c.get("source") for c in columns]
    if sorted(map(str, got)) != sorted(headers):
        missing = sorted(set(headers) - set(map(str, got)))
        extra = sorted(set(map(str, got)) - set(headers))
        raise ValueError(f"columns must keep every file header exactly once; missing {missing}, unknown {extra}")
    order = {h: i for i, h in enumerate(headers)}
    out["columns"] = sorted(
        ({**c, "time_zone_from": None} for c in columns), key=lambda c: order[c["source"]]
    )
    _follow_renames(out, base_draft)
    if isinstance(out.get("tests"), dict):
        gen = out["tests"].get("generated")
        if isinstance(gen, list):
            out["tests"]["generated"] = [t for t in gen if t in GENERATED_TESTS]
        for test in out["tests"].get("business") or []:
            if isinstance(test, dict):
                test.setdefault("status", "to_confirm")
    return out


def _follow_renames(spec: dict[str, Any], base_draft: dict[str, Any]) -> None:
    """Settings that name a column (the last-changed column, a time's time zone) keep pointing at it when the model
    renames it."""
    was = {c["name"]: c["source"] for c in base_draft["columns"]}
    now = {c["source"]: c.get("name") for c in spec["columns"]}
    zones = {c["source"]: was.get(c.get("time_zone_from")) for c in base_draft["columns"]}
    for c in spec["columns"]:  # PRISM reads the time zone from the file, so the model's answer does not count (D220)
        if zones.get(c["source"]) and c.get("type") == "timestamp":
            c["time_zone_from"] = now[zones[c["source"]]]
    source = spec["source"]
    if source.get("watermark_column") in was:
        source["watermark_column"] = now[was[source["watermark_column"]]]
    window = source.get("window")
    if isinstance(window, dict) and window.get("date_column") in was:
        source["window"] = {**window, "date_column": now[was[window["date_column"]]]}


def check_against_sample(spec: ObjectSpec, rows: list[dict[str, str]]) -> list[str]:
    """Problems the generated tests would hit on the sample itself: types, required blanks, patterns, key."""
    problems: list[str] = []
    for col in spec.columns:
        values = [(r.get(col.source) or "").strip() for r in rows]
        present = [v for v in values if v]
        if col.required and len(present) < len(values):
            problems.append(f"{col.name} is required but the sample has blanks")
        bad = next((v for v in present if not _parses(v, col.type)), None)
        if bad is not None:
            problems.append(f"{col.name}: sample value {bad!r} does not parse as {col.type}")
        if col.pattern:
            rx = re.compile(col.pattern)
            miss = next((v for v in present if not rx.fullmatch(v)), None)
            if miss is not None:
                problems.append(f"{col.name}: sample value {miss!r} does not match pattern {col.pattern}")
    if rows and spec.tests.business:
        typed = [{c.name: _typed(r.get(c.source), c.type) for c in spec.columns} for r in rows]
        for test in spec.tests.business:
            if test.name in NAMED_TESTS:
                continue
            bad = failing_rows(compile_rule(test.rule, {c.name for c in spec.columns}), typed)
            if bad:
                problems.append(f"business test {test.name} fails on {len(bad)} sample rows (first: row {bad[0]})")
    if rows and spec.source.connector == "cdc":
        problems += _cdc_key_problems(spec, rows)
    elif rows:
        sources = [spec.column(k).source for k in spec.key]
        keys = [tuple(r.get(s, "") for s in sources) for r in rows]
        if len(set(keys)) != len(keys):
            problems.append(f"key {spec.key} is not unique in the sample")
    return problems


def _cdc_key_problems(spec: ObjectSpec, rows: list[dict[str, str]]) -> list[str]:
    """CDC sample (D109): several changes per key are expected; two different changes at one key and change
    sequence are not. Before-images share their update's sequence and are left out."""
    from prism.connectors.file_csv.connector import OP_BEFORE_IMAGE, hashed_columns, op_codes

    src = spec.source
    names = {c.name: c.source for c in spec.columns}
    op_src = names.get(src.op_column, src.op_column)
    ops = op_codes(spec)
    order = [names.get(c, c) for c in (src.sequence_column, src.timestamp_column) if c]
    keys = [names[k] for k in spec.key]
    business = sorted(names[c] for c in hashed_columns(spec))  # what the record hash covers, as staging compares
    seen: dict[tuple, set] = {}
    for r in rows:
        raw_op = (r.get(op_src) or "").strip().upper()
        op = ops.get(raw_op, raw_op)
        if op == OP_BEFORE_IMAGE:
            continue
        at = next((r.get(c) for c in order if (r.get(c) or "").strip()), "")
        seen.setdefault((tuple(r.get(k, "") for k in keys), at), set()).add(
            (op, tuple((r.get(c) or "").strip() for c in business)))
    if any(len(v) > 1 for v in seen.values()):
        return [f"key {spec.key} with change sequence {src.sequence_column} is not unique in the sample"]
    return []


def _typed(value: str | None, type_name: str) -> Any:
    try:
        return parse_value(value, type_name)
    except ParseError:
        return None


def _parses(value: str, type_name: str) -> bool:
    try:
        parse_value(value, type_name)
    except ParseError:
        return False
    return True


def _errors(exc: ValidationError) -> list[str]:
    return [f"{'.'.join(str(p) for p in e['loc']) or 'spec'}: {e['msg']}" for e in exc.errors()]


def draft_with_ai(llm: llm_mod.LLMSettings, profile: dict[str, Any], rows: list[dict[str, str]],
                  base_draft: dict[str, Any], check_rows: list[dict[str, str]] | None = None,
                  guard: sensitive_data.Guard | None = None) -> dict[str, Any]:
    """Return {"spec", "drafter", "rationale", "confidence", "notice", "model", "tries", "guard"}; never raises for
    model problems. `confidence` (D153) is set for an AI draft: PRISM's own checks set the level, the model's own
    rating can only lower it.

    `rows` (a few) go to the model, masked by the guard (D154); `check_rows` (the profiled rows, default `rows`)
    are used to label columns and check the draft locally, and never leave the machine.
    """
    check_rows = rows if check_rows is None else check_rows
    guard = guard or sensitive_data.Guard()
    base_draft = label_columns(base_draft, guard, check_rows)
    info: dict[str, Any] = {"model": llm.model_id, "provider": llm.provider, "rationale": [], "tries": 0}
    headers = [c["header"] for c in profile["columns"]]
    messages: list[dict[str, Any]] = [{"role": "user",
                                       "content": build_user_message(profile, rows, base_draft, guard)}]
    with ai_log.scope(feature="object_draft"):
        result = _draft_loop(llm, info, messages, headers, base_draft, check_rows, guard)
    if result["drafter"] == "ai":
        own = ai_review.model_signal(result.pop("own_confidence", None))
        result["confidence"] = ai_review.draft_confidence(result["spec"], profile, len(check_rows), result["tries"],
                                                          own)
    result["guard"] = guard.report()
    return result


def _draft_loop(llm: llm_mod.LLMSettings, info: dict[str, Any], messages: list[dict[str, Any]], headers: list[str],
                base_draft: dict[str, Any], check_rows: list[dict[str, str]],
                guard: sensitive_data.Guard) -> dict[str, Any]:
    problem = ""
    for attempt in range(1, MAX_TRIES + 1):
        info["tries"] = attempt
        try:
            reply = llm_mod.complete(llm, SYSTEM_PROMPT, messages)
        except llm_mod.LLMUnavailable as exc:
            return {**info, "spec": base_draft, "drafter": "rules",
                    "notice": f"AI draft unavailable: {exc} Showing the rule-based draft instead."}
        try:
            proposal = extract_json(reply)
            spec = keep_labels(merge_proposal(proposal, base_draft, headers), base_draft, guard.scheme)
            sample_problems = check_against_sample(ObjectSpec.model_validate(spec), check_rows)
            if sample_problems:
                raise ValueError("; ".join(sample_problems))
        except ValidationError as exc:
            problem = "; ".join(_errors(exc))
            ai_log.result("retried" if attempt < MAX_TRIES else "dropped", problem)
        except (ValueError, KeyError, TypeError) as exc:
            problem = str(exc)
            ai_log.result("retried" if attempt < MAX_TRIES else "dropped", problem)
        else:
            ai_log.result("used")
            rationale = proposal.get("rationale") or []
            if isinstance(rationale, str):
                rationale = [rationale]
            info["rationale"] = [str(r) for r in rationale if str(r).strip()][:8]
            return {**info, "spec": spec, "drafter": "ai", "notice": None,
                    "own_confidence": proposal.get("confidence")}
        messages += [
            {"role": "assistant", "content": reply},
            {"role": "user", "content": f"That draft does not validate: {guard.text(problem)}. Reply with the "
                                        "corrected JSON object only."},
        ]
    return {**info, "spec": base_draft, "drafter": "rules",
            "notice": f"The AI draft did not validate after {MAX_TRIES} tries ({problem}). "
                      "Showing the rule-based draft instead."}
