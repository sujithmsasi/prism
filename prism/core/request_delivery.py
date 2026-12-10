"""The request agent after the spec: plan, build, verify and review (D135).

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

from prism.core import llm as llm_mod, model_agent, model_steps, modelling, request_agent
from prism.core.ai_draft import extract_json
from prism.core.config import Settings
from prism.core.model_spec import ModelSpec

HOW = ("test", "sql", "person")
TESTS = ("key_unique", "key_not_null", "row_counts")
ROW = re.compile(r"^\|\s*(A\d+)\s*\|(.*)\|\s*$")
MAX_FAIL_ROWS = 1000

PLAN_SYSTEM = """You are the delivery agent inside PRISM, an AI-native data platform. Write plan.md for building \
the model described by the accepted spec below, from the organisation's template. A reviewer reads and accepts \
your plan. Rules:
- Keep every template heading. Steps are short and ordered.
- The Checks table has one row per acceptance line of the spec, same numbers. How is one of: test (Check is one of \
key_unique, key_not_null, row_counts, or the name of a business rule the build will add), sql (Check is one SELECT \
over the table named output, in backticks, that returns the rows breaking the line; no rows means it holds; \
output columns only, no other tables, no files) or person (Check says what the person looks at).
- Prefer test or sql; use person only when no query on the output can show it (a schedule, a comparison with \
another system).

Template:
{template}

Reply with one JSON object and nothing else: {{"plan_markdown": "<the full plan.md>"}}"""

REVIEW_SYSTEM = """You are the reviewer agent inside PRISM. Review a model built for a request against the \
organisation's standards before a person approves it. Look for: a key that does not match the grain, amounts \
that are not decimal, timestamps not in UTC, personal or card data in the output, business rules still to \
confirm, columns the spec asks for that are missing, and anything the acceptance lines need that the SQL does \
not do. Do not repeat findings already listed. Reply with one JSON object and nothing else:
{{"findings": [{{"severity": "high|medium|low", "text": "<one sentence>"}}], "summary": "<two sentences>"}}"""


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
    if re.search(r"\b(card number|unmasked|personal column|never appears)\b", then):
        return "person", "List the output columns and confirm no full card number or personal column is there"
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
    accepted = (req.get("accepted") or {}).get("spec") or {}
    meta = {"Spec": f"spec.md (accepted {str(accepted.get('time', ''))[:10] or 'not yet'})",
            "Model": f"{model} ({layer})"}
    return request_agent._fill("plan", req["title"], sections, meta)


def draft_plan(settings: Settings, llm: llm_mod.LLMSettings, req: dict[str, Any], note: str | None = None
               ) -> dict[str, Any]:
    status = llm_mod.status(llm)
    if status["available"]:
        try:
            system = PLAN_SYSTEM.format(template=request_agent.template("plan")["body"])
            user = (f"Accepted spec.md:\n{req['current'].get('spec', '')}\n\nModel: {req.get('model') or req.get('model_name')}"
                    f" ({req.get('layer')}), inputs: {', '.join(req.get('inputs') or [])}"
                    + (f"\n\nReviewer note for this redraft: {note}" if note else ""))
            reply = extract_json(llm_mod.complete(llm, system, [{"role": "user", "content": user}], max_tokens=6000))
            plan = str(reply.get("plan_markdown") or "").strip()
            missing = [h for h in request_agent._headings(request_agent.template("plan")["body"]) if f"## {h}" not in plan]
            if not plan or missing:
                raise ValueError(f"the plan misses headings: {', '.join(missing) or 'all'}")
            if not parse_checks(plan):
                raise ValueError("the plan has no Checks rows")
            return {"drafter": "ai", "notice": None, "plan": plan + "\n"}
        except (llm_mod.LLMUnavailable, ValueError, KeyError, TypeError) as exc:
            notice = f"AI delivery agent unavailable ({str(exc).rstrip('.')}). The rule-based agent wrote this plan."
    else:
        notice = f"AI delivery agent unavailable: {status['reason']} The rule-based agent wrote this plan."
    return {"drafter": "rules", "notice": notice, "plan": rules_plan(req)}


# Build ------------------------------------------------------------------------------------------------

def _prompt(req: dict[str, Any], current: ModelSpec | None, note: str | None) -> str:
    answers = "\n".join(f"- {q['text']} {q['answer']}" for q in req.get("questions", []) if q.get("answer"))
    parts = [f"Request {req['id']}: {req['title']}", "", "Accepted intent:", req["current"].get("intent") or "",
             "", "Accepted spec:", req["current"].get("spec") or ""]
    if answers:
        parts += ["", "Answers from the originator:", answers]
    if current is not None and current.build.mode == "sql" and current.build.sql:
        parts += ["", "This is a change to an existing model. Its current SQL (keep what the request does not change):",
                  current.build.sql]
    if note:
        parts += ["", f"Fix this in the new draft: {note}"]
    return "\n".join(parts)


def unique_name(settings: Settings, domain: str, name: str) -> str:
    taken = set(modelling.model_names(settings, domain))
    if name not in taken:
        return name
    n = 2
    while f"{name}_{n}" in taken:
        n += 1
    return f"{name}_{n}"


def build_model(settings: Settings, llm: llm_mod.LLMSettings, req: dict[str, Any], note: str | None = None
                ) -> dict[str, Any]:
    """Draft the model with the modelling agent and save it as a model draft. Returns the build record."""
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
    try:
        out = model_agent.draft_model(settings, llm, domain, name, layer, inputs, skill, _prompt(req, current, note))
    except Exception as exc:  # noqa: BLE001 - a build problem is reported on the request, never a server error
        return {"ok": False, "model": name, "drafter": None, "notice": None, "time": _now(),
                "error": f"The agent could not draft the model: {exc}"}
    spec = out["spec"]
    if current is not None:  # keep what the agent does not draft (owner, load, params, schedule ...)
        spec = {**current.model_dump(exclude_none=True), **{k: v for k, v in spec.items() if k in
                ("build", "key", "tests", "description", "agent")}}
    spec["description"] = spec.get("description") or req["title"]
    try:
        modelling.save_model(settings, domain, spec)
    except (modelling.ModelError, ValueError) as exc:
        return {"ok": False, "model": name, "drafter": out["drafter"], "notice": out["notice"], "time": _now(),
                "error": f"The draft could not be saved: {exc}"}
    preview = out["preview"]
    return {"ok": bool(preview.get("ok")), "model": name, "drafter": out["drafter"], "notice": out["notice"],
            "time": _now(), "error": None if preview.get("ok") else (preview.get("error") or "the draft does not build"),
            "yaml": modelling.dump_model(modelling.load_model(settings, domain, name)[0])}


def _published_yaml(settings: Settings, domain: str, model: str) -> str | None:
    try:
        spec, status = modelling.load_model(settings, domain, model, prefer_draft=False)
    except Exception:  # noqa: BLE001 - a new model has no published copy
        return None
    return modelling.dump_model(spec) if status != "draft" else None


def build_markdown(settings: Settings, req: dict[str, Any], build: dict[str, Any]) -> str:
    domain, model = req["domain"], build["model"]
    lines = [f"# Build: {req['title']}", "", f"- Model: `{model}` ({req.get('layer') or ''})",
             f"- Built: {build['time']} by {'the agent' if build.get('drafter') else 'a person'}"
             + (f" ({'AI' if build['drafter'] == 'ai' else 'rule-based'} draft)" if build.get("drafter") else ""),
             f"- Status: {'builds' if build.get('ok') else 'does not build'}"]
    if build.get("notice"):
        lines.append(f"- Note: {build['notice']}")
    if build.get("error"):
        lines += ["", "## Problem", build["error"]]
    try:
        spec, _ = modelling.load_model(settings, domain, model)
    except Exception:  # noqa: BLE001
        return "\n".join(lines) + "\n"
    draft = modelling.dump_model(spec)
    before = _published_yaml(settings, domain, model)
    lines += ["", "## What changed"]
    if before is None:
        lines.append("A new model; nothing is published yet.")
    else:
        diff = list(difflib.unified_diff(before.splitlines(), draft.splitlines(), "published", "draft", lineterm="", n=2))
        lines += ["```diff", *diff, "```"] if diff else ["Nothing changed against the published model."]
    if spec.build.mode == "sql" and spec.build.sql:
        lines += ["", "## SQL", "```sql", spec.build.sql.rstrip(), "```"]
    lines += ["", "## Key and checks", f"- Key: {', '.join(spec.key)}",
              f"- Generated tests: {', '.join(spec.tests.generated) or 'none'}"]
    lines += [f"- Rule {r.name} ({r.status}): `{r.rule}`" for r in spec.tests.business]
    agent = spec.agent.model_dump() if getattr(spec, "agent", None) else {}
    reqs = agent.get("requirements") or []
    if reqs:
        lines += ["", "## Requirements the agent built to", *[f"- {r}" for r in reqs]]
    return "\n".join(lines) + "\n"


# Verify -----------------------------------------------------------------------------------------------

def _build_output(settings: Settings, spec: ModelSpec) -> dict[str, Any]:
    params = model_steps.resolve_params(spec, {})
    with modelling._model_session(settings, "local") as eng:
        return modelling._build(settings, eng, spec, params=params)


def _run_sql(output, sql: str) -> dict[str, Any]:
    duckdb = modelling._duckdb()
    try:
        modelling.check_select(sql)
    except modelling.ModelError as exc:
        return {"status": "error", "message": str(exc)}
    con = modelling._connect()
    try:
        con.register("output", output)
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
    tests = {t["name"]: t for t in built["tests"]}
    results = []
    for c in checks:
        if c["id"] in confirmed:
            seen = confirmed[c["id"]]
            results.append({**c, "status": seen["result"], "message": f"{seen['by']}: {seen['note']}",
                            "by": seen["by"]})
        elif c["how"] == "test":
            t = tests.get(c["check"])
            if t is None:
                results.append({**c, "status": "not_observed",
                                "message": f"the model has no test named {c['check']}; a person confirms it"})
            else:
                status = {"passed": "passed", "failed": "failed", "error": "failed"}.get(t["status"], "not_observed")
                results.append({**c, "status": status, "message": t["message"],
                                "samples": t.get("samples") or []})
        elif c["how"] == "sql":
            r = _run_sql(output, c["check"])
            if r["status"] == "error":
                r = {**r, "status": "not_observed", "message": f"{r['message']}; a person confirms it"}
            results.append({**c, **r})
        else:
            results.append({**c, "status": "not_observed", "message": "waits for a person to look and confirm"})
    return {"ok": True, "error": None, "row_count": output.num_rows,
            "columns": [f.name for f in output.schema], "results": results, "time": _now(), "model": model,
            "spec_status": status, "tests": [{k: t[k] for k in ("name", "status", "message")} for t in built["tests"]]}


LABEL = {"passed": "PASS", "failed": "FAIL", "not_observed": "NOT OBSERVED"}


def test_record(req: dict[str, Any], result: dict[str, Any]) -> str:
    counts = {k: sum(1 for r in result["results"] if r["status"] == k) for k in LABEL}
    overall = "FAIL" if counts["failed"] or not result["ok"] else "INCOMPLETE" if counts["not_observed"] else "PASS"
    lines = [f"# Test record: {req['title']}", "", f"- Model: `{result['model']}`, built on the local engine",
             f"- Run: {result['time']}", f"- Output rows: {result['row_count']}",
             f"- Result: {overall} ({counts['passed']} pass, {counts['failed']} fail, "
             f"{counts['not_observed']} not observed)"]
    if result.get("error"):
        lines += ["", "## Problem", result["error"]]
    lines += ["", "## Acceptance lines", "", "| # | Acceptance | How | Result | Evidence |", "|---|---|---|---|---|"]
    for r in result["results"]:
        evidence = str(r.get("message") or "").replace("|", "/")
        lines.append(f"| {r['id']} | {r['text'].replace('|', '/')} | {r['how']} | {LABEL[r['status']]} | {evidence} |")
    if result.get("tests"):
        lines += ["", "## Model tests"] + [f"- {t['name']}: {t['status']} ({t['message']})" for t in result["tests"]]
    lines += ["", "A line nobody saw run is NOT OBSERVED, never a pass."]
    return "\n".join(lines) + "\n"


# Review -----------------------------------------------------------------------------------------------

def review_findings(settings: Settings, llm: llm_mod.LLMSettings, req: dict[str, Any]) -> dict[str, Any]:
    model = (req.get("build") or {}).get("model") or req.get("model") or req.get("model_name")
    findings: list[dict[str, str]] = []
    try:
        spec, _ = modelling.load_model(settings, req["domain"], model)
    except Exception as exc:  # noqa: BLE001
        return {"drafter": "rules", "notice": None, "summary": "", "model": model,
                "findings": [{"severity": "high", "text": f"The model draft is missing: {exc}"}]}
    columns = [c.name for c in spec.columns] or (req.get("verify") or {}).get("columns") or []
    sensitive = [c for c in columns if request_agent.SENSITIVE.search(c.lower())]
    if sensitive:
        findings.append({"severity": "high", "text": f"The output has personal or card-like columns: "
                                                     f"{', '.join(sensitive)}. Confirm they may leave the model."})
    for rule in spec.tests.business:
        if rule.status == "to_confirm":
            findings.append({"severity": "medium", "text": f"Rule {rule.name} is still to confirm, so a breach only "
                                                           "warns. Confirm it on the Models page or accept that."})
    missing = [t for t in ("key_unique", "key_not_null") if t not in spec.tests.generated]
    if missing:
        findings.append({"severity": "medium", "text": f"Generated tests are off: {', '.join(missing)}."})
    if not spec.description:
        findings.append({"severity": "low", "text": "The model has no description."})
    person = [r for r in (req.get("verify") or {}).get("results", []) if r.get("by")]
    if person:
        findings.append({"severity": "low", "text": "Confirmed by a person, not a machine: "
                                                    + ", ".join(f"{r['id']} ({r['by']})" for r in person) + "."})
    summary, notice, drafter = "", None, "rules"
    status = llm_mod.status(llm)
    if status["available"]:
        try:
            user = (f"Spec:\n{req['current'].get('spec', '')}\n\nModel spec:\n{modelling.dump_model(spec)}\n\n"
                    f"Already found:\n" + "\n".join(f"- {f['text']}" for f in findings))
            reply = extract_json(llm_mod.complete(llm, REVIEW_SYSTEM, [{"role": "user", "content": user}],
                                                  max_tokens=4000))
            for f in reply.get("findings") or []:
                if isinstance(f, dict) and str(f.get("text") or "").strip():
                    sev = f.get("severity") if f.get("severity") in ("high", "medium", "low") else "medium"
                    findings.append({"severity": sev, "text": str(f["text"]).strip(), "by": "agent"})
            summary, drafter = str(reply.get("summary") or ""), "ai"
        except (llm_mod.LLMUnavailable, ValueError, KeyError, TypeError) as exc:
            notice = f"AI reviewer unavailable ({str(exc).rstrip('.')}). The rule-based review ran alone."
    else:
        notice = f"AI reviewer unavailable: {status['reason']} The rule-based review ran alone."
    return {"drafter": drafter, "notice": notice, "summary": summary, "findings": findings, "model": model}


def review_markdown(req: dict[str, Any], review: dict[str, Any]) -> str:
    accepted = req.get("accepted") or {}
    lines = [f"# Review: {req['title']}", "", f"- Model: `{review['model']}`", f"- Reviewed: {_now()}",
             f"- Reviewer: {'AI and rules' if review['drafter'] == 'ai' else 'rules'}"]
    if review.get("summary"):
        lines += ["", review["summary"]]
    lines += ["", "## Findings"]
    lines += [f"- {f['severity']}: {f['text']}" for f in review["findings"]] or ["- None."]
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
