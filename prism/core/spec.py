"""Pydantic models for PRISM specs: one object spec per source object, one domain spec per domain."""

from __future__ import annotations

import re
from typing import Annotated, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

SNAKE_CASE = re.compile(r"^[a-z][a-z0-9_]*$")
DECIMAL_TYPE = re.compile(r"^decimal\((\d+),\s*(\d+)\)$")
SIMPLE_TYPES = {"string", "int", "bigint", "boolean", "date", "timestamp"}

GeneratedTest = Literal[
    "key_unique", "key_not_null", "required_not_null", "types_parse", "patterns", "row_counts"
]


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid")


def _check_snake(value: str, what: str) -> str:
    if not SNAKE_CASE.match(value):
        raise ValueError(f"{what} must be snake_case (lowercase letters, digits, underscores): {value!r}")
    return value


def parse_type(type_name: str) -> tuple[str, int | None, int | None]:
    """Return (kind, precision, scale) for a spec type, or raise ValueError."""
    name = type_name.strip().lower()
    if name in SIMPLE_TYPES:
        return name, None, None
    m = DECIMAL_TYPE.match(name)
    if m:
        precision, scale = int(m.group(1)), int(m.group(2))
        if not 1 <= precision <= 38 or scale > precision:
            raise ValueError(f"decimal precision must be 1..38 and scale <= precision: {type_name!r}")
        return "decimal", precision, scale
    raise ValueError(
        f"unknown type {type_name!r}; use one of {sorted(SIMPLE_TYPES)} or decimal(p,s)"
    )


class Column(_Model):
    name: str
    source: str = Field(description="Exact header text in the delivered file")
    type: str
    required: bool = False
    pattern: str | None = None
    time_zone_from: str | None = Field(
        default=None, description="For timestamps: the column that holds the source time zone"
    )
    description: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "column name")

    @field_validator("type")
    @classmethod
    def _type(cls, v: str) -> str:
        parse_type(v)
        return v

    @field_validator("pattern")
    @classmethod
    def _pattern(cls, v: str | None) -> str | None:
        if v is not None:
            try:
                re.compile(v)
            except re.error as exc:
                raise ValueError(f"pattern is not a valid regular expression: {exc}") from exc
        return v


Connector = Literal["file_csv", "jdbc", "cdc"]
ENV_VAR = re.compile(r"^[A-Z][A-Z0-9_]*$")


class _SourceBase(_Model):
    """Fields are declared per connector so the canonical YAML keeps system, connector, ..., description."""

    @field_validator("system", check_fields=False)
    @classmethod
    def _system(cls, v: str) -> str:
        return _check_snake(v, "source system")


class FileSource(_SourceBase):
    """A file delivered to landing, matched by a glob pattern (today's connector)."""

    system: str
    connector: Literal["file_csv"] = "file_csv"
    location: str
    file_pattern: str
    description: str | None = None


class JdbcSource(_SourceBase):
    """A table read from a database. The connection lives on the source system as connection_ref (D41)."""

    system: str
    connector: Literal["jdbc"] = "jdbc"
    source_schema: str
    source_table: str
    extract: Literal["full", "incremental"] = "full"
    watermark_column: str | None = Field(default=None, description="Column that orders incremental extracts")
    description: str | None = None

    @model_validator(mode="after")
    def _watermark(self) -> "JdbcSource":
        if self.extract == "incremental" and not self.watermark_column:
            raise ValueError("an incremental jdbc extract needs a watermark_column")
        return self


class CdcOpValues(_Model):
    insert: str = "I"
    update: str = "U"
    delete: str = "D"


class CdcSource(_SourceBase):
    """Change files from a CDC tool: one row per insert, update or delete, mapped onto op_type (D41)."""

    system: str
    connector: Literal["cdc"] = "cdc"
    location: str
    file_pattern: str
    op_column: str = Field(description="Column holding the operation code")
    op_values: CdcOpValues = Field(default_factory=CdcOpValues)
    sequence_column: str = Field(description="Column that orders changes to the same key")
    description: str | None = None


Source = Annotated[Union[FileSource, JdbcSource, CdcSource], Field(discriminator="connector")]


class BaseLayer(_Model):
    history: Literal["scd1", "scd2"] = "scd1"
    dedupe: Literal["exact_duplicates", "none"] = "exact_duplicates"
    description: str | None = None


class BusinessTest(_Model):
    name: str
    rule: str
    description: str | None = None
    status: Literal["active", "to_confirm"] = "active"

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "test name")


class Tests(_Model):
    generated: list[GeneratedTest] = Field(default_factory=list)
    business: list[BusinessTest] = Field(default_factory=list)


class ObjectSpec(_Model):
    spec_version: int = 1
    domain: str
    object: str
    description: str | None = None
    owner: str
    source: Source
    group: str | None = Field(default=None, description="Grouping inside the source system, for example a schema")
    tags: list[str] = Field(default_factory=list)
    freshness_tier: Literal["end_of_day", "intraday", "near_real_time"] = "end_of_day"
    load_mode: Literal["incremental_file", "full_file"] = "incremental_file"
    columns: list[Column] = Field(min_length=1)
    key: list[str] = Field(min_length=1)
    key_description: str | None = None
    base: BaseLayer = Field(default_factory=BaseLayer)
    schema_change: Literal["stop_and_flag", "allow_new_columns"] = "stop_and_flag"
    tests: Tests = Field(default_factory=Tests)

    @field_validator("domain", "object")
    @classmethod
    def _snake(cls, v: str) -> str:
        return _check_snake(v, "domain and object")

    @model_validator(mode="after")
    def _cross_checks(self) -> "ObjectSpec":
        names = [c.name for c in self.columns]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"duplicate column names: {dupes}")
        sources = [c.source for c in self.columns]
        dup_src = sorted({s for s in sources if sources.count(s) > 1})
        if dup_src:
            raise ValueError(f"duplicate source headers: {dup_src}")
        for c in self.columns:
            if c.time_zone_from is not None:
                if parse_type(c.type)[0] != "timestamp":
                    raise ValueError(f"time_zone_from is only allowed on timestamp columns: {c.name}")
                if c.time_zone_from not in names:
                    raise ValueError(f"time_zone_from names an unknown column: {c.time_zone_from}")
        missing = [k for k in self.key if k not in names]
        if missing:
            raise ValueError(f"key columns not in columns: {missing}")
        if len(set(self.key)) != len(self.key):
            raise ValueError("key lists a column more than once")
        if not any(self.column(k).required for k in self.key):
            raise ValueError("at least one key column must be required")
        for field in ("watermark_column", "op_column", "sequence_column"):
            ref = getattr(self.source, field, None)
            if ref is not None and ref not in names:
                raise ValueError(f"source.{field} names an unknown column: {ref}")
        from prism.core.rules import NAMED_TESTS, RuleError, compile_rule

        for i, test in enumerate(self.tests.business):
            if test.name in NAMED_TESTS:
                continue
            try:
                compile_rule(test.rule, set(names))
            except RuleError as exc:
                raise ValueError(f"business test {test.name} (tests.business.{i}.rule): {exc}. Write it as a "
                                 "condition every row must meet, for example net_amount = gross_amount - fees") from exc
        return self

    def column(self, name: str) -> Column:
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError(name)

    @property
    def table_name(self) -> str:
        """Table name without layer, for example fin_adyen_settlement_detail."""
        prefix = DOMAIN_PREFIXES.get(self.domain, self.domain)
        obj = self.object
        if obj.startswith(self.source.system + "_"):
            obj = obj[len(self.source.system) + 1 :]
        return f"{prefix}_{self.source.system}_{obj}"


DOMAIN_PREFIXES = {"finance_accounting": "fin"}


class SourceSystem(_Model):
    name: str
    connector: Connector
    landing_location: str | None = Field(default=None, description="Where files arrive (file_csv and cdc)")
    connection_ref: str | None = Field(
        default=None, description="jdbc: name of the env var or secret holding the connection, never a URL"
    )
    owner: str | None = None
    description: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "source system name")

    @model_validator(mode="after")
    def _by_connector(self) -> "SourceSystem":
        if self.connector in ("file_csv", "cdc") and not self.landing_location:
            raise ValueError(f"source system {self.name}: a {self.connector} system needs a landing_location")
        if self.connector == "jdbc":
            if not self.connection_ref:
                raise ValueError(f"source system {self.name}: a jdbc system needs a connection_ref")
            if not ENV_VAR.match(self.connection_ref):
                raise ValueError(f"source system {self.name}: connection_ref must be an env var or secret name "
                                 "(UPPER_SNAKE_CASE), never a connection URL")
        return self


class DomainSpec(_Model):
    spec_version: int = 1
    domain: str
    owner: str
    description: str | None = None
    steward: str | None = Field(default=None, description="Data steward: answers questions about meaning and quality")
    classification: Literal["public", "internal", "confidential", "restricted"] | None = None
    tags: list[str] = Field(default_factory=list)
    source_systems: list[SourceSystem] = Field(default_factory=list)

    @field_validator("domain")
    @classmethod
    def _domain(cls, v: str) -> str:
        return _check_snake(v, "domain")

    @model_validator(mode="after")
    def _unique_systems(self) -> "DomainSpec":
        names = [s.name for s in self.source_systems]
        if len(set(names)) != len(names):
            raise ValueError("source system names must be unique")
        return self
