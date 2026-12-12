"""Context budget (D145): send the AI model what it needs to answer, and no more.

Every token sent is paid for, slows the answer and gives the model more to get wrong. These helpers shape what
the agents send:

- `json_text`: compact JSON (no indentation), which carries the same facts in fewer tokens.
- `sample_rows`: a few rows per input, with long values cut short and the platform's own audit columns (landing,
  history and audit names from config) left out of the rows. Their names stay in the column list, so the model
  still knows they exist and can use them. Rows are dropped until the whole sample fits the budget.
- `catalog_lines`: the domain's loaded objects for a prompt. Objects in focus (named in the request or chosen
  as inputs) get every column with its type; the rest get a few column names, then only their names once the
  budget is used.

Budgets are counted in characters (about four characters to a token), which needs no tokenizer and no network.
"""

from __future__ import annotations

import json
from typing import Any

from prism.core.config import Settings

MAX_VALUE_CHARS = 80
ROWS_BUDGET_CHARS = 6000   # sample rows for all inputs together
CATALOG_BUDGET_CHARS = 8000
OTHER_OBJECT_COLUMNS = 12  # column names shown for an object that is not in focus
BASE_AUDIT_COLUMNS = ("created_ts", "updated_ts")


def json_text(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False, default=str)


def audit_columns(settings: Settings) -> set[str]:
    """Names PRISM adds to every table (landing, history and base audit columns), from config."""
    names = set(settings.landing_columns.values()) | set(settings.scd2_columns.values())
    return {n.lower() for n in names | set(BASE_AUDIT_COLUMNS) | {"etl_business_date"}}


def short(value: Any, limit: int = MAX_VALUE_CHARS) -> Any:
    if isinstance(value, str) and len(value) > limit:
        return value[: limit - 1] + "…"
    return value


def sample_rows(rows_by_input: dict[str, list[dict[str, Any]]], *, drop: set[str] | None = None,
                keep: set[str] | None = None, max_rows: int = 5,
                budget: int = ROWS_BUDGET_CHARS) -> dict[str, list[dict[str, Any]]]:
    """At most `max_rows` rows per input, values cut short, `drop` columns left out unless in `keep`; fewer rows
    while the sample is over budget (at least one row per input stays)."""
    drop = {d.lower() for d in drop or set()} - {k.lower() for k in keep or set()}
    shaped = {alias: [{k: short(v) for k, v in r.items() if k.lower() not in drop} for r in rows[:max_rows]]
              for alias, rows in rows_by_input.items()}
    n = max_rows
    while n > 1 and len(json_text(shaped)) > budget:
        n -= 1
        shaped = {alias: rows[:n] for alias, rows in shaped.items()}
    return shaped


def catalog_lines(items: list[dict[str, Any]], focus: set[str] | None = None,
                  budget: int = CATALOG_BUDGET_CHARS) -> str:
    """One line per catalog object: in focus with every column and type, else a few column names, else (once the
    budget is used) the name only. Focus objects come first."""
    focus = focus or set()
    ordered = [i for i in items if i["ref"] in focus] + [i for i in items if i["ref"] not in focus]
    lines, used, names_only = [], 0, []
    for i in ordered:
        head = f"- {i['ref']} ({i.get('system') or '?'}, data: {i.get('data') or '?'})"
        if i["ref"] in focus:
            cols = ", ".join(f"{c['name']} {c.get('type') or ''}".strip() for c in i["columns"])
            line = f"{head}, all columns: {cols}"
        else:
            names = [c["name"] for c in i["columns"]]
            more = f" and {len(names) - OTHER_OBJECT_COLUMNS} more" if len(names) > OTHER_OBJECT_COLUMNS else ""
            line = f"{head}: {', '.join(names[:OTHER_OBJECT_COLUMNS])}{more}"
            if used + len(line) > budget:
                names_only.append(i["ref"])
                continue
        lines.append(line)
        used += len(line) + 1
    if names_only:
        lines.append(f"- Also loaded (columns not shown here): {', '.join(names_only)}")
    return "\n".join(lines) or "(no loaded data)"


def compact_input(item: dict[str, Any]) -> dict[str, Any]:
    """One model input for a prompt in fewer tokens (D150): each column as "name type" (with its description
    when it has one), and the sample rows as a table, the column names once and then one list of values per row.
    Empty fields are left out."""
    out = {k: v for k, v in item.items() if k not in ("columns", "rows") and v not in (None, "", [], {})}
    out["columns"] = [f"{c['name']} {c.get('type') or ''}".strip() + (f" ({c['description']})" if c.get("description")
                      else "") for c in item.get("columns") or []]
    rows = item.get("rows") or []
    if rows:
        names = list(dict.fromkeys(k for r in rows for k in r))
        out["sample"] = {"columns": names, "rows": [[r.get(n) for n in names] for r in rows]}
    return out


def sections(markdown: str, drop: tuple[str, ...] = (), keep_header: bool = False) -> str:
    """A markdown file without the `## ` sections named in `drop` (case is ignored), and without the lines
    between the title and the first section (date, status and the like) unless keep_header is set."""
    out, skipping, seen_section = [], False, False
    wanted = {d.lower() for d in drop}
    for line in (markdown or "").splitlines():
        if line.startswith("## "):
            seen_section = True
            skipping = line[3:].strip().lower() in wanted
        elif line.startswith("# ") and not seen_section:
            out.append(line)
            continue
        elif not seen_section and not keep_header:
            continue
        if not skipping:
            out.append(line)
    return "\n".join(out).strip()
