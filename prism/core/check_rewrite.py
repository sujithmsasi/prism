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
from collections.abc import Callable
from functools import partial
from typing import Any

import sqlglot
from sqlglot import exp
from sqlglot.optimizer.simplify import simplify

from prism.core import ai_log, ai_review, context_budget, grounding, llm as llm_mod, modelling, sensitive_data
from prism.core.ai_draft import extract_json
from prism.core.config import Settings
from prism.core.model_spec import ModelSpec

MAX_TRIES = 3
MAX_CHECKS = 25  # in one ask, so that the answer fits its limit (D163)
MAX_EARLIER_SQL = 8000
LONG_NUMBER = 5  # digits. A shorter number in a check is a limit, not a number that points to a person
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
    copies: list[Callable[[], ModelSpec | None]] = [
        lambda: ModelSpec.model_validate(kept) if (kept := modelling._earlier(paths)) else None]
    if paths["published"].exists() or paths["baseline"].exists():
        copies.append(lambda: modelling.load_model(settings, spec.domain, spec.model, prefer_draft=False)[0])
    copies += [partial(modelling.model_version_spec, settings, spec.domain, spec.model, v["version"])
               for v in reversed(modelling.model_versions(settings, spec.domain, spec.model))]
    best, most = None, 0
    for read in copies:
        try:
            old = read()
            sql = modelling.planned_sql(settings, old) if old else None
        except Exception:  # noqa: BLE001 - an old copy that cannot be read, or reads inputs that are gone, is skipped
            continue
        if not sql:
            continue
        words = {w.lower() for w in re.findall(r"\w+", sql)}
        if (n := sum(m.lower() in words for m in missing)) > most:
            best, most = sql, n
    return best


# What the AI gets -------------------------------------------------------------------------------------------------

def _hide(guard: sensitive_data.Guard, sql: str | None, condition: bool = False) -> str | None:
    """SQL with the values of personal columns hidden: a text (or a long number) that is compared with such a column, or
    that is given its name."""
    if not sql:
        return sql
    try:
        tree = _condition(sql) if condition else sqlglot.parse_one(sql, read="duckdb")
    except (ValueError, sqlglot.errors.SqlglotError):
        return guard.text(sql)
    for value in list(tree.find_all(exp.Literal)):
        if value.is_string or len(value.this) >= LONG_NUMBER:
            if column := next((c for c in _columns_of(value) if guard.action(c) != "keep"), None):
                value.replace(exp.Literal.string(str(guard.value(column, value.this))))
    return guard.text(tree.sql("duckdb", pretty=not condition))


def _columns_of(value: exp.Expression) -> list[str]:
    """The columns that a value in SQL belongs to."""
    node = value.parent
    while node is not None and not isinstance(node, exp.Select):
        if isinstance(node, exp.Alias):
            return [node.alias]
        if isinstance(node, (exp.Predicate, exp.Func)) and not isinstance(node, (exp.Case, exp.If, exp.Connector)):
            if columns := [c.name for c in node.find_all(exp.Column)]:
                return columns
        node = node.parent
    return []


def _for_ai(message: str, seen: str) -> str:
    """A message of the engine can quote a value of the table. Only what the AI has seen already goes to it."""
    def quoted(m: re.Match[str]) -> str:
        return m.group(0) if m.group(2) in seen else f"{m.group(1)}{sensitive_data.HIDDEN}{m.group(1)}"

    text = re.sub(r"(?<!\w)(['\"])(.*?)\1(?!\w)", quoted, message)
    return re.sub(rf"\d{{{LONG_NUMBER},}}", lambda m: m.group(0) if m.group(0) in seen else sensitive_data.HIDDEN, text)


def _facts(settings: Settings, spec: ModelSpec, built: dict[str, Any], old: list[dict[str, Any]],
           guard: sensitive_data.Guard) -> str:
    # The rows and the SQL come first: from them the guard learns the values to hide in the other texts.
    rows = context_budget.sample_rows({"output": guard.rows(built["rows"][:ROWS_FOR_MODEL])}, max_rows=ROWS_FOR_MODEL)
    missing = {m for c in old for m in c["missing"]}
    expected = {c["name"]: guard.rows(c["before"]["expect"]) for c in old if c["kind"] == "example"}
    rules = {c["name"]: _hide(guard, c["before"]["rule"], condition=True) for c in old if c["kind"] == "business"}
    sql_now = _hide(guard, modelling.planned_sql(settings, spec))
    earlier = _hide(guard, _earlier_sql(settings, spec, missing))
    about = {(c["kind"], c["name"]): guard.text(c["before"].get("description") or "") or None for c in old}
    facts: dict[str, Any] = {
        "table": {"name": spec.model, "about": guard.text(spec.description or ""), "key": spec.key},
        "output_columns": [f"{c['name']} {c['type']}" for c in built["columns"]],
        "sample_rows": rows["output"], "sql_now": sql_now,
        "earlier_sql": earlier and earlier[:MAX_EARLIER_SQL],
        "rules": [{"name": c["name"], "rule": rules[c["name"]], "about": about["business", c["name"]],
                   "missing_columns": c["missing"]} for c in old if c["kind"] == "business"],
        "examples": [{"name": c["name"], "about": about["example", c["name"]], "expected_rows": expected[c["name"]],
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
_NEW_TWIN = "The new check {0} checks the same. Remove this one only if you use {0}."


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


def _plain(tree: exp.Expression, to: dict[str, str] | None = None) -> exp.Expression:
    """The condition without brackets, with small letters in every name, and with new names for the columns in `to`.
    The order of AND, OR and NOT is in the tree itself, so two conditions are the same when their trees are."""
    def plain(node: exp.Expression) -> exp.Expression:
        while isinstance(node, exp.Paren):
            node = node.this
        if isinstance(node, exp.Column):
            return exp.column((to or {}).get(node.name.lower(), node.name).lower())
        return node

    return tree.copy().transform(plain)


def _checks_nothing(tree: exp.Expression) -> bool:
    """The same answer for every row: a fixed value, one side compared with itself, or a part and its opposite."""
    tree = _plain(tree)
    if not tree.find(exp.Column) or isinstance(simplify(tree.copy()), exp.Boolean):
        return True
    if any(isinstance(n, exp.Predicate) and n.this == n.expression for n in tree.find_all(exp.Binary)):
        return True
    for either in tree.find_all(exp.Or):
        parts = [simplify(p.copy()) for p in either.flatten()]
        if any(simplify(exp.Not(this=p.copy())) in parts for p in parts):
            return True
    return False


def _same_rule(a: str, b: str) -> bool:
    try:
        return _plain(_condition(a)) == _plain(_condition(b))
    except ValueError:
        return False


def _as_strict(rule: dict[str, Any], as_rule: dict[str, Any]) -> bool:
    """A check that only warns does not take the place of one that stops the run."""
    return rule["status"] == "active" or as_rule["status"] != "active"


def _new_rule(check: dict[str, Any], answer: dict[str, Any], spec: ModelSpec, output: list[str]) -> dict[str, Any]:
    rule = _text(answer.get("rule")).rstrip(";").strip()
    if not rule:
        return {"after": None, "columns": {m: [] for m in check["missing"]}}
    places = _matches(answer.get("columns"), check["missing"], output, single=False)
    tree = _condition(rule)
    if gone := grounding.missing_columns(rule, output):
        raise ValueError(f"the table has no column {', '.join(gone)}")
    used = {c.name.lower() for c in tree.find_all(exp.Column)}
    if _checks_nothing(tree):
        raise ValueError("the rule gives the same answer for every row, so it checks nothing")
    if unused := [n for names in places.values() for n in names if n.lower() not in used]:
        raise ValueError(f"\"columns\" names {', '.join(unused)}, but the rule does not use it")
    facts = []
    old = _condition(check["before"]["rule"])
    was, now = _literals(old), _literals(tree)
    if any(sensitive_data.HIDDEN in v or v in {sensitive_data.shape(w) for w in was if sensitive_data.shape(w) != w}
           for v in now if v not in was):
        raise ValueError("the rule has a value that PRISM hides from the AI. Change this check by hand")
    to = {m.lower(): names[0] for m, names in places.items() if len(names) == 1}
    if _plain(old, to) != _plain(tree):
        facts.append(("medium", "The agent changed more than the column names. Compare the old and the new check."))
    became: dict[str, set[str]] = {}
    for name in {c.name.lower() for c in old.find_all(exp.Column)}:
        became.setdefault(to.get(name, name).lower(), set()).add(name)
    for now_one, were in became.items():
        if len(were) > 1:
            facts.append(("medium", f"The columns {', '.join(sorted(were))} are now one column, {now_one}. "
                                    "The new check can say less than the old one."))
    known = {c.name.lower() for c in old.find_all(exp.Column)} | {n.lower() for names in places.values() for n in names}
    if more := sorted(used - known):
        facts.append(("medium", f"The new check also looks at {', '.join(more)}, which the old one did not."))
    if lost := [v for v in was if v not in now]:
        facts.append(("medium", f"The new check no longer has these values: {', '.join(lost)}."))
    if added := [v for v in now if v not in was]:
        facts.append(("medium", f"The agent wrote values that were not in the old check: {', '.join(added)}."))
    old_ones = {c["name"] for c in check["all"]}
    if twin := next((r.name for r in spec.tests.business if r.name not in old_ones and _same_rule(r.rule, rule)
                     and _as_strict(r.model_dump(), check["before"])), None):
        return {"after": None, "twin": True, "columns": places, "how": _TWIN.format(twin), "facts": facts}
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


def _text(value: Any) -> str:
    return value.strip() if isinstance(value, str) else ""


def _described(after: dict[str, Any], answer: dict[str, Any]) -> dict[str, Any]:
    text = _text(answer.get("description"))
    return {**after, "description": text} if text and sensitive_data.HIDDEN not in text else after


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
    guard = sensitive_data.Guard.for_settings(settings, sensitive_data.domain_labels(settings, spec.domain))
    facts = _facts(settings, spec, built, old, guard)
    messages: list[dict[str, Any]] = [{"role": "user", "content": [llm_mod.cached(facts)]}]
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
                done.append({**item, "attempt": attempt})
            if not wrong:
                ai_log.result("used")
                break
            seen = "\n".join([SYSTEM_PROMPT, facts, reply])
            problems = guard.text("; ".join(f"{name}: {_for_ai(why, seen)}" for (_, name), why in wrong.items()))
            ai_log.result("retried" if attempt < MAX_TRIES else "used" if done else "dropped", problems)
            messages += [{"role": "assistant", "content": reply},
                         {"role": "user", "content": "PRISM keeps the other checks. Correct only these, and send the "
                                                     f"same JSON shape again: {problems}."}]
    order = [(c["kind"], c["name"]) for c in old]
    done.sort(key=lambda i: order.index((i["kind"], i["name"])))
    _drop_twins(done)
    done = [_judged(i) for i in done]
    left = {k: wrong.get(k, "the agent gave no answer") for k in waiting} if not notice or done else {}
    if len(every) > len(old) and not notice:
        notice = (f"The agent takes {MAX_CHECKS} checks at a time. Use or remove these, then ask again for the other "
                  f"{len(every) - len(old)}.")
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
            how = new.pop("how", None) or _text(a.get("how"))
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
    """Two old checks can become the same new one. One stays, and the others can go. One that stops the run stays first."""
    stay: list[dict[str, Any]] = []
    for i in sorted((i for i in items if i["kind"] == "business" and i["after"]), key=lambda i: i["after"]["status"] != "active"):
        if twin := next((s for s in stay if _same_rule(s["after"]["rule"], i["after"]["rule"])), None):
            i.pop("result")
            i.update(after=None, twin=True, how=_NEW_TWIN.format(twin["name"]))
        else:
            stay.append(i)


def _judged(item: dict[str, Any]) -> dict[str, Any]:
    """How sure PRISM is, from what it can see itself (D153)."""
    facts, attempt, twin = item.pop("facts"), item.pop("attempt"), item.pop("twin", False)
    if (item["after"] or twin) and (lost := [m for m, new in item["columns"].items() if not new]):
        facts.append(("low", f"No column takes the place of {', '.join(lost)}. This part is no longer checked."))
    if twin:
        facts = facts or [("high", "Only the column names differ.")]
    elif item["after"] is None:
        facts = facts or [("low", "There is no new check. If you remove it, nothing checks this any more.")]
    else:
        if item["result"]["status"] in ("failed", "warned"):
            facts.append(("medium", "The new check runs, but it does not pass on the test data. Look at the result."))
        if attempt > 1:
            facts.append(("medium", f"The agent needed {attempt} tries."))
        facts = facts or [("high", "Only the column names changed, and the check passes on the test data.")]
    sure = ai_review.combine([ai_review.signal(*f) for f in facts])
    # `pick`: ticked when the page first shows it. Only a check with new names and nothing else changed is.
    return {**item, "confidence": sure, "pick": bool(item["after"]) and sure["level"] == "high"}
