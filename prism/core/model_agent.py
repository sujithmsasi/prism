"""The modelling agent: drafts a model's requirements, SQL, key and rules from a skill and a prompt (D52).

A skill is a markdown file in prism/core/model_skills/ (front matter: name, title, layers, description, and what
a person reads before choosing it: use_when, needs, gives, example, D223; body: instructions for the model).
The agent sees the inputs' columns, types, keys and descriptions and a few rows
of each input as the local engine sees them (synthetic data only), within the context budget (D145). Core runs the proposed SQL on the inputs
with DuckDB and sends any error back, at most three tries. Without an LLM connection the caller gets the
rule-based suggestion with a notice.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from prism.core import ai_log, catalog, context_budget, grounding, llm as llm_mod, modelling, sensitive_data
from prism.core.ai_draft import extract_json
from prism.core.config import Settings
from prism.core.model_spec import ModelInput, format_sql

SKILLS_DIR = Path(__file__).with_name("model_skills")
MAX_TRIES = 3
ROWS_FOR_MODEL = 5

SYSTEM_PROMPT = """You are the modelling assistant of PRISM, a declarative data platform. A data engineer is \
designing a {layer} table from catalog objects that are already loaded into the datalake. You draft the model; \
the engineer reviews it, previews it on test data and approves it, so be precise rather than creative.

Skill: {skill_title}
{skill_body}

Rules for the SQL:
- Exactly one SELECT statement (CTEs with WITH are fine). No DDL, DML, SET, PRAGMA, file or URL functions.
- Refer to each input by its alias, which is its table name: FROM <alias>, JOIN <alias> ON ...
- Portable SQL that both DuckDB and Spark SQL run: standard joins, CASE, COALESCE, CAST, UPPER, TRIM, \
window functions, GROUP BY. Avoid engine-specific functions.
- Output columns in snake_case, each named with AS.
- Types: the SQL is written for DuckDB and turned into Spark SQL for Spark. TIMESTAMP has no time zone (Spark \
runs it as TIMESTAMP_NTZ); TIMESTAMPTZ has one (Spark TIMESTAMP). When asked for timestamp_ntz, write TIMESTAMP \
and say so.
- When the request lists changes to make, start from the earlier SQL it shows, keep everything else, and say \
in "changes" what you did with each one.
- Business rules the model already has are kept by PRISM under their names. Add a rule only for something \
they do not check yet.

Reply with one JSON object and nothing else:
{{"requirements": [<3 to 8 short sentences: the grain, joins and why, filters, derivations, edge cases>],
  "sql": "<the SELECT>",
  "key": [<output column names that identify a row>],
  "description": "<one sentence describing the table>",
  "business_rules": [{{"name": "<snake_case>", "rule": "<SQL boolean expression over output columns>", \
"description": "<one sentence>"}}],
  "rationale": [<2 to 5 short sentences for the reviewer>],
  "changes": [{{"change": "<one change the request asked for, in its words>", "done": "yes|already|no", \
"how": "<one plain sentence: what you changed, why it was already so, or why you did not>"}}]}}"""


LAYERS = ("base", "master", "mart")


class SkillFileError(ValueError):
    """A skill file that PRISM cannot use. The message names the file and the field."""


def list_skills() -> list[dict[str, Any]]:
    """Every skill, in the order of the list on the page: by `order`, then by title (D223)."""
    out = [_skill(path) for path in sorted(SKILLS_DIR.glob("*.md"))]
    return sorted(out, key=lambda s: (s["order"], s["title"]))


def _skill(path: Path) -> dict[str, Any]:
    """One skill file as the API gives it. The page shows `use_when`, `needs`, `gives` and `example` before the
    agent runs, so a file without them is refused here and not shown half empty (D223)."""
    meta, body = _parse(path)

    def wrong(field: str, why: str) -> SkillFileError:
        return SkillFileError(f"Skill file {path.name}: `{field}` {why}.")

    for field in ("name", "title", "description", "use_when", "needs", "example"):
        if not isinstance(meta.get(field), str) or not meta[field].strip():
            raise wrong(field, "is missing")
    if meta["name"] != path.stem:
        raise wrong("name", "must be the name of the file")
    layers = meta.get("layers")
    if not isinstance(layers, list) or not layers or any(layer not in LAYERS for layer in layers):
        raise wrong("layers", f"must list one or more of {', '.join(LAYERS)}")
    gives = meta.get("gives")
    if not isinstance(gives, list) or not gives or any(not isinstance(g, str) or not g.strip() for g in gives):
        raise wrong("gives", "must be a list of sentences")
    numbers = {"min_inputs": meta.get("min_inputs", 1), "order": meta.get("order", 100)}
    for field, value in numbers.items():
        if not isinstance(value, int) or isinstance(value, bool) or value < 1:
            raise wrong(field, "must be a whole number, 1 or more")
    if not body:
        raise wrong("body", "is empty: the instructions for the model go under the second `---`")
    return {"name": meta["name"], "title": meta["title"].strip(), "layers": layers,
            "description": meta["description"].strip(), "use_when": meta["use_when"].strip(),
            "needs": meta["needs"].strip(), "gives": [g.strip() for g in gives], "example": meta["example"].strip(),
            **numbers, "instructions": body}


def _parse(path: Path) -> tuple[dict[str, Any], str]:
    text = path.read_text(encoding="utf-8")
    if text.startswith("---"):
        _, front, body = text.split("---", 2)
        try:
            meta = yaml.safe_load(front) or {}
        except yaml.YAMLError as exc:
            raise SkillFileError(f"Skill file {path.name}: the lines between the two `---` cannot be read. {exc}") from exc
        return (meta if isinstance(meta, dict) else {}), body.strip()
    return {}, text.strip()


def get_skill(name: str) -> dict[str, Any]:
    for skill in list_skills():
        if skill["name"] == name:
            return skill
    raise catalog.NotFound(f"skill {name!r} not found")


def _inputs_for_prompt(settings: Settings, domain: str, inputs: list[ModelInput], prompt: str = ""
                       ) -> list[dict[str, Any]]:
    """Columns, key and a few rows of each input, as the local engine sees them. Every column is listed with its
    type; the rows leave out PRISM's own audit columns unless the prompt names one, and long values are cut, so
    the sample stays within the context budget (D145). Values of sensitive columns are masked (D154)."""
    out, rows = [], {}
    with catalog.engine_session(settings) as engine:
        con = modelling._connect()
        try:
            for inp in inputs:
                cols, key = modelling._columns_of(settings, domain, inp)
                table, source, _ = modelling._input_table(settings, engine, con, domain, inp, 0)
                desc = None
                if inp.kind == "object":
                    desc = catalog.load_table_spec(settings, domain, inp.ref).description
                out.append({"alias": inp.alias, "object": inp.ref, "kind": inp.kind, "description": desc,
                            "key": key, "columns": cols, "data": source})
                rows[inp.alias] = modelling._rows(table.slice(0, ROWS_FOR_MODEL))
        finally:
            con.close()
    named = {w.lower() for w in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", prompt or "")}
    # Sensitive values are masked or hidden before they reach the model (D154).
    guard = sensitive_data.Guard.for_settings(settings, sensitive_data.domain_labels(settings, domain))
    shaped = context_budget.sample_rows(guard.rows_by_input(rows), drop=context_budget.audit_columns(settings),
                                        keep=named, max_rows=ROWS_FOR_MODEL)
    for item in out:
        item["rows"] = shaped.get(item["alias"], [])
    return out


def _output_names(result: dict[str, Any]) -> list[str]:
    return [c["name"] for c in result.get("columns") or []]


def _spec_from(proposal: dict[str, Any], base: dict[str, Any], skill: dict[str, Any], prompt: str) -> dict[str, Any]:
    sql = format_sql(str(proposal.get("sql") or "").strip().rstrip(";"))
    key = proposal.get("key") or []
    if not sql:
        raise ValueError("the reply has no sql")
    if not isinstance(key, list) or not key:
        raise ValueError("the reply has no key")
    rules = []
    for r in proposal.get("business_rules") or []:
        if isinstance(r, dict) and r.get("name") and r.get("rule"):
            rules.append({"name": str(r["name"]), "rule": str(r["rule"]), "description": r.get("description"),
                          "status": "to_confirm"})
    return {
        **base,
        "description": proposal.get("description") or base.get("description"),
        "build": {"mode": "sql", "sql": sql},
        "key": [str(k) for k in key],
        "tests": {"generated": ["key_unique", "key_not_null", "row_counts"], "business": rules},
        "agent": {"skill": skill["name"], "prompt": prompt,
                  "requirements": [str(x) for x in proposal.get("requirements") or []][:10],
                  "rationale": [str(x) for x in proposal.get("rationale") or []][:8]},
    }


def draft_model(settings: Settings, llm: llm_mod.LLMSettings, domain: str, model: str, layer: str,
                inputs: list[dict[str, Any]], skill_name: str, prompt: str) -> dict[str, Any]:
    """Return {"spec", "drafter", "notice", "preview", "tries", "model"}; never raises for model problems."""
    skill = get_skill(skill_name)
    suggestion = modelling.suggest(settings, domain, model, layer, inputs)
    base = suggestion["spec"]
    picked = [ModelInput.model_validate(i) for i in base["inputs"]]
    info: dict[str, Any] = {"tries": 0, "model": llm.model_id, "provider": llm.provider}

    def fallback(why: str) -> dict[str, Any]:
        spec = {**base, "agent": {"skill": skill["name"], "prompt": prompt, "requirements": suggestion["notes"],
                                  "rationale": []}}
        return {**info, "spec": spec, "drafter": "rules", "notice": f"{why.rstrip().rstrip('.')}. Showing the rule-based suggestion instead.",
                "preview": modelling.preview(settings, domain, spec)}

    status = llm_mod.status(llm)
    if not status["available"]:
        return fallback(f"AI draft unavailable: {status['reason']}")
    context = _inputs_for_prompt(settings, domain, picked, prompt)
    system = SYSTEM_PROMPT.format(layer=layer, skill_title=skill["title"], skill_body=skill["instructions"])
    shown = [context_budget.compact_input(c) for c in context]
    user = (f"Model name: {model}\nLayer: {layer}\nWhat the engineer wants:\n{prompt.strip() or '(no prompt)'}\n\n"
            "Inputs (columns as name and type; sample rows as a table, values in the order of sample.columns):\n"
            f"{context_budget.json_text(shown)}")
    known = {c["alias"]: [col["name"] for col in c["columns"]] for c in context}
    # The whole first message is cached (D151): a retry sends it again with the reason, and reads it from the cache.
    messages: list[dict[str, Any]] = [{"role": "user", "content": [llm_mod.cached(user)]}]
    problem = ""
    with ai_log.scope(feature="model_draft"):
        for attempt in range(1, MAX_TRIES + 1):
            info["tries"] = attempt
            try:
                reply = llm_mod.complete(llm, system, messages)
            except llm_mod.LLMUnavailable as exc:
                return fallback(f"AI draft unavailable: {exc}")
            try:
                spec = _spec_from(extract_json(reply), base, skill, prompt)
                # Grounding (D145): names first, so the agent hears which name is wrong, not only the engine's error.
                wrong = grounding.sql_problems(spec["build"]["sql"], known, what="The SQL")
                result = modelling.preview(settings, domain, spec)
                if not result["ok"]:
                    error = result["error"] or "; ".join(f"{e['path']}: {e['message']}" for e in result["errors"])
                    raise ValueError(" ".join([*wrong, error]).strip())
                wrong = grounding.model_problems(spec["key"], spec["tests"]["business"], _output_names(result))
                if wrong:
                    raise ValueError(" ".join(wrong))
                broken = [t for t in result["tests"] if t["status"] == "error"]
                if broken:
                    raise ValueError("; ".join(f"rule {t['name']}: {t['message']}" for t in broken))
            except (ValueError, KeyError, TypeError, ValidationError) as exc:
                problem = str(exc)
                ai_log.result("retried" if attempt < MAX_TRIES else "dropped", problem)
            else:
                ai_log.result("used")
                return {**info, "spec": spec, "drafter": "ai", "notice": None, "preview": result,
                        "changes": _changes(extract_json(reply))}
            messages += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": f"That draft does not run: {problem}. Reply with the corrected "
                                                     "JSON object only."}]
    return fallback(f"The AI draft did not run after {MAX_TRIES} tries ({problem}).")


MAX_CHANGES = 100  # a person can queue many points at once, and each has its own answer (D208)


def _changes(proposal: dict[str, Any]) -> list[dict[str, str]]:
    """What the agent says it did with each change it was asked for: yes, already (no edit needed) or no."""
    out = []
    for c in proposal.get("changes") or []:
        if isinstance(c, dict) and str(c.get("change") or "").strip():
            done = str(c.get("done") or "").strip().lower()
            out.append({"change": str(c["change"]).strip()[:500],
                        "done": done if done in ("yes", "already", "no") else "no",
                        "how": str(c.get("how") or "").strip()[:500]})
    return out[:MAX_CHANGES]


def agent_draft(settings: Settings, domain: str, model: str, layer: str, inputs: list[dict[str, Any]],
                skill: str, prompt: str) -> dict[str, Any]:
    """Front-end entry point: uses the configured LLM connection (Settings > LLM connection)."""
    return draft_model(settings, llm_mod.load_llm_settings(settings), domain, model, layer, inputs, skill, prompt)
