"""Import an existing job: turn a legacy PySpark or SQL script into a draft multi-step model (D94, D116).

The script is data, never instructions, and nothing in it runs. Python is read with `ast` (string constants
passed to `spark.sql(...)` and the temporary views they become); SQL is parsed with sqlglot in the Spark dialect
and written back in DuckDB's, which the local engine runs and sqlglot carries to Spark again (D66).

- Each SELECT that becomes a temporary view is a step named after the view. A latest-row-per-key sub-query
  (`ROW_NUMBER() ... = 1`) becomes `latest_per_key`; a plain GROUP BY over one table becomes `aggregate`;
  anything else stays a `sql` step.
- Physical tables (`db.table`) are matched to the domain's objects and models by name; the rest are listed for
  the person to map.
- Boilerplate becomes declarations, each listed: create-or-merge and table-exists checks become `load`, a hash
  and anti-join becomes record-hash change detection, a row-count gate becomes `when_no_rows: skip`, audit-table
  writes become run records, processed-flag reads and writes become `rebuild: changed` (D192).
- Hard-coded environment values, commented-out conditions, casted join keys and duplicate removal become
  questions for the person, never decided silently.
"""

from __future__ import annotations

import ast
import re
from collections.abc import Iterator
from typing import Any

import sqlglot
from pydantic import ValidationError
from sqlglot import exp

from prism.core import catalog, modelling
from prism.core.config import Settings
from prism.core.model_spec import ModelSpec

MAX_SCRIPT_CHARS = 400_000
FLAG_COLUMN = re.compile(r"(processed|_flag$|_flg$|_ind$)", re.I)
PROCESSED_COLUMN = re.compile(r"processed", re.I)  # says by its name that a job has read the row
AUDIT_TABLE = re.compile(r"(audit|_log$|job_log|run_log|etl_log)", re.I)
SNAKE = re.compile(r"[^a-z0-9_]+")
HASH_COLUMN = re.compile(r"(^|_)(hash|md5|checksum)(_|$)", re.I)
AUDIT_COLUMN = re.compile(r"^(insert|update|inserted|updated|load|etl_insert|etl_update|etl_load)_(ts|dt|date|time|timestamp)$"
                          r"|^(created|updated|inserted|insert|update)_by$|processed", re.I)


class ImportError_(ValueError):
    """A script that cannot be read as PySpark or SQL."""


def _snake(name: str) -> str:
    out = SNAKE.sub("_", name.strip().lower()).strip("_")
    if not out or not out[0].isalpha():
        out = f"s_{out}" if out else "step"
    return out


# Reading the script ------------------------------------------------------------------------------

def _string_value(node: ast.AST, strings: dict[str, str] | None = None) -> tuple[str, bool] | None:
    """A string constant, or an f-string; (text, had_unresolved_placeholders).

    Placeholders that name a string constant of the script (`{source_table}` where `source_table = "db.t"`) are
    replaced by its value; the rest are kept as {name}."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value, False
    if isinstance(node, ast.JoinedStr):
        parts, unresolved = [], False
        for v in node.values:
            if isinstance(v, ast.Constant):
                parts.append(str(v.value))
            elif isinstance(v, ast.FormattedValue):
                if strings is not None and isinstance(v.value, ast.Name) and v.value.id in strings and v.format_spec is None:
                    parts.append(strings[v.value.id])
                else:
                    parts.append("{" + ast.unparse(v.value) + "}")
                    unresolved = True
        return "".join(parts), unresolved
    return None


def _root_name(node: ast.AST) -> str | None:
    """`x` for x, x.method(...), x.a(...).b(...): the DataFrame a chain of calls starts from."""
    while True:
        if isinstance(node, ast.Name):
            return node.id
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            node = node.func.value
        elif isinstance(node, ast.Attribute):
            node = node.value
        else:
            return None


def _is_sql_call(node: ast.AST) -> bool:
    return (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "sql"
            and bool(node.args))


def _python_statements(tree: ast.Module, strings: dict[str, str]) -> list[dict[str, Any]]:
    """SQL passed to spark.sql, in source order, with the view each one becomes (if any)."""
    found: list[dict[str, Any]] = []
    var_of: dict[str, dict[str, Any]] = {}

    def sql_arg(call: ast.Call) -> tuple[str, bool] | None:
        arg = call.args[0]
        if isinstance(arg, ast.Name) and arg.id in strings:
            return strings[arg.id], False
        return _string_value(arg, constants)

    constants: dict[str, str] = {}  # module-level names assigned a string once (table names, settings)
    assigned: dict[str, int] = {}
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            assigned[node.targets[0].id] = assigned.get(node.targets[0].id, 0) + 1
    for node in tree.body:
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = _string_value(node.value, constants)
            if value is not None and not value[1] and assigned[node.targets[0].id] == 1:
                constants[node.targets[0].id] = value[0]
    for node in sorted(ast.walk(tree), key=lambda n: getattr(n, "lineno", 0)):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            value = _string_value(node.value, constants)
            if value is not None:
                strings[node.targets[0].id] = value[0]
    for node in sorted(ast.walk(tree), key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0))):
        call = None
        target = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            inner = node.value
            # df = spark.sql(...)  or  df = spark.sql(...).dropDuplicates() ...
            while isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and not _is_sql_call(inner):
                inner = inner.func.value
            if _is_sql_call(inner):
                call, target = inner, node.targets[0].id
            else:
                root = _root_name(node.value)
                if root and root in var_of and node.targets[0].id != root:
                    var_of[node.targets[0].id] = var_of[root]  # df2 = df1.withColumn(...), df1.join(...)
        elif isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            outer = node.value
            if (isinstance(outer.func, ast.Attribute) and outer.func.attr in ("createOrReplaceTempView", "createTempView",
                                                                              "createOrReplaceGlobalTempView")
                    and outer.args):
                view = _string_value(outer.args[0])
                base = outer.func.value
                while isinstance(base, ast.Call) and isinstance(base.func, ast.Attribute) and not _is_sql_call(base):
                    base = base.func.value
                if view and _is_sql_call(base):
                    value = sql_arg(base)
                    if value:
                        found.append({"sql": value[0], "fstring": value[1], "view": view[0], "var": None,
                                      "line": node.lineno})
                    continue
                if view and isinstance(base, ast.Name) and base.id in var_of:
                    item = var_of[base.id]
                    if item["view"] is None and item["var"] == base.id:
                        item["view"] = view[0]
                    else:
                        item.setdefault("also", []).append(view[0])
                    continue
            elif _is_sql_call(outer):
                call = outer
        if call is not None:
            value = sql_arg(call)
            if value:
                item = {"sql": value[0], "fstring": value[1], "view": None, "var": target, "line": node.lineno}
                found.append(item)
                if target:
                    var_of[target] = item
    return found


def read_script(script: str) -> tuple[str, list[dict[str, Any]]]:
    """('python' or 'sql', statements with their view names and source lines)."""
    if len(script) > MAX_SCRIPT_CHARS:
        raise ImportError_(f"the script is longer than {MAX_SCRIPT_CHARS} characters")
    try:
        tree = ast.parse(script)
    except SyntaxError:
        tree = None
    if tree is not None and any(isinstance(n, (ast.Import, ast.ImportFrom, ast.Call)) for n in ast.walk(tree)):
        return "python", _python_statements(tree, {})
    out = []
    line = 1
    for chunk in script.split(";"):
        if chunk.strip():
            out.append({"sql": chunk, "fstring": False, "view": None, "var": None,
                        "line": line + len(chunk) - len(chunk.lstrip("\n"))})
        line += chunk.count("\n")
    return "sql", out


# Speed calls (D156) ------------------------------------------------------------------------------

KEEP_CALLS = {"cache": "cache", "persist": "persist", "checkpoint": "checkpoint", "localCheckpoint": "checkpoint"}
STORAGE_OF = {"MEMORY_ONLY": "memory", "MEMORY_ONLY_2": "memory", "MEMORY_AND_DISK": "memory_and_disk",
              "MEMORY_AND_DISK_2": "memory_and_disk", "MEMORY_AND_DISK_DESER": "memory_and_disk",
              "DISK_ONLY": "disk", "DISK_ONLY_2": "disk", "DISK_ONLY_3": "disk"}
JOIN_HINTS = {"BROADCAST", "BROADCASTJOIN", "MAPJOIN"}


def _column_arg(node: ast.AST) -> str | None:
    """"col", F.col("col") or col("col") as a column name."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.Call) and node.args and isinstance(node.args[0], ast.Constant):
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if name == "col" and isinstance(node.args[0].value, str):
            return node.args[0].value
    return None


def _speed_calls(tree: ast.Module) -> list[dict[str, Any]]:
    """cache, persist, checkpoint, localCheckpoint, repartition and coalesce calls on DataFrames, with the
    variable or view they belong to, plus broadcast(x) and spark.catalog.cacheTable("v"), in source order."""
    found: list[dict[str, Any]] = []
    for node in sorted(ast.walk(tree), key=lambda n: (getattr(n, "lineno", 0), getattr(n, "col_offset", 0))):
        if isinstance(node, ast.Call) and isinstance(node.func, (ast.Name, ast.Attribute)):
            fname = node.func.attr if isinstance(node.func, ast.Attribute) else node.func.id
            if fname == "broadcast" and len(node.args) == 1:
                arg = node.args[0]
                name = arg.id if isinstance(arg, ast.Name) else None
                if (isinstance(arg, ast.Call) and isinstance(arg.func, ast.Attribute) and arg.func.attr == "table"
                        and arg.args and isinstance(arg.args[0], ast.Constant)):
                    name = str(arg.args[0].value)
                if name:
                    found.append({"kind": "broadcast", "name": name, "line": node.lineno, "found": ast.unparse(node)})
            elif (fname == "cacheTable" and isinstance(node.func, ast.Attribute) and node.args
                  and isinstance(node.args[0], ast.Constant)):
                found.append({"kind": "keep", "keep": "cache", "name": str(node.args[0].value), "line": node.lineno,
                              "found": ast.unparse(node)})
        if not isinstance(node, (ast.Assign, ast.Expr)):
            continue
        value = node.value
        target = node.targets[0].id if (isinstance(node, ast.Assign) and len(node.targets) == 1
                                        and isinstance(node.targets[0], ast.Name)) else None
        calls, view = [], None
        inner = value
        while isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute) and not _is_sql_call(inner):
            attr = inner.func.attr
            if attr in ("createOrReplaceTempView", "createTempView") and inner.args:
                v = _string_value(inner.args[0])
                view = v[0] if v else None
            elif attr in KEEP_CALLS or attr in ("repartition", "coalesce"):
                calls.append(inner)
            inner = inner.func.value
        if not calls:
            continue
        root = inner.id if isinstance(inner, ast.Name) else None
        if _is_sql_call(inner) or root == "spark":
            owner = view or target  # spark.sql(...).cache(), spark.table(...).cache(): the name it is given
        else:
            owner = view or target or root  # df2 = df.persist() keeps df2; df.cache() keeps df
        if owner is None:
            continue
        for call in reversed(calls):  # source order: innermost call first
            attr = call.func.attr
            item: dict[str, Any] = {"name": owner, "line": node.lineno, "found": ast.unparse(node)[:160]}
            if attr in KEEP_CALLS:
                item.update(kind="keep", keep=KEEP_CALLS[attr])
                if attr == "persist":
                    level = call.args[0] if call.args else None
                    level_name = level.attr if isinstance(level, ast.Attribute) else None
                    item["storage"] = STORAGE_OF.get(level_name or "", None) if level is not None else None
            elif attr == "repartition":
                parts = None
                by = []
                for a in call.args:
                    if isinstance(a, ast.Constant) and isinstance(a.value, int):
                        parts = a.value
                    elif (col := _column_arg(a)) is not None:
                        by.append(_snake(col))
                if parts is None and not by:
                    item.update(kind="unread")
                else:
                    item.update(kind="repartition", repartition={"by": by, "partitions": parts})
            elif call.args and isinstance(call.args[0], ast.Constant) and isinstance(call.args[0].value, int):
                item.update(kind="coalesce", coalesce=call.args[0].value)
            else:
                item.update(kind="unread")
            found.append(item)
    return found


def _sql_hints(select: exp.Expression) -> tuple[dict[str, Any], list[str]]:
    """Spark SQL hints on a SELECT (/*+ BROADCAST(x), REPARTITION(8, c), COALESCE(2) */) as step hints, plus the
    hints that have no step field."""
    hint = select.args.get("hint") if isinstance(select, exp.Select) else None
    out: dict[str, Any] = {}
    other: list[str] = []
    for h in (hint.expressions if hint is not None else []):
        name = (h.name if isinstance(h, exp.Anonymous) else str(h.this) if isinstance(h, exp.JoinHint)
                else "COALESCE" if isinstance(h, exp.Coalesce) else h.sql("spark")).upper()
        if isinstance(h, exp.JoinHint) and name in JOIN_HINTS:
            out.setdefault("broadcast", []).extend(e.sql("spark") for e in h.expressions)
        elif name == "REPARTITION":
            parts = [e for e in h.expressions if isinstance(e, exp.Literal) and not e.is_string]
            by = [_snake(e.name) for e in h.expressions if isinstance(e, exp.Column)]
            out["repartition"] = {"by": by, "partitions": int(parts[0].this) if parts else None}
            out.pop("coalesce", None)
        elif name == "COALESCE" and isinstance(h, exp.Coalesce) and isinstance(h.this, exp.Literal):
            out["coalesce"] = int(h.this.this)
            out.pop("repartition", None)
        else:
            other.append(h.sql("spark"))
    return out, other


# Recognising steps -------------------------------------------------------------------------------

def _latest_per_key(select: exp.Select) -> dict[str, Any] | None:
    """SELECT * FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY .. ORDER BY ..) AS rn FROM t [WHERE f]) WHERE rn = 1"""
    if not (len(select.expressions) == 1 and isinstance(select.expressions[0], exp.Star)):
        return None
    frm = select.args.get("from") or select.args.get("from_")
    where = select.args.get("where")
    if frm is None or where is None or select.args.get("joins") or select.args.get("group"):
        return None
    sub = frm.this
    if not isinstance(sub, exp.Subquery) or not isinstance(sub.this, exp.Select):
        return None
    inner = sub.this
    rn_alias, window = None, None
    for e in inner.expressions:
        if isinstance(e, exp.Alias) and isinstance(e.this, exp.Window) and isinstance(e.this.this, exp.RowNumber):
            rn_alias, window = e.alias, e.this
    if window is None or not any(isinstance(e, exp.Star) for e in inner.expressions) or inner.args.get("joins"):
        return None
    cond = where.this
    if not (isinstance(cond, exp.EQ) and isinstance(cond.this, exp.Column) and cond.this.name == rn_alias
            and isinstance(cond.expression, exp.Literal) and cond.expression.this == "1"):
        return None
    inner_from = inner.args.get("from") or inner.args.get("from_")
    if inner_from is None or not isinstance(inner_from.this, exp.Table):
        return None
    partition = [p.sql("duckdb") for p in window.args.get("partition_by") or []]
    order = [o.sql("duckdb") for o in (window.args.get("order").expressions if window.args.get("order") else [])]
    if not partition or not order:
        return None
    inner_where = inner.args.get("where")
    return {"type": "latest_per_key", "from": inner_from.this, "partition_by": partition, "order_by": order,
            "filter": inner_where.this.sql("duckdb") if inner_where else None}


def _aggregate(select: exp.Select) -> dict[str, Any] | None:
    """A GROUP BY over one table whose columns are group columns or named aggregates."""
    group = select.args.get("group")
    frm = select.args.get("from") or select.args.get("from_")
    if group is None or frm is None or not isinstance(frm.this, exp.Table) or select.args.get("joins") \
            or select.args.get("having") or select.args.get("distinct"):
        return None
    group_cols = [g for g in group.expressions]
    if not all(isinstance(g, exp.Column) for g in group_cols):
        return None
    names = [g.name for g in group_cols]
    measures = []
    for e in select.expressions:
        if isinstance(e, exp.Column) and e.name in names:
            continue
        if isinstance(e, exp.Alias) and e.this.find(exp.AggFunc) is not None and not e.this.find(exp.Window):
            measures.append({"name": _snake(e.alias), "expr": e.this.sql("duckdb")})
            continue
        return None
    if not measures:
        return None
    where = select.args.get("where")
    return {"type": "aggregate", "from": frm.this, "group_by": names, "measures": measures,
            "filter": where.this.sql("duckdb") if where else None}


# Analysis ----------------------------------------------------------------------------------------

def _catalog_names(settings: Settings, domain: str) -> dict[str, tuple[str, str]]:
    """Lower-case name -> (ref, kind) for every object (by object name and table name) and model."""
    names: dict[str, tuple[str, str]] = {}
    for spec in catalog.live_specs(settings, domain):
        names[spec.object.lower()] = (spec.object, "object")
        names.setdefault(spec.table_name.lower(), (spec.object, "object"))
    for m in modelling.model_names(settings, domain):
        names.setdefault(m.lower(), (m, "model"))
    return names


def _table_key(t: exp.Table) -> str:
    return ".".join(p for p in (t.catalog, t.db, t.name) if p)


def _nodes(statements: list[dict[str, Any]]) -> Iterator[exp.Expression]:
    for st in statements:
        try:
            yield from filter(None, sqlglot.parse(re.sub(r"\{[^{}]+\}", "x", st["sql"]), read="spark"))
        except sqlglot.errors.ParseError:
            continue


def _write_targets(statements: list[dict[str, Any]]) -> set[str]:
    """Tables the job writes (MERGE INTO, CREATE TABLE AS, INSERT): its own output, not inputs."""
    out: set[str] = set()
    for node in _nodes(statements):
        if isinstance(node, exp.Merge) and isinstance(node.this, exp.Table):
            out.add(_table_key(node.this).lower())
        elif isinstance(node, exp.Create) and isinstance(node.this, exp.Table) and node.args.get("kind", "").upper() == "TABLE":
            out.add(_table_key(node.this).lower())
        elif isinstance(node, exp.Insert):
            target = node.this.this if isinstance(node.this, exp.Schema) else node.this
            if isinstance(target, exp.Table) and not AUDIT_TABLE.search(_table_key(target)):
                out.add(_table_key(target).lower())
    return out


def _passthrough(select: exp.Expression) -> str | None:
    """'x' for SELECT * FROM x (no joins, filters or grouping), else None."""
    if not isinstance(select, exp.Select) or len(select.expressions) != 1 or not isinstance(select.expressions[0], exp.Star):
        return None
    frm = select.args.get("from") or select.args.get("from_")
    if frm is None or not isinstance(frm.this, exp.Table) or any(select.args.get(k) for k in ("joins", "where", "group")):
        return None
    return _table_key(frm.this).lower()


def _scan_python(script: str) -> tuple[list[dict], list[dict], dict[str, Any]]:
    """Boilerplate and questions found in the script text, with line numbers, plus load hints."""
    replaced, questions = [], []
    hints: dict[str, Any] = {}
    lines = script.splitlines()

    def hit(pattern: str, flags: int = re.I):
        rx = re.compile(pattern, flags)
        return [(i + 1, line.strip()) for i, line in enumerate(lines) if rx.search(line)]

    for n, text in hit(r"\b(md5|sha2|sha1|xxhash64)\s*\(")[:1]:
        replaced.append({"kind": "hash", "line": n, "found": text, "source": "text",
                         "replaced_by": "load.change_detection: record_hash (LUMEN's record hash over the business columns)"})
    for n, text in hit(r"left_anti|left\s+anti\s+join")[:1]:
        replaced.append({"kind": "anti_join", "line": n, "found": text, "source": "text",
                         "replaced_by": "record-hash change detection: unchanged rows are not written again"})
    for n, text in hit(r"\.count\(\)\s*(>|!=)\s*0|if\s+.*\.count\(\)|\.isEmpty\(\)|\.rdd\.isEmpty\(\)")[:1]:
        replaced.append({"kind": "row_count_gate", "line": n, "found": text, "replaced_by": "load.when_no_rows: skip"})
        hints["when_no_rows"] = "skip"
    for n, text in hit(r"tableExists|table_exists|SHOW TABLES")[:1]:
        replaced.append({"kind": "table_exists", "line": n, "found": text,
                         "replaced_by": "the load creates the table on the first run"})
    for n, text in hit(r"spark\s*=\s*SparkSession|getOrCreate\(\)|GlueContext\(|Job\(glue|job\.init|job\.commit|spark\.conf\.set")[:1]:
        replaced.append({"kind": "session_setup", "line": n, "found": text,
                         "replaced_by": "LUMEN's runner sets up the session and catalogs from the job config"})
    for n, text in hit(r"from_utc_timestamp|convert_timezone|America/|Europe/|Asia/|Australia/")[:1]:
        questions.append({"kind": "local_time", "line": n, "found": text,
                          "question": "Audit times are converted to a local time zone. PRISM keeps created_ts and "
                                      "updated_ts in UTC; does the business need a local business date column?"})
    for n, text in hit(r"\b\d{12}\b"):
        questions.append({"kind": "environment_value", "line": n, "found": text,
                          "question": "A 12-digit number looks like an account id. Environment values come from the "
                                      "job config and stack parameters, never the spec: which catalog or setting is it?"})
    for n, text in hit(r"s3a?://"):
        questions.append({"kind": "environment_value", "line": n, "found": text,
                          "question": "A storage location is written in the script. Locations come from the stack "
                                      "parameters per environment: can it be dropped?"})
    for n, text in hit(r"['\"](us|eu|ap|ca|sa|me|af)-(east|west|north|south|central|northeast|southeast)-\d['\"]"):
        questions.append({"kind": "environment_value", "line": n, "found": text,
                          "question": "The region is written in the script; LUMEN takes it from the environment."})
    for n, text in hit(r"dropDuplicates|drop_duplicates|\.distinct\(\)"):
        questions.append({"kind": "duplicates", "line": n, "found": text,
                          "question": "Duplicates are removed here. That can hide a join that multiplies rows; the "
                                      "step preview and the key_unique test now show it. Is the removal still needed?"})
    first_code = next((i + 1 for i, line in enumerate(lines) if line.strip() and not line.lstrip().startswith("#")), 0)
    for n, text in hit(r"^\s*#\s*(AND|OR|WHERE|ON)\b|^\s*#.*\w\s*(==?|!=|<>)\s*['\w]|--\s*(AND|OR|WHERE|ON)\b"
                       r"|--.*\w\s*(=|!=|<>)\s*['\w]", 0):
        if n < first_code or re.match(r"^#+\s*[=#\-]{5,}", text):
            continue  # the header block and separator lines describe the job; they are not dropped code
        questions.append({"kind": "commented_out", "line": n, "found": text,
                          "question": "A condition is commented out. Was it dropped on purpose?"})
    return replaced, questions, hints


def _describe_hints(h: dict[str, Any]) -> str:
    parts = []
    if h.get("broadcast"):
        parts.append("broadcast " + ", ".join(h["broadcast"]))
    if h.get("repartition"):
        r = h["repartition"]
        parts.append("repartition" + (f" into {r['partitions']}" if r.get("partitions") else "")
                     + (f" by {', '.join(r['by'])}" if r.get("by") else ""))
    if h.get("coalesce"):
        parts.append(f"coalesce to {h['coalesce']}")
    return "; ".join(parts)


def _apply_speed(calls: list[dict[str, Any]], steps: list[dict[str, Any]], step_names: dict[str, str],
                 tables: dict[str, dict[str, Any]], replaced: list[dict], questions: list[dict]) -> None:
    """Put the script's cache, persist, checkpoint, repartition, coalesce and broadcast calls on the steps they
    belong to (D156), so the model keeps the job's stages. What cannot be placed becomes a question."""
    by_name = {st["name"]: st for st in steps}

    def step_of(name: str) -> dict[str, Any] | None:
        hit = step_names.get(name.lower())
        return by_name.get(hit) if hit else None

    def joins(st: dict[str, Any], name: str) -> bool:
        """The step's SQL reads the table in a query that has a join (found with sqlglot, as the compiler does)."""
        if st["type"] != "sql":
            return False
        try:
            tree = sqlglot.parse_one(st["sql"], read="duckdb")
        except sqlglot.errors.SqlglotError:
            return False
        return any(t.name.lower() == name.lower() and t.parent_select is not None
                   and t.parent_select.args.get("joins") for t in tree.find_all(exp.Table))

    for call in calls:
        if call["kind"] == "unread":
            questions.append({"kind": "speed", "line": call["line"], "found": call["found"],
                              "question": "This repartition or coalesce takes its number from a variable, so PRISM "
                                          "cannot copy it. Set it on the step under Speed options."})
            continue
        if call["kind"] == "broadcast":
            target = step_names.get(call["name"].lower()) or (
                tables[call["name"].lower()]["alias"] if call["name"].lower() in tables else None)
            readers = [st for st in steps if target and st["name"] != target and joins(st, target)]
            if not readers:
                questions.append({"kind": "spark_hint", "line": call["line"], "found": call["found"],
                                  "question": f"{call['name']} is broadcast in the script, but no step joins it in "
                                              "SQL. Add broadcast on the step that joins it, or drop it."})
                continue
            for st in readers:
                h = st.setdefault("hints", {})
                if target not in h.setdefault("broadcast", []):
                    h["broadcast"].append(target)
            replaced.append({"kind": "spark_hint", "line": call["line"], "found": call["found"],
                             "replaced_by": f"broadcast {target} on step {', '.join(st['name'] for st in readers)}"})
            continue
        st = step_of(call["name"])
        if st is None:
            questions.append({"kind": "speed", "line": call["line"], "found": call["found"],
                              "question": f"{call['name']} is kept or spread in the script, but it is not a step. "
                                          "Inputs are read once per run; is it still needed?"})
            continue
        if call["kind"] == "keep":
            st["keep"] = call["keep"]
            st.pop("storage", None)
            if call.get("storage") and call["keep"] == "persist":
                st["storage"] = call["storage"]
            what = call["keep"] + (f" ({call['storage']})" if call.get("storage") else "")
            replaced.append({"kind": "keep", "line": call["line"], "found": call["found"],
                             "replaced_by": f"step {st['name']} keeps its rows with {what}; a new stage starts there"})
        else:
            h = st.setdefault("hints", {})
            h.pop("repartition" if call["kind"] == "coalesce" else "coalesce", None)
            h[call["kind"]] = call[call["kind"]]
            replaced.append({"kind": "spark_hint", "line": call["line"], "found": call["found"],
                             "replaced_by": f"step {st['name']} hints: {_describe_hints(h)}"})


def analyse(settings: Settings, domain: str, script: str, model: str | None = None, layer: str = "master",
            mapping: dict[str, str] | None = None, source: dict[str, Any] | None = None,
            arguments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Read a legacy script and draft a multi-step model. mapping: physical table -> object or model name.

    source and arguments come from where the script was read (D118): a Glue job's name and its own default
    arguments, or a repository file. Arguments that hold locations become stack parameters; the rest are asked."""
    catalog.load_domain(settings, domain)
    if not script.strip():
        raise ImportError_("paste or upload a script first")
    kind, statements = read_script(script)
    known = _catalog_names(settings, domain)
    mapping = {k.lower(): v for k, v in (mapping or {}).items() if v}
    replaced, questions, hints = _scan_python(script) if kind == "python" else ([], [], {})
    speed: list[dict[str, Any]] = []  # cache, persist, broadcast and the rest, put on steps after they exist
    steps: list[dict[str, Any]] = []
    step_names: dict[str, str] = {}  # view or variable name (lower) -> step name
    tables: dict[str, dict[str, Any]] = {}
    load: dict[str, Any] = {}
    key: list[str] = []
    output: str | None = None
    read_changes: set[str] = set()
    targets = _write_targets(statements)
    written_flags = _written_flags(statements)

    def table_ref(t: exp.Table) -> str | None:
        """The name a table reference should have in step SQL: a step, an input alias, or None (left as is)."""
        name = _table_key(t).lower()
        if not t.db and name in step_names:
            return step_names[name]
        if name not in tables:
            short = t.name.lower()
            ref = mapping.get(name)
            kind_ = None
            if ref:
                hit = next((v for v in known.values() if v[0] == ref), None)
                kind_ = hit[1] if hit else None
                if hit is None:
                    ref = None
            if ref is None and short in known:
                ref, kind_ = known[short]
            tables[name] = {"table": name, "ref": ref, "kind": kind_, "alias": _snake(short), "line": None}
        return tables[name]["alias"]

    def rewrite(select: exp.Expression) -> exp.Expression:
        ctes = {c.alias_or_name.lower() for c in select.find_all(exp.CTE)}

        def swap(node: exp.Expression) -> exp.Expression:
            if isinstance(node, exp.Table) and not node.db and node.name.lower() in ctes:
                return node
            if isinstance(node, exp.Table) and not isinstance(node.parent, (exp.Merge, exp.Insert, exp.Create)):
                new = table_ref(node)
                if new:
                    alias = node.args.get("alias")
                    t = exp.to_table(new)
                    if alias is not None:
                        t.set("alias", alias)
                    elif node.db:
                        t.set("alias", exp.TableAlias(this=exp.to_identifier(node.name)))
                    return t
            return node
        return select.copy().transform(swap)

    def strip_boilerplate(select: exp.Select, line: int) -> exp.Select:
        """Joins to the job's own target (hash anti-joins) and hash, audit and flag columns become declarations."""
        select = select.copy()
        for join in list(select.args.get("joins") or []):
            t = join.this
            if isinstance(t, exp.Table) and _table_key(t).lower() in targets:
                join.pop()
                replaced.append({"kind": "anti_join", "line": line, "found": join.sql("spark")[:160],
                                 "replaced_by": "record-hash change detection against the target"})
        keep = []
        for e in select.expressions:
            alias = e.alias if isinstance(e, exp.Alias) else ""
            flag = bool(alias) and FLAG_COLUMN.search(alias) and isinstance(e.this, exp.Literal)
            if alias and (HASH_COLUMN.search(alias) or AUDIT_COLUMN.search(alias) or flag):
                replaced.append({"kind": "audit_column", "line": line, "found": e.sql("spark")[:160],
                                 "replaced_by": "standard columns written by the load (record_hash, created_ts, "
                                                "updated_ts in UTC); no processed flag"})
                continue
            keep.append(e)
        if keep and len(keep) != len(select.expressions):
            select.set("expressions", keep)
        return select

    def add_step(name_hint: str, select: exp.Select, line: int) -> str:
        select = strip_boilerplate(select, line)
        sql_hints, other_hints = _sql_hints(select)
        if select.args.get("hint") is not None:
            select.set("hint", None)  # carried as step hints (D156); the step SQL itself is portable
        name = _snake(name_hint)
        base, n = name, 2
        taken = {s["name"] for s in steps} | {t["alias"] for t in tables.values()}
        while name in taken:
            name, n = f"{base}_{n}", n + 1
        for part in _flag_conditions(select):
            names = {c.name.lower() for c in part.find_all(exp.Column)}
            if all(PROCESSED_COLUMN.search(n) or n in written_flags for n in names):  # it only marks rows already read
                for t in select.find_all(exp.Table):
                    read_changes.add(_table_key(t).lower())
                replaced.append({"kind": "processed_flag_read", "line": line, "found": part.sql("spark"),
                                 "replaced_by": "rebuild: changed (each input's change list says what changed; the "
                                                "place is kept on this model's own table, not in the producer's)"})
                _drop_condition(part)
            else:
                questions.append({"kind": "flag_condition", "line": line, "found": part.sql("spark"),
                                  "question": f"Step {name} keeps this condition. Is it a rule of the business, or does "
                                              "the flag only say that a job has read the row? If it only marks the rows "
                                              "already read, take the condition out."})
        for join in select.find_all(exp.Join):
            on = join.args.get("on")
            if on is not None and on.find(exp.Cast) is not None:
                questions.append({"kind": "cast_join_key", "line": line, "found": on.sql("spark"),
                                  "question": f"Step {name} joins on casted keys. Conform the key once in a base "
                                              "model, or keep the cast?"})
        typed = _latest_per_key(select) or _aggregate(select)
        step: dict[str, Any]
        if typed:
            src = typed.pop("from")
            typed["from"] = table_ref(src)
            if not typed.get("filter"):
                typed.pop("filter", None)
            step = {"name": name, **typed}
        else:
            try:
                sql = rewrite(select).sql("duckdb", pretty=True)
            except Exception as exc:  # noqa: BLE001 - written as Spark SQL, flagged below
                sql = select.sql("spark", pretty=True)
                questions.append({"kind": "dialect", "line": line, "found": str(exc)[:200],
                                  "question": f"Step {name} could not be converted to portable SQL; check it."})
            step = {"name": name, "type": "sql", "sql": sql}
        step["description"] = f"From line {line} of the imported script."
        if sql_hints:
            if sql_hints.get("broadcast"):
                sql_hints["broadcast"] = [hint_name(b) for b in sql_hints["broadcast"]]
            step["hints"] = sql_hints
            replaced.append({"kind": "spark_hint", "line": line, "found": "/*+ ... */ in the SELECT",
                             "replaced_by": f"step {name} hints: {_describe_hints(sql_hints)}"})
        if other_hints:
            questions.append({"kind": "spark_hint", "line": line, "found": ", ".join(other_hints)[:160],
                              "question": f"Step {name} has Spark hints that PRISM does not carry over "
                                          f"({', '.join(other_hints)[:120]}). Spark usually picks the best "
                                          "join on its own while the job runs. Are they still needed?"})
        steps.append(step)
        step_names[name_hint.lower()] = name
        return name

    def hint_name(name: str) -> str:
        """A broadcast name as the step reads it: a step, an input alias, or the alias written in the SQL."""
        low = name.lower()
        if low in step_names:
            return step_names[low]
        if low in tables:
            return tables[low]["alias"]
        return _snake(low.split(".")[-1])

    for st in statements:
        if st["fstring"] and not AUDIT_TABLE.search(st["sql"]):
            questions.append({"kind": "placeholder", "line": st["line"], "found": st["sql"].strip()[:120],
                              "question": "This SQL is built with placeholders ({...}). Each becomes a parameter "
                                          "(:name) or a setting: which is it?"})
        text = re.sub(r"\{([^{}]+)\}", lambda m: _snake(m.group(1).split(".")[-1].split("[")[0]), st["sql"])
        try:
            parsed = [p for p in sqlglot.parse(text, read="spark") if p is not None]
        except sqlglot.errors.ParseError as exc:
            questions.append({"kind": "unparsed", "line": st["line"], "found": text.strip()[:120],
                              "question": f"This SQL does not parse ({str(exc).splitlines()[0][:120]}); add it by hand."})
            continue
        for node in parsed:
            if isinstance(node, exp.Merge):
                target = _table_key(node.this).lower()
                src = node.args.get("using")
                on = node.args.get("on")
                load = {"pattern": "merge", "change_detection": "record_hash", "when_no_rows": "skip",
                        "publish": "wap"}
                if on is not None:
                    for eq in on.find_all(exp.EQ):
                        col = next((c for c in eq.find_all(exp.Column)), None)
                        if col is not None and col.name not in key:
                            key.append(_snake(col.name))
                    if on.find(exp.Trim) is not None:
                        questions.append({"kind": "trimmed_key", "line": st["line"], "found": on.sql("spark"),
                                          "question": "The merge trims the key. Trim it in a step so the output key "
                                                      "is clean, or is it already clean?"})
                if isinstance(src, exp.Table):
                    output = step_names.get(_table_key(src).lower(), output)
                elif isinstance(src, exp.Subquery) and isinstance(src.this, exp.Select):
                    output = add_step("final", src.this, st["line"])
                replaced.append({"kind": "merge", "line": st["line"], "found": f"MERGE INTO {target}",
                                 "replaced_by": "load: pattern merge on the key; created_ts kept, updated_ts set"})
                hints["target"] = target
            elif isinstance(node, exp.Create) and isinstance(node.expression, exp.Select):
                kind_ = (node.args.get("kind") or "").upper()
                props = node.args.get("properties")
                temporary = "TEMPORARY" in node.sql("spark").upper().split(" AS ", 1)[0] or (
                    props is not None and props.find(exp.TemporaryProperty) is not None)
                name = node.this.name if isinstance(node.this, exp.Table) else str(node.this)
                passthrough = _passthrough(node.expression)
                if kind_ == "VIEW" or temporary:
                    add_step(name, node.expression, st["line"])
                elif passthrough and passthrough in step_names and (load or _table_key(node.this).lower() in targets):
                    output = output or step_names[passthrough]
                    replaced.append({"kind": "create_table", "line": st["line"], "found": f"CREATE TABLE {name} AS SELECT",
                                     "replaced_by": "the load creates the table on the first run; table properties "
                                                    "come from the layer's standard"})
                else:
                    out = add_step("final", node.expression, st["line"])
                    if not load:
                        load = {"pattern": "full", "change_detection": "record_hash", "when_no_rows": "skip",
                                "publish": "wap"}
                        output = out
                    replaced.append({"kind": "create_table", "line": st["line"], "found": f"CREATE TABLE {name} AS SELECT",
                                     "replaced_by": "the load creates the table on the first run; table properties "
                                                    "come from the layer's standard"})
            elif isinstance(node, exp.Create) and (node.args.get("kind") or "").upper() == "TABLE":
                tnode = node.this.this if isinstance(node.this, exp.Schema) else node.this
                tname = _table_key(tnode).lower() if isinstance(tnode, exp.Table) else ""
                if AUDIT_TABLE.search(tname):
                    replaced.append({"kind": "audit_table", "line": st["line"], "found": f"CREATE TABLE {tname}",
                                     "replaced_by": "the run record (row counts per step, tests, timings) and the "
                                                    "central control tables"})
                else:
                    replaced.append({"kind": "create_table", "line": st["line"], "found": f"CREATE TABLE {tname}",
                                     "replaced_by": "the load creates the table on the first run; table properties "
                                                    "come from the layer's standard"})
            elif isinstance(node, exp.Create) and (node.args.get("kind") or "").upper() == "TABLE":
                tnode = node.this.this if isinstance(node.this, exp.Schema) else node.this
                tname = _table_key(tnode).lower() if isinstance(tnode, exp.Table) else ""
                if AUDIT_TABLE.search(tname):
                    replaced.append({"kind": "audit_table", "line": st["line"], "found": f"CREATE TABLE {tname}",
                                     "replaced_by": "the run record (row counts per step, tests, timings) and the "
                                                    "central control tables"})
                else:
                    replaced.append({"kind": "create_table", "line": st["line"], "found": f"CREATE TABLE {tname}",
                                     "replaced_by": "the load creates the table on the first run; table properties "
                                                    "come from the layer's standard"})
            elif isinstance(node, exp.Insert):
                target = node.this.this if isinstance(node.this, exp.Schema) else node.this
                tname = _table_key(target).lower() if isinstance(target, exp.Table) else ""
                if AUDIT_TABLE.search(tname):
                    replaced.append({"kind": "audit_table", "line": st["line"], "found": f"INSERT INTO {tname}",
                                     "replaced_by": "the run record (row counts per step, tests, timings) and the "
                                                    "central control tables"})
                elif isinstance(node.expression, exp.Select):
                    out = add_step("final", node.expression, st["line"])
                    if not load:
                        overwrite = bool(node.args.get("overwrite"))
                        load = {"pattern": "full" if overwrite else "append", "change_detection": "record_hash",
                                "when_no_rows": "skip", "publish": "wap"}
                        output = out
                    hints.setdefault("target", tname)
            elif isinstance(node, exp.Update):
                cols = [e.this.name for e in node.expressions if isinstance(e, exp.EQ) and isinstance(e.this, exp.Column)]
                tname = _table_key(node.this).lower()
                if any(FLAG_COLUMN.search(c) for c in cols):
                    read_changes.add(tname)  # this job marks rows it consumed
                    replaced.append({"kind": "processed_flag_write", "line": st["line"], "found": f"UPDATE {tname} SET {', '.join(cols)}",
                                     "replaced_by": "nothing: this model reads the change list of each input and keeps "
                                                    "its own place; PRISM never writes processed flags"})
                else:
                    questions.append({"kind": "update", "line": st["line"], "found": f"UPDATE {tname}",
                                      "question": "The script updates a table in place. Is it part of this model's load?"})
            elif isinstance(node, exp.Select):
                read = {_table_key(t).lower() for t in node.find_all(exp.Table)}
                if read and read <= targets:
                    replaced.append({"kind": "anti_join", "line": st["line"], "found": node.sql("spark")[:160],
                                     "replaced_by": "record-hash change detection: the load compares with the target "
                                                    "itself"})
                    continue
                hint = st["view"] or st["var"] or f"step_{len(steps) + 1}"
                name = add_step(hint, node, st["line"])
                for alias in st.get("also", []):
                    step_names[alias.lower()] = name
                if st["var"]:
                    step_names.setdefault(st["var"].lower(), name)  # df.cache() names the variable
            elif type(node).__name__ == "Cache" and isinstance(node.this, exp.Table):
                view = node.this.name
                if isinstance(node.args.get("expression"), exp.Select):
                    add_step(view, node.args["expression"], st["line"])
                speed.append({"kind": "keep", "keep": "cache", "name": view, "line": st["line"],
                              "found": node.sql("spark")[:120]})
            elif isinstance(node, (exp.Command, exp.Set, exp.Use)) or type(node).__name__ in ("Refresh", "Cache", "Uncache"):
                replaced.append({"kind": "session_setup", "line": st["line"], "found": node.sql("spark")[:120],
                                 "replaced_by": "LUMEN's runner sets up the session"})
            else:
                questions.append({"kind": "unhandled", "line": st["line"], "found": node.sql("spark")[:120],
                                  "question": "This statement is not a SELECT, a view, a merge or a create; add it by hand."})

    if kind == "python":
        speed = _speed_calls(ast.parse(script)) + speed
    _apply_speed(sorted(speed, key=lambda c: c["line"]), steps, step_names, tables, replaced, questions)

    for a in arguments or []:
        shown = f"--{a['name']} = {a.get('value', '')}"
        if re.match(r"^s3a?://", str(a.get("value", ""))):
            replaced.append({"kind": "job_argument", "line": None, "found": shown,
                             "replaced_by": "a stack parameter per environment in the domain repository; the job "
                                            "config names it, the spec does not"})
        elif a.get("masked"):
            questions.append({"kind": "job_argument", "line": None, "found": f"--{a['name']}",
                              "question": f"The job takes a secret-looking argument --{a['name']}. Secrets come from "
                                          "the connection's secret reference; which connection is it?"})
        else:
            questions.append({"kind": "job_argument", "line": None, "found": shown,
                              "question": f"The job takes --{a['name']}. Is it a model parameter (:{_snake(a['name'])}) "
                                          "or a setting of the job config?"})
    found_in_sql = {r["kind"] for r in replaced if "source" not in r}
    if "audit_column" in found_in_sql:  # a hash column found in the SQL covers the hash found in the text
        found_in_sql.add("hash")
    replaced = [r for r in replaced if r.get("source") != "text" or r["kind"] not in found_in_sql]
    for r in replaced:
        r.pop("source", None)
    replaced.sort(key=lambda r: r["line"] or 0)
    questions.sort(key=lambda q: q["line"] or 0)
    if not steps:
        raise ImportError_("no SELECT was found: paste the PySpark script (spark.sql calls) or the SQL")
    if output is None:
        output = steps[-1]["name"]
        if not load:
            questions.append({"kind": "no_write", "line": None, "found": "",
                              "question": f"No write was found; the last step ({output}) is used as the output."})
    if not load:
        load = {"pattern": "merge", "change_detection": "record_hash",
                "when_no_rows": hints.get("when_no_rows", "skip"), "publish": "wap"}
    elif "when_no_rows" in hints:
        load["when_no_rows"] = hints["when_no_rows"]

    inputs = []
    for t in tables.values():
        if t["ref"]:
            inputs.append({"ref": t["ref"], "alias": t["alias"], "kind": t["kind"] or "object"})
    unmapped = [t["table"] for t in tables.values() if not t["ref"]]
    name = _snake(model or (hints.get("target", "").split(".")[-1]) or "imported_model")
    if not key:
        questions.append({"kind": "key", "line": None, "found": "",
                          "question": "No merge key was found. Which columns identify a row of the output?"})
    spec = {
        "spec_version": 1, "domain": domain, "model": name, "layer": layer if layer in ("base", "master", "mart") else "master",
        "description": f"Imported from an existing job ({len(steps)} steps); review the questions before publishing.",
        "owner": "domain owner", "inputs": inputs,
        "build": {"mode": "steps", "steps": steps, "output": output},
        "key": key, "history": "scd1", "load": load,
        "tests": {"generated": ["key_unique", "key_not_null", "row_counts"], "business": []},
        "agent": {"skill": "import_existing_job", "prompt": None,
                  "requirements": [q["question"] for q in questions][:50],
                  "rationale": ([origin] if (origin := _origin(source)) else [])
                               + [f"{r['found']} -> {r['replaced_by']}" for r in replaced][:50]},
    }
    errors: list[dict[str, str]] = []
    if not unmapped and key:
        if read_changes:
            spec, refused = _changed_rows(settings, domain, spec)
            if refused:
                questions.append({"kind": "changed_rows", "line": None, "found": "",
                                  "question": "The job read only new rows. PRISM builds all rows of this model in each run, "
                                              f"because it cannot tell which rows a change touches. {refused}"})
                spec["agent"]["requirements"] = [q["question"] for q in questions][:50]
        try:
            ModelSpec.model_validate(spec)
        except ValidationError as exc:
            errors = modelling.validation_errors(exc)
    return {"script_kind": kind, "statements": len(statements), "spec": spec, "source": source, "steps": steps, "output": output,
            "tables": list(tables.values()), "unmapped": unmapped, "replaced": replaced,
            "questions": questions, "errors": errors, "load": spec["load"], "key": key, "read_changes": bool(read_changes),
            "ready": not unmapped and bool(key) and not errors}


def _written_flags(statements: list[dict[str, Any]]) -> set[str]:
    """The flag columns that an UPDATE of the script sets to a fixed value: it marks the rows it has read."""
    return {e.this.name.lower() for u in _nodes(statements) if isinstance(u, exp.Update) for e in u.expressions
            if isinstance(e, exp.EQ) and isinstance(e.this, exp.Column) and FLAG_COLUMN.search(e.this.name)
            and isinstance(e.expression, (exp.Literal, exp.Boolean))}


def _flag_conditions(select: exp.Select) -> list[exp.Expression]:
    """The conditions of each WHERE, split at AND, that use a flag column."""
    found: list[exp.Expression] = []

    def split(node: exp.Expression) -> None:
        inside = node
        while isinstance(inside, exp.Paren):
            inside = inside.this
        if isinstance(inside, exp.And):
            split(inside.left)
            split(inside.right)
        elif any(FLAG_COLUMN.search(c.name) for c in inside.find_all(exp.Column)):
            found.append(node)

    for where in select.find_all(exp.Where):
        split(where.this)
    return found


def _drop_condition(node: exp.Expression) -> None:
    """Take one condition out of a WHERE where it is joined to the others with AND."""
    while isinstance(node.parent, exp.Paren):
        node = node.parent
    above = node.parent
    if isinstance(above, exp.And):
        above.replace(above.right if above.left is node else above.left)
    elif isinstance(above, exp.Where):
        above.pop()


def _changed_rows(settings: Settings, domain: str, spec: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """The job read only the rows it had not processed yet, so the model builds only its changed rows (D192)."""
    if spec["load"]["pattern"] != "merge":
        return spec, None
    return modelling.with_changed_rows(settings, domain, spec)


def _origin(source: dict[str, Any] | None) -> str | None:
    """One line naming where the script came from, kept on the draft for the reviewer."""
    if not source:
        return None
    if source.get("kind") == "glue_job":
        workers = f", {source.get('workers')} x {source.get('worker_type')}" if source.get("workers") else ""
        return (f"Imported from AWS Glue job {source.get('name')} ({source.get('region')}, Glue "
                f"{source.get('glue_version') or '?'}{workers}), script {source.get('script_location')}")
    if source.get("kind") == "repo_file":
        return (f"Imported from {source.get('repo')}:{source.get('path')} on {source.get('branch')} "
                f"(commit {str(source.get('commit') or '')[:12]})")
    return None


def create_draft(settings: Settings, domain: str, script: str, model: str | None = None, layer: str = "master",
                 mapping: dict[str, str] | None = None, key: list[str] | None = None,
                 source: dict[str, Any] | None = None, arguments: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    """Analyse with the person's table mapping and key, and save the result as the model's draft."""
    result = analyse(settings, domain, script, model, layer, mapping, source, arguments)
    spec = result["spec"]
    if key and (keys := [_snake(k) for k in key]) != spec["key"]:  # what a change touches is told in key columns
        load = {k: v for k, v in spec["load"].items() if k != "rebuild"}
        spec |= {"key": keys, "load": load, "inputs": [{k: v for k, v in i.items() if k != "touches"} for i in spec["inputs"]]}
        if result["read_changes"] and not result["unmapped"]:
            spec = _changed_rows(settings, domain, spec)[0]
    if result["unmapped"]:
        raise ImportError_("map every table to an object or model first: " + ", ".join(result["unmapped"]))
    if not spec["key"]:
        raise ImportError_("choose the key columns of the output first")
    if spec["model"] in modelling.model_names(settings, domain):
        raise ImportError_(f"a model named {spec['model']} already exists; choose another name")
    return modelling.save_model(settings, domain, spec)
