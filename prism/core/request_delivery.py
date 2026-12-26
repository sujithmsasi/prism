"""The request agent after the spec: plan, build, verify and review (D136).

- Plan: plan.md from the organisation's template, with a Checks table that says how each acceptance line of the
  spec is checked (a model test, a query on the output, or a person). The table is the source of truth: Verify
  reads it back from the accepted plan.md, so a person's correction counts.
- Build: the modelling agent (D52) drafts the model from the request and saves it as a model draft; build.md
  records what changed (the diff against the published model), the SQL and the preview.
- Verify: core builds the draft on the local engine and runs every check. A query check runs on the output only,
  in a DuckDB connection with external access switched off. A line a machine cannot check waits for a person.
  test-record.md says PASS, FAIL or NOT OBSERVED per line.
- Review: rules (and the LLM, when connected) read the model against the standards; serious findings become flags
  a reviewer must clear, and review.md lists them with the evidence.

With no LLM connection every step still runs on rules and says so.
"""

from __future__ import annotations

import difflib
import re
from datetime import UTC, datetime
from typing import Any

from prism.core import ai_log, asked_changes, context_budget, grounding, llm as llm_mod, model_agent, model_steps
from prism.core import model_history, modelling, request_agent
from prism.core.ai_draft import extract_json
from prism.core.config import Settings
from prism.core.model_spec import ModelSpec, SqlStep, model_sql

HOW = ("test", "sql", "person")
TESTS = ("key_unique", "key_not_null", "row_counts")
# Checks core runs on a request's output that are not model tests (they read values or column names)
REQUEST_TESTS = {"no_card_numbers": "no output value looks like a full card number (13 to 19 digits that pass the "
                                    "card check digit)",
                 "no_unmasked_personal_columns": "every column with a personal name (email, phone, card number, "
                                                 "person's name) is blank or masked"}
CARD_NUMBER = re.compile(r"(?<!\d)\d{13,19}(?!\d)")
# Columns named like these hold a business's name, a token or a masked value, not a person's details.
NOT_PERSONAL = re.compile(r"(^|_)(merchant|company|account_holder_type|product|bank|file|table|column|scheme|store|"
                          r"shop|brand|event|report|job|model|step|region|country|currency)_name$|"
                          r"_(token|hash|masked|mask|last4|last_four|id|ref|reference)$")
MASKED = re.compile(r"[*xX#\u2022]{3,}")
HASHED = re.compile(r"^[0-9a-f]{32}$|^[0-9a-f]{40}$|^[0-9a-f]{64}$")
SIMPLE_CHECK = re.compile(r"^\s*select\s+\*\s+from\s+(?:output|\w+__new)\s+where\s+(.+?)\s*;?\s*$", re.I | re.S)
MAX_REPORT_COLUMNS = 12
ROW = re.compile(r"^\|\s*(A\d+)\s*\|(.*)\|\s*$")
MAX_FAIL_ROWS = 1000
EXAMPLE_TRIES = 3  # one draft and at most two corrections (D145)

PLAN_SYSTEM = """You are the delivery agent inside PRISM, an AI-native data platform. Write plan.md for building \
the model described by the accepted spec below, from the organisation's template. A reviewer reads and accepts \
your plan. Rules:
- Keep every template heading. Steps are short and ordered.
- The Checks table has one row per acceptance line of the spec, same numbers. How is one of: test (Check is one of \
key_unique, key_not_null, row_counts, no_card_numbers, no_unmasked_personal_columns, or the name of a business rule the build will add), sql (Check is one SELECT \
over the table named output, in backticks, that returns the rows breaking the line; no rows means it holds; \
output columns only, no files; write it as SELECT * FROM output WHERE <condition> when you can, so the build turns \
it into a model rule that runs on every local run. For a change to a model that is live, the query may also read \
<model>__published, the version live now, to compare old and new) or person (Check says what the person looks at).
- Prefer test or sql; use person only when no query can show it (a schedule, a comparison with another system).

Template:
{template}

Reply with one JSON object and nothing else: {{"plan_markdown": "<the full plan.md>"}}"""

REVIEW_SYSTEM = """You are the reviewer agent inside PRISM. Review a model built for a request against the \
organisation's standards before a person approves it. Look for: a key that does not match the grain, amounts \
that are not decimal, timestamps not in UTC, personal or card data in the output, business rules still to \
confirm, columns the spec asks for that are missing, and anything the acceptance lines need that the SQL does \
not do. Do not repeat findings already listed.
Write for anyone: very simple English, short sentences. Name a table by its object name from the model's inputs \
(ref), never by its short alias in the SQL. For each finding, add a suggestion: one sentence that says what to \
change in the model and why, so a person can accept it with one click.
Reply with one JSON object and nothing else:
{"findings": [{"severity": "high|medium|low", "text": "<one sentence>", "suggestion": "<one sentence>"}], \
"summary": "<two sentences>"}"""


# A later look at the same model (D168): the agent sees what changed and what people already decided, so it does
# not start again from scratch and raise new points about parts nobody touched.
CHANGE_REVIEW = """This is a later look at a model you reviewed before. "Changed since the last review" shows the lines \
that changed (- old, + new). Only report a problem in a changed line, or a change a person asked for that the \
model does not make yet. Never raise a point listed under "Already decided". If nothing that changed has a \
problem, reply with no findings."""

OPEN_POINTS = """"Open points" are points you raised before that nobody has decided yet. For each one, read the model \
as it is now and say if the problem is gone. Add this to the JSON object: "points": [{"id": "<id>", "fixed": true or \
false, "why": "<one sentence: what in the model shows it>"}]. Say true only when a changed line solves the problem. If \
you are not sure, say false. Do not raise an open point again under "findings"."""

_IDENT = re.compile(r"[a-z_][a-z0-9_]*")


def name_tables(text: str, inputs: list[Any]) -> str:
    """Put the real table name where a text uses an input's short SQL alias (for example `arpr`)."""
    for inp in inputs:
        alias, ref = getattr(inp, "alias", None), getattr(inp, "ref", None)
        if not alias or not ref or alias == ref:
            continue
        text = text.replace(f"`{alias}`", f"`{ref}`")
        if len(alias) >= 3:
            text = re.sub(rf"(?<![\w'`.]){re.escape(alias)}(?![\w`])", ref, text)
    return text


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds")


def acceptance_lines(spec_md: str) -> list[dict[str, str]]:
    """Rows of the spec's Acceptance table: {id, text} where text is 'given; when; then'."""
    out = []
    for line in (spec_md or "").splitlines():
        m = ROW.match(line.strip())
        if not m:
            continue
        cells = [c.strip() for c in m.group(2).split("|")]
        text = "; ".join(c for c in cells if c) if len(cells) > 1 else cells[0]
        out.append({"id": m.group(1), "text": text, "then": cells[-1] if cells else text})
    return out


def parse_checks(plan_md: str) -> list[dict[str, Any]]:
    """The Checks table of plan.md: {id, text, how, check}. Unknown How values become person."""
    out = []
    section = ""
    for line in (plan_md or "").splitlines():
        if line.startswith("## "):
            section = line[3:].strip().lower()
            continue
        m = ROW.match(line.strip())
        if section != "checks" or not m:
            continue
        cells = [c.strip() for c in m.group(2).split("|")]
        if len(cells) < 3:
            continue
        text, how, check = cells[0], cells[1].lower(), "|".join(cells[2:]).strip()
        check = check[1:-1].strip() if check.startswith("`") and check.endswith("`") else check
        out.append({"id": m.group(1), "text": text, "how": how if how in HOW else "person", "check": check})
    return out


# Plan -------------------------------------------------------------------------------------------------

def _rule_check(line: dict[str, str]) -> tuple[str, str]:
    then = line["then"].lower()
    if re.search(r"\b(unique|no two rows|share the key|one row per)\b", then):
        return "test", "key_unique"
    if re.search(r"\b(empty key|has a key|key is not null)\b", then):
        return "test", "key_not_null"
    if re.search(r"\b(personal|unmasked)\b", then):
        return "test", "no_unmasked_personal_columns"
    if re.search(r"\b(card number|never appears)\b", then):
        return "test", "no_card_numbers"
    if re.search(r"\b(not empty|at least one row|has rows)\b", then):
        return "test", "row_counts"
    return "person", f"Look at the output and confirm: {line['then']}"


def rules_plan(req: dict[str, Any]) -> str:
    lines = acceptance_lines(req["current"].get("spec") or "")
    layer = req.get("layer") or "base"
    model = req.get("model") or req.get("model_name")
    skill = request_agent.LAYER_SKILL.get(layer, "conform_and_join")
    steps = [f"1. {'Change' if req.get('model') else 'Draft'} model `{model}` with the agent and the {skill} skill, "
             f"from the request's words, the spec's design and its inputs ({', '.join(req.get('inputs') or []) or 'to name'}).",
             "2. Save it as a model draft; a person can review it as Visual, SQL or Steps on the Models page.",
             "3. Verify: build the draft on the local engine and run every check below.",
             "4. Review: check the model against the standards, then a person who did not write it approves."]
    rows = ["How each acceptance line is checked in Verify. How is test (a model test), sql (a query on the output "
            "that returns the rows breaking the line; none returned means it holds) or person (someone looks and "
            "confirms).", "", "| # | Acceptance | How | Check |", "|---|---|---|---|"]
    for line in lines or [{"id": "A1", "text": "the key is unique", "then": "the key is unique"}]:
        how, check = _rule_check(line)
        shown = f"`{check}`" if how in ("test", "sql") else check
        rows.append(f"| {line['id']} | {line['then'].replace('|', '/')} | {how} | {shown} |")
    sections = {"Steps": steps, "Checks": rows,
                "Risks": ["- Checks run on synthetic rows where an input has no loaded data; a person confirms "
                          "anything a query cannot show."]}
    meta = {"Spec": request_agent.accepted_line(req, "spec"),
            "Model": f"{model} ({layer})"}
    return request_agent._fill("plan", req["title"], sections, meta)


def draft_plan(settings: Settings, llm: llm_mod.LLMSettings, req: dict[str, Any], note: str | None = None
               ) -> dict[str, Any]:
    status = llm_mod.status(llm)
    if status["available"]:
        try:
            system = PLAN_SYSTEM.format(template=request_agent.template("plan")["body"])
            name = req.get("model") or req.get("model_name") or "model"
            plan_tables = ["output", f"{name}__new"] + ([f"{name}__published"] if req.get("model") else [])
            user = (f"Accepted spec.md:\n{req['current'].get('spec', '')}\n\nModel: {req.get('model') or req.get('model_name')}"
                    f" ({req.get('layer')}), inputs: {', '.join(req.get('inputs') or [])}"
                    + (f"\n\nReviewer note for this redraft: {note}" if note else ""))
            messages: list[dict[str, Any]] = [{"role": "user", "content": user}]
            with ai_log.scope(feature="plan"):
                for attempt in (1, 2):
                    text = llm_mod.complete(llm, system, messages)
                    reply = extract_json(text)
                    plan = str(reply.get("plan_markdown") or "").strip()
                    missing = [h for h in request_agent._headings(request_agent.template("plan")["body"])
                               if f"## {h}" not in plan]
                    if not plan or missing:
                        ai_log.result("dropped", f"the plan misses headings: {', '.join(missing) or 'all'}")
                        raise ValueError(f"the plan misses headings: {', '.join(missing) or 'all'}")
                    checks = parse_checks(plan)
                    if not checks:
                        ai_log.result("dropped", "the plan has no Checks rows")
                        raise ValueError("the plan has no Checks rows")
                    # Grounding (D145): a check query reads the output only. Its columns are checked once the
                    # build has made the output.
                    wrong = [f"{c['id']}: {w}" for c in checks if c["how"] == "sql"
                             for w in grounding.table_problems(c["check"].strip("` "), plan_tables, "The check")]
                    if not wrong:
                        ai_log.result("used")
                        plan = request_agent.set_meta(plan, "Spec", request_agent.accepted_line(req, "spec"))
                        return {"drafter": "ai", "notice": None, "plan": plan + "\n"}
                    if attempt == 2:
                        ai_log.result("dropped", "; ".join(wrong))
                        raise ValueError("its checks read other tables: " + "; ".join(wrong))
                    ai_log.result("retried", "; ".join(wrong))
                    messages += [{"role": "assistant", "content": text},
                                 {"role": "user", "content": "These checks do not match the rules: " + "; ".join(wrong)
                                  + " Reply with the corrected JSON object only."}]
        except (llm_mod.LLMUnavailable, ValueError, KeyError, TypeError) as exc:
            notice = f"AI delivery agent unavailable ({str(exc).rstrip('.')}). The rule-based agent wrote this plan."
    else:
        notice = f"AI delivery agent unavailable: {status['reason']} The rule-based agent wrote this plan."
    return {"drafter": "rules", "notice": notice, "plan": rules_plan(req)}


# Build ------------------------------------------------------------------------------------------------

INTENT_NOT_FOR_BUILD = ("Not in this intent", "Open questions")
SPEC_NOT_FOR_BUILD = ("Risks and rollback", "Not in this spec", "Standards applied")


def _prompt(req: dict[str, Any], current: ModelSpec | None, note: str | None,
            earlier: ModelSpec | None = None, numbered: bool = False) -> str:
    """`numbered`: the note has points with a number (F2, A3), and the agent answers each one by it (D208)."""
    answers = "\n".join(f"- {q['text']} {q['answer']}" for q in req.get("questions", []) if q.get("answer"))
    # The parts of intent and spec that shape the SQL; the rest (dates, open questions, rollback) is left out (D151).
    intent = context_budget.sections(req["current"].get("intent") or "", INTENT_NOT_FOR_BUILD)
    spec = context_budget.sections(req["current"].get("spec") or "", SPEC_NOT_FOR_BUILD)
    parts = [f"Request {req['id']}: {req['title']}", "", "Accepted intent:", intent, "", "Accepted spec:", spec]
    if answers:
        parts += ["", "Answers from the originator:", answers]
    if current is not None and current.build.mode == "sql" and current.build.sql:
        parts += ["", "This is a change to an existing model. Its current SQL (keep what the request does not change):",
                  current.build.sql]
    elif earlier is not None and earlier.build.mode != "steps":
        parts += ["", "Your earlier draft of this model. Its SQL (keep what the changes below do not touch):",
                  model_sql(earlier)]
    if note:
        parts += ["", "Changes to make. Fix this in the new draft, and say in \"changes\" what you did with each "
                      + ("one. Give every numbered change its own entry, and start its \"change\" with that number "
                         f"(such as F2 or A3):\n{note}" if numbered else f"one: {note}"),
                  "Keep the checks (business rules) the model already has. Do not add new checks unless a change "
                  "asks for one: each new check is one more point the reviewer must decide."]
    return "\n".join(parts)


_NAME = re.compile(r"`([a-z_][a-z0-9_]*)`")
_REMOVAL = re.compile(r"\b(remove|removes|removed|drop|drops|delete|leave out|take out|without|no longer|stop)\b", re.I)


def change_scope(spec: ModelSpec) -> tuple[str, set[str]]:
    """What a change check reads (D167): the model's SQL, or every step of a multi-step model, and the names it
    does not look for in that SQL because they name a table, not a column: the inputs, the model and its steps."""
    skip = {i.ref for i in spec.inputs} | {i.alias for i in spec.inputs if i.alias} | {spec.model}
    if spec.build.mode != "steps":
        return model_sql(spec), skip
    skip |= {st.name for st in spec.build.steps}
    parts = [st.sql if isinstance(st, SqlStep) else " ".join(_values(st.model_dump(exclude_none=True)))
             for st in spec.build.steps]
    return "\n".join(parts), skip


def _values(data: Any) -> list[str]:
    """The text values of a step (its expressions and column names), not its field names."""
    if isinstance(data, dict):
        return [v for value in data.values() for v in _values(value)]
    if isinstance(data, list):
        return [v for value in data for v in _values(value)]
    return [str(data)] if isinstance(data, str) else []


def check_changes(changes: list[dict[str, Any]], sql: str, columns: list[str], tables: set[str]
                  ) -> list[dict[str, Any]]:
    """The agent's word on each change, checked against the model it saved: a change it calls made (or already in
    place) that names a column in backticks which is nowhere in the new SQL or output is Not made, with the name.
    Removals are not looked for, and table names are skipped."""
    text = f"{sql}\n{' '.join(columns)}".lower()
    out = []
    for c in changes:
        names = [n for n in dict.fromkeys(_NAME.findall(c.get("change") or "")) if n not in tables]
        if c.get("done") in ("yes", "already") and names and not _REMOVAL.search(c.get("change") or ""):
            gone = [n for n in names if not re.search(rf"\b{re.escape(n)}\b", text)]
            if gone:
                c = {**c, "done": "no", "how": "The agent said it made this, but "
                     + ", ".join(f"`{n}`" for n in gone) + " is not in the new model."}
        out.append(c)
    return out


def unique_name(settings: Settings, domain: str, name: str) -> str:
    taken = set(modelling.model_names(settings, domain))
    if name not in taken:
        return name
    n = 2
    while f"{name}_{n}" in taken:
        n += 1
    return f"{name}_{n}"


def rule_name(req: dict[str, Any], line_id: str) -> str:
    return f"{req['id'].lower().replace('-', '')}_{line_id.lower()}"


def request_rules(req: dict[str, Any], checks: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Plan checks written as SELECT * FROM output WHERE <breaks> become active model rules NOT (<breaks>), so
    every local run of the model checks them, not only this request's Verify."""
    out = []
    for c in checks:
        m = SIMPLE_CHECK.match(c["check"]) if c["how"] == "sql" else None
        if m and ";" not in m.group(1):
            out.append({"name": rule_name(req, c["id"]), "rule": f"NOT ({m.group(1).strip()})", "status": "active",
                        "description": f"{req['id']} {c['id']}: {c['text']}"})
    return out


def _with_request_checks(spec: dict[str, Any], req: dict[str, Any], checks: list[dict[str, Any]]) -> dict[str, Any]:
    """Add the request's rules and the model tests its plan names; rules from an earlier build are replaced."""
    tests = dict(spec.get("tests") or {})
    prefix = rule_name(req, "")
    business = [r for r in tests.get("business") or [] if not str(r.get("name", "")).startswith(prefix)]
    business += request_rules(req, checks)
    generated = list(tests.get("generated") or TESTS)
    for c in checks:
        if c["how"] == "test" and c["check"] in TESTS and c["check"] not in generated:
            generated.append(c["check"])
    tests["business"], tests["generated"] = business, generated
    return {**spec, "tests": tests}


def _keep_rules(before: ModelSpec | None, spec: dict[str, Any]) -> dict[str, Any]:
    """A rebuild keeps the model's checks with the names and status people already decided on; the agent's
    rules are added only when they check something new. Otherwise each rebuild renames the same checks, and
    every review asks about them again."""
    if before is None or not before.tests.business:
        return spec
    norm = lambda text: re.sub(r"\s+", " ", str(text)).strip().lower()  # noqa: E731
    kept = [r.model_dump(exclude_none=True) for r in before.tests.business]
    names, exprs = {r["name"] for r in kept}, {norm(r["rule"]) for r in kept}
    tests = dict(spec.get("tests") or {})
    added = [r for r in tests.get("business") or [] if r.get("name") not in names and norm(r.get("rule")) not in exprs]
    tests["business"] = kept + added
    return {**spec, "tests": tests}


def _keep_examples(settings: Settings, domain: str, name: str, spec: dict[str, Any]) -> dict[str, Any]:
    """A rebuild keeps the worked examples the last build wrote: they state what the model must do, so they
    check the new draft instead of being written again."""
    try:
        before, _ = modelling.load_model(settings, domain, name)
    except Exception:  # noqa: BLE001 - a new model has nothing to keep
        return spec
    tests = dict(spec.get("tests") or {})
    have = {e.get("name") for e in tests.get("examples") or []}
    kept = [e.model_dump(exclude_none=True) for e in before.tests.examples if e.name not in have]
    if kept:
        tests["examples"] = list(tests.get("examples") or []) + kept
        spec = {**spec, "tests": tests}
    return spec


def build_model(settings: Settings, llm: llm_mod.LLMSettings, req: dict[str, Any], note: str | None = None,
                checks: list[dict[str, Any]] | None = None, asked: list[dict[str, Any]] | None = None
                ) -> dict[str, Any]:
    """Draft the model with the modelling agent and save it as a model draft. The plan's checks go into the model
    as tests and rules (see request_rules). `asked` are the changes in the note, one point each (asked_changes);
    without it the note is one change. Returns the build record."""
    asked = asked or ([asked_changes.own_words(note)] if note else [])
    domain, layer = req["domain"], req.get("layer") or "base"
    current: ModelSpec | None = None
    if req.get("model"):
        current = modelling.load_model(settings, domain, req["model"])[0]
        name = current.model
        layer = current.layer
        if current.build.mode == "steps":
            return {"ok": False, "model": name, "drafter": None, "notice": None, "time": _now(),
                    "error": f"{name} is a multi-step model; change its steps on the Models page, then mark the "
                             "build ready."}
        inputs = [{"ref": i.ref, "alias": i.alias, "kind": i.kind} for i in current.inputs]
    else:
        name = req.get("built_model") or unique_name(settings, domain, req.get("model_name") or "new_model")
        kinds = {i["ref"]: i["kind"] for i in request_agent.domain_catalog(settings, domain)}
        inputs = [{"ref": r, "kind": kinds.get(r, "object")} for r in req.get("inputs") or [] if r in kinds]
        if not inputs:
            return {"ok": False, "model": name, "drafter": None, "notice": None, "time": _now(),
                    "error": "The request names no loaded inputs; name them in a note and rebuild."}
    skill = request_agent.LAYER_SKILL.get(layer, "conform_and_join")
    earlier = _earlier_draft(settings, domain, name) if current is None and req.get("built_model") else None
    try:
        out = model_agent.draft_model(settings, llm, domain, name, layer, inputs, skill,
                                      _prompt(req, current, note, earlier if note else None,
                                              numbered=any(p["id"] for p in asked)))
    except Exception as exc:  # noqa: BLE001 - a build problem is reported on the request, never a server error
        return {"ok": False, "model": name, "drafter": None, "notice": None, "time": _now(),
                "error": f"The agent could not draft the model: {exc}"}
    spec = out["spec"]
    notice = out["notice"]
    ai_down = ai_down_reason(out)
    sql_kept = out["drafter"] != "ai" and (current is not None or (earlier is not None and bool(note)))
    changes = out.get("changes") or []
    if note and out["drafter"] != "ai":
        kept_sql = current is not None or earlier is not None
        changes = [{**p, "done": "no", "how": asked_changes.NOT_USED + (asked_changes.SQL_KEPT if kept_sql else "")}
                   for p in asked]
    if earlier is not None and out["drafter"] != "ai" and note:
        # A rebuild with a note needs the AI agent. The rules can only write a fresh model from the inputs, which
        # would quietly drop the note and earlier work, so keep the draft and say the change was not made.
        spec = earlier.model_dump(exclude_none=True)
        notice = (f"{NO_ANSWER}, so the changes you asked for were not made. The model is kept as it was. "
                  f"{_why_no_ai(out)}").strip()
    elif current is not None and out["drafter"] != "ai":
        # The rule-based drafter writes a model from the inputs; it cannot edit existing SQL. Keep the model as it
        # is, add the request's tests, and say so, rather than replace working SQL with a generic draft.
        spec = current.model_dump(exclude_none=True)
        notice = (f"{NO_ANSWER}, so the model's SQL is kept as it is. {_why_no_ai(out)} Only the request's tests are "
                  f"added. You can make the change on the model page: save it, then press Use this model in {req['id']} "
                  "there.")
    elif current is not None:  # keep what the agent does not draft (owner, load, params, schedule ...)
        spec = {**current.model_dump(exclude_none=True), **{k: v for k, v in spec.items() if k in
                ("build", "key", "tests", "description", "agent")}}
    elif earlier is not None:  # a rebuild of a new model keeps what an engineer set on the first draft
        mine = earlier.model_dump(exclude_none=True)
        spec = {**spec, **{k: mine[k] for k in ("owner", "freshness_tier", "refresh", "day_check", "master_type",
                                                "surrogate_key", "surrogate_key_type", "links", "codes") if k in mine}}
        if earlier.keeps_history:  # it needs its load
            spec |= {k: mine[k] for k in ("history", "versions", "load") if k in mine}
    else:
        spec = model_history.answered(settings, domain, spec, request_agent.analyse(settings, req)["answers"].get("history"))
    spec["description"] = spec.get("description") or req["title"]
    spec = _keep_rules(current or earlier, spec)
    spec = _keep_examples(settings, domain, name, spec)
    spec = _with_request_checks(spec, req, checks or [])
    try:
        modelling.save_model(settings, domain, spec)
    except (modelling.ModelError, ValueError) as exc:
        return {"ok": False, "model": name, "drafter": out["drafter"], "notice": notice, "time": _now(),
                "error": f"The draft could not be saved: {exc}"}
    preview = out["preview"]
    drafted = spec.get("build") == out["spec"].get("build")  # else the earlier SQL was kept, and the preview is not of it
    if changes and out["drafter"] == "ai":
        # The agent's own words are checked, before they go to the points: a fix such as "rename `x` to `y`" names a
        # column that is rightly gone.
        sql, skip = change_scope(modelling.load_model(settings, domain, name)[0])
        changes = check_changes(changes, sql, [c["name"] for c in preview.get("columns") or []], skip)
    if out["drafter"] == "ai":
        changes = asked_changes.with_answers(asked, changes)
    notice = " ".join(x for x in (notice, _rule_names_notice(req, spec, preview),
                                  _old_checks_notice(req, spec, preview) if drafted else None) if x) or None
    return {"ok": bool(preview.get("ok")), "model": name, "drafter": out["drafter"], "notice": notice, "ai_down": ai_down,
            "ai_answered": llm_mod.answered(ai_down), "by_point": True,
            "changes": changes, "sql_kept": sql_kept,
            "time": _now(), "error": None if preview.get("ok") else (preview.get("error") or "the draft does not build"),
            "yaml": modelling.dump_model(modelling.load_model(settings, domain, name)[0])}


def _rule_names_notice(req: dict[str, Any], spec: dict[str, Any], preview: dict[str, Any]) -> str | None:
    """Grounding (D145): the plan's check queries became model rules; say plainly when one names a column the
    built output does not have, so a person fixes the plan line instead of reading an engine error later."""
    if not preview.get("ok"):
        return None
    prefix = rule_name(req, "")
    rules = [r for r in (spec.get("tests") or {}).get("business") or [] if str(r.get("name", "")).startswith(prefix)]
    wrong = grounding.model_problems([], rules, [c["name"] for c in preview.get("columns") or []])
    return ("Some plan checks name columns the model does not give: " + " ".join(wrong)) if wrong else None


def _old_checks_notice(req: dict[str, Any], spec: dict[str, Any], preview: dict[str, Any]) -> str | None:
    """The checks of an earlier build that use columns this build does not have (D201). They stay until a person
    removes them: a check can be right and the column missing by mistake."""
    columns = [c["name"] for c in preview.get("columns") or []]
    if not preview.get("ok") or not columns:
        return None
    tests, have = spec.get("tests") or {}, {c.lower() for c in columns}
    old = [str(r["name"]) for r in tests.get("business") or [] if grounding.missing_columns(str(r.get("rule") or ""), columns)
           and not str(r["name"]).startswith(rule_name(req, ""))]
    old += [str(e["name"]) for e in tests.get("examples") or []
            if {str(c).lower() for row in e.get("expect") or [] for c in row} - have]
    if not old:
        return None
    return (f"These older checks use columns that this build does not have: {', '.join(old)}. A run stops on them. "
            "Remove them in the Verify step of the model page, or ask for the columns back.")


NO_ANSWER = "The AI gave no answer that PRISM could use"


def _why_no_ai(out: dict[str, Any]) -> str:
    """The reason in the drafter's notice, without its words about a rule-based model that is not used here."""
    why = (out.get("notice") or "").removeprefix("AI draft unavailable:")
    return why.replace("Showing the rule-based suggestion instead.", "").strip()


def ai_down_reason(out: dict[str, Any]) -> str | None:
    """Why the agent fell back to the rules because the AI could not be reached, or None."""
    notice = out.get("notice") or ""
    if out.get("drafter") == "ai" or "unavailable" not in notice.lower():
        return None
    reason = notice.split(":", 1)[1] if ":" in notice else notice
    return reason.replace("Showing the rule-based suggestion instead.", "").strip()


def _earlier_draft(settings: Settings, domain: str, model: str) -> ModelSpec | None:
    try:
        spec, status = modelling.load_model(settings, domain, model)
    except Exception:  # noqa: BLE001 - no earlier draft
        return None
    return spec if status == "draft" else None


def _published_yaml(settings: Settings, domain: str, model: str) -> str | None:
    try:
        spec, status = modelling.load_model(settings, domain, model, prefer_draft=False)
    except Exception:  # noqa: BLE001 - a new model has no published copy
        return None
    return modelling.dump_model(spec) if status != "draft" else None


def _published_spec(settings: Settings, domain: str, model: str) -> ModelSpec | None:
    try:
        spec, status = modelling.load_model(settings, domain, model, prefer_draft=False)
    except Exception:  # noqa: BLE001 - a new model has no published copy
        return None
    return spec if status != "draft" else None


def _sql_of(settings: Settings, spec: ModelSpec | None) -> str:
    if spec is None:
        return ""
    try:
        return modelling.planned_sql(settings, spec) or ""
    except Exception:  # noqa: BLE001
        return ""


def _diff(before: str, after: str, a: str, b: str) -> list[str]:
    return list(difflib.unified_diff(before.splitlines(), after.splitlines(), a, b, lineterm="", n=2))


def _schema(table) -> list[dict[str, str]]:
    return [{"name": f.name, "type": modelling.spec_type(f.type)} for f in table.schema]


def _row_changes(before, after, key: list[str]) -> dict[str, Any]:
    """Compare two outputs built from the same inputs, by key: rows only in one, rows whose values differ."""
    names_b, names_a = set(before.schema.names), set(after.schema.names)
    if not key or not set(key) <= names_b or not set(key) <= names_a:
        return {"compared": False, "reason": "the key changed, so rows are not compared one to one"}
    common = [c for c in after.schema.names if c in names_b and c not in key and c not in ("created_ts", "updated_ts")]
    q = modelling._q
    on = " AND ".join(f"b.{q(k)} IS NOT DISTINCT FROM a.{q(k)}" for k in key)
    con = modelling._connect()
    try:
        con.register("b", before)
        con.register("a", after)
        con.execute("SET enable_external_access = false")
        added = con.execute(f"SELECT count(*) FROM a WHERE NOT EXISTS (SELECT 1 FROM b WHERE {on})").fetchall()[0][0]
        removed = con.execute(f"SELECT count(*) FROM b WHERE NOT EXISTS (SELECT 1 FROM a WHERE {on})").fetchall()[0][0]
        per_column: dict[str, int] = {}
        changed = 0
        if common:
            diffs = ", ".join(f"count(*) FILTER (WHERE CAST(b.{q(c)} AS VARCHAR) IS DISTINCT FROM CAST(a.{q(c)} AS VARCHAR))"
                              for c in common)
            any_diff = " OR ".join(f"CAST(b.{q(c)} AS VARCHAR) IS DISTINCT FROM CAST(a.{q(c)} AS VARCHAR)" for c in common)
            row = con.execute(f"SELECT {diffs}, count(*) FILTER (WHERE {any_diff}) FROM b JOIN a ON {on}").fetchall()[0]
            per_column = {c: int(n) for c, n in zip(common, row[:-1]) if n}
            changed = int(row[-1])
    finally:
        con.close()
    top = sorted(per_column.items(), key=lambda kv: -kv[1])[:MAX_REPORT_COLUMNS]
    return {"compared": True, "added": int(added), "removed": int(removed), "changed": changed,
            "unchanged": int(after.num_rows) - int(added) - changed,
            "changed_columns": [{"name": c, "rows": n} for c, n in top]}


def _impact(settings: Settings, domain: str, model: str, removed: list[str], changed: list[str]) -> dict[str, Any]:
    """Who reads this model and which of their SQL mentions a column this build removes or changes."""
    downstream = []
    for user in modelling.model_users(settings, domain, model):
        kind, _, name = user.partition(" ")
        entry: dict[str, Any] = {"kind": kind, "name": name, "uses_removed": [], "uses_changed": []}
        if kind == "model":
            try:
                spec, _ = modelling.load_model(settings, domain, name)
                text = modelling.planned_sql(settings, spec).lower()
            except Exception:  # noqa: BLE001
                text = ""
            words = set(re.findall(r"[a-z_][a-z0-9_]*", text))
            entry["uses_removed"] = [c for c in removed if c.lower() in words]
            entry["uses_changed"] = [c for c in changed if c.lower() in words]
        downstream.append(entry)
    return {"downstream": downstream,
            "note": "Readers outside PRISM (reports, extracts) are not known to PRISM; the published table name "
                    "does not change."}


def _luhn(digits: str) -> bool:
    """The check digit every payment card number carries; most reference numbers of the same length fail it."""
    total = 0
    for i, ch in enumerate(reversed(digits)):
        d = int(ch)
        if i % 2:
            d = d * 2 - 9 if d > 4 else d * 2
        total += d
    return total % 10 == 0


def looks_like_card_number(value: Any) -> bool:
    text = str(value).replace(" ", "").replace("-", "")
    return any(_luhn(m.group(0)) for m in CARD_NUMBER.finditer(text))


def card_number_hits(output) -> dict[str, int]:
    """How many values in each column look like a full card number."""
    hits: dict[str, int] = {}
    for f in output.schema:
        n = sum(1 for v in output.column(f.name).to_pylist() if v is not None and looks_like_card_number(v))
        if n:
            hits[f.name] = n
    return hits


def _check_no_card_numbers(output, not_card: list[str] | tuple[str, ...] = ()) -> dict[str, Any]:
    hits = card_number_hits(output)
    skipped = {c: n for c, n in hits.items() if c in not_card}
    hits = {c: n for c, n in hits.items() if c not in not_card}
    problems = [f"{c} has {n} {'value that looks like a card number' if n == 1 else 'values that look like card numbers'}"
                for c, n in hits.items()]
    detail = "no column holds a full card number"
    if skipped:
        detail += f" (not checked, marked as reference numbers: {', '.join(sorted(skipped))})"
    return {"status": "failed" if problems else "passed", "failed_rows": sum(hits.values()),
            "message": "; ".join(problems) if problems else detail, "samples": [], "card_hits": hits}


def personal_columns(names: list[str]) -> list[str]:
    return [n for n in names if request_agent.sensitive_name(n) and not NOT_PERSONAL.search(n.lower())]


def _masked(value: Any) -> bool:
    text = str(value).strip()
    return not text or bool(MASKED.search(text)) or bool(HASHED.match(text.lower()))


def _check_personal_columns(output) -> dict[str, Any]:
    named = personal_columns(list(output.schema.names))
    open_values = {}
    for c in named:
        n = sum(1 for v in output.column(c).to_pylist() if v is not None and not _masked(v))
        if n:
            open_values[c] = n
    if open_values:
        problems = [f"{c} shows {n} {'value' if n == 1 else 'values'} without a mask" for c, n in open_values.items()]
        return {"status": "failed", "failed_rows": sum(open_values.values()), "message": "; ".join(problems),
                "samples": [], "personal_open": open_values}
    detail = (f"personal columns ({', '.join(named)}) are blank or masked" if named
              else "no column has a personal name")
    return {"status": "passed", "failed_rows": 0, "message": detail, "samples": []}


def earlier_examples(spec: ModelSpec, req_id: str, published: ModelSpec | None) -> dict[str, str | None]:
    """Examples on the model that another request wrote (name -> that request, None when not recorded) (D173).
    Their covers name that request's lines, not this one's. An example with no request recorded counts as earlier
    work when the published model already has it."""
    before = {e.name for e in published.tests.examples} if published is not None else set()
    return {e.name: e.request for e in spec.tests.examples
            if (e.request is not None and e.request != req_id) or (e.request is None and e.name in before)}


def scoped_examples(spec: ModelSpec, req_id: str, published: ModelSpec | None) -> ModelSpec:
    """The model as one request reads it: examples other requests wrote keep running, but cover none of its lines."""
    earlier = earlier_examples(spec, req_id, published)
    if not earlier:
        return spec
    examples = [e.model_copy(update={"covers": []}) if e.name in earlier else e for e in spec.tests.examples]
    return spec.model_copy(update={"tests": spec.tests.model_copy(update={"examples": examples})})


def _scope_tests(tests: dict[str, dict[str, Any]], earlier: dict[str, str | None]) -> dict[str, dict[str, Any]]:
    return {n: {**t, "covers": [], "earlier": True, "request": earlier[n]} if n in earlier and t.get("kind") == "example"
            else t for n, t in tests.items()}


def _from_test(c: dict[str, Any], t: dict[str, Any]) -> dict[str, Any]:
    status = {"passed": "passed", "failed": "failed", "error": "failed"}.get(t["status"], "not_observed")
    via = f"example {t['name']}: " if t.get("kind") == "example" and t["name"] != c["check"] else ""
    out = {**c, "status": status, "message": via + t["message"], "samples": t.get("samples") or []}
    if t.get("compare"):
        out.update({k: t[k] for k in ("compare", "compare_rows", "tested_columns") if k in t})
    if t.get("missing_columns") and t.get("kind") == "example":
        out.update(missing_columns=t["missing_columns"], example=t["name"])
    if t.get("example_broken"):
        out.update(example_broken=True, example=t["name"])
    return out


AGENT_ONLY_NOTE = ("Only the agent's own example checks this line. A person should read the example's rows and "
                   "press I read it.")


def _example_evidence(c: dict[str, Any], tests: dict[str, dict[str, Any]],
                      by_cover: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    """The worked examples a line's result rests on: none when another kind of test or a query decides it."""
    if c["how"] == "sql" or (c["how"] == "test" and c["check"] in REQUEST_TESTS):
        return []
    first = tests.get(c["check"]) if c["how"] == "test" else None
    if first is None:
        first = by_cover.get(c["id"])
    if first is None or first.get("kind") != "example":
        return []
    return [t for t in tests.values() if t.get("kind") == "example"
            and (t["name"] == c["check"] or c["id"] in (t.get("covers") or []))]


def _agent_only(r: dict[str, Any], evidence: list[dict[str, Any]]) -> dict[str, Any]:
    """A passing line whose every example is the agent's and unread is marked: the agent that built the model also
    wrote the rows that check it, so both can share one misreading of the spec (D162)."""
    if r["status"] != "passed" or not evidence:
        return r
    unread = [t["name"] for t in evidence if t.get("written_by") != "person" and not t.get("read_by")]
    if len(unread) < len(evidence):
        return r
    return {**r, "agent_only": unread, "message": f"{str(r['message']).rstrip('.')}. {AGENT_ONLY_NOTE}"}


def sample_note(sample: list[str]) -> str:
    """Why checks on this build cannot show real numbers (D164), in plain words."""
    names = ", ".join(sample)
    has = "has" if len(sample) == 1 else "have"
    return (f"{names} {has} no loaded rows on the local engine or on Spark, so this build ran on sample rows. "
            f"Counts and totals on sample rows are not the real ones. Load {names} (Run now on "
            f"{'the object' if len(sample) == 1 else 'each object'}), then press Run again.")


def _on_sample(r: dict[str, Any], sample: list[str]) -> dict[str, Any]:
    """A check that read the build's output when an input was sample rows (D164). A failure there says nothing
    about the real data, so it waits (NOT OBSERVED) instead of asking for a fix; a pass is marked as on sample rows."""
    if r["status"] == "failed":
        return {**r, "status": "not_observed", "on_sample": True, "sample_result": "failed",
                "message": f"Not checked on real data yet. {sample_note(sample)} On the sample rows: {r['message']}"}
    if r["status"] == "passed":
        return {**r, "on_sample": True}
    return r


def _run_checks(output, tests: dict[str, dict[str, Any]], checks: list[dict[str, Any]],
                confirmed: dict[str, dict[str, Any]], inputs: dict[str, Any] | None = None,
                sample: list[str] | None = None) -> list[dict[str, Any]]:
    by_cover = {line: t for t in tests.values() if t.get("kind") == "example" for line in t.get("covers") or []}
    columns = list(output.schema.names) if output is not None else []
    names = _table_names(inputs or {})
    results = []
    for c in checks:
        examples = _example_evidence(c, tests, by_cover)
        r = _agent_only(_machine_result(output, tests, by_cover, c, inputs), examples)
        if sample and not examples and c["how"] in ("sql", "test"):
            r = _on_sample(r, sample)  # a worked example brings its own rows, so it stands
        if r["status"] == "not_observed" and names:
            r = _compare_columns(r, inputs or {}, names) or r
        if r["status"] == "not_observed":
            r = {**r, "hint": check_hint(c, columns, names)}
        seen = confirmed.get(c["id"])
        if seen and r["status"] == "failed" and seen["result"] == "passed":
            # A person cannot pass a line the built model fails: the evidence would contradict the record.
            r = {**r, "message": f"{r['message']} ({seen['by']} said it holds, but the check fails on this build: "
                                 "send it back to Build)"}
        elif seen:
            carried = " (confirmed before the rebuild; the line has not changed)" if seen.get("carried") else ""
            r = {**c, "status": seen["result"], "message": f"{seen['by']}: {seen['note']}{carried}", "by": seen["by"]}
        results.append(r)
    return results


def _machine_result(output, tests: dict[str, dict[str, Any]], by_cover: dict[str, dict[str, Any]],
                    c: dict[str, Any], inputs: dict[str, Any] | None = None) -> dict[str, Any]:
    """What core observes for one acceptance line on the built output, before any person's confirmation."""
    if c["how"] == "test" and c["check"] == "no_unmasked_personal_columns":
        return {**c, **_check_personal_columns(output)}
    if c["how"] == "test" and c["check"] in REQUEST_TESTS:
        return {**c, **_check_no_card_numbers(output, c.get("not_card_columns") or ())}
    if c["how"] == "test":
        t = tests.get(c["check"]) or by_cover.get(c["id"])
        if t is None:
            return {**c, "status": "not_observed",
                    "message": f"the model has no test named {c['check']} yet: let the agent write example tests, "
                               "or a person confirms it"}
        return _from_test(c, t)
    if c["how"] == "sql":
        r = _run_sql(output, c["check"], inputs)
        if r["status"] == "error":
            r = {**r, "status": "not_observed", "message": f"{r['message']}; a person confirms it"}
        if c.get("automated_by"):
            r = {**r, "message": f"check query added by {c['automated_by']}: {r['message']}"}
        return {**c, **r}
    if c["id"] in by_cover:
        return _from_test(c, by_cover[c["id"]])
    return {**c, "status": "not_observed", "message": "waits for a person to look and confirm"}


def tests_for_build(req: dict[str, Any], spec: ModelSpec, checks: list[dict[str, Any]],
                    results: list[dict[str, Any]] | None = None,
                    model_tests: list[dict[str, Any]] | None = None,
                    earlier: dict[str, str | None] | None = None) -> list[dict[str, Any]]:
    """Every test this build carries, with the acceptance lines it covers, why it exists, when it runs and its
    latest result: the model's own tests (every Run locally), the request's rules (every Run locally), core's
    request checks and SQL checks (Build and Verify), and the lines a person confirms."""
    by_line = {r["id"]: r for r in results or []}
    ran = {t["name"]: {"passed": "passed", "failed": "failed", "error": "failed", "warned": "warned"}
           .get(t["status"], "not_observed") for t in model_tests or []}
    lines_for: dict[str, list[str]] = {}
    for c in checks:
        if c["how"] == "test":
            lines_for.setdefault(c["check"], []).append(c["id"])
    why_generated = {"key_unique": f"one row per key ({', '.join(spec.key)})",
                     "key_not_null": "every row has a key", "row_counts": "the model produces rows from its inputs"}
    out: list[dict[str, Any]] = []
    for name in spec.tests.generated:
        covers = lines_for.get(name, [])
        status = next((by_line[i]["status"] for i in covers if i in by_line), ran.get(name))
        out.append({"name": name, "kind": "model test", "covers": covers, "why": why_generated.get(name, name),
                    "runs": "every Run locally", "check": name, "status": status})
    rule_lines = {rule_name(req, c["id"]): c for c in checks}
    for rule in spec.tests.business:
        c = rule_lines.get(rule.name)
        out.append({"name": rule.name, "kind": "model rule" + (" from this request" if c else ""),
                    "covers": [c["id"]] if c else [], "why": rule.description or rule.rule,
                    "runs": "every Run locally" if rule.status == "active" else "every Run locally (warns only)",
                    "check": rule.rule,
                    "status": by_line[c["id"]]["status"] if c and c["id"] in by_line else ran.get(rule.name)})
    example_names = set()
    for ex in spec.tests.examples:
        example_names.add(ex.name)
        covers = list(ex.covers) or lines_for.get(ex.name, [])
        status = ran.get(ex.name)
        n_in = sum(len(v) for v in ex.inputs.values())
        entry = {"name": ex.name, "kind": "example", "covers": covers,
                 "why": ex.description or f"{n_in} input rows give {len(ex.expect)} expected output rows",
                 "runs": "every Run locally", "check": ex.name, "status": status,
                 "written_by": ex.written_by, "read_by": ex.read_by}
        if earlier and ex.name in earlier:  # another request's example: a model test here, not this request's evidence
            entry.update(covers=[], earlier=True, request=earlier[ex.name])
        out.append(entry)
    covered = {line for ex in spec.tests.examples for line in ex.covers}
    rules = {rule_name(req, c["id"]) for c in checks} & {r.name for r in spec.tests.business}
    for c in checks:
        if c["how"] == "test" and (c["check"] in TESTS or c["check"] in example_names):
            continue
        if c["id"] in covered and c["how"] != "sql":
            continue
        if c["how"] == "sql" and rule_name(req, c["id"]) in rules:
            continue
        kind = {"test": "request check", "sql": "SQL check", "person": "person"}[c["how"]]
        why = REQUEST_TESTS.get(c["check"], c["text"]) if c["how"] == "test" else c["text"]
        out.append({"name": c["check"] if c["how"] == "test" else c["id"], "kind": kind, "covers": [c["id"]],
                    "why": why, "runs": "a person, in Verify" if c["how"] == "person" else "Build and Verify",
                    "check": c["check"], "status": by_line.get(c["id"], {}).get("status")})
    return out


EXAMPLES_SYSTEM = """You are the test agent inside PRISM, an AI-native data platform. Write worked examples that \
check a model against acceptance lines: for each line, a few input rows per input alias and the output rows the \
model must give for exactly those rows. Rules:
- Only lines that rows can show. Skip a line about schedules, freshness or other systems; list it in skipped.
- Use only the input columns listed, with values of their type (numbers as numbers, decimals as strings like \
"100.00", timestamps as "2026-12-01T10:00:00"). In every input row, give each column the SQL uses in a filter, \
join, order, window or expression, and each column whose output the example checks: a left-out column is read as \
blank. Write null for a blank on purpose. Leave out other columns.
- expect uses only the output columns listed.
- expect lists output rows with only the columns that prove the line. match is "exact" when the line is about \
which rows appear (counts, filters), else "contains".
- name: snake_case; when a line names a test, use that exact name. covers: the line ids.
- Work out the expected values from the SQL by hand; do not guess.
Reply with one JSON object and nothing else:
{"examples": [{"name": "...", "description": "<one sentence>", "covers": ["A1"], "inputs": {"<alias>": [{...}]}, \
"expect": [{...}], "match": "contains"}], "skipped": [{"line": "A2", "why": "<short>"}]}"""


def lines_needing_examples(spec: ModelSpec, checks: list[dict[str, Any]],
                           results: list[dict[str, Any]] | None = None) -> list[dict[str, Any]]:
    """Plan lines no test checks yet: a test name the model does not have, or (with results) a line still not
    observed and not confirmed by a person."""
    known = set(TESTS) | set(REQUEST_TESTS) | {r.name for r in spec.tests.business} | \
        {e.name for e in spec.tests.examples}
    covered = {line for e in spec.tests.examples for line in e.covers}
    waiting = {r["id"] for r in results or [] if r["status"] == "not_observed" and not r.get("by")}
    out = []
    for c in checks:
        if c["id"] in covered:
            continue
        if (c["how"] == "test" and c["check"] not in known) or c["id"] in waiting:
            out.append(c)
    return out


def _output_columns(settings: Settings, spec: ModelSpec) -> list[str] | None:
    """The model's output columns as the local engine builds them, or None when it does not build."""
    try:
        built = _build_output(settings, spec)
    except Exception:  # noqa: BLE001 - the example checks then skip the output side
        return None
    output = built.get("output") if isinstance(built, dict) else None
    return list(output.schema.names) if output is not None else None


def draft_examples(settings: Settings, llm: llm_mod.LLMSettings, spec: ModelSpec, lines: list[dict[str, Any]],
                   request: str | None = None, earlier: set[str] | frozenset[str] = frozenset()) -> dict[str, Any]:
    """Ask the agent for worked examples for these lines, check every name against the real schema, run each,
    keep the ones that run. An example with a wrong or missing name goes back to the agent with the reason, at
    most twice; then it is dropped and said (D145). Returns {examples, results, skipped, notice, drafter}."""
    from prism.core.model_spec import ModelExample

    if not lines:
        return {"examples": [], "results": [], "skipped": [], "notice": None, "drafter": None}
    status = llm_mod.status(llm)
    if not status["available"]:
        return {"examples": [], "results": [], "skipped": [], "drafter": "rules",
                "notice": f"No example tests written: the AI agent is unavailable ({status['reason'].rstrip('.')}). "
                          "A person confirms these lines."}
    sql = _sql_of(settings, spec)
    schemas: dict[str, list[tuple[str, str]]] = {}
    for inp in spec.inputs:
        try:
            schemas[inp.alias] = [(f.name, modelling.spec_type(f.type)) for f in
                                  modelling._input_schema(settings, spec.domain, inp)]
        except Exception:  # noqa: BLE001
            schemas[inp.alias] = []
    input_cols = {a: [n for n, _ in cols] for a, cols in schemas.items()}
    read = grounding.columns_read(sql, input_cols)
    output_cols = _output_columns(settings, spec)
    inputs = []
    for inp in spec.inputs:
        # Only the columns the model reads (context budget): the agent needs no others. When the SQL cannot be
        # read, every column is listed.
        wanted = set(read.get(inp.alias) or input_cols[inp.alias])
        cols = ", ".join(f"{n} {t}" for n, t in schemas[inp.alias] if n in wanted) or "(columns unknown)"
        inputs.append(f"- {inp.alias} ({inp.ref}), columns the model reads: {cols}")
    wanted_lines = "\n".join(f"- {c['id']}: {c['text']}" + (f" (test name: {c['check']})" if c["how"] == "test" else "")
                             for c in lines)
    user = (f"Model {spec.model}, key {', '.join(spec.key)}.\n\nInputs:\n" + "\n".join(inputs)
            + (f"\n\nOutput columns: {', '.join(output_cols)}" if output_cols else "")
            + f"\n\nModel SQL:\n{sql}\n\nAcceptance lines to show:\n{wanted_lines}")
    # Cached (D151): a correction sends this again with the reasons, and reads it from the cache.
    messages: list[dict[str, Any]] = [{"role": "user", "content": [llm_mod.cached(user)]}]
    kept, results, dropped, skipped = [], [], [], []
    problems: list[str] = []
    taken = {e.name for e in spec.tests.examples}
    with ai_log.scope(feature="examples"):
        for attempt in range(1, EXAMPLE_TRIES + 1):
            try:
                text = llm_mod.complete(llm, EXAMPLES_SYSTEM, messages)
                reply = extract_json(text)
            except (llm_mod.LLMUnavailable, ValueError, KeyError, TypeError) as exc:
                if isinstance(exc, (ValueError, KeyError, TypeError)):
                    ai_log.result("dropped", f"the reply was not the JSON asked for: {exc}")
                if kept:
                    dropped = problems  # the examples the agent could not correct are still dropped, and said
                    break
                return {"examples": [], "results": [], "skipped": [], "drafter": "rules",
                        "notice": f"No example tests written: the AI agent failed ({str(exc).rstrip('.')})."}
            problems = []
            kept_now = 0
            for raw in reply.get("examples") or []:
                label = raw.get("name") if isinstance(raw, dict) else "?"
                try:
                    if not isinstance(raw, dict):
                        raise ValueError("not an object")
                    # Only core says who wrote an example; the agent cannot claim a person wrote or read it (D162).
                    raw = {**{k: v for k, v in raw.items() if k not in ("written_by", "read_by", "request")},
                           "written_by": "agent", **({"request": request} if request else {})}
                    # Another request's example of the same name stays: it checks the lines it was written for (D173).
                    if request and raw.get("name") in earlier:
                        raw["name"] = f"{raw['name']}_{request.lower().replace('-', '_')}"
                    ex = ModelExample.model_validate(raw)
                except Exception as exc:  # noqa: BLE001 - a malformed example is sent back or dropped, and said
                    problems.append(f"{label}: {str(exc).splitlines()[0]}")
                    continue
                if ex.name in taken:
                    continue
                found = grounding.example_problems(ex.model_dump(), input_cols, output_cols, sql)
                if found:
                    problems += found
                    continue
                r = modelling.run_example(settings, spec, ex)
                if r["status"] == "error":
                    problems.append(f"{ex.name}: {r['message']}")
                    continue
                taken.add(ex.name)
                kept_now += 1
                kept.append(ex.model_dump(exclude_none=True))
                results.append(r)
            skipped += [x for x in reply.get("skipped") or [] if isinstance(x, dict)]
            if not problems:
                ai_log.result("used")
                break
            if attempt == EXAMPLE_TRIES:
                dropped = problems
                ai_log.result("used" if kept_now else "dropped", "; ".join(problems))
                break
            ai_log.result("retried", "; ".join(problems))
            messages += [{"role": "assistant", "content": text},
                         {"role": "user", "content": "These examples do not match the model, so they were not kept:\n"
                          + "\n".join(f"- {x}" for x in problems)
                          + "\nReply with the same JSON shape, holding only the corrected examples (the others are "
                            "kept already)."}]
    notice = f"Dropped examples that did not match the model: {'; '.join(dropped)}." if dropped else None
    return {"examples": kept, "results": results, "skipped": skipped, "notice": notice, "drafter": "ai"}


def add_examples(settings: Settings, domain: str, model: str, examples: list[dict[str, Any]]) -> None:
    """Save examples into the model draft; they then run with every build of the model."""
    if not examples:
        return
    spec, _ = modelling.load_model(settings, domain, model)
    data = spec.model_dump(exclude_none=True)
    tests = dict(data.get("tests") or {})
    names = {e["name"] for e in examples}
    tests["examples"] = [e for e in tests.get("examples") or [] if e["name"] not in names] + examples
    data["tests"] = tests
    modelling.save_model(settings, domain, data)


def change_report(settings: Settings, req: dict[str, Any], model: str, checks: list[dict[str, Any]]
                  ) -> dict[str, Any]:
    """What the build changed and whether it holds, before anyone opens the Models page: the spec and SQL diffs,
    columns and rows before and after (both built on the local engine from the same inputs), who reads the
    model, and every test with its result."""
    domain = req["domain"]
    spec, _ = modelling.load_model(settings, domain, model)
    published = _published_spec(settings, domain, model)
    earlier = earlier_examples(spec, req["id"], published)
    report: dict[str, Any] = {"model": model, "time": _now(), "new": published is None, "error": None}
    report["spec_diff"] = _diff(modelling.dump_model(published), modelling.dump_model(spec), "published", "draft") \
        if published is not None else []
    report["sql_diff"] = _diff(_sql_of(settings, published), _sql_of(settings, spec), "published", "draft") \
        if published is not None else []
    try:
        after = _build_output(settings, spec)
    except Exception as exc:  # noqa: BLE001 - reported on the request
        report["error"] = f"The draft does not build: {exc}"
        report["tests"] = tests_for_build(req, scoped_examples(spec, req["id"], published), checks, earlier=earlier)
        return report
    out_a = after["output"]
    report["inputs"] = [{"alias": i.get("alias"), "rows": i.get("rows"), "source": i.get("source")}
                        for i in after.get("inputs") or []]
    report["after"] = {"rows": out_a.num_rows, "columns": _schema(out_a)}
    report["before"] = None
    report["rows"] = None
    if published is not None:
        try:
            out_b = _build_output(settings, published)["output"]
            report["before"] = {"rows": out_b.num_rows, "columns": _schema(out_b)}
            report["rows"] = _row_changes(out_b, out_a, spec.key if spec.key == published.key else [])
        except Exception as exc:  # noqa: BLE001
            report["before_error"] = f"the published model does not build on these inputs: {exc}"
    cols_b = {c["name"]: c["type"] for c in (report["before"] or {}).get("columns", [])}
    cols_a = {c["name"]: c["type"] for c in report["after"]["columns"]}
    report["columns"] = {
        "added": [n for n in cols_a if report["before"] is not None and n not in cols_b],
        "removed": [n for n in cols_b if n not in cols_a],
        "type_changed": [{"name": n, "before": cols_b[n], "after": t} for n, t in cols_a.items()
                         if n in cols_b and cols_b[n] != t]}
    if published is not None and spec.key != published.key:
        report["key_change"] = {"before": published.key, "after": spec.key}
    changed_cols = [c["name"] for c in (report["rows"] or {}).get("changed_columns", [])] + \
        [c["name"] for c in report["columns"]["type_changed"]]
    report["impact"] = _impact(settings, domain, model, report["columns"]["removed"], changed_cols)
    tests = _scope_tests({t["name"]: t for t in after["tests"]}, earlier)
    report["sample_inputs"] = modelling.sample_inputs(after.get("inputs") or [])
    results = _run_checks(out_a, tests, checks, {}, sample=report["sample_inputs"])
    report["checks"] = results
    report["tests"] = tests_for_build(req, scoped_examples(spec, req["id"], published), checks, results,
                                      after["tests"], earlier)
    report["model_tests"] = [{k: t.get(k) for k in ("name", "kind", "status", "message")} for t in after["tests"]]
    return report


CHANGE_RESULT = asked_changes.RESULT


def build_markdown(settings: Settings, req: dict[str, Any], build: dict[str, Any]) -> str:
    domain, model = req["domain"], build["model"]
    lines = [f"# Build: {req['title']}", "", f"- Model: `{model}` ({req.get('layer') or ''})",
             f"- Built: {build['time']} by {'the agent' if build.get('drafter') else 'a person'}"
             + (f" ({'AI' if build['drafter'] == 'ai' else 'rule-based'} draft)" if build.get("drafter") else ""),
             f"- Status: {'builds' if build.get('ok') else 'does not build'}"]
    if build.get("notice"):
        lines.append(f"- Note: {build['notice']}")
    if build.get("changes"):
        lines += ["", asked_changes.HEADING, "", *asked_changes.table(build["changes"])]
    if build.get("error"):
        lines += ["", "## Problem", build["error"]]
    try:
        spec, _ = modelling.load_model(settings, domain, model)
    except Exception:  # noqa: BLE001
        return "\n".join(lines) + "\n"
    report = build.get("report") or {}
    lines += ["", "## What changed in the data"]
    if report.get("error"):
        lines.append(report["error"])
    elif report:
        after = report.get("after") or {}
        before = report.get("before")
        inputs = ", ".join(f"{i['alias']} {i['rows']} rows ({_source_words(i.get('source'))})"
                           for i in report.get("inputs") or [])
        lines.append(f"Both versions built on the local engine from the same inputs: {inputs or 'none'}.")
        if report.get("sample_inputs"):
            lines += ["", f"**Sample rows only.** {sample_note(report['sample_inputs'])}"]
        lines.append("")
        if before is None:
            lines.append(f"- A new model: {after.get('rows', 0)} rows, {len(after.get('columns', []))} columns.")
        else:
            lines.append(f"- Rows: {before['rows']} before, {after.get('rows', 0)} after.")
            rows = report.get("rows") or {}
            if rows.get("compared"):
                lines.append(f"- By key: {rows['added']} new, {rows['removed']} gone, {rows['changed']} changed, "
                             f"{rows['unchanged']} unchanged.")
                if rows["changed_columns"]:
                    lines.append("- Values changed in: " + ", ".join(f"{c['name']} ({c['rows']} rows)"
                                                                  for c in rows["changed_columns"]) + ".")
            elif rows:
                lines.append(f"- Rows not compared: {rows.get('reason')}.")
            cols = report.get("columns") or {}
            lines.append(f"- Columns added: {', '.join(cols.get('added') or []) or 'none'}; removed: "
                         f"{', '.join(cols.get('removed') or []) or 'none'}; type changed: "
                         + (", ".join(f"{c['name']} {c['before']} to {c['after']}" for c in cols.get("type_changed") or [])
                            or "none") + ".")
            if report.get("key_change"):
                kc = report["key_change"]
                lines.append(f"- Key changed: ({', '.join(kc['before'])}) to ({', '.join(kc['after'])}).")
    lines += ["", "## Impact"]
    impact = report.get("impact") or {"downstream": [], "note": ""}
    if impact["downstream"]:
        for d in impact["downstream"]:
            risk = []
            if d.get("uses_removed"):
                risk.append(f"uses removed columns {', '.join(d['uses_removed'])}")
            if d.get("uses_changed"):
                risk.append(f"uses changed columns {', '.join(d['uses_changed'])}")
            lines.append(f"- {d['kind']} `{d['name']}`: {'; '.join(risk) if risk else 'reads this model; no removed or changed column it names'}")
    else:
        lines.append("- No model or workflow in PRISM reads this model.")
    if impact.get("note"):
        lines.append(f"- {impact['note']}")
    tests = report.get("tests") or tests_for_build(req, spec, [])
    lines += ["", "## Tests for this build", "",
              "| Test | Kind | Covers | Why | Runs | Result |", "|---|---|---|---|---|---|"]
    for t in tests:
        lines.append(f"| `{t['name']}` | {t['kind']} | {', '.join(t['covers']) or '-'} | {str(t['why']).replace('|', '/')} "
                     f"| {t['runs']} | {LABEL.get(t['status'], 'not run') if t['status'] else 'not run'} |")
    if report.get("sql_diff"):
        lines += ["", "## SQL changes", "```diff", *report["sql_diff"], "```"]
    elif spec.build.mode == "sql" and spec.build.sql:
        lines += ["", "## SQL", "```sql", spec.build.sql.rstrip(), "```"]
    before_yaml = _published_yaml(settings, domain, model)
    if before_yaml is not None:
        diff = report["spec_diff"] if "spec_diff" in report else _diff(before_yaml, modelling.dump_model(spec),
                                                                         "published", "draft")
        lines += ["", "## Spec changes"] + (["```diff", *diff, "```"] if diff else
                                            ["Nothing changed against the published model."])
    agent = spec.agent.model_dump() if getattr(spec, "agent", None) else {}
    reqs = agent.get("requirements") or []
    if reqs:
        lines += ["", "## Requirements the agent built to", *[f"- {r}" for r in reqs]]
    return "\n".join(lines) + "\n"


LABEL = {"passed": "PASS", "failed": "FAIL", "not_observed": "NOT OBSERVED", "warned": "WARN"}


def _source_words(source: str | None) -> str:
    """Where an input's rows came from, as build.md says it."""
    if source == modelling.SAMPLE_SOURCE:
        return "sample rows, nothing loaded yet"
    return source or "local"


# Verify -----------------------------------------------------------------------------------------------

def _build_output(settings: Settings, spec: ModelSpec) -> dict[str, Any]:
    params = model_steps.resolve_params(spec, {})
    with modelling._model_session(settings, "local") as eng:
        return modelling._build(settings, eng, spec, params=params)


def check_names(model: str) -> tuple[str, str]:
    """What a check query calls the new build and the version live now. `output` stays a second name for the new
    build, so checks written before keep working."""
    return f"{model}__new", f"{model}__published"


def show_sql(sql: str, model: str) -> str:
    """A check query as a person reads it: the new build by its own name, not `output`. Both names run."""
    return re.sub(r"(?<![\w.'\"])output(?![\w'\"])", check_names(model)[0], sql or "")


def check_tables(settings: Settings, spec: ModelSpec, built: dict[str, Any]) -> dict[str, Any]:
    """The tables a check query may read: the model's inputs by alias, the new build (<model>__new) and, for a model
    that is live, the version live now (<model>__published), built here on the same inputs. All local, no AWS."""
    new, live = check_names(spec.model)
    tables = {**(built.get("input_tables") or {}), new: built["output"]}
    try:
        published, status = modelling.load_model(settings, spec.domain, spec.model, prefer_draft=False)
        tables[live] = _build_output(settings, published)["output"]
    except Exception:  # noqa: BLE001 - a new model has no live version; one that does not build is left out
        pass
    return tables


def _table_names(tables: dict[str, Any]) -> tuple[str, str] | None:
    new = next((t for t in tables if t.endswith("__new")), None)
    return (new, new[:-5] + "__published") if new else None


_SAME_COLUMNS = re.compile(r"\b(same column(s| names)?|column (names|order)|same order)\b", re.I)


def _columns_query(new_cols: list[str], live_cols: list[str]) -> str:
    """Rows only where the two tables differ: position, the new build's column and the live version's column."""
    q = lambda v: "NULL" if v is None else "'" + v.replace("'", "''") + "'"  # noqa: E731
    rows = [f"({i}, {q(new_cols[i - 1] if i <= len(new_cols) else None)}, "
            f"{q(live_cols[i - 1] if i <= len(live_cols) else None)})"
            for i in range(1, max(len(new_cols), len(live_cols)) + 1)]
    return ("SELECT position, new_column, published_column FROM (VALUES " + ", ".join(rows)
            + ") AS t(position, new_column, published_column) WHERE new_column IS DISTINCT FROM published_column")


def _compare_columns(c: dict[str, Any], tables: dict[str, Any], names: tuple[str, str]) -> dict[str, Any] | None:
    """A line about the same columns as before is a fact PRISM can see: compare the new build with the live version,
    and say plainly what differs."""
    new, live = names
    if not _SAME_COLUMNS.search(c.get("text") or "") or live not in tables:
        return None
    now, before = list(tables[new].schema.names), list(tables[live].schema.names)
    missing = [x for x in before if x not in now]
    added = [x for x in now if x not in before]
    moved = not missing and not added and now != before
    rows = [{"position": i, "new_column": a, "published_column": b}
            for i, (a, b) in enumerate(zip(now + [None] * (len(before) - len(now)),
                                           before + [None] * (len(now) - len(before))), 1) if a != b]
    parts = ([f"missing in this build: {', '.join(missing)}"] if missing else []) + \
            ([f"new in this build: {', '.join(added)}"] if added else []) + \
            (["same names, but in a different order"] if moved else [])
    said = (f"PRISM compared the columns of {new} with {live}: "
            + ("same names, same order" if not rows else "; ".join(parts)))
    return {**c, "how": "sql", "check": f"Compare the columns of {new} with {live}, names and order", "auto": True,
            "status": "failed" if rows else "passed", "failed_rows": len(rows), "samples": rows[:5], "message": said}


def _run_sql(output, sql: str, inputs: dict[str, Any] | None = None) -> dict[str, Any]:
    """Run a check query: it returns the rows that break the line, so no rows is a pass. It reads `output` and,
    when given, the model's inputs by alias, with external access off."""
    duckdb = modelling._duckdb()
    try:
        modelling.check_select(sql)
    except modelling.ModelError as exc:
        return {"status": "error", "message": str(exc)}
    con = modelling._connect()
    try:
        con.register("output", output)
        for alias, table in (inputs or {}).items():
            if alias != "output":
                con.register(alias, table)
        con.execute("SET enable_external_access = false")
        bad = modelling._as_table(con.sql(f"SELECT * FROM ({sql}) AS __check LIMIT {MAX_FAIL_ROWS}").to_arrow_table())
    except duckdb.Error as exc:
        return {"status": "error", "message": f"the check does not run: {modelling._clean(exc)}"}
    finally:
        con.close()
    n = bad.num_rows
    return {"status": "failed" if n else "passed", "failed_rows": n, "samples": modelling._rows(bad.slice(0, 5)),
            "message": f"{n}{'+' if n >= MAX_FAIL_ROWS else ''} rows break it" if n else "no rows break it"}


def verify(settings: Settings, req: dict[str, Any], checks: list[dict[str, Any]],
           confirmed: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """Build the model draft and run each check. Returns {ok, error, row_count, columns, results}."""
    model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
    try:
        spec, status = modelling.load_model(settings, req["domain"], model)
        built = _build_output(settings, spec)
    except Exception as exc:  # noqa: BLE001 - every failure is reported, none raised
        return {"ok": False, "error": f"The model does not build: {exc}", "row_count": 0, "columns": [],
                "results": [{**c, "status": "not_observed", "message": "the model did not build"} for c in checks],
                "time": _now(), "model": model}
    output = built["output"]
    earlier = earlier_examples(spec, req["id"], _published_spec(settings, req["domain"], model))
    tests = _scope_tests({t["name"]: t for t in built["tests"]}, earlier)
    sample = modelling.sample_inputs(built.get("inputs") or [])
    results = _run_checks(output, tests, checks, confirmed, check_tables(settings, spec, built), sample=sample)
    rows = {e.name: e for e in spec.tests.examples}
    for r in results:
        if r.get("how") == "sql":
            r["check"] = show_sql(r["check"], spec.model)
        if r.get("agent_only"):
            r["agent_examples"] = [{"name": n, "description": rows[n].description, "inputs": rows[n].inputs,
                                    "expect": rows[n].expect, "match": rows[n].match}
                                   for n in r["agent_only"] if n in rows]
    return {"ok": True, "error": None, "row_count": output.num_rows, "sample_inputs": sample,
            "inputs": [{"alias": i.get("alias"), "ref": i.get("ref"), "rows": i.get("rows"), "source": i.get("source")}
                       for i in built.get("inputs") or []],
            "columns": [f.name for f in output.schema], "results": results, "time": _now(), "model": model,
            "spec_status": status,
            "tests": [{**{k: t[k] for k in ("name", "status", "message")},
                       **({"earlier": True, "request": earlier[t["name"]]} if t["name"] in earlier else {})}
                      for t in built["tests"]]}


def test_record(req: dict[str, Any], result: dict[str, Any]) -> str:
    counts = {k: sum(1 for r in result["results"] if r["status"] == k) for k in LABEL}
    overall = "FAIL" if counts["failed"] or not result["ok"] else "INCOMPLETE" if counts["not_observed"] else "PASS"
    lines = [f"# Test record: {req['title']}", "", f"- Model: `{result['model']}`, built on the local engine",
             f"- Run: {result['time']}", f"- Output rows: {result['row_count']}",
             f"- Result: {overall} ({counts['passed']} pass, {counts['failed']} fail, "
             f"{counts['not_observed']} not observed)"]
    if result.get("inputs"):
        lines.append("- Inputs: " + ", ".join(f"{i['alias']} {i['rows']} rows ({_source_words(i.get('source'))})"
                                              for i in result["inputs"]))
    if result.get("sample_inputs"):
        lines += ["", "## Sample rows only", sample_note(result["sample_inputs"])]
    if result.get("error"):
        lines += ["", "## Problem", result["error"]]
    lines += ["", "## Acceptance lines", "", "| # | Acceptance | How | Result | Evidence |", "|---|---|---|---|---|"]
    for r in result["results"]:
        evidence = str(r.get("message") or "").replace("|", "/")
        lines.append(f"| {r['id']} | {r['text'].replace('|', '/')} | {r['how']} | {LABEL[r['status']]} | {evidence} |")
    agent_only = [r["id"] for r in result["results"] if r.get("agent_only")]
    if agent_only:
        lines += ["", "## Checked only by the agent's own examples",
                  f"{', '.join(agent_only)} pass, but only on example rows the agent wrote. No person has read those "
                  "rows yet (D162)."]
    if result.get("tests"):
        lines += ["", "## Model tests"] + [f"- {t['name']}: {t['status']} ({t['message']})" for t in result["tests"]]
    lines += ["", "A line nobody saw run is NOT OBSERVED, never a pass."]
    return "\n".join(lines) + "\n"


# Help with lines a person checks ---------------------------------------------------------------------

_WORD = re.compile(r"[a-z][a-z0-9]+")
_BLANK = re.compile(r"\b(blank|null|empty|missing|without)\b", re.I)
_UNIQUE = re.compile(r"\b(unique|one row per|duplicates?)\b", re.I)
_TIMING = re.compile(r"\b(ready by|by \d{1,2}:\d{2}|schedule[ds]?|fresh(ness)?|on time|daily run|every (day|morning)|"
                     r"\d{1,2}:\d{2} ?utc)\b", re.I)
_OTHER_SYSTEM = re.compile(r"\b(jira|confluence|dashboard|report in|email|teams|control-m|downstream|consumer)\b",
                           re.I)
_SAME_COUNT = re.compile(r"\b(still appear|no rows? (are )?(lost|dropped)|every (row|transaction|payment)|all rows|"
                         r"same (number|count)|nothing (is )?(lost|dropped))\b", re.I)


def _named_columns(text: str, columns: list[str]) -> list[str]:
    """Output columns the line names, by whole name or by a word of the name (token -> pan_token)."""
    words = set(_WORD.findall(text.lower()))
    whole = [c for c in columns if c.lower() in text.lower()]
    if whole:
        return whole
    # The last part of a name is its noun (pan_token is a token, card_scheme is a scheme): match on it first.
    by_noun = [c for c in columns if c.lower().split("_")[-1] in words and len(c.split("_")[-1]) > 3]
    return by_noun or [c for c in columns if any(part in words and len(part) > 3 for part in c.lower().split("_"))]


_OLD = re.compile(r"\b(old|before|earlier|previous|published|live now|current version)\b", re.I)


def check_hint(c: dict[str, Any], columns: list[str], names: tuple[str, str] | None = None) -> str:
    """What a person looks at for a line no machine checks yet, in a sentence or two (rules, no LLM)."""
    text = c.get("text") or ""
    if names and _OLD.search(text):
        new, live = names
        return (f"You can check this here in PRISM, no AWS needed. A check query can read {live} (the version live "
                f"now) and {new} (this build). Press Suggest a check, or write a query and press Try it.")
    named = _named_columns(text, columns)
    col = f" ({', '.join(named[:3])})" if named else ""
    if _TIMING.search(text):
        return ("This line is about timing, which the output alone cannot show. Look at the schedule or the last runs "
                "(the workflow's run history, or the orchestrator) and write the time you saw.")
    if _OTHER_SYSTEM.search(text):
        return ("This line names another system. Look there, and write what you saw and where, for example a "
                "dashboard name and its figure.")
    if _BLANK.search(text):
        return (f"Count the rows with a blank value{col} in the input and in the output, for example in Query data. "
                "The line holds when the output keeps them. Suggest a check writes that query for you.")
    if _UNIQUE.search(text):
        return ("Look for keys that appear more than once in the output. Suggest a check writes the query.")
    if _SAME_COUNT.search(text):
        return ("Compare row counts between the input and the output. Suggest a check writes the query.")
    return ("Open the output in Query data and look for rows that break this line, or ask for a suggested check. "
            "Write what you looked at, then press It holds or It fails.")


def _rule_query(c: dict[str, Any], output_cols: list[str], inputs: dict[str, list[str]], key: list[str],
                live_cols: list[str] | None = None) -> str | None:
    """A check query from the line's words, when the rules can see one. Returns rows that break the line."""
    text = c.get("text") or ""
    if _SAME_COLUMNS.search(text) and live_cols is not None:
        return _columns_query(output_cols, live_cols)
    named = _named_columns(text, output_cols)
    if _BLANK.search(text) and named:
        col = named[0]
        src = next((a for a, cols in inputs.items() if col in cols), None)
        if src:
            return (f"SELECT source_blank, output_blank FROM (SELECT (SELECT count(*) FROM {src} WHERE {col} IS NULL "
                    f"OR CAST({col} AS VARCHAR) = '') AS source_blank, (SELECT count(*) FROM output WHERE {col} IS NULL "
                    f"OR CAST({col} AS VARCHAR) = '') AS output_blank) WHERE output_blank < source_blank")
        return None
    if _UNIQUE.search(text) and key:
        cols = ", ".join(key)
        return f"SELECT {cols}, count(*) AS n FROM output GROUP BY {cols} HAVING count(*) > 1"
    if _SAME_COUNT.search(text) and len(inputs) == 1:
        src = next(iter(inputs))
        return (f"SELECT source_rows, output_rows FROM (SELECT (SELECT count(*) FROM {src}) AS source_rows, "
                "(SELECT count(*) FROM output) AS output_rows) WHERE output_rows < source_rows")
    return None


SUGGEST_SYSTEM = """You are the test agent inside PRISM, an AI-native data platform. A person must confirm an \
acceptance line that no test covers yet. Help them: say in one or two sentences what to look at, and when the data \
can show it, write one DuckDB SELECT that returns the rows that BREAK the line (no rows means it holds). The query may \
read the new build and, for a model that is live, the version live now, by the names given, and the model's inputs \
by alias; nothing else. A comparison of old and new reads both. Everything runs inside PRISM. Count comparisons go in one row \
with a WHERE that keeps the row only when the line breaks. When the line is about schedules, other systems or anything \
the data cannot show, set query to null. Reply with one JSON object and nothing else:
{"help": "<what to look at>", "query": "<SELECT ...>" or null, "why": "<one sentence: what the query shows>"}"""


def suggest_check(settings: Settings, llm: llm_mod.LLMSettings, req: dict[str, Any], line: dict[str, Any]
                  ) -> dict[str, Any]:
    """Help for one line a person checks: what to look at, a check query when the data can show it (the agent's,
    else the rules'), its result on the built model, and a note the person can accept. Nothing is recorded."""
    model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
    spec, _ = modelling.load_model(settings, req["domain"], model)
    built = _build_output(settings, spec)
    output, tables = built["output"], check_tables(settings, spec, built)
    new, live = check_names(spec.model)
    out_cols = list(output.schema.names)
    in_cols = {a: list(t.schema.names) for a, t in tables.items() if a not in (new, live)}
    live_cols = list(tables[live].schema.names) if live in tables else None
    help_text, query, why, drafter, notice = check_hint(line, out_cols, (new, live) if live_cols else None), None, None, "rules", None
    status = llm_mod.status(llm)
    if status["available"]:
        # The model's context is the same for every line of this request, so it goes first and is cached (D151):
        # the next line, or a correction, reads it from the cache. Inputs show only the columns the model reads.
        read = grounding.columns_read(_sql_of(settings, spec), in_cols)
        context = (f"Model {spec.model}, key {', '.join(spec.key)}.\n\nThe new build is {new}: {', '.join(out_cols)}\n"
                   + (f"The version live now is {live}: {', '.join(live_cols)}\n" if live_cols else
                      "There is no live version yet.\n")
                   + "\nInputs (the columns the model reads):\n"
                   + "\n".join(f"- {a}: {', '.join(read.get(a) or cols)}" for a, cols in in_cols.items())
                   + f"\n\nModel SQL:\n{_sql_of(settings, spec)}")
        messages: list[dict[str, Any]] = [{"role": "user", "content": [
            llm_mod.cached(context), {"type": "text", "text": f"Acceptance line {line['id']}: {line['text']}"}]}]
        known = {"output": out_cols, new: out_cols, **({live: live_cols} if live_cols else {}), **in_cols}
        try:
            with ai_log.scope(feature="suggest_check"):
                for attempt in (1, 2):  # one correction when the query names something that is not there (D145)
                    text = llm_mod.complete(llm, SUGGEST_SYSTEM, messages)
                    reply = extract_json(text)
                    help_text = str(reply.get("help") or help_text)
                    query = (str(reply["query"]).strip().rstrip(";") or None) if reply.get("query") else None
                    why = str(reply.get("why") or "") or None
                    drafter = "ai"
                    wrong = grounding.sql_problems(query, known) if query else []
                    if not wrong:
                        ai_log.result("used")
                        break
                    if attempt == 2:
                        ai_log.result("dropped", "; ".join(wrong))
                        query, why, drafter = None, None, "rules"
                        notice = f"The agent's query named things that are not there ({' '.join(wrong)}), so this " \
                                 "suggestion comes from the rules."
                        break
                    ai_log.result("retried", "; ".join(wrong))
                    messages += [{"role": "assistant", "content": text},
                                 {"role": "user", "content": "That query does not match the tables: " + " ".join(wrong)
                                  + " Reply with the corrected JSON object only."}]
        except (llm_mod.LLMUnavailable, ValueError, KeyError, TypeError) as exc:
            notice = f"The AI agent failed ({str(exc).rstrip('.')}); this suggestion comes from the rules."
            query, why, drafter = None, None, "rules"
    else:
        notice = f"The AI agent is unavailable ({status['reason'].rstrip('.')}); this suggestion comes from the rules."
    if query is None and drafter == "rules":
        query = _rule_query(line, out_cols, in_cols, list(spec.key), live_cols)
        why = why or ("Rows come back only when the line breaks." if query else None)
    result = _run_sql(output, query, tables) if query else None
    if result and result["status"] == "error" and drafter == "ai":
        fallback = _rule_query(line, out_cols, in_cols, list(spec.key), live_cols)
        if fallback:
            query, result, why = fallback, _run_sql(output, fallback, tables), "Rows come back only when the line breaks."
            notice = "The agent's query did not run, so this one comes from the rules."
    note = None
    if result and result["status"] in ("passed", "failed"):
        verdict = "no rows break it" if result["status"] == "passed" else result["message"]
        note = f"Ran the suggested check on {output.num_rows} output rows: {verdict}."
    query = show_sql(query, spec.model) if query else query
    help_text = show_sql(help_text, spec.model).replace("`output`", f"`{new}`")
    return {"line": line["id"], "help": help_text, "query": query, "why": why, "drafter": drafter,
            "notice": notice, "result": result, "note": note,
            "inputs": sorted(a for a in tables if a not in (new, live)), "new": new,
            "published": live if live_cols else None, "time": _now()}


def try_check(settings: Settings, req: dict[str, Any], sql: str) -> dict[str, Any]:
    """Run a check query a person wrote or edited on the built model, without recording anything."""
    model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
    spec, _ = modelling.load_model(settings, req["domain"], model)
    built = _build_output(settings, spec)
    return _run_sql(built["output"], sql, check_tables(settings, spec, built))


# Review -----------------------------------------------------------------------------------------------

def review_findings(settings: Settings, llm: llm_mod.LLMSettings, req: dict[str, Any], before: str | None = None,
                    decided: list[str] | None = None, waiting: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """The agent's review of the model draft: rule findings every time, and the AI's. With before (the model as it
    was last reviewed) the AI looks only at what changed, and drops points not about a changed line (D168);
    decided lists points people already decided, which it does not raise again. waiting lists its own open points:
    fixed says which of them the change solved, by id with the reason (D207)."""
    model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
    findings: list[dict[str, str]] = []
    try:
        spec, _ = modelling.load_model(settings, req["domain"], model)
    except Exception as exc:  # noqa: BLE001
        return {"drafter": "rules", "notice": None, "summary": "", "model": model,
                "findings": [{"severity": "high", "text": f"The model draft is missing: {exc}"}], "fixed": {}}
    columns = [c.name for c in spec.columns] or (req.get("verify") or {}).get("columns") or []
    sensitive = [c for c in columns if request_agent.sensitive_name(c)]
    if sensitive:
        findings.append({"severity": "high", "key": "personal:" + ",".join(sorted(sensitive)),
                         "text": f"The output has columns that may hold personal or card details: "
                                                     f"{', '.join(sensitive)}. Make sure it is safe to share them "
                                                     "outside this model.",
                         "suggestion": f"Leave out {', '.join(sensitive)}, or keep only a masked form, so no personal "
                                       "or card details leave the model."})
    prefix = rule_name(req, "")
    for rule in spec.tests.business:
        if rule.status == "to_confirm":
            findings.append({"severity": "medium", "rule": rule.name, "model": model, "key": f"rule:{rule.name}",
                             "agent_rule": not rule.name.startswith(prefix),
                             "description": (rule.description or "").strip().rstrip("."),
                             "text": _warn_only_text(rule, rule.name.startswith(prefix)),
                             "suggestion": f"Make the check {rule.name} stop the run, so a row that breaks it is "
                                           "never published.",
                             "fix": {"kind": "rule_stops_run", "rule": rule.name}})
    missing = [t for t in ("key_unique", "key_not_null") if t not in spec.tests.generated]
    if missing:
        findings.append({"severity": "medium", "key": "key_checks", "text": f"The basic key checks are switched off: "
                                                       f"{', '.join(missing)}. Repeated or empty keys will not be "
                                                       "caught.",
                         "suggestion": f"Turn on {', '.join(missing)} for this model, so repeated or empty keys stop "
                                       "the run.",
                         "fix": {"kind": "key_checks", "tests": missing}})
    if not spec.description:
        findings.append({"severity": "low", "text": "The model has no short description. Add one so others know "
                                                    "what it holds."})
    person = [r for r in (req.get("verify") or {}).get("results", []) if r.get("by")]
    if person:
        findings.append({"severity": "low", "text": "A person said these lines hold, PRISM did not check them: "
                                                    + ", ".join(f"{r['id']} ({r['by']})" for r in person) + "."})
    summary, notice, drafter = "", None, "rules"
    fixed: dict[str, str] = {}
    yaml_now = modelling.dump_model(spec)
    changed = review_diff(before, yaml_now) if before is not None else None
    status = llm_mod.status(llm)
    if changed == []:
        summary = "Nothing in the model changed since the last review, so the agent did not look again."
    elif status["available"]:
        try:
            user = (f"Spec:\n{req['current'].get('spec', '')}\n\nModel spec:\n{_model_for_review(spec)}\n\n"
                    f"Already found:\n" + "\n".join(f"- {f['text']}" for f in findings))
            if decided:
                user += "\n\nAlready decided (do not raise again):\n" + "\n".join(f"- {d}" for d in decided[:40])
            system = REVIEW_SYSTEM
            if changed is not None:
                user += "\n\nChanged since the last review:\n" + "\n".join(changed[:200])
                system = f"{REVIEW_SYSTEM}\n{CHANGE_REVIEW}"
            if waiting:
                user += "\n\nOpen points:\n" + "\n".join(f"- {f['id']}: {f['text']}" for f in waiting)
                system += f"\n{OPEN_POINTS}"
            with ai_log.scope(feature="review"):
                reply = extract_json(llm_mod.complete(llm, system, [{"role": "user", "content": user}]))
                ai_log.result("used")
            touched = {w for line in changed or [] for w in _IDENT.findall(line[1:].lower())}
            fixed = _fixed_points(reply.get("points"), waiting or [], touched, spec.inputs)
            # A change someone asked for that the build did not make touches no line; keep points about it too.
            touched |= {w for c in (req.get("build") or {}).get("changes") or [] if c.get("done") != "yes"
                        for w in _names(f"{c.get('problem') or ''} {c.get('change') or ''}")}
            for f in reply.get("findings") or []:
                if isinstance(f, dict) and str(f.get("text") or "").strip():
                    sev = f.get("severity") if f.get("severity") in ("high", "medium", "low") else "medium"
                    found = {"severity": sev, "text": name_tables(str(f["text"]).strip(), spec.inputs), "by": "agent"}
                    if str(f.get("suggestion") or "").strip():
                        found["suggestion"] = name_tables(str(f["suggestion"]).strip(), spec.inputs)
                    if changed is not None and not (_names(found["text"]) & touched):
                        continue  # a later look raises only points about what changed (D168)
                    findings.append(found)
            summary, drafter = str(reply.get("summary") or ""), "ai"
        except (llm_mod.LLMUnavailable, ValueError, KeyError, TypeError) as exc:
            notice = f"AI reviewer unavailable ({str(exc).rstrip('.')}). The rule-based review ran alone."
    else:
        notice = f"AI reviewer unavailable: {status['reason']} The rule-based review ran alone."
    return {"drafter": drafter, "notice": notice, "summary": summary, "findings": findings, "model": model,
            "yaml": yaml_now, "changed_only": changed is not None, "fixed": fixed}


def _fixed_points(answers: Any, waiting: list[dict[str, Any]], touched: set[str], inputs: list[Any]) -> dict[str, str]:
    """The open points the agent says are fixed, and why. PRISM takes its word only when a changed line has a name
    the point is about: a change somewhere else cannot have fixed it (D207)."""
    out: dict[str, str] = {}
    points = {f["id"]: f for f in waiting}
    for a in answers if isinstance(answers, list) else []:
        f = points.get(str(a.get("id"))) if isinstance(a, dict) and a.get("fixed") is True else None
        if f and _names(f["text"]) & touched:
            out[f["id"]] = name_tables(str(a.get("why") or "").strip(), inputs)
    return out


def review_diff(before: str, after: str) -> list[str]:
    """The model lines that changed between two reviews, as - old and + new lines."""
    return [line for line in difflib.unified_diff(before.splitlines(), after.splitlines(), lineterm="", n=0)
            if line[:1] in "+-" and not line.startswith(("+++", "---"))]


def _names(text: str) -> set[str]:
    """Names a finding is about: words in backticks, else every snake_case word with an underscore."""
    marked = set(_NAME.findall(text or ""))
    return marked or {w for w in _IDENT.findall((text or "").lower()) if "_" in w}


def apply_fix(settings: Settings, domain: str, model: str, fix: dict[str, Any]) -> str:
    """Make a setting change on the model draft that needs no agent and no rebuild (D168). Returns what was done,
    in plain words."""
    spec, status = modelling.load_model(settings, domain, model)
    if status != "draft":
        raise ValueError(f"model {model} has no draft to change")
    data = spec.model_dump(exclude_none=True)
    tests = data.setdefault("tests", {})
    if fix.get("kind") == "rule_stops_run":
        names = list(fix.get("rules") or [fix.get("rule")])
        rules = {r.get("name"): r for r in tests.get("business") or []}
        lost = [n for n in names if n not in rules]
        if lost:
            raise ValueError(f"the check {', '.join(map(str, lost))} is not in model {model}")
        for n in names:
            rules[n]["status"] = "active"
        done = (f"The check {names[0]} now stops the run." if len(names) == 1
                else f"The checks {', '.join(names)} now stop the run.")
    elif fix.get("kind") == "key_checks":
        wanted = [t for t in fix.get("tests") or [] if t in ("key_unique", "key_not_null")]
        tests["generated"] = list(dict.fromkeys([*(tests.get("generated") or []), *wanted]))
        done = f"Turned on {', '.join(wanted)}."
    else:
        raise ValueError("PRISM cannot make this change by itself")
    modelling.save_model(settings, domain, data)
    return done


def _warn_only_text(rule: Any, from_request: bool) -> str:
    """A check that only warns, said plainly: what it checks, where it came from, what happens now."""
    what = (rule.description or "").strip().rstrip(".")
    said = f"The check {rule.name}" + (f" makes sure: {what}." if what else ".")
    origin = "It comes from this request." if from_request else "The agent added it. It is not in your request."
    return (f"{said} {origin} Right now it only warns. If a row breaks it, the run still goes on. "
            "Keep it as a warning, or ask to make it stop the run.")


def _model_for_review(spec: ModelSpec) -> str:
    """The model spec for the reviewer, within the context budget (D145): worked examples keep their name, what
    they show and how many rows they use; their rows are left out (Verify has already run them)."""
    import yaml

    data = spec.model_dump(exclude_none=True)
    tests = data.get("tests") or {}
    if tests.get("examples"):
        tests["examples"] = [{"name": e["name"], "description": e.get("description"), "covers": e.get("covers"),
                              "input_rows": sum(len(v) for v in (e.get("inputs") or {}).values()),
                              "expected_rows": len(e.get("expect") or [])} for e in tests["examples"]]
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "/")


def review_markdown(req: dict[str, Any], review: dict[str, Any],
                    overrides: list[dict[str, Any]] | None = None) -> str:
    accepted = req.get("accepted") or {}
    lines = [f"# Review: {req['title']}", "", f"- Model: `{review['model']}`", f"- Reviewed: {_now()}",
             f"- Reviewer: {'AI and rules' if review['drafter'] == 'ai' else 'rules'}"]
    if review.get("summary"):
        lines += ["", review["summary"]]
    lines += ["", "## Findings"]
    lines += [f"- {f['severity']}: {f['text']}" for f in review["findings"]] or ["- None."]
    if overrides:
        lines += ["", "## Overrides", "", "High findings a person chose to go past, with their reason:", "",
                  "| Flag | Finding | By | Reason |", "|---|---|---|---|"]
        lines += [f"| {o['id']} | {_cell(o['text'])} | {o['by']} | {_cell(o['reason'])} |" for o in overrides]
    lines += ["", "## Evidence", "", "| File | Version | Accepted by |", "|---|---|---|"]
    for name in ("intent", "spec", "plan", "build", "test-record"):
        versions = (req.get("files") or {}).get(name) or []
        if not versions:
            continue
        acc = accepted.get(name)
        who = f"{acc['by']} ({acc['time'][:16].replace('T', ' ')})" if acc else "not accepted yet"
        lines.append(f"| {name}.md | v{versions[-1]['version']} | {who} |")
    lines += ["", "Approval: a person who did not write this request or its files approves it; approving publishes "
                  "the model in PRISM. Deployment goes through IRIS."]
    return "\n".join(lines) + "\n"
