"""Pydantic models for model specs: base and master tables built from one or more catalog objects (D50).

A source object spec ends at the datalake. A model spec names its inputs (objects or other models, each with
an alias that is its table name in SQL) and how to build the output: a mapping (joins, filters, target
columns) that compiles to SQL, or one SQL SELECT written by a person or drafted by the agent.
"""

from __future__ import annotations

import re
from typing import Literal

from pydantic import Field, field_validator, model_validator

from prism.core.spec import _check_snake, _Model

ModelTest = Literal["key_unique", "key_not_null", "row_counts"]
QUALIFIED = re.compile(r"^([a-z][a-z0-9_]*)\.([a-z][a-z0-9_]*)$")


class ModelInput(_Model):
    ref: str = Field(description="Object or model name in this domain")
    alias: str = Field(description="Table name of this input in the model's SQL")
    kind: Literal["object", "model"] = "object"

    @field_validator("ref", "alias")
    @classmethod
    def _snake(cls, v: str) -> str:
        return _check_snake(v, "input name")


class JoinKey(_Model):
    left: str = Field(description="alias.column of an input already in the query")
    right: str = Field(description="column of the joined input")

    @field_validator("left")
    @classmethod
    def _left(cls, v: str) -> str:
        if not QUALIFIED.match(v):
            raise ValueError(f"join key {v!r} must be written alias.column")
        return v

    @field_validator("right")
    @classmethod
    def _right(cls, v: str) -> str:
        return _check_snake(v, "join column")


class Join(_Model):
    input: str = Field(description="alias of the joined input")
    how: Literal["left", "inner"] = "left"
    on: list[JoinKey] = Field(min_length=1)


class TargetColumn(_Model):
    name: str
    expr: str = Field(description="SQL expression over the inputs, for example s.gross_currency")
    description: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "column name")


class Mapping(_Model):
    primary: str
    joins: list[Join] = Field(default_factory=list)
    filters: list[str] = Field(default_factory=list)
    columns: list[TargetColumn] = Field(min_length=1)


class Build(_Model):
    mode: Literal["mapping", "sql"]
    mapping: Mapping | None = None
    sql: str | None = None

    @model_validator(mode="after")
    def _one(self) -> "Build":
        if self.mode == "mapping" and self.mapping is None:
            raise ValueError("build.mapping is required when mode is mapping")
        if self.mode == "sql" and not (self.sql or "").strip():
            raise ValueError("build.sql is required when mode is sql")
        return self


class ModelRule(_Model):
    name: str
    rule: str = Field(description="SQL boolean expression every output row must meet")
    description: str | None = None
    status: Literal["active", "to_confirm"] = "to_confirm"

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "rule name")


class ModelTests(_Model):
    generated: list[ModelTest] = Field(default_factory=lambda: ["key_unique", "key_not_null", "row_counts"])
    business: list[ModelRule] = Field(default_factory=list)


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


class ModelSpec(_Model):
    spec_version: int = 1
    domain: str
    model: str
    layer: Literal["base", "master"] = "base"
    description: str | None = None
    owner: str = "domain owner"
    inputs: list[ModelInput] = Field(min_length=1)
    build: Build
    key: list[str] = Field(min_length=1)
    history: Literal["scd1"] = "scd1"
    tests: ModelTests = Field(default_factory=ModelTests)
    columns: list[OutputColumn] = Field(default_factory=list, description="Target columns, filled from the build")
    agent: AgentNote | None = None

    @field_validator("domain", "model")
    @classmethod
    def _snake(cls, v: str) -> str:
        return _check_snake(v, "name")

    @field_validator("key")
    @classmethod
    def _key(cls, v: list[str]) -> list[str]:
        for k in v:
            _check_snake(k, "key column")
        if len(set(v)) != len(v):
            raise ValueError("key columns must be unique")
        return v

    @model_validator(mode="after")
    def _cross_checks(self) -> "ModelSpec":
        aliases = [i.alias for i in self.inputs]
        if len(set(aliases)) != len(aliases):
            raise ValueError("input aliases must be unique")
        if any(i.kind == "model" and i.ref == self.model for i in self.inputs):
            raise ValueError("a model cannot read itself")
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
                    left_alias = k.left.split(".", 1)[0]
                    if left_alias not in seen:
                        raise ValueError(f"join key {k.left!r} must name an input joined before {j.input!r}")
                seen.add(j.input)
            names = [c.name for c in m.columns]
            if len(set(names)) != len(names):
                raise ValueError("target column names must be unique")
            missing = [k for k in self.key if k not in names]
            if missing:
                raise ValueError(f"key columns {missing} are not target columns")
        names = [r.name for r in self.tests.business]
        if len(set(names)) != len(names):
            raise ValueError("business rule names must be unique")
        return self

    @property
    def table_name(self) -> str:
        return self.model


def compile_mapping(m: Mapping) -> str:
    """Turn a mapping into one plain SELECT (standard SQL, so the Spark engine can run it later)."""
    cols = ",\n  ".join(f"{c.expr} AS {c.name}" for c in m.columns)
    sql = f"SELECT\n  {cols}\nFROM {m.primary}"
    for j in m.joins:
        cond = " AND ".join(f"{k.left} = {j.input}.{k.right}" for k in j.on)
        sql += f"\n{'LEFT JOIN' if j.how == 'left' else 'JOIN'} {j.input} ON {cond}"
    if m.filters:
        sql += "\nWHERE " + "\n  AND ".join(f"({f})" for f in m.filters)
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
