"""The end of day check in the job configs (D210): what LUMEN needs to check a table in AWS, as SQL for both sides.

PRISM writes the SQL, and LUMEN runs it after the last load of the day. The SQL reads views with fixed names, which LUMEN
makes: `table_rows` is the table that is checked, `landed_rows` the rows of the landed files, and an input of a model has
its own alias. docs/day-check.md says which rows are in each view, and how the numbers are compared.
"""

from __future__ import annotations

import logging
import re
from typing import Any

from prism.connectors.jdbc.drivers import ansi_quote
from prism.connectors.jdbc.extract import numbers_sql
from prism.core import day_check, day_check_models, live_model, model_steps, modelling, standard_columns
from prism.core.config import Settings
from prism.core.model_spec import CheckLine, ModelSpec
from prism.core.spec import ObjectSpec
from prism.core.types import parse_type

_log = logging.getLogger("prism")
CONTRACT = "prism-day-check-job/v1"
SINCE = "0.12.0"  # the first LUMEN release that runs the check, proposed
CAPABILITY = "day_check:1"


# Objects ----------------------------------------------------------------------------------------------------------

def cannot(settings: Settings, spec: ObjectSpec) -> str | None:
    """Why the setting of this object has no SQL for AWS."""
    if spec.day_check is None:
        return None
    if spec.source.connector not in ("jdbc", "file_csv", "cdc"):
        return "this kind of source is not compared with the datalake yet"
    if spec.source.connector == "jdbc" and spec.datalake.history != "scd2":
        return "its table keeps every row that it ever loaded"
    if spec.source.system in ((settings.day_check or {}).get("skip_sources") or []):
        return f"checks on {spec.source.system} are turned off in the config (day_check.skip_sources)"
    return None


def object_block(settings: Settings, spec: ObjectSpec) -> dict[str, Any] | None:
    """The block of an object with `day_check`: its row count and its totals, on both sides. None without the setting."""
    if spec.day_check is None or cannot(settings, spec):
        return None
    plan = day_check._plan(settings, spec)  # noqa: SLF001 - the same rules for sensitive columns as in PRISM
    scales = {c: parse_type(spec.column(c).type)[2] or 0 for c in plan.totals}
    rows, target_where = _rows(settings, spec)

    def numbers(view: str, where: str | None) -> dict[str, Any]:
        sums = [f"SUM(CAST(`{c}` AS DECIMAL(38, {scale}))) AS total_{n}" for n, (c, scale) in enumerate(scales.items(), 1)]
        by = f"`{plan.by}`" if plan.by else "NULL"
        text = f"SELECT {', '.join([f'{by} AS group_value', 'COUNT(*) AS row_count', *sums])} FROM {view}"
        text += (f" WHERE {where}" if where else "") + (f" GROUP BY {by}" if plan.by else "")
        return {"dialect": "spark", "sql": text, "sql_params": model_steps.spark_markers(text)}

    if spec.source.connector == "jdbc":
        table = ".".join(ansi_quote(n) for n in (spec.source.source_schema, spec.source.source_table) if n)
        by = spec.column(plan.by).source if plan.by else None
        text = numbers_sql(ansi_quote, table, {spec.column(c).source: s for c, s in scales.items()}, by)
        text += f" GROUP BY {ansi_quote(by)}" if by else ""
        source: dict[str, Any] = {"kind": "database", "dialect": "ansi", "sql": text, "sql_params": []}
    else:
        op = settings.col("op_type")
        gone = f"`{op}` IS NULL OR `{op}` NOT IN ('D', 'B')" if spec.source.connector == "cdc" and rows != "all_rows" else None
        source = {"kind": "landed_files", "rows": rows, **numbers("landed_rows", gone)}
    target = {"table": f"datalake.{spec.table_name}", **numbers("table_rows", target_where)}
    return {
        "contract": CONTRACT, "kind": "object",
        "lines": [{"name": "rows", "value": "row_count", "decimals": 0},
                  *({"name": c, "value": f"total_{n}", "decimals": s} for n, (c, s) in enumerate(scales.items(), 1))],
        "split": {"column": plan.by, "type": spec.column(plan.by).type} if plan.by else None, "max_groups": day_check.MAX_GROUPS, "source": source, "target": target,
        "params": {"business_date": "date"} if target["sql_params"] else {}, "notes": list(plan.notes),
    }


def _rows(settings: Settings, spec: ObjectSpec) -> tuple[str, str]:
    """Which landed rows are compared, and the condition for the same rows of the datalake table."""
    flag = f"`{settings.scd2('is_current')}`"
    current = f"({flag} = '{settings.scd2_flags['current']}' OR {flag} IS NULL)"
    if spec.datalake.history == "append":
        return "all_rows", f"`{settings.col('etl_business_date')}` = :business_date"
    if spec.source.connector == "jdbc":
        return "table", current
    if spec.load_mode == "full_file":
        return "last_full_file", current
    rows = "last_change_of_each_key" if spec.source.connector == "cdc" else "last_row_of_each_key"
    return rows, f"{current} AND key_hash IN (SELECT key_hash FROM landed_rows)"


# Models -------------------------------------------------------------------------------------------------------------

def model_block(settings: Settings, spec: ModelSpec) -> dict[str, Any] | None:
    """The block of a model with lines. A line that PRISM would not compare is left out, with the reason in `notes`. The
    loads are right without the check, so a mistake in a line never stops the publish."""
    if spec.day_check is None:
        return None
    out: dict[str, Any] = {
        "contract": CONTRACT, "kind": "model", "table": f"{spec.layer}.{spec.table_name}",
        "table_rows": "last_run" if spec.load is not None and spec.load.pattern == "append" else
                      "latest" if spec.keeps_history else "all",
        "max_groups": day_check.MAX_GROUPS, "lines": [], "params": {}, "notes": []}
    try:
        facts = day_check_models._Facts(settings, published=True)  # noqa: SLF001 - the same rules as the check in PRISM
        if day_check_models._keeps_other_rows(facts, spec):  # noqa: SLF001
            out["notes"].append(day_check_models.OTHER_ROWS)
            return out
        mine = _model_columns(settings, facts, spec)
        inputs = {i.alias: (i, facts.schema(spec.domain, i), facts.spec_of(spec.domain, i)) for i in spec.inputs}
    except Exception:  # noqa: BLE001 - see above; the message can name a table, so it stays in the log
        _log.warning("day check of %s.%s: no SQL for AWS", spec.domain, spec.model, exc_info=True)
        out["notes"].append("PRISM could not read the inputs of this model, so there are no numbers to compare. See App logs "
                            "for the error.")
        return out
    types = model_steps.param_types(spec)
    for line in spec.day_check.lines:
        inp, schema, own = inputs[line.input]
        theirs = {f.name.lower(): str(f.type) for f in schema}
        try:
            _known(inp.alias, theirs, [line.input_value, line.input_where], line.by and line.by.input)
            _known(spec.table_name, mine, [line.table_value], line.by and line.by.table)
            by, note = day_check_models._split(facts, line, day_check_models._Input(inp, own, None, ""), spec)  # noqa: SLF001
            found = _line(line, bool(by), theirs, mine or {}, spec.table_name)
            used = {p["name"]: types.get(p["name"]) for p in [*found["source_params"], *found["table_params"]]}
            if unknown := [n for n, kind in used.items() if kind is None]:
                raise day_check.CannotCheck(f"the model has no parameter {', '.join(unknown)}.")
        except (day_check_models._Hidden, day_check.CannotCheck) as exc:  # noqa: SLF001
            out["notes"].append(f"Line {line.name} is left out: {exc}")
            continue
        except Exception:  # noqa: BLE001 - as above
            _log.warning("day check of %s.%s: line %s has no SQL for AWS", spec.domain, spec.model, line.name, exc_info=True)
            out["notes"].append(f"Line {line.name} is left out: PRISM cannot write its SQL for Spark. See App logs for the "
                                "error.")
            continue
        if note:
            out["notes"].append(note)
        out["lines"].append(found)
        out["params"].update(used)
    if saved := _saved_inputs(settings, spec):
        out["inputs"] = saved
        out["params"].update({p["name"]: types[p["name"]] for i in saved for p in i["filter_params"]})
    out["params"] = dict(sorted(out["params"].items()))
    return out


def _saved_inputs(settings: Settings, spec: ModelSpec) -> list[dict[str, Any]]:
    """The tables behind the live inputs of a mart (D213). Its job reads the objects behind them, so the job config does not
    have these names. The check compares the mart with the saved tables."""
    out = []
    for inp in spec.inputs:
        if inp.read == "live" and inp.kind == "model" and any(ln.input == inp.alias for ln in spec.day_check.lines):
            of = live_model.followed(settings, spec.domain, inp.ref)
            where = None
            if inp.filter:
                where = modelling._spark_condition(spec, inp.filter, f"input {inp.alias}: filter")  # noqa: SLF001
            out.append({"alias": inp.alias, "table": f"{of.layer}.{of.table_name}", **({"rows": "latest"} if of.keeps_history else {}), "filter": where,
                        "filter_params": modelling._places(where or "", inp.filter or "")})  # noqa: SLF001
    return out


def _model_columns(settings: Settings, facts: Any, spec: ModelSpec) -> dict[str, str] | None:
    """The columns of the model's table with their types, where known. None when PRISM cannot tell which it has."""
    relation, _ = facts.relation(spec)
    if not spec.columns and relation is None:
        return None
    own = {c.name.lower(): c.type or "" for c in spec.columns} or dict.fromkeys((c.lower() for c in relation.columns), "")
    return {**{standard_columns.name(settings, c).lower(): "" for c in standard_columns.in_layer("base")}, **own}


def _known(name: str, columns: dict[str, str] | None, texts: list[str | None], by: str | None) -> None:
    """Refuse a column that is not there, as the check in PRISM does."""
    needed = [*(c for text in texts for c in day_check_models._columns(text)), *([by.lower()] if by else [])]  # noqa: SLF001
    missing = [c for c in dict.fromkeys(needed) if columns is not None and c not in columns]
    if missing:
        raise day_check.CannotCheck(f"{name} has no column {', '.join(missing)}.")


def _line(line: CheckLine, split: bool, theirs: dict[str, str], mine: dict[str, str], table: str) -> dict[str, Any]:
    def side(value: str, view: str, where: str | None, by: str | None, types: dict[str, str]) -> tuple[str, list[dict[str, Any]]]:
        group = f"lower({_text_of(by, types)})" if by else "NULL"
        text = f"SELECT {group} AS group_value, ({value}) AS value FROM {view}"
        text += (f" WHERE ({where})" if where else "") + (f" GROUP BY {group}" if by else "")
        spark = modelling.spark_sql(model_steps.to_duckdb_params(text))
        return spark, modelling._places(spark, text)  # noqa: SLF001 - the markers of D155

    def both(by: Any) -> dict[str, Any]:
        source, source_params = side(line.input_value, modelling._q(line.input), line.input_where, by and by.input, theirs)  # noqa: SLF001
        target, table_params = side(line.table_value, f"table_rows AS {modelling._q(table)}", None, by and by.table, mine)  # noqa: SLF001
        return {"source_sql": source, "source_params": source_params, "table_sql": target, "table_params": table_params}

    # With too many values, a line is asked again for all rows: a MAX of each value, for example, cannot be added up.
    return {"name": line.name, "input": line.input, "split": split, "tolerance": line.tolerance,
            **both(line.by if split else None), **({"all_rows": both(None)} if split else {})}


def _text_of(column: str, types: dict[str, str]) -> str:
    """A value as text. A whole number is written the same way when its type has decimal places."""
    text, kind = f"CAST({modelling._q(column)} AS VARCHAR)", types.get(column.lower(), "")  # noqa: SLF001
    return f"rtrim(rtrim({text}, '0'), '.')" if re.fullmatch(r"decimal\w*\(\d+,\s*[1-9]\d*\)", kind) else text


# Publish --------------------------------------------------------------------------------------------------------------

def notes(settings: Settings, specs: list[Any], blocks: list[dict[str, Any] | None], since: str, late: bool, lumen_version: str) -> list[str]:
    """What the publish preview says: the release that runs the check, and what is not checked."""
    out = [f"The numbers of {s.object} cannot be checked in AWS: {why}." for s in specs
           if isinstance(s, ObjectSpec) and (why := cannot(settings, s))]
    if late and any(blocks):
        out.append(f"LUMEN can run the end of day check from release {since}, and this job uses {lumen_version}. Until then, "
                   "nothing checks the tables in AWS. PRISM checks its own tables.")
    said = dict.fromkeys(n for b in blocks if b for n in b["notes"])
    return out + [f"End of day check in AWS: {n}" for n in said]
