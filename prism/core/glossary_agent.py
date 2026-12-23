"""The glossary agent (D195): drafts what a table's columns still miss, for a person to correct and accept.

The agent gets names, types, descriptions, the SQL of each column and the names of the terms in use. It gets no table
values. Core checks the answer: it must be about columns of the table, a term name must keep the naming rules, and a
definition must say more than the name. What is wrong goes back to the agent, at most three tries for each part of a wide
table. `glossary.save_drafts` then keeps only what nobody has written yet. It never reads an owner or a criticality level,
so the agent cannot make one up.
"""

from __future__ import annotations

import json
from typing import Any

from prism.core import ai_log, glossary, llm as llm_mod, term_names
from prism.core.ai_draft import extract_json
from prism.core.config import Settings
from prism.core.glossary import Glossary

MAX_TRIES = 3
PART = 30  # columns in one call
MAX_TERMS = 200  # names of terms in use that the agent sees

SYSTEM_PROMPT = """You draft the business glossary of one table for PRISM, a data platform. A domain owner corrects your \
drafts, and data governance decides. So be exact, and never guess a fact.

For each column you are asked about, write only what "write" lists:
- description: one or two sentences on what this column holds in this table.
- calculation: how the value is made, in plain words: the formula, the source columns, the filters, what is left out. \
Take it from the SQL you are given and from nothing else.
- term: the business idea behind the column. Use a term that is in use when the idea is the same: {"use": "<id>"}. \
Otherwise give {"name", "definition", "example", "synonyms"}. The definition explains the idea in business words, does \
not name the column or table, and does not repeat the name. The example uses made-up values.
- cde: true only when the column looks like a critical data element (CDE): wrong values could break a rule of a regulator, \
mislead leaders who decide from it, or stop daily work, or the column has personal or sensitive data. Leave it out when \
you are not sure.
- reason: always. One short sentence on why you wrote this, for the person who checks it.

Rules for the name of a term:
- Words a business user knows, each main word with a capital letter, 6 words or fewer.
- No acronym, short form, symbol or joined words. Put a well-known short name in synonyms.
- End with the standard word: Number, Indicator (yes or no), Description, Percentage, Amount or Date.
- Say which one when a word is general: Merchant Account Type, not Account Type.

Never write an owner, a steward, a classification, a criticality level or the name of a report. PRISM shows \
"To Be Confirmed" for those. When you cannot tell what a column means, leave it out of the answer.

Reply with one JSON object and nothing else:
{"columns": [{"column": "<name>", "description": "...", "calculation": "...", "term": {...}, "cde": true, "reason": "..."}]}"""


def wanted(g: Glossary, table: str) -> dict[str, list[str]]:
    """What the agent should write, for each column that misses something."""
    out: dict[str, list[str]] = {}
    in_sheet = g.table(table)["layer"] in glossary.SHEET_LAYERS
    for c in g.graph.tables[table]["columns"]:
        node = (table, c["name"])
        if c["system"]:
            continue
        r = g.rules(node)
        cde = bool(r["cde"]["value"])
        ask = []
        if not r["description"]["value"] or (r["description"]["by"] == "agent" and r["description"]["stale"]):
            ask.append("description")
        calc = r["calculation"]
        if in_sheet and calc["value"] and not calc["checked"] and (calc["by"] == "prism" or calc["stale"]):
            ask.append("calculation")
        if cde and in_sheet and not r["term"]["value"]:
            ask.append("term")
        if not cde and not r["cde"]["checked"]:
            ask.append("cde")
        if [a for a in ask if a != "cde"]:
            out[c["name"]] = ask
    return out


def _context(g: Glossary, table: str, ask: dict[str, list[str]]) -> dict[str, Any]:
    """The facts for one call: no values, only what the specs and the lineage say."""
    t = g.graph.tables[table]
    columns = []
    for c in t["columns"]:
        if c["name"] not in ask:
            continue
        node = (table, c["name"])
        r = g.rules(node)
        columns.append({"column": c["name"], "type": c["type"], "write": ask[c["name"]],
                        "description": r["description"]["value"], "cde": r["cde"]["value"], "sql": [m["sql"] for m in c["made_by"]],
                        "made_from": [{"column": g.short(e.source), "description": g.rules(e.source)["description"]["value"]}
                                      for e in g._inputs(node)]})
    return {"table": t["name"], "layer": t["layer"], "about": t["description"],
            "filters": [{"column": g.short(x.source), "condition": x.condition} for x in g.graph.decided_by.get(table, [])
                        if x.kind == "filter"],
            "other_columns": [c["name"] for c in t["columns"] if c["name"] not in ask and not c["system"]],
            "terms_in_use": [{"id": i, "name": x["name"]} for i, x in g.data["terms"].items() if x["status"] != "retired"][:MAX_TERMS],
            "columns": columns}


def _read(reply: str, ask: dict[str, list[str]], terms: dict[str, Any]) -> tuple[list[dict[str, Any]], list[str]]:
    """The usable drafts of an answer, and what is wrong with the rest."""
    items = extract_json(reply).get("columns")
    if not isinstance(items, list):
        raise ValueError("the reply has no columns list")
    good, wrong = [], []
    for item in items:
        name = item.get("column") if isinstance(item, dict) else None
        if not isinstance(name, str) or name not in ask:
            wrong.append(f"{name!r} is not a column you were asked about")
            continue
        draft = {"column": name}
        for k in ("description", "calculation", "reason"):
            if (k == "reason" or k in ask[name]) and item.get(k):
                problem = _text_problem(k, item[k])
                if problem:
                    wrong.append(f"{name}: {problem}")
                else:
                    draft[k] = item[k]
        if "cde" in ask[name] and item.get("cde") is True:
            draft["cde"] = True
        term = item.get("term")
        if isinstance(term, dict) and ("term" in ask[name] or draft.get("cde")):
            problem = _term_problem(term, terms)
            if problem:
                wrong.append(f"{name}: {problem}")
            else:
                draft["term"] = term
        good.append(draft)
    return good, wrong


def _text_problem(what: str, value: Any) -> str | None:
    if not isinstance(value, str):
        return f"the {what} must be text"
    return f"the {what} is too long. Use at most {glossary.MAX_TEXT} letters" if len(value) > glossary.MAX_TEXT else None


def _term_problem(term: dict[str, Any], terms: dict[str, Any]) -> str | None:
    for k in ("use", "name", "definition", "example"):
        if term.get(k) and (problem := _text_problem(k, term[k])):
            return problem
    synonyms = term.get("synonyms") or []
    if not isinstance(synonyms, list) or any(_text_problem("synonym", s) for s in synonyms):
        return "the synonyms must be a list of short texts"
    if term.get("use"):
        return None if term["use"] in terms else f"there is no term {term['use']!r}. Give a name and a definition"
    name, definition = str(term.get("name") or ""), str(term.get("definition") or "").strip()
    found = term_names.problems(name)
    if found:
        return f"the name {name!r} breaks a rule. " + " ".join(p["message"] for p in found)
    if not definition or term_names.key(definition.rstrip(".")) == term_names.key(name):
        return f"the definition of {name!r} must say more than its name"
    return None


def by_rules(g: Glossary, table: str, ask: dict[str, list[str]]) -> list[dict[str, Any]]:
    """Without an AI connection: a term name made from the column name, with the definition left open."""
    return [{"column": name, "reason": "PRISM made this name from the column name. Write the definition.",
             "term": {"name": term_names.from_column(name)}} for name, what in ask.items()
            if "term" in what and not term_names.problems(term_names.from_column(name))]


def draft(settings: Settings, domain: str, table: str, llm: llm_mod.LLMSettings | None = None) -> dict[str, Any]:
    """Draft what the table still misses, and keep it as drafts. Returns the table as the page shows it, with `drafted`:
    the columns that got a draft, who wrote them (ai or rules) and a notice when something went wrong."""
    g = Glossary(settings, domain)
    ask = wanted(g, table)
    if not ask:
        return _result(settings, domain, table, [], None, "Every column has what it needs. There is nothing to draft.")
    llm = llm or llm_mod.load_llm_settings(settings)
    status = llm_mod.status(llm)
    if not status["available"]:
        return _rules_result(settings, domain, table, g, ask, f"The AI is not available: {status['reason']}")
    names, drafts, left = list(ask), [], []
    with ai_log.scope(feature="glossary"):
        for i in range(0, len(names), PART):
            part = {n: ask[n] for n in names[i:i + PART]}
            try:
                found, wrong = _ask(llm, g, table, part)
            except llm_mod.LLMUnavailable as exc:
                if drafts:
                    left.append(f"The AI stopped before it was done: {exc}")
                    break
                return _rules_result(settings, domain, table, g, ask, f"The AI is not available: {exc}")
            drafts += found
            left += wrong
    changed = glossary.save_drafts(settings, domain, table, drafts)
    notice = f"Some drafts did not pass PRISM's checks and are left out. {' '.join(left)}" if left else None
    return _result(settings, domain, table, changed, "ai", notice)


def _rules_result(settings: Settings, domain: str, table: str, g: Glossary, ask: dict[str, list[str]], why: str
                  ) -> dict[str, Any]:
    changed = glossary.save_drafts(settings, domain, table, by_rules(g, table, ask))
    after = "PRISM drafted the names of the terms only." if changed else "Nothing was drafted."
    return _result(settings, domain, table, changed, "rules", f"{why.rstrip('. ')}. {after}")


def _result(settings: Settings, domain: str, table: str, columns: list[str], drafter: str | None, notice: str | None
            ) -> dict[str, Any]:
    return {**glossary.table_view(settings, domain, table),
            "drafted": {"columns": columns, "drafter": drafter, "notice": notice}}


def _ask(llm: llm_mod.LLMSettings, g: Glossary, table: str, ask: dict[str, list[str]]
         ) -> tuple[list[dict[str, Any]], list[str]]:
    """One part of the table. Good drafts of each try are kept, so a try that fixes one column loses no other."""
    facts = json.dumps(_context(g, table, ask), ensure_ascii=False, separators=(",", ":"))
    messages: list[dict[str, Any]] = [{"role": "user", "content": [llm_mod.cached(facts)]}]
    kept: dict[str, dict[str, Any]] = {}
    wrong: list[str] = []
    for attempt in range(1, MAX_TRIES + 1):
        reply = llm_mod.complete(llm, SYSTEM_PROMPT, messages)
        try:
            found, wrong = _read(reply, ask, g.data["terms"])
        except ValueError as exc:
            found, wrong = [], [f"The answer could not be read: {exc}."]
        for d in found:
            kept[d["column"]] = {**kept.get(d["column"], {}), **d}
        if not wrong:
            ai_log.result("used")
            break
        ai_log.result("retried" if attempt < MAX_TRIES else "used" if kept else "dropped", "; ".join(wrong))
        messages += [{"role": "assistant", "content": reply},
                     {"role": "user", "content": f"Correct this and send the JSON object again: {'; '.join(wrong)}."}]
    return list(kept.values()), wrong
