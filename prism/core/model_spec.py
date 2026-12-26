"""Pydantic models for model specs: base and master tables built from one or more catalog objects (D50).

A source object spec ends at the datalake. A model spec names its inputs (objects or other models, each with
an alias that is its table name in SQL) and how to build the output: a mapping (joins, filters, target
columns) that compiles to SQL, or one SQL SELECT written by a person or drafted by the agent.
"""

from __future__ import annotations

import re
from typing import Annotated, Any, Literal

from pydantic import ConfigDict, Field, ValidationInfo, field_validator, model_serializer, model_validator

from prism.core.freshness import Tier, interval
from prism.core.row_hash import MODEL_COLUMNS
from prism.core.spec import Refresh, _check_snake, _Model, checked_refresh

ModelTest = Literal["key_unique", "key_not_null", "row_counts"]
FULL_EVERY = "7 days"  # how often a model with `rebuild: changed` builds all rows again, when it does not say
QUALIFIED = re.compile(r"^([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)$")


class _Quiet(_Model):
    """Fields that are left out of every file while they have their default, so older specs, job configs and digests
    stay as they are (D192)."""

    @model_serializer(mode="wrap")
    def _leave_out(self, handler) -> dict[str, Any]:
        out = handler(self)
        for name in self._quiet():
            if getattr(self, name) == type(self).model_fields[name].default:
                out.pop(name, None)
        return out

    @classmethod
    def _quiet(cls) -> tuple[str, ...]:
        raise NotImplementedError


class ModelInput(_Quiet):
    ref: str = Field(description="Object or model name in this domain")
    alias: str = Field(description="Table name of this input in the model's SQL")
    kind: Literal["object", "model"] = "object"
    read: Literal["current", "history", "changes", "live"] = Field(
        "current", description="current: latest row per key; history: every version; live: a mart works this model out "
                               "again from the newest rows (D211), or reads an object with the rows that wait in staging "
                               "over it (D212); changes: of older specs, read as current, and not "
                               "published any more. Use rebuild: changed (D192)")
    filter: str | None = Field(None, description="Optional SQL condition applied when the input is read")
    touches: dict[str, str] | str | None = Field(
        None, description="rebuild: changed: the output rows that a change here touches. Key column of the model -> "
                          "column of this input, or a SELECT that gives key columns. In it the name of this input "
                          "stands for its changed rows. Blank: a change here builds all rows (D192)")
    on_change: Literal["build", "ignore"] = Field(
        "build", description="ignore: a change here waits for the next build of all rows (D192)")

    @classmethod
    def _quiet(cls) -> tuple[str, ...]:
        return "touches", "on_change"

    @field_validator("ref", "alias")
    @classmethod
    def _snake(cls, v: str) -> str:
        return _check_snake(v, "input name")

    @field_validator("touches")
    @classmethod
    def _touches(cls, v: dict[str, str] | str | None) -> dict[str, str] | str | None:
        if isinstance(v, str):
            v = v.strip().rstrip(";").strip()
        return v or None


JoinOp = Literal["=", "<>", "<", "<=", ">", ">="]
# What a pair of a join can compare a column with (D225): a number, a text in quotes, a date, a parameter, true or
# false. An empty value never matches, so it is not one of them. The page has the same rule (modelEdit.ts).
JOIN_VALUE = re.compile(r"^(-?[0-9]+(\.[0-9]+)?|'([^']|'')*'|(date|timestamp) *'[^']*'|:[a-z_][a-z0-9_]*|true|false)$",
                        re.IGNORECASE | re.ASCII)


class JoinKey(_Quiet):
    """One comparison of a join: a column joined before, or a fixed value, with a column of the joined input."""

    left: str | None = Field(None, description="alias.column of an input already in the query")
    right: str = Field(description="column of the joined input")
    op: JoinOp = Field("=", description="How the two are compared (D225): left op right, as in txn.paid_at >= rate.valid_from")
    value: str | None = Field(None, description="A fixed value in place of left (D225): a number, a text in quotes, a "
                                                "date, a parameter, true or false")

    @classmethod
    def _quiet(cls) -> tuple[str, ...]:
        return ("op",)

    @field_validator("left")
    @classmethod
    def _left(cls, v: str | None) -> str | None:
        if v is not None and not QUALIFIED.match(v):
            raise ValueError(f"join key {v!r} must be written alias.column")
        return v

    @field_validator("right")
    @classmethod
    def _right(cls, v: str) -> str:
        return _check_snake(v, "join column")

    @field_validator("value")
    @classmethod
    def _value(cls, v: str | None) -> str | None:
        if v is None:
            return None
        if not JOIN_VALUE.match(v.strip()):
            raise ValueError(f"{v!r} is not a fixed value. Give a number, a text in single quotes, a date, a parameter "
                             "such as :business_date, true or false")
        return v.strip()

    @model_validator(mode="after")
    def _one_side(self) -> "JoinKey":
        if (self.left is None) == (self.value is None):
            raise ValueError(f"the join pair of {self.right} needs a column or a fixed value to compare with, and not both")
        return self

    def sql(self, joined: str) -> str:
        return f"{self.left if self.value is None else self.value} {self.op} {joined}.{self.right}"


class Join(_Model):
    input: str = Field(description="alias of the joined input")
    how: Literal["left", "inner"] = "left"
    on: list[JoinKey] = Field(min_length=1)

    def condition(self) -> str:
        return " AND ".join(k.sql(self.input) for k in self.on)


Total = Literal["sum", "count", "count_distinct", "min", "max", "avg", "own"]
TOTAL_SQL = {"sum": "SUM({})", "count": "COUNT({})", "count_distinct": "COUNT(DISTINCT {})", "min": "MIN({})",
             "max": "MAX({})", "avg": "AVG({})", "own": "{}"}
# A number, a text in quotes, a parameter, or a word for empty, true or false. The page has the same rule (modelEdit.ts).
FIXED_VALUE = re.compile(r"^[ \t\r\n]*(-?[0-9]+(\.[0-9]+)?|'([^']|'')*'|:[a-z_][a-z0-9_]*|null|true|false)[ \t\r\n]*$",
                         re.IGNORECASE | re.ASCII)
_CALL = re.compile(r"[A-Za-z_]\w*\s*\(")


class TargetColumn(_Model):
    name: str
    expr: str = Field(description="SQL expression over the inputs, for example s.gross_currency")
    description: str | None = None
    total: Total | None = Field(
        None, description="The column is a total of the rows of each group (D223): the function around expr, or own "
                          "when expr already holds its total, such as SUM(a) / COUNT(*). With a total in a mapping, the "
                          "columns without one say what a group is")

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "column name")


class Mapping(_Model):
    primary: str
    joins: list[Join] = Field(default_factory=list)
    filters: list[str] = Field(default_factory=list)
    columns: list[TargetColumn] = Field(min_length=1)


# Multi-step models (D94, D115) -------------------------------------------------------------------

KEEP = ("none", "cache", "persist", "checkpoint", "table")
StepKeep = Literal["none", "cache", "persist", "checkpoint", "table"]


class Repartition(_Model):
    """Spread a step's rows over a number of parts, by columns or evenly (Spark REPARTITION hint)."""

    by: list[str] = Field(default_factory=list, description="Columns that decide the part of each row")
    partitions: int | None = Field(None, ge=1, description="How many parts; empty lets Spark decide")

    @model_validator(mode="after")
    def _some(self) -> "Repartition":
        if not self.by and self.partitions is None:
            raise ValueError("repartition needs columns (by), a number of parts (partitions), or both")
        return self


class StepHints(_Model):
    """Spark hints for one step (D156). They change how Spark runs the step, never its rows."""

    broadcast: list[str] = Field(default_factory=list,
                                 description="Small inputs or steps joined in this step that Spark copies to every "
                                             "worker instead of shuffling the big side")
    repartition: Repartition | None = None
    coalesce: int | None = Field(None, ge=1, description="Fewer parts without a shuffle, for example before a write")

    @model_validator(mode="after")
    def _one_spread(self) -> "StepHints":
        if self.repartition is not None and self.coalesce is not None:
            raise ValueError("pick repartition or coalesce (fewer parts) for a step, not both")
        return self

    def empty(self) -> bool:
        return not self.broadcast and self.repartition is None and self.coalesce is None


class _Step(_Model):
    """A named step of a multi-step model: its name is its view name in later steps."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True, serialize_by_alias=True)

    name: str
    description: str | None = None
    when: str | None = Field(None, description="SQL condition over parameters; when false the step is empty")
    checkpoint: bool = Field(False, description="LUMEN writes the step to a work table so a rerun can resume "
                                                "(the same as keep: table)")
    compute: Literal["spark", "athena"] = Field("spark", description="athena: runs in Athena first (D103)")
    keep: StepKeep = Field("none", description="How Spark keeps the step's rows for later steps (D156): none "
                           "(worked out again where read), cache (memory), persist (storage level), checkpoint "
                           "(saved, plan cut), table (written to a work table)")
    storage: Literal["memory", "memory_and_disk", "disk"] | None = Field(
        None, description="Where persist keeps the rows; empty means memory_and_disk")
    hints: StepHints | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "step name")

    @model_validator(mode="after")
    def _keep(self) -> "_Step":
        if self.storage is not None and self.keep != "persist":
            raise ValueError(f"step {self.name!r}: storage is only for keep: persist")
        if self.checkpoint and self.keep not in ("none", "table"):
            raise ValueError(f"step {self.name!r}: checkpoint already writes a work table; "
                             "use keep: table, or turn checkpoint off")
        if self.compute == "athena" and (self.kept() != "none" or (self.hints and not self.hints.empty())):
            raise ValueError(f"step {self.name!r} runs in Athena; keep and hints are for Spark steps")
        if self.hints and self.name in self.hints.broadcast:
            raise ValueError(f"step {self.name!r} cannot broadcast itself")
        return self

    def kept(self) -> str:
        """How the step's rows are kept, with the older `checkpoint: true` read as keep: table."""
        return "table" if self.keep == "none" and self.checkpoint else self.keep

    def reads(self) -> list[str]:
        raise NotImplementedError


class ColumnExpr(_Model):
    name: str
    expr: str = Field(description="SQL expression")
    description: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "column name")


class Measure(_Model):
    """An aggregate output column: an aggregate expression, or the distinct values of a column as a sorted list."""

    name: str
    expr: str | None = Field(None, description="Aggregate SQL expression, for example SUM(amount)")
    list_distinct: str | None = Field(None, description="Column whose distinct values are listed, sorted, comma separated")
    where: str | None = Field(None, description="Only rows meeting this condition count (conditional aggregate)")
    description: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "measure name")

    @model_validator(mode="after")
    def _one(self) -> "Measure":
        if bool((self.expr or "").strip()) == bool((self.list_distinct or "").strip()):
            raise ValueError(f"measure {self.name!r} needs exactly one of expr or list_distinct")
        return self


class LatestPerKeyStep(_Step):
    type: Literal["latest_per_key"]
    source: str = Field(alias="from")
    partition_by: list[str] = Field(min_length=1)
    order_by: list[str] = Field(min_length=1, description="SQL order terms; the first row per key is kept")
    filter: str | None = None

    def reads(self) -> list[str]:
        return [self.source]


class DeriveStep(_Step):
    type: Literal["derive"]
    source: str = Field(alias="from")
    columns: list[ColumnExpr] = Field(default_factory=list, description="Columns added, or replaced when the name exists")
    drop: list[str] = Field(default_factory=list)
    filters: list[str] = Field(default_factory=list)

    def reads(self) -> list[str]:
        return [self.source]


class StepJoinKey(_Model):
    left: str = Field(description="SQL expression over the steps or inputs already in the join")
    right: str = Field(description="Column of the joined step or input, or an expression over it")


class StepRange(_Model):
    model_config = ConfigDict(extra="forbid", populate_by_name=True, serialize_by_alias=True)

    column: str
    start: str = Field(alias="from")
    end: str = Field(alias="to")


class StepJoin(_Model):
    input: str
    how: Literal["left", "inner"] = "left"
    on: list[StepJoinKey] = Field(min_length=1)
    within: StepRange | None = Field(None, description="Also join only where column is between from and to")


class JoinStep(_Step):
    type: Literal["join"]
    primary: str
    joins: list[StepJoin] = Field(min_length=1)
    columns: list[ColumnExpr] = Field(default_factory=list, description="Output columns; empty keeps every column "
                                                                         "of the primary and new ones of the joins")
    filters: list[str] = Field(default_factory=list)

    def reads(self) -> list[str]:
        return [self.primary, *[j.input for j in self.joins]]


class PivotStep(_Step):
    type: Literal["pivot"]
    source: str = Field(alias="from")
    group_by: list[str] = Field(min_length=1)
    pivot_column: str
    values: dict[str, str] = Field(min_length=1, description="Value of pivot_column -> column prefix")
    measures: list[Measure] = Field(min_length=1)

    def reads(self) -> list[str]:
        return [self.source]

    @field_validator("values")
    @classmethod
    def _prefixes(cls, v: dict[str, str]) -> dict[str, str]:
        for prefix in v.values():
            _check_snake(prefix, "pivot column prefix")
        if len(set(v.values())) != len(v):
            raise ValueError("pivot column prefixes must be unique")
        return v


class AggregateStep(_Step):
    type: Literal["aggregate"]
    source: str = Field(alias="from")
    group_by: list[str] = Field(default_factory=list)
    measures: list[Measure] = Field(min_length=1)
    filter: str | None = None

    def reads(self) -> list[str]:
        return [self.source]


class UnionStep(_Step):
    type: Literal["union"]
    inputs: list[str] = Field(min_length=2, description="Steps or inputs with the same columns")
    distinct: bool = False

    def reads(self) -> list[str]:
        return list(self.inputs)


class SqlStep(_Step):
    type: Literal["sql"]
    sql: str

    def reads(self) -> list[str]:
        return []  # worked out from the SQL by the compiler


Step = Annotated[
    LatestPerKeyStep | DeriveStep | JoinStep | PivotStep | AggregateStep | UnionStep | SqlStep,
    Field(discriminator="type"),
]
STEP_TYPES = ["latest_per_key", "derive", "join", "pivot", "aggregate", "union", "sql"]


class Build(_Model):
    mode: Literal["mapping", "sql", "steps"]
    mapping: Mapping | None = None
    sql: str | None = None
    steps: list[Step] = Field(default_factory=list)
    output: str | None = Field(None, description="The step whose rows the model writes (steps mode)")

    @model_validator(mode="after")
    def _one(self) -> "Build":
        if self.mode == "mapping" and self.mapping is None:
            raise ValueError("build.mapping is required when mode is mapping")
        if self.mode == "sql" and not (self.sql or "").strip():
            raise ValueError("build.sql is required when mode is sql")
        if self.mode == "steps":
            if not self.steps:
                raise ValueError("a multi-step model needs at least one step")
            names = [st.name for st in self.steps]
            if len(set(names)) != len(names):
                raise ValueError("step names must be unique")
            if self.output is None:
                self.output = names[-1]
            if self.output not in names:
                raise ValueError(f"build.output {self.output!r} is not a step")
        return self


ParamType = Literal["string", "integer", "decimal", "date", "boolean"]
BUILTIN_PARAMS = {"business_date": "date", "run_id": "string", "is_month_end": "boolean"}


class ModelParam(_Model):
    name: str
    type: ParamType = "string"
    default: str | int | float | bool | None = None
    description: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        _check_snake(v, "parameter name")
        if v in BUILTIN_PARAMS:
            raise ValueError(f"{v!r} is a built-in parameter")
        return v


class Load(_Quiet):
    """How the output is written (D94). Absent: a full rebuild, as before."""

    pattern: Literal["merge", "full", "append"] = "merge"
    change_detection: Literal["record_hash", "none"] = "record_hash"
    when_no_rows: Literal["skip", "succeed_empty", "fail"] = "skip"
    delete_missing: bool = Field(False, description="merge: keys no longer produced are removed")
    publish: Literal["wap", "direct"] = Field("wap", description="wap: write to a branch, audit, then publish")
    rebuild: Literal["all", "changed"] = Field(
        "all", description="changed: a run builds only the output rows that changed inputs touch (D192)")
    full_every: str | None = Field(None, description=f"rebuild: changed: all rows are built again after this time. "
                                                     f"Blank: {FULL_EVERY}")
    table_format: Literal[2, 3] = Field(2, description="Iceberg format of the model's table. A table never goes back from "
                                                       "3 to 2 (D198)")
    run_after_load: bool = Field(False, description="A mart that reads an input live runs after each load of an object "
                                                    "behind it (D211)")

    @classmethod
    def _quiet(cls) -> tuple[str, ...]:
        return "rebuild", "full_every", "table_format", "run_after_load"

    @field_validator("full_every")
    @classmethod
    def _full_every(cls, v: str | None) -> str | None:
        return interval(v) if v and v.strip() else None

    @model_validator(mode="after")
    def _merge_only(self) -> "Load":
        if self.rebuild == "changed" and self.pattern != "merge":
            raise ValueError("only the changed rows can be built with pattern: merge. Choose merge, or build all rows")
        if self.table_format == 3 and self.pattern != "merge":
            raise ValueError(f"table format 3 helps only a table with pattern: merge. This one is {self.pattern}, so keep "
                             "format 2")
        return self


class TableOptions(_Model):
    partition_by: list[str] = Field(default_factory=list)
    options: dict[str, str] = Field(default_factory=dict)


class ModelRule(_Model):
    name: str
    rule: str = Field(description="SQL boolean expression every output row must meet")
    description: str | None = None
    status: Literal["active", "to_confirm"] = "to_confirm"

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "rule name")


class ModelExample(_Model):
    """A worked example (D101, D136): a few input rows per alias and the output rows they must give. It runs on
    DuckDB over exactly these rows, so it checks the model's logic, not the data that happens to be loaded."""
    name: str
    description: str | None = None
    covers: list[str] = Field(default_factory=list, description="Acceptance lines it shows, for example A1")
    inputs: dict[str, list[dict[str, Any]]] = Field(default_factory=dict, description="Input alias -> rows")
    expect: list[dict[str, Any]] = Field(min_length=1, description="Output rows; only the columns given are compared")
    match: Literal["contains", "exact"] = Field("contains", description="exact: the output has these rows only")
    written_by: Literal["agent", "person"] | None = Field(
        None, description="Who wrote the rows (D162): agent (PRISM's test agent) or person. Blank: not recorded")
    read_by: str | None = Field(
        None, description="The person who read an agent's example and agreed its expected rows are right (D162)")
    request: str | None = Field(
        None, description="The request that wrote it (D173). Its covers name that request's acceptance lines, so "
                          "another request runs it as a model test but does not read it as evidence for its own lines")

    def independent(self) -> bool:
        """Evidence from someone other than the agent that built the model: a person wrote it, or read it (D162)."""
        return self.written_by == "person" or bool(self.read_by)

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "example name")


class ModelTests(_Model):
    generated: list[ModelTest] = Field(default_factory=lambda: ["key_unique", "key_not_null", "row_counts"])
    business: list[ModelRule] = Field(default_factory=list)
    examples: list[ModelExample] = Field(default_factory=list)


class AgentNote(_Model):
    """What the agent was asked and what it answered, kept on the spec for the reviewer."""

    skill: str | None = None
    prompt: str | None = None
    requirements: list[str] = Field(default_factory=list)
    rationale: list[str] = Field(default_factory=list)


class OutputColumn(_Model):
    """A column of the model's output table. PRISM fills these from the build when the model is saved."""

    name: str
    type: str
    description: str | None = None


def _line_sql(text: str, what: str, total: bool) -> str:
    """Check one piece of SQL of an end of day check line: a number for all rows (`total`), or a condition on one row."""
    import sqlglot
    from sqlglot import exp

    text = text.strip()
    try:
        found = sqlglot.parse(f"SELECT {text}", read="duckdb")
    except sqlglot.errors.SqlglotError as exc:
        raise ValueError(f"PRISM cannot read {what}. Check its SQL") from exc
    only = found[0] if len(found) == 1 else None
    if not isinstance(only, exp.Select) or len(only.expressions) != 1 or any(v for k, v in only.args.items() if k != "expressions"):
        raise ValueError(f"PRISM cannot read {what}. Write one expression, such as "
                         + ("SUM(amount)" if total else "status = 'open'"))
    node = only.expressions[0]
    sums = list(node.find_all(exp.AggFunc))
    alone = [c for c in node.find_all(exp.Column) if c.find_ancestor(exp.AggFunc, exp.Filter) is None]
    if node.find(exp.Query, exp.Window) or (alone or not sums if total else sums):
        raise ValueError(f"{what} must give one number for all rows, such as SUM(amount)" if total else
                         f"{what} must be a condition on one row, such as status = 'open'")
    return text


class CheckSplit(_Model):
    """One result for each value of a column, for example one for each currency."""

    input: str = Field(description="Column of the input")
    table: str = Field(description="Column of this model's table with the same values")

    @field_validator("input", "table")
    @classmethod
    def _column(cls, v: str) -> str:
        return _check_snake(v, "column")


class CheckLine(_Quiet):
    """Two numbers that must be the same: one of an input, one of this model's table (D209)."""

    name: str
    input: str = Field(description="alias of the input")
    input_value: str = Field(description="SQL that gives one number from the input, for example SUM(amount)")
    table_value: str = Field(description="SQL that gives the same number from this model's table")
    input_where: str | None = Field(None, description="Only these rows of the input, when the model leaves some out on "
                                                      "purpose")
    by: CheckSplit | None = Field(None, description="One result for each value of a column")
    tolerance: float = Field(0, ge=0, allow_inf_nan=False, description="A difference up to this amount is still the same")

    @classmethod
    def _quiet(cls) -> tuple[str, ...]:
        return "input_where", "by", "tolerance"

    @field_validator("name", "input")
    @classmethod
    def _names(cls, v: str) -> str:
        return _check_snake(v, "name of a line")

    @field_validator("input_value", "table_value")
    @classmethod
    def _value(cls, v: str, info: ValidationInfo) -> str:
        return _line_sql(v, info.field_name or "", True)

    @field_validator("input_where")
    @classmethod
    def _where(cls, v: str | None) -> str | None:
        return _line_sql(v, "input_where", False) if v and v.strip() else None


class ModelDayCheck(_Model):
    """What the end of day check compares for this model (D209)."""

    lines: list[CheckLine] = Field(default_factory=list)

    @field_validator("lines")
    @classmethod
    def _lines(cls, v: list[CheckLine]) -> list[CheckLine]:
        names = [ln.name for ln in v]
        twice = next((n for n in names if names.count(n) > 1), None)
        if twice:
            raise ValueError(f"two lines have the name {twice}")
        return v


class Versions(_Quiet):
    """How a table with `history: scd2` makes its versions (D214)."""

    starts: str = Field("run", description="When a version starts: run, the time of the run; or a date or time column of "
                                           "the model")
    not_for: list[str] = Field([], description="Columns whose change starts no new version. Their new value goes into the "
                                               "latest version")
    new_logic: Literal["correct", "new_version"] = Field(
        "correct", description="When the logic of the model changed. correct: the latest versions get the new values. "
                               "new_version: each row that differs gets a new version")

    @classmethod
    def _quiet(cls) -> tuple[str, ...]:
        return "starts", "not_for", "new_logic"

    @field_validator("not_for")
    @classmethod
    def _once(cls, v: list[str]) -> list[str]:
        return list(dict.fromkeys(v))


class Link(_Quiet):
    """The surrogate key of a row in another model, worked out from the columns of this one (D216)."""

    model: str = Field(description="The model to point to. It has a surrogate key")
    column: str = Field(description="Name of the new column, for example payment_card_sk")
    on: dict[str, str] = Field(description="Key column there: column of this model")
    as_of: str | None = Field(None, description="A date or time column of this model. <column>_version then names the version "
                                                "of that time. The other model keeps history")
    no_match: Literal["warn", "fail"] = Field("warn", description="What a row without a match does to the run")

    @classmethod
    def _quiet(cls) -> tuple[str, ...]:
        return "as_of", "no_match"

    @field_validator("column")
    @classmethod
    def _column(cls, v: str) -> str:
        return _check_snake(v, "link column")

    @field_validator("on")
    @classmethod
    def _on(cls, v: dict[str, str]) -> dict[str, str]:
        if not v or not all(v.values()):
            raise ValueError("choose a column of this model for each key column of the other model")
        return v


class CodeColumn(_Quiet):
    """A column with the standard value of a source code, from a code list of the domain (D218)."""

    column: str = Field(description="Name of the new column, for example transaction_kind")
    list: str = Field(description="The code list, for example transaction_type")
    system: str = Field(description="The source system whose codes the rows have")
    from_column: str = Field(description="The column of this model with the source code")
    gives: Literal["value", "meaning"] = Field("value", description="The standard value, or its meaning in words")

    @classmethod
    def _quiet(cls) -> tuple[str, ...]:
        return ("gives",)

    @field_validator("column")
    @classmethod
    def _column(cls, v: str) -> str:
        return _check_snake(v, "column name")

    @field_validator("list", "system", "from_column")
    @classmethod
    def _chosen(cls, v: str, info: ValidationInfo) -> str:
        if not v.strip():
            what = {"list": "a code list", "system": "a source system", "from_column": "the column with the source code"}
            raise ValueError(f"choose {what[info.field_name]}")
        return v


class ModelSpec(_Quiet):
    spec_version: int = 1
    domain: str
    model: str
    layer: Literal["base", "master", "mart"] = "base"
    master_type: Literal["gold", "transaction", "component"] | None = Field(
        None, description="Only for a master, and it decides about history (D214). gold: never; transaction: always; "
                          "component: a choice. Blank: not chosen yet, so no history")
    description: str | None = None
    owner: str = "domain owner"
    freshness_tier: Tier | None = Field(None, description="Latency; blank: not chosen yet (D183)")
    refresh: Refresh | None = Field(None, description="How often this table is refreshed; blank: the standard of its "
                                                      "latency (D183)")
    inputs: list[ModelInput] = Field(min_length=1)
    build: Build
    key: list[str] = Field(min_length=1)
    history: Literal["scd1", "scd2"] = Field("scd1", description="scd1: only the latest row of each key; scd2: the old "
                                                                 "versions stay in the table too (D214)")
    versions: Versions | None = Field(None, description="Only with history: scd2. How versions are made")
    surrogate_key: str | None = Field(None, description="Name of a column with one number for each row, made from the key "
                                                        "(D216)")
    surrogate_key_type: Literal["number", "text"] = Field("number", description="text: 64 characters, for a table with "
                                                                                "very many rows")
    links: list[Link] = Field([], description="Surrogate keys of rows in other models")
    codes: list[CodeColumn] = Field([], description="Columns with the standard value of a source code, from a code list")
    params: list[ModelParam] = Field(default_factory=list)
    load: Load | None = None
    table: TableOptions | None = None
    tests: ModelTests = Field(default_factory=ModelTests)
    day_check: ModelDayCheck | None = Field(None, description="Numbers the end of day check compares (D209)")
    columns: list[OutputColumn] = Field(default_factory=list, description="Target columns, filled from the build")
    agent: AgentNote | None = None

    @classmethod
    def _quiet(cls) -> tuple[str, ...]:
        return "master_type", "versions", "surrogate_key", "surrogate_key_type", "links", "codes"

    @field_validator("versions")
    @classmethod
    def _versions(cls, v: Versions | None) -> Versions | None:
        return None if v == Versions() else v

    @field_validator("domain", "model")
    @classmethod
    def _snake(cls, v: str) -> str:
        return _check_snake(v, "name")

    @field_validator("refresh")
    @classmethod
    def _refresh(cls, v: Refresh | None, info: ValidationInfo) -> Refresh | None:
        return checked_refresh(v, info.data)

    @field_validator("day_check")
    @classmethod
    def _day_check(cls, v: ModelDayCheck | None) -> ModelDayCheck | None:
        return v if v is not None and v.lines else None

    @field_validator("key")
    @classmethod
    def _key(cls, v: list[str]) -> list[str]:
        for k in v:
            _check_snake(k, "key column")
        if len(set(v)) != len(v):
            raise ValueError("key columns must be unique")
        return v

    @field_validator("surrogate_key")
    @classmethod
    def _surrogate_key(cls, v: str | None) -> str | None:
        return _check_snake(v, "surrogate key") if v else None

    @model_validator(mode="after")
    def _cross_checks(self) -> "ModelSpec":
        if why := _why_not_these_keys(self):
            raise ValueError(why)
        for link in self.links:  # a link to a version reads the versions; a new one there builds nothing here again
            if link.as_of and self.versions_for(link) is None:
                alias, n, taken = f"{link.model}_history", 2, {i.alias for i in self.inputs}
                while alias in taken:
                    alias, n = f"{link.model}_history_{n}", n + 1
                self.inputs.append(ModelInput(ref=link.model, alias=alias, kind="model", read="history", on_change="ignore"))
        aliases = [i.alias for i in self.inputs]
        if len(set(aliases)) != len(aliases):
            raise ValueError("input aliases must be unique")
        if any(i.kind == "model" and i.ref == self.model for i in self.inputs):
            raise ValueError("a model cannot read itself")
        if why := _why_not_live(self) or _why_not_this_history(self):
            raise ValueError(why)
        for ln in self.day_check.lines if self.day_check else []:
            if ln.input not in aliases:
                raise ValueError(f"day_check line {ln.name} names {ln.input}, which is not an input of this model")
        m = self.build.mapping if self.build.mode == "mapping" else None
        if m is not None:
            if m.primary not in aliases:
                raise ValueError(f"mapping.primary {m.primary!r} is not an input alias")
            seen = {m.primary}
            for j in m.joins:
                if j.input not in aliases:
                    raise ValueError(f"join input {j.input!r} is not an input alias")
                if j.input in seen:
                    raise ValueError(f"input {j.input!r} is joined twice")
                for k in j.on:
                    if k.left is None:
                        continue
                    left_alias = k.left.split(".", 1)[0]
                    if left_alias not in seen:
                        raise ValueError(f"join key {k.left!r} must name an input joined before {j.input!r}")
                seen.add(j.input)
            names = [c.name for c in m.columns]
            if len(set(names)) != len(names):
                raise ValueError("target column names must be unique")
            missing = [k for k in self.key if k not in names and k not in [c.column for c in self.codes]]
            if missing:
                raise ValueError(f"key columns {missing} are not target columns")
            if total := next((c.name for c in m.columns if c.total and c.name in self.key), None):
                raise ValueError(f"{total} is a total, so it cannot be a key column. The key is made of the columns that "
                                 "the rows are grouped by")
        for i in self.inputs:
            strange = [k for k in i.touches if k not in self.key] if isinstance(i.touches, dict) else []
            if strange:
                raise ValueError(f"input {i.alias}: touches names {', '.join(strange)}, which is not a key column of "
                                 f"this model ({', '.join(self.key)})")
        names = [r.name for r in self.tests.business]
        if len(set(names)) != len(names):
            raise ValueError("business rule names must be unique")
        params = [p.name for p in self.params]
        if len(set(params)) != len(params):
            raise ValueError("parameter names must be unique")
        if self.build.mode == "steps":
            known = list(aliases)
            for st in self.build.steps:
                if st.name in aliases:
                    raise ValueError(f"step {st.name!r} has the same name as an input alias")
                for ref in st.reads():
                    if ref not in known:
                        raise ValueError(f"step {st.name!r} reads {ref!r}, which is not an input or an earlier step")
                known.append(st.name)
        return self

    @property
    def table_name(self) -> str:
        return self.model

    def versions_for(self, link: Link) -> str | None:
        """The input with every version of the model of a link. One with a filter does not have them all."""
        return next((i.alias for i in self.inputs if i.kind == "model" and i.ref == link.model and i.read == "history"
                     and not (i.filter or "").strip()), None)

    @property
    def keeps_history(self) -> bool:
        return self.history == "scd2"


def _why_not_these_keys(spec: ModelSpec) -> str | None:
    """Why this model cannot have this surrogate key, these links (D216) or these columns of code lists (D218)."""
    if spec.surrogate_key_type != "number" and not spec.surrogate_key:
        return "Give the surrogate key a name, or leave surrogate_key_type out"
    names = [spec.surrogate_key] if spec.surrogate_key else []
    if spec.surrogate_key and spec.keeps_history:
        names.append(f"{spec.surrogate_key}_version")
    for link in spec.links:
        if link.model == spec.model:
            return f"The link {link.column} points to this model itself. Choose another model"
        names += [link.column, *([f"{link.column}_version"] if link.as_of else [])]
    for n in names:
        if n in spec.key:
            return f"{n} is a key column. PRISM adds this column, so give it another name"
        if n in MODEL_COLUMNS:
            return f"PRISM adds {n} to every model table. Give the surrogate key or the link another name"
        if names.count(n) > 1:
            return f"The surrogate key and the links would add two columns with the name {n}. Give each one its own name"
    for use in spec.codes:  # one of these can be a key column
        names.append(use.column)
        if use.column in MODEL_COLUMNS:
            return f"PRISM adds {use.column} to every model table. Give the column from the code list another name"
        if names.count(use.column) > 1:
            return f"PRISM would add two columns with the name {use.column}. Give each one its own name"
    return None


def _why_not_this_history(spec: ModelSpec) -> str | None:
    """Why this table cannot keep, or leave out, its old versions (D214)."""
    if spec.master_type and spec.layer != "master":
        return f"Only a master has a type, and this is a {spec.layer} table. Leave the type out"
    if not spec.keeps_history:
        if spec.master_type == "transaction":
            return "A transaction master always keeps history. Turn on Keep history, or choose another type"
        return "versions is set, but this table keeps no history. Turn on Keep history, or leave versions out" if spec.versions else None
    if spec.layer == "mart":
        return "A mart keeps no history. Keep it in the master or the base table that the mart reads"
    if spec.master_type == "gold":
        return "A gold master keeps only the latest row of each key. Turn off Keep history, or choose another type"
    if spec.layer == "master" and spec.master_type is None:
        return "Choose the type of this master first: gold, transaction or component. Only the last two can keep history"
    if spec.load is None or spec.load.pattern != "merge":
        return "A table that keeps history needs a load with pattern: merge, so that a run finds the version it replaces"
    if spec.load.change_detection != "record_hash":
        return "A table that keeps history needs change_detection: record_hash. Else each run would start a version of every row"
    if spec.versions and (key := [c for c in spec.versions.not_for if c in spec.key]):
        return f"{', '.join(key)} is a key column. Another key is another row, so it cannot be left out of the versions"
    return None


def reads_live(spec: ModelSpec) -> bool:
    return any(i.read == "live" for i in spec.inputs)


def _why_not_live(spec: ModelSpec) -> str | None:
    """Why this model cannot be a live mart as it is written (D211)."""
    load = spec.load
    if not reads_live(spec):
        return ("Only a mart that reads an input live can run after each load. Read an input live, or turn this off"
                if load is not None and load.run_after_load else None)
    if spec.layer != "mart":
        return f"only a mart can read an input live, and this is a {spec.layer} table. Read the saved table, or make a mart"
    if spec.build.mode == "steps":
        return "a mart that reads an input live cannot be built in steps. Write it as one SQL, or put the steps in the model"
    if load is None or load.pattern == "full":
        return None
    if load.pattern == "append":
        return "a mart that reads an input live builds all its rows in each run, and pattern: append adds rows. Choose merge"
    if load.rebuild == "changed":
        return "a mart that reads an input live builds all its rows in each run. Set rebuild to all"
    if not load.delete_missing:
        return "a mart that reads an input live removes the rows that its SQL no longer gives. Turn on delete_missing"
    return None


def group_by(m: Mapping) -> list[str] | None:
    """The expressions that say what one row of a mapping with totals is (D223); None for a mapping with no total. A
    fixed value needs no place in it, and the same expression is there once."""
    if not any(c.total for c in m.columns):
        return None
    return list(dict.fromkeys(c.expr.strip() for c in m.columns if not c.total and not FIXED_VALUE.match(c.expr)))


def mapping_problem(m: Mapping) -> str | None:
    """Why this mapping cannot build, in words for the page, where the engine would only give its own error: a column
    that holds a total such as SUM() and is not marked as one (D223). A running total (OVER) and a total inside a
    query in brackets are plain values. A mapping of such columns and fixed values only is one row of totals, as it
    always was."""
    if any(c.total for c in m.columns):
        plain = [c for c in m.columns if not c.total]
    else:
        plain = list(m.columns)
    holds = [c for c in plain if _holds_total(c.expr)]
    if not holds or (len(plain) == len(m.columns) and all(c in holds or FIXED_VALUE.match(c.expr) for c in plain)):
        return None
    return (f"The column {holds[0].name} holds a total of many rows, such as SUM() or COUNT(). Under Total, choose "
            f"\"Own formula with totals\" for it. Or choose Sum, Count or another total there, and leave only "
            f"the column in the expression.")


def _holds_total(expr: str) -> bool:
    if not _CALL.search(expr):
        return False
    try:
        import sqlglot
        from sqlglot import exp

        tree = sqlglot.parse_one(f"SELECT {expr}", read="duckdb")
    except Exception:  # noqa: BLE001 - an expression that does not parse is for the engine to explain
        return False
    return any(a.find_ancestor(exp.Window) is None and a.find_ancestor(exp.Select) is tree for a in tree.find_all(exp.AggFunc))


def compile_mapping(m: Mapping) -> str:
    """Turn a mapping into one plain SELECT (standard SQL, so the Spark engine can run it later)."""
    cols = ",\n  ".join(f"{TOTAL_SQL[c.total].format(c.expr) if c.total else c.expr} AS {c.name}" for c in m.columns)
    sql = f"SELECT\n  {cols}\nFROM {m.primary}"
    for j in m.joins:
        sql += f"\n{'LEFT JOIN' if j.how == 'left' else 'JOIN'} {j.input} ON {j.condition()}"
    if m.filters:
        sql += "\nWHERE " + "\n  AND ".join(f"({f})" for f in m.filters)
    if groups := group_by(m):
        sql += "\nGROUP BY\n  " + ",\n  ".join(groups)
    return sql


def format_sql(sql: str) -> str:
    """Readable SQL: one clause per line, one column per line. Unparseable SQL comes back unchanged."""
    try:
        import sqlglot

        pretty = sqlglot.transpile(sql, read="duckdb", write="duckdb", pretty=True)
    except Exception:  # noqa: BLE001 - formatting is cosmetic; the engine reports real errors
        return sql
    return pretty[0] if len(pretty) == 1 else sql


def model_sql(spec: ModelSpec) -> str:
    if spec.build.mode == "mapping":
        assert spec.build.mapping is not None
        return compile_mapping(spec.build.mapping)
    return (spec.build.sql or "").strip().rstrip(";").strip()
