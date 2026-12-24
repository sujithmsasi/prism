"""The agent rewrites checks whose columns are gone for the columns the table has now (D202).

A request can replace the columns of a model. The rules and worked examples of the build before it then name columns
that do not exist (D201). This module finds them, asks the agent for each one, and judges every answer before a person
sees it. It saves nothing: the person picks the rewrites to use on the page.

Two limits keep a rewrite honest:
- Only a check that cannot run goes to the agent. A check that runs and fails can be right about the table, so it is
  never sent, and a rewrite that runs and fails is shown as it is and not sent back to be bent until it passes.
- For a worked example the agent only says which column takes the place of which. PRISM puts the names in, so the agent
  never writes an input value or an expected value.
"""

from __future__ import annotations

import re
from typing import Any

import sqlglot
from pydantic import ValidationError
from sqlglot import exp
from sqlglot.optimizer.simplify import simplify

from prism.core import ai_log, ai_review, context_budget, grounding, llm as llm_mod, modelling, sensitive_data
from prism.core.ai_draft import extract_json
from prism.core.config import Settings
from prism.core.model_spec import ModelSpec

MAX_TRIES = 3
MAX_CHECKS = 25  # in one ask, so that the answer fits its limit (D163)
MAX_EARLIER_SQL = 8000
ROWS_FOR_MODEL = 5

SYSTEM_PROMPT = """You help a data engineer in PRISM, a declarative data platform. The columns of a table were changed. \
Some checks on the table still use columns that are gone, so they cannot run. Rewrite each check for the columns the \
table has now. The engineer sees the old and the new check side by side and decides.

Rules:
- Keep what the check means. Use the earlier SQL, when it is given, to see how a missing column was made.
- A missing column may be made from the new columns, for example a net amount from a credit and a debit column.
- When a part of a check cannot be written with the new columns, leave out that part and say so. When nothing useful \
is left, give no rewrite. Never write a check that is always true, and never make a check weaker so that it passes.
- A rule is one SQL condition that every row of the output must meet. Use only output columns, no query inside, and SQL \
that both DuckDB and Spark SQL run. Look at the sample rows before you compare a column with a text value.
- A worked example keeps all its values. You only say which column takes the place of a missing one. A column takes its \
place only when it holds the same value for the same row.
- "columns" has one entry for each missing column of the check. The value is the name of the new column, a list of \
names when it is made from more than one, or null when no column takes its place.
- For a worked example, "expect" has the missing output columns, with one name or null each. "inputs" has the missing \
input columns, written as "alias.column", with the name of one column of the same input or null.

Reply with one JSON object and nothing else:
{"rules": [{"name": "<name of the check>", "rule": "<the new condition, or null>", \
"columns": {"<missing column>": "<new column>"}, "description": "<one sentence: what the new check says>", \
"how": "<one or two sentences: what changed, or why it can only be removed>"}],
 "examples": [{"name": "<name of the check>", "keep": true, "expect": {"<missing column>": "<new column>"}, \
"inputs": {"<alias.missing column>": "<new column>"}, "description": "<one sentence>", "how": "<one or two sentences>"}]}
Set "keep" to false when the example shows nothing useful any more."""


# The checks to rewrite --------------------------------------------------------------------------------------------

def _old_checks(spec: ModelSpec, tests: list[dict[str, Any]], output: list[str]) -> list[dict[str, Any]]:
    """The rules and examples that use columns that do not exist, from the results of a build."""
    rules = {r.name: r for r in spec.tests.business}
    examples = {e.name: e for e in spec.tests.examples}
    out = []
    for t in tests:
        gone, inputs = t.get("missing_columns") or [], t.get("missing_inputs") or []
        if t["kind"] == "business" and gone:
            out.append({"kind": "business", "name": t["name"], "missing": gone, "missing_inputs": [],
                        "before": rules[t["name"]].model_dump(exclude_none=True)})
        elif t["kind"] == "example" and (gone or inputs):
            before = examples[t["name"]].model_dump(exclude_none=True)
            # An example stops at its inputs, before its expected columns are looked at.
            gone = list(dict.fromkeys(c for row in before["expect"] for c in row if c not in output))
            out.append({"kind": "example", "name": t["name"], "missing": gone, "missing_inputs": inputs, "before": before})
    return out


def _earlier_sql(settings: Settings, spec: ModelSpec, missing: set[str]) -> str | None:
    """The SQL of a kept, published or older version that has the most of the missing columns."""
    paths = modelling._paths(settings, spec.domain, spec.model)
    found: list[ModelSpec] = []
    try:
        if kept := modelling._earlier(paths):
            found.append(ModelSpec.model_validate(kept))
        if paths["published"].exists() or paths["baseline"].exists():
            found.append(modelling.load_model(settings, spec.domain, spec.model, prefer_draft=False)[0])
        for v in reversed(modelling.model_versions(settings, spec.domain, spec.model)):
            if old := modelling.model_version_spec(settings, spec.domain, spec.model, v["version"]):
                found.append(old)
    except (ValidationError, ValueError, KeyError, OSError):  # an old copy that cannot be read is no reason to stop
        pass
    best, most = None, 0
    for old in found:
        try:
            sql = modelling.planned_sql(settings, old) or ""
        except Exception:  # noqa: BLE001 - an old version may read inputs that are gone
            continue
        words = {w.lower() for w in re.findall(r"\w+", sql)}
        if (n := sum(m.lower() in words for m in missing)) > most:
            best, most = sql, n
    return best[:MAX_EARLIER_SQL] if best else None


def _facts(settings: Settings, spec: ModelSpec, built: dict[str, Any], old: list[dict[str, Any]]) -> str:
    guard = sensitive_data.Guard.for_settings(settings, sensitive_data.domain_labels(settings, spec.domain))
    rows = context_budget.sample_rows({"output": guard.rows(built["rows"][:ROWS_FOR_MODEL])}, max_rows=ROWS_FOR_MODEL)
    missing = {m for c in old for m in c["missing"]}
    facts: dict[str, Any] = {
        "table": {"name": spec.model, "about": spec.description, "key": spec.key},
        "output_columns": [f"{c['name']} {c['type']}" for c in built["columns"]],
        "sample_rows": rows["output"], "sql_now": modelling.planned_sql(settings, spec),
        "earlier_sql": _earlier_sql(settings, spec, missing),
        "rules": [{"name": c["name"], "rule": guard.text(c["before"]["rule"]), "about": c["before"].get("description"),
                   "missing_columns": c["missing"]} for c in old if c["kind"] == "business"],
        "examples": [{"name": c["name"], "about": c["before"].get("description"),
                      "expected_rows": guard.rows(c["before"]["expect"]),
                      "missing_output_columns": c["missing"], "missing_input_columns": c["missing_inputs"]}
                     for c in old if c["kind"] == "example"],
    }
    if aliases := {m.split(".")[0] for c in old for m in c["missing_inputs"]}:
        facts["input_columns"] = {a: cols for a, cols in _input_columns(settings, spec).items() if a in aliases}
    return context_budget.json_text({k: v for k, v in facts.items() if v})


def _input_columns(settings: Settings, spec: ModelSpec) -> dict[str, list[str]]:
    return {i.alias: list(modelling._input_schema(settings, spec.domain, i).names) for i in spec.inputs}


# Reading an answer ------------------------------------------------------------------------------------------------

def _names(value: Any) -> list[str]:
    return [str(v) for v in (value if isinstance(value, list) else [value]) if v]


def _matches(what: Any, asked: list[str], known: list[str], single: bool) -> dict[str, list[str]]:
    """Missing column -> the columns that take its place, none for no match. Raises ValueError when it is not usable."""
    said = {str(k).lower(): v for k, v in what.items()} if isinstance(what, dict) else {}
    left = [a for a in asked if a.lower() not in said]
    if left:
        raise ValueError(f"say what takes the place of {', '.join(left)}. Leave it blank (null) when no column does")
    real = {k.lower(): k for k in known}
    out = {}
    for a in asked:
        names = _names(said[a.lower()])
        if wrong := [n for n in names if n.lower() not in real]:
            raise ValueError(f"there is no column {', '.join(wrong)}")
        if single and len(names) > 1:
            raise ValueError(f"only one column can take the place of {a} in a worked example")
        out[a] = [real[n.lower()] for n in names]
    return out


_TWIN = "The rule {} already checks this for the new columns."
_IS_THERE = ("high", "The same check is already there.")


def _condition(rule: str) -> exp.Expression:
    try:
        tree = sqlglot.parse_one(f"SELECT * FROM output WHERE {rule}", read="duckdb")
    except (sqlglot.errors.ParseError, sqlglot.errors.TokenError) as exc:
        raise ValueError("the rule is not a complete SQL condition") from exc
    if not isinstance(tree, exp.Select) or len(list(tree.find_all(exp.Select))) > 1 or tree.args.get("group"):
        raise ValueError("the rule must be one condition, with no query inside")
    return tree.args["where"].this


def _literals(tree: exp.Expression) -> list[str]:
    return list(dict.fromkeys(v.this for v in tree.find_all(exp.Literal) if v.is_string or v.this not in ("0", "1")))


def _only_names(old: exp.Expression, new: exp.Expression, places: dict[str, list[str]]) -> bool:
    """The new condition is the old one, with one new name for each missing column and nothing else changed."""
    to = {m.lower(): names[0] for m, names in places.items() if len(names) == 1}
    renamed = old.copy()
    for col in list(renamed.find_all(exp.Column)):
        if name := to.get(col.name.lower()):
            col.set("this", exp.to_identifier(name))
    return renamed.sql("duckdb", normalize=True) == new.sql("duckdb", normalize=True)


def _same_rule(a: str, b: str) -> bool:
    try:
        return _condition(a).sql("duckdb", normalize=True) == _condition(b).sql("duckdb", normalize=True)
    except ValueError:
        return False


def _new_rule(check: dict[str, Any], answer: dict[str, Any], spec: ModelSpec, output: list[str]) -> dict[str, Any]:
    rule = str(answer.get("rule") or "").strip().rstrip(";").strip()
    if not rule:
        return {"after": None, "columns": {m: [] for m in check["missing"]}}
    places = _matches(answer.get("columns"), check["missing"], output, single=False)
    tree = _condition(rule)
    if gone := grounding.missing_columns(rule, output):
        raise ValueError(f"the table has no column {', '.join(gone)}")
    used = {c.name.lower() for c in tree.find_all(exp.Column)}
    if not used or isinstance(simplify(tree.copy()), exp.Boolean):
        raise ValueError("the rule gives the same answer for every row, so it checks nothing")
    if unused := [n for names in places.values() for n in names if n.lower() not in used]:
        raise ValueError(f"\"columns\" names {', '.join(unused)}, but the rule does not use it")
    old_ones = {c["name"] for c in check["all"]}
    twin = next((r.name for r in spec.tests.business if r.name not in old_ones and _same_rule(r.rule, rule)), None)
    if twin:
        return {"after": None, "columns": places, "how": _TWIN.format(twin), "facts": [_IS_THERE]}
    facts = []
    old = _condition(check["before"]["rule"])
    was, now = _literals(old), _literals(tree)
    if any(v == sensitive_data.HIDDEN or v in {sensitive_data.shape(w) for w in was if sensitive_data.shape(w) != w}
           for v in now if v not in was):
        raise ValueError("the rule has a value that PRISM hides from the AI. Change this check by hand")
    if not _only_names(old, tree, places):
        facts.append(("medium", "The agent changed more than the column names. Compare the old and the new check."))
    known = {c.name.lower() for c in old.find_all(exp.Column)} | {n.lower() for names in places.values() for n in names}
    if more := sorted(used - known):
        facts.append(("medium", f"The new check also looks at {', '.join(more)}, which the old one did not."))
    if lost := [v for v in was if v not in now]:
        facts.append(("medium", f"The new check no longer has these values: {', '.join(lost)}."))
    if added := [v for v in now if v not in was]:
        facts.append(("medium", f"The agent wrote values that were not in the old check: {', '.join(added)}."))
    after = {**check["before"], "rule": rule}
    return {"after": _described(after, answer), "columns": places, "facts": facts}


def _new_example(check: dict[str, Any], answer: dict[str, Any], output: list[str],
                 inputs: dict[str, list[str]]) -> dict[str, Any]:
    if answer.get("keep") is False:
        return {"after": None, "columns": {m: [] for m in [*check["missing"], *check["missing_inputs"]]}}
    expect = _matches(answer.get("expect"), check["missing"], output, single=True)
    places, by_alias = dict(expect), {}
    for full in check["missing_inputs"]:
        alias = full.split(".")[0]
        places |= _matches(answer.get("inputs"), [full], inputs[alias], single=True)
        by_alias.setdefault(alias, {})[full.split(".", 1)[1]] = places[full]
    before = check["before"]
    after = {k: v for k, v in before.items() if k not in modelling.EXAMPLE_MARKS}
    after["expect"] = [_renamed(row, expect) for row in before["expect"]]
    after["inputs"] = {a: [_renamed(row, by_alias.get(a, {})) for row in rows] for a, rows in before["inputs"].items()}
    if not all(after["expect"]):
        return {"after": None, "columns": places, "how": "No expected column of this example has a match in the table."}
    return {"after": _described(after, answer), "columns": places, "facts": []}


def _renamed(row: dict[str, Any], places: dict[str, list[str]]) -> dict[str, Any]:
    """The same values under the new names. A column with no match is left out."""
    out: dict[str, Any] = {k: v for k, v in row.items() if k not in places}
    for k, v in row.items():
        for new in places.get(k, []):
            if new in out and out[new] != v:
                raise ValueError(f"{k} cannot become {new}, because the example has another value there")
            out[new] = v
    return out


def _described(after: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    text = str(answer.get("description") or "").strip()
    return {**after, "description": text} if text else after


# Asking -----------------------------------------------------------------------------------------------------------

def rewrite(settings: Settings, domain: str, data: dict[str, Any], params: dict[str, Any] | None = None,
            llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Ask the agent to rewrite the checks of this model that use columns that do not exist.

    Returns `items` (one per check: before, after or None for "only remove it", the columns that take a place, how, the
    test result and how sure PRISM is), `left` (checks with no usable answer, with the reason) and a `notice`."""
    built = modelling.preview(settings, domain, data, params=params)
    if not built["ok"]:
        raise modelling.ModelError("The model must build before its checks can be rewritten. "
                                   + str(built["error"] or "; ".join(e["message"] for e in built["errors"])))
    spec = ModelSpec.model_validate({**data, "domain": domain})
    output = [c["name"] for c in built["columns"]]
    every = _old_checks(spec, built["tests"], output)
    old = every[:MAX_CHECKS]
    if not old:
        return _result([], {}, None, "Every check uses columns that exist. There is nothing to rewrite.")
    llm = llm or llm_mod.load_llm_settings(settings)
    status = llm_mod.status(llm)
    if not status["available"]:
        return _result([], {}, llm, f"The AI is not available: {status['reason']}")
    for c in old:
        c["all"] = every
    inputs = _input_columns(settings, spec)
    messages: list[dict[str, Any]] = [{"role": "user", "content": [llm_mod.cached(_facts(settings, spec, built, old))]}]
    waiting, done, notice = {(c["kind"], c["name"]): c for c in old}, [], None
    wrong: dict[tuple[str, str], str] = {}
    with ai_log.scope(feature="rewrite_checks"):
        for attempt in range(1, MAX_TRIES + 1):
            try:
                reply = llm_mod.complete(llm, SYSTEM_PROMPT, messages)
            except llm_mod.LLMUnavailable as exc:
                notice = f"The AI stopped before it was done: {exc}" if done else f"The AI is not available: {exc}"
                break
            found, wrong = _read(reply, waiting, spec, output, inputs)
            found, failed = _tried(settings, domain, spec, params, found)
            wrong |= failed
            for item in found:
                waiting.pop((item["kind"], item["name"]))
                done.append(_judged(item, attempt))
            if not wrong:
                ai_log.result("used")
                break
            problems = "; ".join(f"{name}: {why}" for (_, name), why in wrong.items())
            ai_log.result("retried" if attempt < MAX_TRIES else "used" if done else "dropped", problems)
            messages += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": "PRISM keeps the other checks. Correct only these, and send the "
                                                     f"same JSON shape again: {problems}."}]
    order = [(c["kind"], c["name"]) for c in old]
    done.sort(key=lambda i: order.index((i["kind"], i["name"])))
    _drop_twins(done)
    left = {k: wrong.get(k, "the agent gave no answer") for k in waiting} if not notice or done else {}
    if len(every) > len(old) and not notice:
        notice = f"The agent takes {MAX_CHECKS} checks at a time. Ask again for the other {len(every) - len(old)}."
    return _result(done, left, llm, notice)


def _result(items: list[dict[str, Any]], left: dict[tuple[str, str], str], llm: llm_mod.LLMSettings | None,
            notice: str | None) -> dict[str, Any]:
    return {"items": items, "left": [{"kind": k, "name": n, "why": why} for (k, n), why in left.items()],
            "notice": notice, "model": llm_mod.model_for(llm, "rewrite_checks") if llm else None}


def _read(reply: str, waiting: dict[tuple[str, str], dict[str, Any]], spec: ModelSpec, output: list[str],
          inputs: dict[str, list[str]]) -> tuple[list[dict[str, Any]], dict[tuple[str, str], str]]:
    """The usable rewrites of an answer, and what is wrong with each of the others."""
    try:
        said = extract_json(reply)
    except ValueError as exc:
        return [], {k: f"the answer could not be read ({exc})" for k in waiting}
    answers = {(kind, str(a.get("name"))): a for kind, part in (("business", "rules"), ("example", "examples"))
               for a in (said.get(part) if isinstance(said.get(part), list) else []) if isinstance(a, dict)}
    good, wrong = [], {}
    for key, check in waiting.items():
        if key not in answers:
            wrong[key] = "there is no answer for this check"
            continue
        a = answers[key]
        try:
            new = _new_rule(check, a, spec, output) if key[0] == "business" else _new_example(check, a, output, inputs)
            how = str(new.pop("how", None) or a.get("how") or "").strip()
            if not how:
                raise ValueError("say in \"how\" what changed")
        except ValueError as exc:
            wrong[key] = str(exc)
            continue
        good.append({"kind": key[0], "name": key[1], "before": check["before"], "how": how, "facts": [], **new})
    return good, wrong


def _tried(settings: Settings, domain: str, spec: ModelSpec, params: dict[str, Any] | None, items: list[dict[str, Any]]
           ) -> tuple[list[dict[str, Any]], dict[tuple[str, str], str]]:
    """Run the new checks on the test data. One that cannot run is not usable. One that fails is, and says so."""
    new = [i for i in items if i["after"]]
    if not new:
        return items, {}
    trial = spec.model_dump(exclude_none=True)
    trial["tests"] = {"generated": [], "business": [i["after"] for i in new if i["kind"] == "business"],
                      "examples": [i["after"] for i in new if i["kind"] == "example"]}
    built = modelling.preview(settings, domain, trial, limit=0, params=params)
    if not built["ok"]:
        why = built["error"] or "; ".join(e["message"] for e in built["errors"])
        return [i for i in items if not i["after"]], {(i["kind"], i["name"]): why for i in new}
    results = {(t["kind"], t["name"]): t for t in built["tests"]}
    good, wrong = [], {}
    for i in items:
        key = (i["kind"], i["name"])
        if i["after"] and results[key]["status"] == "error":
            wrong[key] = results[key]["message"]
            continue
        if i["after"]:
            i["result"] = {k: results[key][k] for k in ("status", "message")}
        good.append(i)
    return good, wrong


def _drop_twins(items: list[dict[str, Any]]) -> None:
    """Two old checks can become the same new one. The first stays, the others can go."""
    seen: list[dict[str, Any]] = []
    for i in items:
        if i["kind"] != "business" or not i["after"]:
            continue
        twin = next((s for s in seen if _same_rule(s["after"]["rule"], i["after"]["rule"])), None)
        if twin is None:
            seen.append(i)
            continue
        i.pop("result")
        i.update(after=None, how=_TWIN.format(twin["name"]), pick=False,
                 confidence=ai_review.combine([ai_review.signal(*_IS_THERE)]))


def _judged(item: dict[str, Any], attempt: int) -> dict[str, Any]:
    """How sure PRISM is, from what it can see itself (D153)."""
    facts = item.pop("facts")
    if item["after"] is None:
        facts = facts or [("low", "There is no new check. If you remove it, nothing checks this any more.")]
    else:
        if lost := [m for m, new in item["columns"].items() if not new]:
            facts.append(("low", f"No column takes the place of {', '.join(lost)}. This part is no longer checked."))
        if item["result"]["status"] in ("failed", "warned"):
            facts.append(("medium", "The new check runs, but it does not pass on the test data. Look at the result."))
        if attempt > 1:
            facts.append(("medium", f"The agent needed {attempt} tries."))
        facts = facts or [("high", "Only the column names changed, and the check passes on the test data.")]
    sure = ai_review.combine([ai_review.signal(*f) for f in facts])
    # `pick`: ticked when the page first shows it. Only a check with new names and nothing else changed is.
    return {**item, "confidence": sure, "pick": bool(item["after"]) and sure["level"] == "high"}
