"""Pydantic models for PRISM specs: one object spec per source object, one domain spec per domain."""

from __future__ import annotations

import re
from datetime import date
from typing import Annotated, Any, Literal, Union

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, field_validator, model_validator

from prism.core.freshness import Tier, check_every, interval
from prism.core.repo_link import DomainRepository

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
    source: str = Field(description="Exact header text in the delivered file; for a JSON object, the path of the "
                                    "value in a record, such as $.site.code")
    type: str
    required: bool = False
    pattern: str | None = None
    time_zone_from: str | None = Field(
        default=None, description="For timestamps: the column that holds the source time zone"
    )
    description: str | None = None
    classification: str | None = Field(
        default=None, description="Sensitivity label from the organisation's scheme; decides what the AI sees (D154)"
    )
    pick: Literal["winner", "first", "all", "count", "json"] | None = Field(
        default=None, description="file_json: which value to take when the path holds a list (D178). Left out: the "
                                  "winner of a list of values, else the whole list as JSON text")
    staging_only: bool = Field(
        default=False, description="Load this column to staging, and leave it out of the datalake and base (D182)")

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "column name")

    @field_validator("classification")
    @classmethod
    def _classification(cls, v: str | None) -> str | None:
        if v is not None and not SNAKE_CASE.match(v):
            raise ValueError(f"sensitivity label must be lowercase letters, digits and underscores: {v!r}")
        return v or None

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


Connector = Literal["file_csv", "file_json", "jdbc", "cdc", "kafka", "salesforce", "rest_api"]
CdcTool = Literal["qlik", "aws_dms"]
SalesforceApi = Literal["bulk_api", "rest_api", "appflow", "pubsub_api"]
LANDING_CONNECTORS = ("file_csv", "file_json", "cdc")  # systems whose data arrives as files in landing
CONNECTION_CONNECTORS = ("jdbc", "kafka", "salesforce", "rest_api")  # systems reached through a named connection secret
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


class JsonValues(_Model):
    """How a customer master (MDM) export marks its values: every attribute is a list, and one item is the winner."""

    winner_flag: str = Field(description="The field that is true on the winning value, for example ov")
    value_field: str = Field(default="value", description="The field that holds the value itself")


class JsonMatch(_Model):
    path: str = Field(description="Path of a value in the record, such as $.type")
    equals: str | list[str] = Field(description="The value, or any one of these values")

    @field_validator("path")
    @classmethod
    def _path(cls, v: str) -> str:
        return _check_json_path(v)

    @property
    def wanted(self) -> set[str]:
        return {self.equals} if isinstance(self.equals, str) else set(self.equals)


def _check_json_path(value: str) -> str:
    from prism.core.json_path import parse_path

    parse_path(value)
    return value


class JsonFileSource(_SourceBase):
    """JSON files delivered to landing, of any size: split part by part, then opened into tables (D178)."""

    system: str
    connector: Literal["file_json"] = "file_json"
    location: str
    file_pattern: str
    records_path: str = Field(default="$", description="Where the list of records is. $ when the file is itself a "
                                                       "list, or has one record per line")
    values: JsonValues | None = Field(default=None, description="Set when every attribute is a list of values with "
                                                                "a winner. Left out for plain JSON")
    keep: JsonMatch | None = Field(default=None, description="Load only these records, for example one entity type")
    deleted_when: JsonMatch | None = Field(default=None, description="Records that mean the row was deleted")
    updated_column: str | None = Field(
        default=None, description="Column with the time the record last changed. It is left out of the record hash, "
                                  "so a record touched without a real change adds no new version")
    description: str | None = None

    @field_validator("records_path")
    @classmethod
    def _records_path(cls, v: str) -> str:
        return _check_json_path(v)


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
    before_image: str | None = Field(default=None, description="Before-image rows (Qlik B / BEFOREIMAGE) are skipped")


class CdcSource(_SourceBase):
    """Change files from a CDC tool: one row per insert, update or delete, mapped onto op_type (D41)."""

    system: str
    connector: Literal["cdc"] = "cdc"
    location: str
    file_pattern: str
    op_column: str = Field(description="Column holding the operation code")
    op_values: CdcOpValues = Field(default_factory=CdcOpValues)
    sequence_column: str = Field(description="Column that orders changes to the same key")
    timestamp_column: str | None = Field(default=None, description="Column with the source change time (UTC)")
    header_prefix: str | None = Field(
        default=None, description="Prefix of the CDC tool's header columns (Qlik: header__); they are left out of "
                                  "the record hash, so an update that changes no business value adds no version")
    file_format: Literal["csv", "parquet"] | None = Field(
        default=None, description="Format of the change files (D98). Left out: csv. A file ending in .parquet is "
                                  "always read as Parquet")
    csv_header: bool | None = Field(
        default=None, description="False: the CSV files have no header row (AWS DMS writes none unless "
                                  "AddColumnName is set), so columns are read by position in the spec's column "
                                  "order. Left out: the first row is the header")
    full_load_pattern: str | None = Field(
        default=None, description="Glob of the full-load files (AWS DMS: LOAD*). Their rows may lack the "
                                  "operation column and then load as inserts, and they run before the change "
                                  "files that landed with them")
    description: str | None = None

    @field_validator("full_load_pattern")
    @classmethod
    def _full_load_pattern(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v and ("/" in v or "\\" in v):
            raise ValueError("full_load_pattern matches file names only, without folders")
        return v

    @property
    def reads_parquet(self) -> bool:
        return self.file_format == "parquet"

    @property
    def has_header(self) -> bool:
        return self.csv_header is not False and not self.reads_parquet

    def is_full_load(self, file_name: str) -> bool:
        import fnmatch

        return bool(self.full_load_pattern) and fnmatch.fnmatch(file_name, self.full_load_pattern)


class KafkaSource(_SourceBase):
    """Messages read from a Kafka topic, one message per row (D53). The brokers live on the system's connection_ref."""

    system: str
    connector: Literal["kafka"] = "kafka"
    topic: str
    value_format: Literal["json", "avro", "csv"] = "json"
    start_from: Literal["earliest", "latest"] = "earliest"
    description: str | None = None


AppFlowOperator = Literal["equal_to", "not_equal_to", "greater_than", "greater_than_or_equal_to", "less_than",
                          "less_than_or_equal_to", "between", "contains"]
APPFLOW_SCHEDULE = re.compile(r"^(rate\(\s*([1-9][0-9]*)\s*(minutes?|hours?|days?)\s*\)|cron\(.+\))$")
# AppFlow allows 256 characters; 200 leaves room for the environment prefix and -initial or -keys.
APPFLOW_FLOW_NAME = re.compile(r"^[A-Za-z0-9][\w!@#.-]{0,199}$")
S3_PREFIX = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.=/-]{0,511}$")


class AppFlowFilter(_Model):
    """A filter the flow applies at the source (D112): Salesforce returns only the rows that pass."""

    column: str = Field(description="The spec column to filter on (its source field is what the flow filters)")
    operator: AppFlowOperator
    value: str = Field(description="The value; a date or timestamp in ISO form for date and timestamp columns. "
                                   "between: the lower bound (exclusive)")
    value_to: str | None = Field(default=None, description="between: the upper bound (exclusive)")

    @model_validator(mode="after")
    def _between(self) -> "AppFlowFilter":
        if (self.operator == "between") != (self.value_to is not None):
            raise ValueError("value_to is needed with between, and only with between")
        return self


class AppFlowOptions(_Model):
    """How an Amazon AppFlow flow copies a Salesforce object to landing (D112).

    `generated`: PRISM writes the flow (AWS::AppFlow::Flow) into the object's stack from this block and the spec's
    columns. `existing`: a flow someone else owns writes to `landing_prefix`; PRISM loads what it writes."""

    flow: Literal["generated", "existing"] = "generated"
    trigger: Literal["scheduled", "on_demand"] = Field(
        default="scheduled", description="scheduled: AppFlow runs the flow on `schedule` (incremental extracts need "
                                         "it); on_demand: an orchestrator starts it (Control-M through lumen-launch)")
    schedule: str | None = Field(
        default=None, description="scheduled: AppFlow's schedule expression, for example rate(1hours) or "
                                  "cron(0 2 * * ? *); once a minute at most for Salesforce")
    schedule_offset_minutes: int = Field(
        default=0, ge=0, le=599, description="scheduled incremental: each run reads changes up to this many minutes "
                                             "before the run, for records Salesforce timestamps late (under 10 hours)")
    data_transfer_api: Literal["bulkv2", "rest"] = Field(
        default="bulkv2", description="The Salesforce API the flow uses. Pinned, never automatic: AppFlow's automatic "
                                      "choice switches API by record count, and the two format dates and nulls "
                                      "differently, so the files would change shape between runs")
    file_type: Literal["csv", "parquet"] = Field(
        default="csv", description="What the flow writes to landing; parquet keeps the source data types")
    initial_load: Literal["full_flow", "last_30_days"] = Field(
        default="full_flow", description="incremental: full_flow adds an on-demand flow that reads the whole object "
                                         "(from initial_from) once; last_30_days leaves the first scheduled run to "
                                         "read the 30 days AppFlow reads by default")
    initial_from: str | None = Field(default=None, description="full_flow: read records changed on or after this date "
                                                               "(YYYY-MM-DD); left out, the whole object")
    filters: list[AppFlowFilter] = Field(default_factory=list)
    landing_prefix: str | None = Field(
        default=None, description="Where in the landing bucket the flow writes (no bucket, no leading /). Left out "
                                  "for a generated flow: appflow/<domain>/<system>/<object>. Required for an "
                                  "existing flow")
    deactivate_after_failures: int | None = Field(
        default=None, ge=1, le=100, description="scheduled: AppFlow turns the flow off after this many failed runs "
                                                "in a row. Left out: AppFlow's default")
    description: str | None = None

    @field_validator("schedule")
    @classmethod
    def _schedule(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v is None:
            return None
        m = APPFLOW_SCHEDULE.match(v)
        if not m:
            raise ValueError("schedule must be rate(<n>minutes|hours|days) or cron(...), for example rate(1hours)")
        if m.group(2):  # AppFlow writes rate expressions without a space and with a plural unit: rate(5minutes)
            n, unit = m.group(2), m.group(3).rstrip("s") + "s"
            return f"rate({n}{unit})"
        return v

    @field_validator("landing_prefix")
    @classmethod
    def _prefix(cls, v: str | None) -> str | None:
        v = (v or "").strip().strip("/") or None
        if v and (v.startswith("s3:") or not S3_PREFIX.match(v) or ".." in v.split("/")):
            raise ValueError("landing_prefix is a path inside the landing bucket, such as appflow/crm/account "
                             "(letters, digits, - _ . = /; no bucket, no s3://)")
        return v

    @field_validator("initial_from")
    @classmethod
    def _initial_from(cls, v: str | None) -> str | None:
        v = (v or "").strip() or None
        if v and not re.fullmatch(r"\d{4}-\d{2}-\d{2}", v):
            raise ValueError("initial_from is a date, YYYY-MM-DD")
        return v


class SalesforceSource(_SourceBase):
    """A Salesforce object read through the Bulk API, the REST API (D120), an AppFlow flow or the Pub/Sub API (D53)."""

    system: str
    connector: Literal["salesforce"] = "salesforce"
    api: SalesforceApi = "bulk_api"
    sobject: str = Field(description="Salesforce object API name, for example Account or Opportunity")
    connection: str | None = Field(
        default=None, description="Which of the system's named Salesforce connections to use (D124); blank: the default")
    extract: Literal["full", "incremental"] = "full"
    watermark_column: str | None = Field(default=None, description="Column that orders incremental extracts")
    flow_name: str | None = Field(
        default=None, description="appflow: the flow's name. A generated flow left out is named "
                                  "<environment>-prism-<domain>-<system>-<object>; an existing flow needs it")
    channel: str | None = Field(default=None, description="pubsub_api: the event channel, e.g. /data/AccountChangeEvent")
    deletes: Literal["query_all", "key_compare", "none"] | None = Field(
        default=None,
        description="bulk_api, rest_api and appflow: how deleted records are found (D107, D112, D120): query_all (deleted rows with "
                    "IsDeleted, while they are in the Recycle Bin), key_compare (an Id-only extract compared with "
                    "current keys) or none")
    appflow: AppFlowOptions | None = Field(default=None, description="appflow: how the flow runs (D112)")
    description: str | None = None

    @property
    def appflow_options(self) -> AppFlowOptions:
        return self.appflow or AppFlowOptions()

    @model_validator(mode="after")
    def _by_api(self) -> "SalesforceSource":
        if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]*", self.sobject):
            raise ValueError("sobject must be a Salesforce API name such as Account or Invoice__c")
        if self.connection == "default":
            self.connection = None
        if self.connection is not None and not re.fullmatch(r"[a-z][a-z0-9_]*", self.connection):
            raise ValueError("connection must be the snake_case name of one of the system's connections")
        if self.api == "pubsub_api" and not self.channel:
            raise ValueError("a pubsub_api source needs a channel, for example /data/AccountChangeEvent")
        if self.extract == "incremental" and not self.watermark_column:
            raise ValueError("an incremental salesforce extract needs a watermark_column")
        if self.deletes is not None and self.api == "pubsub_api":
            raise ValueError("deletes applies to bulk_api, rest_api and appflow objects; Pub/Sub change events carry "
                             "deletes")
        if self.appflow is not None and self.api != "appflow":
            raise ValueError("appflow settings apply to appflow objects only")
        if self.flow_name is not None and not APPFLOW_FLOW_NAME.match(self.flow_name):
            raise ValueError("flow_name: up to 200 letters, digits and _ ! @ # . -, starting with a letter or digit")
        if self.api == "appflow":
            af = self.appflow_options
            if af.flow == "existing":
                if not self.flow_name:
                    raise ValueError("an existing AppFlow flow needs its flow_name")
                if not af.landing_prefix:
                    raise ValueError("an existing AppFlow flow needs appflow.landing_prefix, where it writes")
            else:
                if af.trigger == "scheduled" and not af.schedule:
                    raise ValueError("a scheduled AppFlow flow needs appflow.schedule, for example rate(1hours)")
                if self.extract == "incremental" and af.trigger != "scheduled":
                    raise ValueError("AppFlow reads incrementally only on a schedule: use trigger scheduled, or a "
                                     "full extract for an on-demand flow")
                if af.trigger == "on_demand" and af.schedule:
                    raise ValueError("an on-demand flow has no schedule: a scheduler such as Control-M starts it")
        return self


# REST API (D176, D177) ------------------------------------------------------------------------------------------

# Names of headers and parameters that carry a key or a token. They belong in the connection, never in a spec.
_SECRET_WORDS = {"authorization", "authorisation", "auth", "cookie", "password", "passwd", "pwd", "passphrase", "secret",
                 "token", "jwt", "bearer", "signature", "sig", "credential", "credentials", "session", "sid"}
_SECRET_ENDINGS = re.compile(r"(api|app|access|auth|client|consumer|secret|subscription|functions?|licen[cs]e|account|"
                             r"private|shared|service|user)key$|secret$|token$|password$|^session(id|key)$")
# Words that make a key or a token something else: a page token is a place in a list, a sort key is a column.
_NOT_SECRET = {"page", "next", "previous", "prev", "continuation", "cursor", "sync", "sort", "order", "group",
               "partition", "primary", "foreign", "last", "start", "row"}


def looks_secret(name: str) -> bool:
    """Whether a header or parameter name says it carries a key, a token or a password: X-App-Key, authToken, sig."""
    words = [w for w in re.split(r"[^a-z0-9]+", re.sub(r"([a-z0-9])([A-Z])", r"\1-\2", name).lower()) if w]
    if not words:
        return False
    if words[-1] in ("key", "token") and _NOT_SECRET & set(words[:-1]):
        return False
    squashed = "".join(words)
    if re.fullmatch(r"(page|nextpage|next|continuation|cursor|sync|sort|partition)(token|key)", squashed):
        return False
    return bool(_SECRET_WORDS & set(words)) or words[-1] == "key" or bool(_SECRET_ENDINGS.search(squashed))


REST_TIME_FORMATS = ("iso_utc", "date", "epoch_seconds", "epoch_millis")


def _optional_json_path(value: str | None, what: str) -> str | None:
    from prism.core.json_path import PathError, parse_path

    text = (value or "").strip()
    if not text:
        return None
    try:
        parse_path(text)
    except PathError as exc:
        raise ValueError(f"{what}: {exc}") from exc
    return text


def _blank(value: Any) -> Any:
    return (value.strip() or None) if isinstance(value, str) else value


class RestRequest(_Model):
    """The call that asks for records. Fixed parameters and headers only; a key or token is never one of them."""

    method: Literal["GET", "POST"] = Field(default="GET", description="POST only for a search that changes nothing")
    path: str = Field(description="Joined to the connection's address, for example /v1/booking-times")
    params: dict[str, Union[bool, int, str]] = Field(
        default_factory=dict, description="Fixed values sent with every call. POST sends them in the JSON body")
    headers: dict[str, str] = Field(default_factory=dict, description="Fixed headers sent with every call")

    @field_validator("path")
    @classmethod
    def _path(cls, v: str) -> str:
        v = (v or "").strip()
        if not v.startswith("/") or v.startswith("//"):
            raise ValueError("path starts with one /, for example /v1/booking-times. The address is on the connection")
        if "?" in v or "#" in v or any(c.isspace() for c in v):
            raise ValueError("path has no ?, # or spaces. Put what comes after the ? in the fixed parameters")
        return v

    @model_validator(mode="after")
    def _no_secrets(self) -> "RestRequest":
        for kind, names in (("parameter", self.params), ("header", self.headers)):
            for name in names:
                if not name.strip():
                    raise ValueError(f"a fixed {kind} needs a name")
                if looks_secret(name):
                    raise ValueError(f"{name} looks like a key or a token. Keep it in the connection, not in the spec")
        for name, value in self.headers.items():
            if not re.fullmatch(r"[A-Za-z0-9!#$%&'*+.^_`|~-]+", name) or re.search(r"[\r\n]", value):
                raise ValueError(f"{name!r} is not a header PRISM can send")
        return self


class RestResponse(_Model):
    records_path: str = Field(default="$", description="Where the list of records is, for example $.data")
    total_path: str | None = Field(default=None, description="Where the API says how many records there are")

    @field_validator("records_path", "total_path", mode="before")
    @classmethod
    def _paths(cls, v: Any, info: Any) -> Any:
        return _optional_json_path(v, info.field_name) or ("$" if info.field_name == "records_path" else None)


RestPagingStyle = Literal["none", "page_number", "offset", "cursor", "next_link", "link_header"]


class RestPaging(_Model):
    """How the next page is asked for."""

    style: RestPagingStyle = "none"
    param: str | None = Field(default=None, description="page_number, offset, cursor: the parameter that moves on")
    next_path: str | None = Field(default=None, description="cursor, next_link: where the next value or link is")
    next_header: str | None = Field(default=None, description="cursor: the response header that holds the next value")
    size_param: str | None = Field(default=None, description="The parameter that sets the page size")
    size: int | None = Field(default=None, ge=1, le=100_000, description="Records on a page")
    first_page: int = Field(default=1, ge=0, le=1, description="page_number: 0 when the API counts from 0")
    more_path: str | None = Field(default=None, description="Where the API says yes or no to more pages")

    @field_validator("param", "next_header", "size_param", "size", mode="before")
    @classmethod
    def _blanks(cls, v: Any) -> Any:
        return _blank(v)

    @field_validator("next_path", "more_path", mode="before")
    @classmethod
    def _paths(cls, v: Any, info: Any) -> Any:
        return _optional_json_path(v, info.field_name)

    @model_validator(mode="after")
    def _by_style(self) -> "RestPaging":
        if self.style in ("page_number", "offset", "cursor") and not self.param:
            raise ValueError(f"{self.style} paging needs param, the parameter that asks for the next page")
        if self.style == "cursor" and not (self.next_path or self.next_header):
            raise ValueError("cursor paging needs next_path or next_header, where the next cursor is")
        if self.style == "next_link" and not self.next_path:
            raise ValueError("next_link paging needs next_path, where the next link is")
        if self.size_param and not self.size:
            raise ValueError("size_param needs size, how many records to ask for on a page")
        if self.style == "offset" and not self.size:
            raise ValueError("offset paging needs size, how many records a page holds")
        return self


class RestWindow(_Model):
    """Which rows each run asks for: those changed since the last run, or a moving range of business dates."""

    kind: Literal["changed_since", "date_range"] = "changed_since"
    from_param: str = Field(description="The parameter for the start of the range")
    to_param: str | None = Field(default=None, description="The parameter for the end; blank when the API has none")
    format: str = Field(default="iso_utc", description="iso_utc, date, epoch_seconds, epoch_millis or a pattern "
                                                       "such as %d/%m/%Y")
    days_back: int = Field(default=7, ge=0, le=3660, description="date_range: how many days back each run reads")
    days_ahead: int = Field(default=0, ge=0, le=3660, description="date_range: how many days ahead each run reads")
    date_column: str | None = Field(default=None, description="date_range: the column the filter works on")

    @field_validator("to_param", "date_column", mode="before")
    @classmethod
    def _blanks(cls, v: Any) -> Any:
        return _blank(v)

    @model_validator(mode="after")
    def _check(self) -> "RestWindow":
        if not self.from_param.strip():
            raise ValueError("window needs from_param, the parameter for the start of the range")
        if self.format not in REST_TIME_FORMATS and "%" not in self.format:
            raise ValueError(f"window.format is one of {', '.join(REST_TIME_FORMATS)}, or a pattern such as %d/%m/%Y")
        return self


class RestDeletedWhen(_Model):
    path: str = Field(description="The field that marks a deleted record, for example $.status")
    equals: str = Field(description="The value that means deleted")

    @field_validator("path")
    @classmethod
    def _path(cls, v: str) -> str:
        found = _optional_json_path(v, "deleted_when.path")
        if not found or found == "$":
            raise ValueError("deleted_when needs the path of one field, for example $.status")
        return found

    @field_validator("equals", mode="before")
    @classmethod
    def _equals(cls, v: Any) -> Any:
        return ("true" if v else "false") if isinstance(v, bool) else str(v) if isinstance(v, (int, float)) else v

    @property
    def wanted(self) -> set[str]:
        return {self.equals}


class RestRecheck(_Model):
    """Read older days again now and then, because page numbers can skip a row that moved while we were paging."""

    every: Literal["daily", "weekly", "monthly"] = "weekly"
    days: int = Field(default=30, ge=1, le=3660)


class RestApiSource(_SourceBase):
    """Records read from any HTTP API that returns JSON (D176). The address and the sign-in are on the system's
    connection; each column's source is a JSON path in the record."""

    system: str
    connector: Literal["rest_api"] = "rest_api"
    request: RestRequest
    response: RestResponse = Field(default_factory=RestResponse)
    paging: RestPaging = Field(default_factory=RestPaging)
    extract: Literal["full", "incremental"] = "full"
    window: RestWindow | None = None
    watermark_column: str | None = Field(default=None, description="The column with the time a record last changed")
    initial_from: str | None = Field(default=None, description="The first run reads from this date (YYYY-MM-DD)")
    deletes: Literal["none", "flag", "full_compare"] = "none"
    deleted_when: RestDeletedWhen | None = None
    time_zone: str = Field(default="UTC", description="For times the API sends without a zone")
    recheck: RestRecheck | None = None
    description: str | None = None

    @field_validator("watermark_column", "initial_from", mode="before")
    @classmethod
    def _blanks(cls, v: Any) -> Any:
        return v.isoformat() if hasattr(v, "isoformat") else _blank(v)

    @field_validator("initial_from")
    @classmethod
    def _initial(cls, v: str | None) -> str | None:
        if v:
            try:
                date.fromisoformat(v)
            except ValueError as exc:
                raise ValueError("initial_from is a date, YYYY-MM-DD") from exc
        return v

    @field_validator("time_zone")
    @classmethod
    def _zone(cls, v: str) -> str:
        from zoneinfo import ZoneInfo

        try:
            ZoneInfo(v)
        except Exception as exc:
            raise ValueError(f"{v!r} is not a time zone name. Use one such as UTC or Asia/Kolkata") from exc
        return v

    @model_validator(mode="after")
    def _together(self) -> "RestApiSource":
        if self.extract == "incremental" and self.window is None:
            raise ValueError("an incremental REST API extract needs window, the date filter each run uses")
        if self.extract == "full" and self.window is not None:
            raise ValueError("a full REST API extract reads everything, so it takes no window")
        if self.deletes == "flag" and self.deleted_when is None:
            raise ValueError("deletes flag needs deleted_when, the field and value that mark a deleted record")
        if self.deletes != "flag" and self.deleted_when is not None:
            raise ValueError("deleted_when is only for deletes flag")
        if self.recheck and (self.window is None or self.window.kind != "changed_since"):
            raise ValueError("recheck is only for a changed_since window")
        used = [self.paging.param, self.paging.size_param, self.window.from_param if self.window else None,
                self.window.to_param if self.window else None]
        names = [n for n in used if n]
        twice = sorted({n for n in names if names.count(n) > 1} | ({n for n in names if n in self.request.params}))
        if twice:
            raise ValueError(f"{', '.join(twice)} is set in two places. Each parameter is used once")
        return self


Source = Annotated[Union[FileSource, JsonFileSource, JdbcSource, CdcSource, KafkaSource, SalesforceSource,
                         RestApiSource],
                   Field(discriminator="connector")]


EffectiveDateFrom = Literal["arrival", "business_date", "column", "file_name"]


class DatalakeLayer(_Model):
    """The datalake keeps every version of every row (SCD2) by platform standard; append keeps every landed row.

    effective_date says where a version's record_effective_date comes from (D59): the time the batch arrived
    (default), the run's etl_business_date, a date or timestamp column in the data, or a date in the file name."""
    history: Literal["scd2", "append"] = "scd2"
    effective_date: EffectiveDateFrom | None = Field(default=None, description="Left out: arrival")
    effective_date_column: str | None = Field(default=None, description="effective_date column: the column to use")
    effective_date_pattern: str | None = Field(
        default=None, description="effective_date file_name: a regular expression whose first group is the date")
    effective_date_format: str | None = Field(default=None, description="strptime format of the file name date (%Y%m%d)")
    change_list: bool = Field(default=False, description="Also keep a table that lists the keys and columns each load "
                                                         "changed (D187)")
    table_format: Literal[2, 3] = Field(default=2, description="Iceberg format of the tables that a load merges into. A "
                                                               "table never goes back from 3 to 2 (D198)")
    description: str | None = None

    @model_validator(mode="after")
    def _merged_only(self) -> "DatalakeLayer":
        if self.table_format == 3 and self.history == "append":
            raise ValueError("table format 3 helps only a table that a load merges into. This datalake table only gets new "
                             "rows (history: append), so keep format 2")
        return self

    @model_validator(mode="after")
    def _effective(self) -> "DatalakeLayer":
        if self.effective_date == "column" and not self.effective_date_column:
            raise ValueError("effective_date column needs an effective_date_column")
        if self.effective_date == "file_name":
            if not self.effective_date_pattern:
                raise ValueError(r"effective_date file_name needs an effective_date_pattern, for example _(\d{8})\.csv$")
            try:
                if re.compile(self.effective_date_pattern).groups < 1:
                    raise ValueError("effective_date_pattern needs one group around the date")
            except re.error as exc:
                raise ValueError(f"effective_date_pattern is not a valid regular expression: {exc}") from exc
        return self


class BaseLayer(_Model):
    """Optional 1:1 base table: the datalake's current rows, MERGEd per run. Onboarding ends at the datalake;
    base tables are normally models (D50, D71). Off unless the spec says enabled: true (the seeded repo specs
    do), so objects onboarded before the flag existed end at the datalake too (D74)."""

    enabled: bool = Field(default=False, description="Also keep a 1:1 base table of the datalake's current rows")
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


PARENT_KEY = "parent_key_hash"  # on every child table row: the key of the record it came from


class ChildTable(_Model):
    """A list inside a JSON record, kept as its own table: one row per item (D178). Its rows carry the record's key
    columns, and follow the record: when a record changes, items it no longer has are closed."""

    name: str = Field(description="Added to the object's name: address on customer gives customer_address")
    path: str = Field(description="Path of the list in the record, such as $.attributes.address. A list inside the "
                                  "items of another list is $.lines[].taxes")
    description: str | None = None
    columns: list[Column] = Field(min_length=1, description="Paths start at the list item. $ is the item itself and "
                                                            "@index is its position in the record, from 1. For a list "
                                                            "inside a list, @parent.uri is a value of the item around "
                                                            "it and @parent_index is that item's position")
    key: list[str] = Field(min_length=1, description="What makes an item unique inside its record")

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "child table name")

    @field_validator("path")
    @classmethod
    def _path(cls, v: str) -> str:
        from prism.core.json_path import list_steps

        list_steps(v)
        return v

    @model_validator(mode="after")
    def _columns(self) -> "ChildTable":
        names = [c.name for c in self.columns]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"child table {self.name} has the same column twice: {dupes}")
        missing = [k for k in self.key if k not in names]
        if missing:
            raise ValueError(f"child table {self.name}: key columns not in its columns: {missing}")
        return self


class Refresh(_Model):
    """How often a table is expected to be refreshed (D183). A blank value uses the standard of the table's speed."""

    every: str | None = Field(default=None, description='A number and a unit, for example "30 minutes" or "1 month"')
    allowed_delay: str | None = Field(default=None, description="How late a refresh may be before the table counts as late")

    @field_validator("every")
    @classmethod
    def _every(cls, v: str | None) -> str | None:
        return None if v is None else interval(v)

    @field_validator("allowed_delay")
    @classmethod
    def _delay(cls, v: str | None) -> str | None:
        return None if v is None else interval(v, zero=True)


def checked_refresh(refresh: Refresh | None, data: dict[str, Any]) -> Refresh | None:
    """The refresh of an object or model spec: it fits the speed, and an empty block is left out of the YAML."""
    if refresh is None or (refresh.every is None and refresh.allowed_delay is None):
        return None
    if "freshness_tier" in data:  # missing when the speed itself is wrong, which is reported on its own
        check_every(data["freshness_tier"], refresh.every)
        if data["freshness_tier"] is None:
            raise ValueError("choose a latency before you set the allowed delay")
    return refresh


class DayCheck(_Model):
    """What the end of day check compares besides the row count (D204)."""

    totals: list[str] = Field(default_factory=list, description="Number columns whose total must be the same")
    by: str | None = Field(default=None, description="A column that gives one total for each of its values, for example "
                                                     "the currency")


class ObjectSpec(_Model):
    spec_version: int = 1
    domain: str
    object: str
    description: str | None = None
    owner: str
    source: Source
    group: str | None = Field(default=None, description="Grouping inside the source system, for example a schema")
    tags: list[str] = Field(default_factory=list)
    freshness_tier: Tier = "end_of_day"
    refresh: Refresh | None = Field(default=None, description="How often this table is refreshed; blank: the standard "
                                                              "of its latency (D183)")
    load_mode: Literal["incremental_file", "full_file"] = "incremental_file"
    columns: list[Column] = Field(min_length=1)
    key: list[str] = Field(min_length=1)
    key_description: str | None = None
    child_tables: list[ChildTable] = Field(
        default_factory=list,
        description="file_json and rest_api: lists inside the record that become their own tables (D178, D179)")
    datalake: DatalakeLayer = Field(default_factory=DatalakeLayer)
    base: BaseLayer = Field(default_factory=BaseLayer)
    schema_change: Literal["stop_and_flag", "allow_new_columns"] = "stop_and_flag"
    tests: Tests = Field(default_factory=Tests)
    day_check: DayCheck | None = Field(default=None, description="Totals the end of day check compares (D204)")

    @field_validator("day_check")
    @classmethod
    def _day_check(cls, v: DayCheck | None) -> DayCheck | None:
        return None if v is None or (not v.totals and v.by is None) else v

    @field_validator("domain", "object")
    @classmethod
    def _snake(cls, v: str) -> str:
        return _check_snake(v, "domain and object")

    @field_validator("refresh")
    @classmethod
    def _refresh(cls, v: Refresh | None, info: ValidationInfo) -> Refresh | None:
        return checked_refresh(v, info.data)

    @model_validator(mode="after")
    def _cross_checks(self) -> "ObjectSpec":
        names = [c.name for c in self.columns]
        dupes = sorted({n for n in names if names.count(n) > 1})
        if dupes:
            raise ValueError(f"duplicate column names: {dupes}")
        sources = [(c.source, c.pick) if self.has_lists else c.source for c in self.columns]
        dup_src = sorted({str(s[0] if self.has_lists else s) for s in sources if sources.count(s) > 1})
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
        if self.datalake.effective_date_column is not None:
            name = self.datalake.effective_date_column
            if name not in names:
                raise ValueError(f"datalake.effective_date_column names an unknown column: {name}")
            if parse_type(self.column(name).type)[0] not in ("date", "timestamp"):
                raise ValueError(f"datalake.effective_date_column must be a date or timestamp column: {name}")
        self._check_json()
        self._check_staging_only()
        self._check_day_check(names)
        for field in ("watermark_column", "op_column", "sequence_column", "timestamp_column", "updated_column"):
            ref = getattr(self.source, field, None)
            if ref is not None and ref not in names:
                raise ValueError(f"source.{field} names an unknown column: {ref}")
        if self.source.connector == "rest_api":
            self._rest_checks(names)
        appflow = getattr(self.source, "appflow", None)
        for i, f in enumerate(appflow.filters if appflow else []):
            if f.column not in names:
                raise ValueError(f"source.appflow.filters.{i}: {f.column} is not a column")
        api = getattr(self.source, "api", None)
        if (api in ("appflow", "bulk_api", "rest_api") and getattr(self.source, "deletes", None) == "query_all"
                and not any(c.source == "IsDeleted" for c in self.columns)):
            reader = "AppFlow" if api == "appflow" else "queryAll"
            raise ValueError(f"deletes query_all needs a column with source IsDeleted: {reader} marks deleted records "
                             "only through that field")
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

    @property
    def is_json(self) -> bool:
        return self.source.connector == "file_json"

    @property
    def has_lists(self) -> bool:
        """The source sends JSON records, so a list inside one can become a child table (D178, D179)."""
        return self.source.connector in ("file_json", "rest_api")

    def _check_json(self) -> None:
        """A JSON object's paths can be read, and its child tables do not clash with the record's own columns."""
        from prism.core.json_path import ITEM_NUMBER, OUTER, OUTER_NUMBER, outer_path, split_item_path

        tables = [("", self.columns, False)] + [(f"child table {t.name}: ", t.columns, bool(split_item_path(t.path)[0]))
                                                for t in self.child_tables]
        if not self.has_lists:
            if self.child_tables:
                raise ValueError("child_tables are only for JSON files and REST APIs")
            if any(c.pick for c in self.columns):
                raise ValueError("pick is only for columns read from JSON files and REST APIs")
            return
        for where, columns, inside in tables:
            for c in columns:
                if c.source.startswith(OUTER) and not inside:
                    raise ValueError(f"{where}column {c.name}: {OUTER} is only for a list inside a list, such as "
                                     "$.lines[].taxes")
                if c.source in (ITEM_NUMBER, OUTER_NUMBER):
                    if not where:
                        raise ValueError(f"column {c.name}: @index is only for child tables")
                    continue
                try:
                    _check_json_path(outer_path(c.source) or c.source)
                except ValueError as exc:
                    raise ValueError(f"{where}column {c.name}: {exc}") from exc
                if c.pick == "winner" and getattr(self.source, "values", None) is None:
                    raise ValueError(f"{where}column {c.name}: pick winner needs source.values, which says how the "
                                     "winner is marked")
                if where and c.time_zone_from and c.time_zone_from not in {x.name for x in columns}:
                    raise ValueError(f"{where}time_zone_from names an unknown column: {c.time_zone_from}")
        names = [t.name for t in self.child_tables]
        if len(set(names)) != len(names):
            raise ValueError("two child tables have the same name")
        for t in self.child_tables:
            clash = sorted({c.name for c in t.columns} & {*self._carried(), PARENT_KEY})
            if clash:
                raise ValueError(f"child table {t.name}: {', '.join(clash)} comes from the record itself, so give "
                                 "the child column another name")

    def _check_staging_only(self) -> None:
        """Columns that a table cannot work without must go to the datalake (D182)."""
        needed = {k: "it is part of the key" for k in self.key}
        needed.update({c: "it dates each version of a row" for c in self._carried() if c not in needed})
        order = getattr(self.source, "sequence_column", None)
        if order:
            needed.setdefault(order, "it puts the changes in order")
        for where, columns, own in [("", self.columns, needed)] + [
                (f"child table {t.name}: ", t.columns, {k: "it is part of the key" for k in t.key})
                for t in self.child_tables]:
            for c in columns:
                if c.staging_only and c.name in own:
                    raise ValueError(f"{where}column {c.name} must go to the datalake, because {own[c.name]}")
        if not self.base.enabled:
            return
        from prism.core.rules import NAMED_TESTS

        left_out = {c.name for c in self.columns if c.staging_only}
        for test in self.tests.business:
            used = sorted(left_out & set(NAMED_TESTS.get(test.name, ())))
            if used:
                raise ValueError(f"column {', '.join(used)} must go to the datalake, because the test {test.name} "
                                 "reads it from the base table")

    def _check_day_check(self, names: list[str]) -> None:
        if self.day_check is None:
            return
        totals, by = self.day_check.totals, self.day_check.by
        if not totals:
            raise ValueError("day_check needs at least one total")
        if len(set(totals)) != len(totals):
            raise ValueError("day_check.totals lists a column more than once")
        for name in [*totals, *([by] if by else [])]:
            if name not in names:
                raise ValueError(f"day_check names an unknown column: {name}")
            if self.column(name).staging_only:
                raise ValueError(f"column {name} must go to the datalake, because the end of day check reads it")
        if by and parse_type(self.column(by).type)[0] == "timestamp":
            raise ValueError(f"day_check.by cannot be a time: {by} has a new value on almost every row")
        for name in totals:
            if parse_type(self.column(name).type)[0] not in ("decimal", "int", "bigint"):
                raise ValueError(f"day_check.totals: {name} must be a number column")

    def in_datalake(self) -> "ObjectSpec":
        """The spec with only the columns that go to the datalake: what models, samples and queries see (D182)."""
        if not any(c.staging_only for c in self.columns):
            return self
        return self.model_copy(update={"columns": [c for c in self.columns if not c.staging_only]})

    def _carried(self) -> list[str]:
        """Record columns every child row repeats: the key, and the column that dates a new version."""
        date_from = self.datalake.effective_date_column if self.datalake.effective_date == "column" else None
        return [*self.key, *([date_from] if date_from and date_from not in self.key else [])]

    def child_spec(self, name: str) -> "ObjectSpec":
        """The spec of one child table, so every engine, test and page handles it like any other table."""
        t = next((t for t in self.child_tables if t.name == name), None)
        if t is None:
            raise KeyError(name)
        parent = [c.model_copy(update={"required": c.name in self.key and c.required}) for n in self._carried()
                  for c in [self.column(n)]]
        link = Column(name=PARENT_KEY, source="$", type="string", required=True,
                      description=f"Key of the {self.object} record this row came from")
        return self.model_copy(update={
            "object": f"{self.object}_{t.name}", "description": t.description, "columns": [*parent, link, *t.columns],
            "key": [*self.key, *t.key], "key_description": None, "child_tables": [], "day_check": None,
            "load_mode": "incremental_file", "base": BaseLayer(),
            "tests": Tests(generated=self.tests.generated)}, deep=True)

    def child_specs(self) -> list["ObjectSpec"]:
        return [self.child_spec(t.name) for t in self.child_tables]

    def _rest_checks(self, names: list[str]) -> None:
        for c in self.columns:
            if _optional_json_path(c.source, f"columns {c.name}") in (None, "$"):
                raise ValueError(f"column {c.name} needs the path of its field, for example $.site.code")
        if self.load_mode != "incremental_file":
            raise ValueError("a REST API object uses load_mode incremental_file. To close records the API no longer "
                             "returns, set source.deletes to full_compare")
        date_column = self.source.window.date_column if self.source.window else None
        if date_column and date_column not in names:
            raise ValueError(f"source.window.date_column names an unknown column: {date_column}")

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


# Words that name how data arrives, not which business system it comes from (D57).
METHOD_WORDS = {
    "jdbc", "odbc", "cdc", "csv", "json", "file", "files", "extract", "extracts", "feed", "feeds", "system", "systems",
    "source", "sources", "kafka", "topic", "stream", "salesforce", "api", "rest", "http", "sftp", "ftp", "db", "database",
    "qlik", "dms", "appflow", "bulk", "pubsub", "upload", "uploads", "landing", "load", "data", "sql",
}


def method_only_name(name: str) -> str | None:
    """A message when a source system name only describes the ingestion method, else None.

    A source system is the business system (erp_core, payments_platform); JDBC, files or CDC is how it is
    ingested and is set separately as the connector."""
    parts = [p for p in (name or "").split("_") if p and not p.isdigit()]
    if parts and all(p in METHOD_WORDS for p in parts):
        return (f"{name} names the ingestion method, not the source system. Use the business system's name "
                "(for example erp_core or payments_platform) and pick the method separately.")
    return None


METHOD_FIELDS = ("connector", "cdc_tool", "landing_location", "connection_ref")


class NamedConnection(_Model):
    """One more connection of a Salesforce method (D124), for a second org inside the same business system. Objects
    choose it by name as source.connection; the method's own connection_ref stays the default."""

    name: str
    connection_ref: str = Field(description="name of the env var or secret holding this connection, never a URL")
    description: str | None = None

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        v = _check_snake(v, "connection name")
        if v == "default":
            raise ValueError("default is the method's own connection; give this one another name")
        return v

    @field_validator("connection_ref")
    @classmethod
    def _ref(cls, v: str) -> str:
        if not ENV_VAR.match(v):
            raise ValueError("connection_ref must be an env var or secret name (UPPER_SNAKE_CASE), never a connection URL")
        return v


class SystemMethod(_Model):
    """One way a source system delivers data (D104): files, a JDBC extract, CDC change files, Kafka, Salesforce or a
    REST API.

    The settings that depend on the method live here, not on the system: where its files land, or the name of the
    secret holding its connection, and for CDC the tool writing the change files."""

    connector: Connector
    cdc_tool: CdcTool | None = Field(default=None, description="cdc: the tool writing the change files (D53)")
    landing_location: str | None = Field(default=None, description="Where files arrive (file_csv, file_json and cdc)")
    connection_ref: str | None = Field(
        default=None,
        description="jdbc, kafka, salesforce, rest_api: name of the env var or secret holding the connection, never a URL",
    )
    connections: list[NamedConnection] | None = Field(
        default=None,
        description="salesforce: more named connections besides the default connection_ref, one per org (D124)",
    )
    requests_per_minute: int | None = Field(
        default=None, ge=1, le=6000,
        description="rest_api: the most calls a minute PRISM makes to this API (default 60)")

    @model_validator(mode="after")
    def _by_connector(self) -> "SystemMethod":
        if self.connector in LANDING_CONNECTORS and not self.landing_location:
            raise ValueError(f"a {self.connector} method needs a landing_location")
        if self.cdc_tool is not None and self.connector != "cdc":
            raise ValueError("cdc_tool is only for cdc methods")
        if self.connector in CONNECTION_CONNECTORS:
            if not self.connection_ref:
                raise ValueError(f"a {self.connector} method needs a connection_ref")
            if not ENV_VAR.match(self.connection_ref):
                raise ValueError("connection_ref must be an env var or secret name (UPPER_SNAKE_CASE), never a "
                                 "connection URL")
        if self.requests_per_minute is not None and self.connector != "rest_api":
            raise ValueError("requests_per_minute is only for rest_api methods")
        if self.connections:
            if self.connector != "salesforce":
                raise ValueError("named connections are only for salesforce methods")
            names = [c.name for c in self.connections]
            refs = [self.connection_ref, *(c.connection_ref for c in self.connections or [])]
            if len(set(names)) != len(names):
                raise ValueError("each named connection needs its own name")
            if len(set(refs)) != len(refs):
                raise ValueError("each named connection needs its own connection_ref")
        return self


class SourceSystem(_Model):
    """A business system (an ERP, a payments platform) and the methods it delivers data by (D57, D104).

    Each object of the system names its own method as source.connector. The flat form of earlier specs (one
    connector, landing_location, connection_ref and cdc_tool on the system) is still read, as a system with one
    method."""

    name: str
    methods: list[SystemMethod] = Field(min_length=1, description="How the system delivers data, one per connector")
    owner: str | None = None
    description: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _flat_form(cls, data: Any) -> Any:
        if isinstance(data, dict) and any(k in data for k in METHOD_FIELDS):
            data = dict(data)
            flat = {k: data.pop(k) for k in METHOD_FIELDS if k in data}
            data["methods"] = [flat, *(data.get("methods") or [])]
        return data

    @field_validator("name")
    @classmethod
    def _name(cls, v: str) -> str:
        return _check_snake(v, "source system name")

    @model_validator(mode="after")
    def _one_per_connector(self) -> "SourceSystem":
        seen = [m.connector for m in self.methods]
        dupes = sorted({c for c in seen if seen.count(c) > 1})
        if dupes:
            raise ValueError(f"source system {self.name}: {', '.join(dupes)} is listed twice; a system has one "
                             "method per connector")
        return self

    @property
    def connectors(self) -> list[str]:
        return [m.connector for m in self.methods]

    def method(self, connector: str) -> SystemMethod | None:
        return next((m for m in self.methods if m.connector == connector), None)

    def connection_ref_for(self, connector: str, connection: str | None = None) -> str | None:
        """The method's connection_ref, or a named connection's (D124); None when either is missing."""
        m = self.method(connector)
        if m is None:
            return None
        if not connection or connection == "default":
            return m.connection_ref
        return next((c.connection_ref for c in m.connections or [] if c.name == connection), None)


def default_method(domain: str, system: SourceSystem | str, connector: str,
                   cdc_tool: str | None = None, others: list[dict[str, Any]] | None = None) -> SystemMethod:
    """The settings a new method gets when it is added to a system (D104). The first method keeps the system's own
    landing folder (landing/<domain>/<system>/) and secret (PRISM_<SYSTEM>_URL); a later one that would clash with
    another method's gets the method in the name (landing/<domain>/<system>/cdc/, PRISM_<SYSTEM>_KAFKA_URL)."""
    name = system if isinstance(system, str) else system.name
    if others is None:
        others = [] if isinstance(system, str) else [m.model_dump() for m in system.methods]
    data: dict[str, Any] = {"connector": connector}
    if connector in LANDING_CONNECTORS:
        loc = f"landing/{domain}/{name}/"
        folder = {'file_csv': 'files', 'file_json': 'json'}.get(connector, connector)
        if any(m.get("landing_location") == loc for m in others):
            loc = f"{loc}{folder}/"
        data["landing_location"] = loc
    if connector in CONNECTION_CONNECTORS:
        stem = "PRISM_" + re.sub(r"[^A-Z0-9]+", "_", name.upper()).strip("_")
        ref = stem + "_URL"
        if any(m.get("connection_ref") == ref for m in others):
            ref = f"{stem}_{connector.upper()}_URL"
        data["connection_ref"] = ref
    if connector == "cdc":
        data["cdc_tool"] = cdc_tool or "qlik"
    return SystemMethod.model_validate(data)


class DomainSpec(_Model):
    spec_version: int = 1
    domain: str
    owner: str
    description: str | None = None
    steward: str | None = Field(default=None, description="Data steward: answers questions about meaning and quality")
    classification: Literal["public", "internal", "confidential", "restricted"] | None = None
    tags: list[str] = Field(default_factory=list)
    source_systems: list[SourceSystem] = Field(default_factory=list)
    repositories: list[DomainRepository] = Field(
        default_factory=list, description="GitHub repositories the domain's jobs are published to (D84, D86)")

    @field_validator("domain")
    @classmethod
    def _domain(cls, v: str) -> str:
        return _check_snake(v, "domain")

    @model_validator(mode="after")
    def _repositories(self) -> "DomainSpec":
        repos = self.repositories
        if not repos:
            return self
        names = [r.name for r in repos]
        if len(set(names)) != len(names):
            raise ValueError("repository link names must be unique")
        defaults = [r for r in repos if r.default]
        if len(repos) == 1 and not defaults:
            repos[0].default = True
        elif len(defaults) != 1:
            raise ValueError("exactly one repository link must be the default")
        seen: dict[str, str] = {}
        for r in repos:
            for system in r.systems:
                if system in seen:
                    raise ValueError(f"source system {system} is linked to two repositories: {seen[system]} and {r.name}")
                seen[system] = r.name
        return self

    def repository_for(self, system: str, name: str | None = None) -> DomainRepository | None:
        """The link an object of this system publishes to: a named link, else the one listing the system, else the
        default."""
        if name:
            return next((r for r in self.repositories if r.name == name), None)
        return (next((r for r in self.repositories if system in r.systems), None)
                or next((r for r in self.repositories if r.default), None))

    @model_validator(mode="after")
    def _unique_systems(self) -> "DomainSpec":
        names = [s.name for s in self.source_systems]
        if len(set(names)) != len(names):
            raise ValueError("source system names must be unique")
        return self
