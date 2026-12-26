"""Salesforce objects copied by Amazon AppFlow, then loaded from landing like files (D112).

PRISM writes the flow and the load into the object's stack; LUMEN runs the load; nothing here calls AWS.

    spec (api: appflow, appflow: {...})
      -> job config `appflow` section: flow names, connector profile, trigger, fields, landing prefix
      -> CloudFormation: AWS::AppFlow::Flow (+ an on-demand initial flow, + an Id-only keys flow), the D97 split
         load (staging Lambda, datalake Glue job for heavy runs), and an EventBridge rule that starts the load when
         AppFlow reports a finished flow run
      -> AppFlow writes <prefix>/<flow name>/<yyyy>/<mm>/<dd>/<execution id>/ in the landing bucket; LUMEN loads
         each successful execution once, in data-pull order, as one batch

Facts the design rests on (AppFlow documentation, checked 2026-12-09): incremental transfer exists only on
schedule-triggered flows, and the first scheduled run reads the last 30 days; Salesforce flows run at most once a
minute and a run can take up to 48 hours and about 15 GB; the automatic API choice switches between REST and Bulk
API 2.0 at 1,000,000 records and the two format dates and nulls differently, so the API is pinned; Bulk API 2.0
does not return compound fields (drafts leave them out already); IncludeDeletedRecords returns deleted rows with
IsDeleted while they are in the Recycle Bin; a scheduled flow is created as Draft unless its status says Active.

Locally there is no AppFlow: Run now writes simulated AppFlow output (same folder layout, CSV or Parquet, AppFlow's
value formats) into landing and loads it, so the demo and the tests run without AWS.
"""

from __future__ import annotations

import csv
import io
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any

from prism.core.config import Settings
from prism.core.spec import AppFlowFilter, ObjectSpec, parse_type

ADAPTER = "appflow"
KEYS_SCHEDULE = {"key_compare": "rate(1days)", "query_all": "rate(7days)"}  # D107: daily, or a weekly safety net
MAX_CLOSE_PCT = 5  # a key snapshot that would close more than this share of current keys is refused (D107)
TARGET_FILE_MB = 128
API = {"bulkv2": "BULKV2", "rest": "REST_SYNC"}
FILE_TYPE = {"csv": "CSV", "parquet": "PARQUET"}
OPERATORS = {"equal_to": "EQUAL_TO", "not_equal_to": "NOT_EQUAL_TO", "greater_than": "GREATER_THAN",
             "greater_than_or_equal_to": "GREATER_THAN_OR_EQUAL_TO", "less_than": "LESS_THAN",
             "less_than_or_equal_to": "LESS_THAN_OR_EQUAL_TO", "between": "BETWEEN", "contains": "CONTAINS"}
# The data type a filter task names, from the spec column's type. Date and time values go as epoch milliseconds.
FILTER_TYPES = {"timestamp": "datetime", "date": "date", "boolean": "boolean", "int": "int", "bigint": "long",
                "decimal": "double", "string": "string"}
EVENT_DETAIL_TYPE = "AppFlow End Flow Run Report"
TIME_FIELDS = ("SystemModstamp", "LastModifiedDate")  # left out of the record hash (D107)


class AppFlowError(ValueError):
    """The object cannot be rendered or simulated as an AppFlow source; the message is safe to show."""


def is_appflow(spec: ObjectSpec) -> bool:
    return spec.source.connector == "salesforce" and spec.source.api == "appflow"


# Names and layout -------------------------------------------------------------------------------------------

def base_name(spec: ObjectSpec) -> str:
    """The flow's name without the environment: the spec's flow_name, else prism-<domain>-<system>-<object>."""
    from prism.core.job_bundle import resource_name

    return spec.source.flow_name or resource_name(spec.domain, spec.source.system, spec.object)


def flow_names(spec: ObjectSpec) -> dict[str, str | None]:
    """The flows that write this object's landing files, as deployed (${Environment} is the stack's parameter).
    An existing flow keeps its own name; it has no initial or keys flow."""
    src = spec.source
    af = src.appflow_options
    if af.flow == "existing":
        return {"main": src.flow_name, "initial": None, "keys": None}
    main = "${Environment}-" + base_name(spec)
    initial = f"{main}-initial" if src.extract == "incremental" and af.initial_load == "full_flow" else None
    keys = f"{main}-keys" if src.deletes in KEYS_SCHEDULE else None
    return {"main": main, "initial": initial, "keys": keys}


def landing_prefix(spec: ObjectSpec) -> str:
    af = spec.source.appflow_options
    return af.landing_prefix or f"appflow/{spec.domain}/{spec.source.system}/{spec.object}"


def fields(spec: ObjectSpec) -> list[str]:
    """The Salesforce fields the flow reads: the spec's columns, by source name, in spec order."""
    return [c.source for c in spec.columns]


def watermark_field(spec: ObjectSpec) -> str | None:
    src = spec.source
    if src.extract != "incremental" or not src.watermark_column:
        return None
    return spec.column(src.watermark_column).source


def id_column(spec: ObjectSpec) -> str | None:
    """The key column whose source is Salesforce's Id, when the key is that one column."""
    if len(spec.key) == 1 and spec.column(spec.key[0]).source == "Id":
        return spec.key[0]
    return None


def deleted_column(spec: ObjectSpec) -> str | None:
    """The column holding IsDeleted, when deleted rows are read (deletes query_all)."""
    if spec.source.connector != "salesforce" or spec.source.deletes != "query_all":
        return None
    return next((c.name for c in spec.columns if c.source == "IsDeleted"), None)


def hash_skipped_columns(spec: ObjectSpec) -> set[str]:
    """Columns a Salesforce object's record hash leaves out: SystemModstamp and LastModifiedDate change when a
    record is touched without a business change, which must add no version (D107)."""
    if spec.source.connector != "salesforce":
        return set()
    return {c.name for c in spec.columns if c.source in TIME_FIELDS}


# Job config -------------------------------------------------------------------------------------------------

def connector_profile(spec: ObjectSpec, repo: Any) -> str | None:
    return (getattr(repo, "appflow_connections", None) or {}).get(spec.source.system)


def job_block(spec: ObjectSpec, repo: Any) -> dict[str, Any]:
    """The `appflow` section of an AppFlow object's job config: everything LUMEN needs to find and load what the
    flows write, and what the stack deploys. Only AppFlow jobs carry it (the D97 and D99 rule)."""
    src = spec.source
    af = src.appflow_options
    names = flow_names(spec)
    generated = af.flow == "generated"
    block: dict[str, Any] = {
        "flow": af.flow,
        "flow_name": names["main"],
        "sobject": src.sobject,
        "extract": src.extract,
        "landing": {"bucket_parameter": "LandingBucket", "prefix": landing_prefix(spec),
                    "layout": "<prefix>/<flow name>/<yyyy>/<mm>/<dd>/<execution id>/<file>",
                    "file_type": af.file_type},
        "load": {"unit": "execution", "order": "data_pull_end_time", "status": "Successful",
                 "verify_records": True, "on_flow_run": EVENT_DETAIL_TYPE},
    }
    if generated:
        block.update({
            "connector_profile": connector_profile(spec, repo),
            "trigger": af.trigger,
            "schedule": af.schedule,
            "data_pull_mode": "Incremental" if src.extract == "incremental" else "Complete",
            "watermark_field": watermark_field(spec),
            "schedule_offset_minutes": af.schedule_offset_minutes,
            "data_transfer_api": API[af.data_transfer_api],
            "fields": fields(spec),
            "include_deleted_records": src.deletes == "query_all",
            # Rendered as AppFlow filter tasks, so the stack can be rendered again from the job config alone
            # (moving a job to another LUMEN release, D96).
            "filter_tasks": [filter_task(spec, f) for f in af.filters],
            "deactivate_after_failures": af.deactivate_after_failures,
            "description": af.description,
        })
    if names["initial"]:
        block["initial"] = {"flow_name": names["initial"], "from": af.initial_from,
                            "from_epoch_ms": _epoch_ms(af.initial_from, "date") if af.initial_from else None,
                            "load_before": names["main"]}
    if names["keys"]:
        block["key_compare"] = {"flow_name": names["keys"], "schedule": KEYS_SCHEDULE[src.deletes],
                                "max_close_pct": MAX_CLOSE_PCT}
    block["orchestration"] = "controlm" if generated and af.trigger == "on_demand" else "appflow_schedule"
    return block


def split_trigger(spec: ObjectSpec) -> dict[str, Any]:
    """What starts the load: AppFlow's end-of-run event for any of the object's flows."""
    names = [n for n in flow_names(spec).values() if n]
    return {"appflow_run": {"detail_type": EVENT_DETAIL_TYPE, "flow_names": names}}


# CloudFormation ---------------------------------------------------------------------------------------------

def _epoch_ms(value: str, kind: str) -> str:
    """A filter value as AppFlow takes date and time values: epoch milliseconds, UTC."""
    text = value.strip()
    try:
        if kind == "date" or len(text) == 10:
            moment = datetime.combine(date.fromisoformat(text[:10]), datetime.min.time(), timezone.utc)
        else:
            moment = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if moment.tzinfo is None:
                moment = moment.replace(tzinfo=timezone.utc)
    except ValueError as exc:
        raise AppFlowError(f"filter value {value!r} is not an ISO date or timestamp") from exc
    return str(int(moment.timestamp() * 1000))


def filter_task(spec: ObjectSpec, f: AppFlowFilter) -> dict[str, Any]:
    col = spec.column(f.column)
    kind = parse_type(col.type)[0]
    conv = (lambda v: _epoch_ms(v, kind)) if kind in ("date", "timestamp") else (lambda v: v)
    props = [{"Key": "DATA_TYPE", "Value": FILTER_TYPES[kind]}]
    if f.operator == "between":
        props += [{"Key": "LOWER_BOUND", "Value": conv(f.value)}, {"Key": "UPPER_BOUND", "Value": conv(f.value_to or "")}]
    else:
        props.append({"Key": "VALUE", "Value": conv(f.value)})
    return {"TaskType": "Filter", "SourceFields": [col.source],
            "ConnectorOperator": {"Salesforce": OPERATORS[f.operator]}, "TaskProperties": props}


def tasks(field_list: list[str], filters: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """A projection of the fields, a straight map per field (the files keep Salesforce's field names, which are
    the spec columns' sources), then the filters."""
    out: list[dict[str, Any]] = [{"TaskType": "Filter", "SourceFields": list(field_list),
                                  "ConnectorOperator": {"Salesforce": "PROJECTION"}}]
    out += [{"TaskType": "Map", "SourceFields": [f], "ConnectorOperator": {"Salesforce": "NO_OP"},
             "DestinationField": f} for f in field_list]
    return out + filters


def _flow(job: dict[str, Any], *, name: str, kind: str, tags: dict[str, str]) -> dict[str, Any]:
    """One AWS::AppFlow::Flow, from the job config's `appflow` section only."""
    from prism.core.job_bundle import GENERATED, _ref, _sub

    af = job["appflow"]
    profile = af.get("connector_profile") or ""
    field_list = ["Id"] if kind == "keys" else af["fields"]
    sf: dict[str, Any] = {"Object": af["sobject"], "EnableDynamicFieldUpdate": False,
                          "IncludeDeletedRecords": bool(af["include_deleted_records"]) and kind != "keys",
                          "DataTransferApi": af["data_transfer_api"]}
    source: dict[str, Any] = {"ConnectorType": "Salesforce",
                              "ConnectorProfileName": _sub(profile) if "${" in profile else profile,
                              "SourceConnectorProperties": {"Salesforce": sf}}
    filters = [dict(f) for f in af.get("filter_tasks") or []] if kind != "keys" else []
    if kind == "main" and af["data_pull_mode"] == "Incremental":
        source["IncrementalPullConfig"] = {"DatetimeTypeFieldName": af["watermark_field"]}
    since = (af.get("initial") or {}).get("from_epoch_ms")
    if kind == "initial" and since and af.get("watermark_field"):
        filters.append({"TaskType": "Filter", "SourceFields": [af["watermark_field"]],
                        "ConnectorOperator": {"Salesforce": "GREATER_THAN_OR_EQUAL_TO"},
                        "TaskProperties": [{"Key": "DATA_TYPE", "Value": "datetime"}, {"Key": "VALUE", "Value": since}]})
    file_type = af["landing"]["file_type"]
    s3_format: dict[str, Any] = {
        "FileType": FILE_TYPE[file_type],
        "PrefixConfig": {"PrefixType": "PATH", "PrefixFormat": "DAY", "PathPrefixHierarchy": ["EXECUTION_ID"]},
        "AggregationConfig": {"AggregationType": "None", "TargetFileSize": TARGET_FILE_MB},
    }
    if file_type == "parquet":
        s3_format["PreserveSourceDataTyping"] = True
    if kind == "initial":
        trigger: dict[str, Any] = {"TriggerType": "OnDemand"}
    elif kind == "keys":
        trigger = {"TriggerType": "Scheduled", "TriggerProperties": {
            "ScheduleExpression": af["key_compare"]["schedule"], "DataPullMode": "Complete"}}
    elif af["trigger"] == "on_demand":
        trigger = {"TriggerType": "OnDemand"}
    else:
        props: dict[str, Any] = {"ScheduleExpression": af["schedule"], "DataPullMode": af["data_pull_mode"]}
        if af.get("schedule_offset_minutes") and af["data_pull_mode"] == "Incremental":
            props["ScheduleOffset"] = af["schedule_offset_minutes"] * 60
        if af.get("deactivate_after_failures"):
            props["FlowErrorDeactivationThreshold"] = af["deactivate_after_failures"]
        trigger = {"TriggerType": "Scheduled", "TriggerProperties": props}
    what = {"main": "Copies", "initial": "Reads once, in full,", "keys": "Lists the Ids of"}[kind]
    # A scheduled flow is created as Draft unless it says Active; an on-demand flow is Active by default.
    status = {"FlowStatus": "Active"} if trigger["TriggerType"] == "Scheduled" else {}
    return {"Type": "AWS::AppFlow::Flow", "Condition": "HasLandingBucket", "Properties": {**status,
        "FlowName": _sub(name) if "${" in name else name,
        "Description": ((f"{af['description']} " if af.get("description") else "")
                        + f"{what} Salesforce {af['sobject']} for {job['object_key']} v{job['spec']['version']} into "
                        f"landing. {GENERATED}")[:2048],
        "SourceFlowConfig": source,
        "DestinationFlowConfigList": [{"ConnectorType": "S3", "DestinationConnectorProperties": {"S3": {
            "BucketName": _ref("LandingBucket"), "BucketPrefix": af["landing"]["prefix"],
            "S3OutputFormatConfig": s3_format}}}],
        "Tasks": tasks(field_list, filters),
        "TriggerConfig": trigger,
        "Tags": [{"Key": k, "Value": v} for k, v in {**tags, "prism:step": f"appflow-{kind}"}.items()],
    }}


def resources(job: dict[str, Any], repo: Any, name: str, version: str, tags: dict[str, str],
              job_config_uri: dict[str, str]) -> tuple[dict, dict, dict]:
    """The AppFlow job's stack: the flows (generated flows only), the split load, and the rule that starts the
    load when one of the flows finishes a run. The load's own file-arrival rule is left out: an execution writes
    many files, and loading them as one batch, once AppFlow says the run is complete, is what keeps a run whole."""
    from prism.core.job_bundle import _split_resources

    split = {**job["split"], "trigger": {**job["split"]["trigger"], "file_arrival": {"key": {"prefix": ""}}}}
    res, conditions, outputs = _split_resources({**job, "split": split}, repo, name, version, tags, job_config_uri)
    for drop in ("FileArrivalRule", "FileArrivalPermission"):
        res.pop(drop, None)
    af = job["appflow"]
    names = {"main": af["flow_name"], "initial": (af.get("initial") or {}).get("flow_name"),
             "keys": (af.get("key_compare") or {}).get("flow_name")}
    flows: dict[str, Any] = {}
    if af["flow"] == "generated":
        for kind, logical in (("main", "Flow"), ("initial", "InitialFlow"), ("keys", "KeysFlow")):
            if names[kind]:
                flows[logical] = _flow(job, name=names[kind], kind=kind, tags=tags)
                outputs[f"{logical}Name"] = {"Condition": "HasLandingBucket", "Value": {"Ref": logical}}
    from prism.core.job_bundle import _sub

    flow_list = [_sub(n) if "${" in n else n for n in names.values() if n]
    res["FlowRunRule"] = {"Type": "AWS::Events::Rule", "Properties": {
        "Description": f"A finished AppFlow run for {job['object_key']} starts its load (PRISM D112)",
        "State": "ENABLED",
        "EventPattern": {"source": ["aws.appflow"], "detail-type": [EVENT_DETAIL_TYPE],
                         "detail": {"flow-name": flow_list}},
        "Targets": [{"Id": "load", "Arn": {"Fn::GetAtt": ["Function", "Arn"]}}],
    }}
    res["FlowRunPermission"] = {"Type": "AWS::Lambda::Permission", "Properties": {
        "Action": "lambda:InvokeFunction", "FunctionName": {"Ref": "Function"},
        "Principal": "events.amazonaws.com", "SourceArn": {"Fn::GetAtt": ["FlowRunRule", "Arn"]},
    }}
    return {**flows, **res}, conditions, outputs


def blocked_reason(spec: ObjectSpec, repo: Any, adapter: str) -> str | None:
    """Why this object cannot be published with this adapter, or None."""
    if is_appflow(spec) and adapter != ADAPTER:
        return ("An AppFlow object publishes with the AppFlow adapter: its flow writes the files the load reads. "
                "Pick Amazon AppFlow.")
    if not is_appflow(spec) and adapter == ADAPTER:
        return "The AppFlow adapter is for Salesforce objects with api appflow. Pick another engine."
    if is_appflow(spec) and spec.source.appflow_options.flow == "generated" and not connector_profile(spec, repo):
        return (f"No AppFlow connection for {spec.source.system} on this repository link, so the flow cannot name "
                "the Salesforce connector profile it reads with. Set it under AppFlow connections in Edit domain.")
    return None


def notes(spec: ObjectSpec, repo: Any) -> list[str]:
    """What the publish preview says about an AppFlow object beyond its files."""
    if not is_appflow(spec):
        return []
    src = spec.source
    af = src.appflow_options
    where = ("the repository variable LANDING_BUCKET" if repo.deploy == "github_actions"
             else f"LandingBucket in {repo.parameters_path()}")
    out = [f"The flow writes to the landing bucket named by {where}; with it empty the stack creates no flow. The "
           "bucket policy (shared infrastructure) must let appflow.amazonaws.com put objects, limited to this "
           "account's flows with aws:SourceAccount and aws:SourceArn."]
    if af.flow == "generated":
        out.append(f"The flow reads Salesforce through the AppFlow connector profile {connector_profile(spec, repo)}, "
                   "which the domain's AWS account keeps (its OAuth sign-in never enters the repository).")
        out.append("The deploy role also needs appflow CreateFlow, UpdateFlow, DeleteFlow, DescribeFlow, StartFlow, "
                   "StopFlow and TagResource on the *-prism-* flows, and appflow UseConnectorProfile on the connector "
                   "profile. The job role needs appflow DescribeFlowExecutionRecords"
                   + (" and StartFlow" if af.trigger == "on_demand" or af.initial_load == "full_flow" else "")
                   + " on these flows.")
    else:
        out.append(f"PRISM loads what the existing flow {src.flow_name} writes under {landing_prefix(spec)}; its "
                   "owner keeps the flow's fields in step with the spec's columns.")
    if src.extract == "incremental" and af.flow == "generated" and af.initial_load == "last_30_days":
        out.append("The first scheduled run reads only the last 30 days: older records arrive only when they change. "
                   "Use initial load full_flow to read the whole object once.")
    if src.extract == "incremental" and af.flow == "generated" and af.initial_load == "full_flow":
        out.append("Start the initial flow once after the stack deploys (Control-M or the AppFlow console). LUMEN "
                   "loads its run before any scheduled run.")
    if src.deletes == "query_all":
        out.append("Deleted records arrive with IsDeleted only while they are in the Recycle Bin (15 days at most); "
                   "the weekly keys flow closes records deleted for good.")
    return out


# Local simulation -------------------------------------------------------------------------------------------

SAMPLES_INCREMENTAL = {
    "appflow_initial": ("AppFlow run 1: initial flow", "The on-demand initial flow: forty records, in full"),
    "appflow_run_2": ("AppFlow run 2: scheduled, incremental",
                      "Three changed, two new, one deleted (IsDeleted) and one touched without a change"),
}
SAMPLES_FULL = {
    "appflow_full_1": ("AppFlow run 1: full", "A complete transfer: forty records"),
    "appflow_full_2": ("AppFlow run 2: full", "Two changed, one new, one gone from the snapshot"),
}
SAMPLE_KEYS = {"appflow_keys": ("AppFlow keys flow", "The Id-only snapshot: one record deleted for good")}
BASE_TIME = datetime(2026, 12, 1, 8, 0, tzinfo=timezone.utc)


def run_options(spec: ObjectSpec) -> list[dict[str, str]]:
    src = spec.source
    out = [{"value": "landed", "label": "AppFlow output already in landing",
            "hint": "Every execution in landing, oldest first; loaded files are skipped unless you reprocess"}]
    samples = dict(SAMPLES_INCREMENTAL if src.extract == "incremental" else SAMPLES_FULL)
    if flow_names(spec)["keys"] and id_column(spec):
        samples.update(SAMPLE_KEYS)
    out += [{"value": k, "label": label, "hint": hint} for k, (label, hint) in samples.items()]
    return out


def samples(spec: ObjectSpec) -> set[str]:
    return {o["value"] for o in run_options(spec)} - {"landed"}


def local_root(settings: Settings, spec: ObjectSpec) -> Path:
    return settings.landing / landing_prefix(spec)


def local_flow_name(spec: ObjectSpec, kind: str) -> str:
    name = flow_names(spec)[kind] or flow_names(spec)["main"] or base_name(spec)
    return name.replace("${Environment}", "local")


def execution_id(spec: ObjectSpec, sample: str) -> str:
    """Deterministic, so running a sample again writes the same files (and the load skips them)."""
    return str(uuid.uuid5(uuid.NAMESPACE_URL, f"prism-appflow/{spec.domain}/{spec.object}/{sample}"))


@dataclass
class Execution:
    sample: str
    kind: str  # main | initial | keys
    flow_name: str
    execution_id: str
    pulled_until: datetime
    files: list[Path]


def _ts(moment: datetime) -> str:
    return moment.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.000Z")  # Bulk API 2.0's form


def _value(col, i: int, version: int, moment: datetime) -> str:
    """A synthetic value in the format AppFlow's Salesforce output uses."""
    kind, precision, scale = parse_type(col.type)
    src = col.source
    if src == "Id":
        return f"a0X{i:015d}"[:18]
    if src == "IsDeleted":
        return "false"
    if src in ("SystemModstamp", "LastModifiedDate"):
        return _ts(moment)
    if src == "CreatedDate":
        return _ts(BASE_TIME - timedelta(days=90 - i))
    if src.endswith("Id") and kind == "string":
        return f"005{(i % 4) + 1:015d}"[:18]
    if kind == "boolean":
        return "true" if (i + version) % 3 == 0 else "false"
    if kind in ("int", "bigint"):
        return str(10 * i + version)
    if kind == "decimal":
        whole = max((precision or 18) - (scale or 0), 1)  # stay inside decimal(p,s)
        amount = Decimal((1000 + 37 * i + 5 * version) % (10 ** whole))
        return str(amount.quantize(Decimal(1).scaleb(-(scale or 0)))) if scale else str(int(amount))
    if kind == "date":
        return (BASE_TIME.date() + timedelta(days=i)).isoformat()
    if kind == "timestamp":
        return _ts(BASE_TIME + timedelta(hours=i))
    label = col.name.replace("_", " ").title()
    return f"{label} {i}" + (f" v{version}" if version > 1 else "")


def _rows(spec: ObjectSpec, sample: str) -> list[list[str]]:
    """The records one simulated execution writes, as raw strings in spec column order."""
    cols = spec.columns
    deleted = deleted_column(spec)

    def row(i: int, version: int, moment: datetime, *, is_deleted: bool = False, touched_from: int = 0):
        values = [_value(c, i, touched_from or version, moment) for c in cols]
        for n, c in enumerate(cols):
            if c.source in TIME_FIELDS:
                values[n] = _ts(moment)
            if c.name == deleted and is_deleted:
                values[n] = "true"
        return values

    t1, t2 = BASE_TIME + timedelta(hours=1), BASE_TIME + timedelta(days=1, hours=1)
    if sample in ("appflow_initial", "appflow_full_1"):
        return [row(i, 1, t1 - timedelta(minutes=40 - i)) for i in range(1, 41)]
    if sample == "appflow_run_2":
        out = [row(i, 2, t2 + timedelta(minutes=i)) for i in (2, 5, 9)]          # changed
        out += [row(i, 1, t2 + timedelta(minutes=i)) for i in (41, 42)]          # new
        out.append(row(7, 1, t2 + timedelta(minutes=20), touched_from=1))       # touched: same values
        if deleted:
            out.append(row(11, 1, t2 + timedelta(minutes=30), is_deleted=True))
        return out
    if sample == "appflow_full_2":
        keep = [i for i in range(1, 41) if i != 4]
        return [row(i, 2 if i in (3, 8) else 1, t2 if i in (3, 8) else t1 - timedelta(minutes=40 - i))
                for i in keep] + [row(41, 1, t2)]
    raise AppFlowError(f"unknown AppFlow sample {sample!r}")


def _write(path: Path, header: list[str], rows: list[list[str]], file_type: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if file_type == "parquet":
        import pyarrow as pa
        import pyarrow.parquet as pq

        table = pa.table({h: [r[n] if r[n] != "" else None for r in rows] for n, h in enumerate(header)})
        pq.write_table(table, path)
        return
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(header)
    w.writerows(rows)
    path.write_text(buf.getvalue(), encoding="utf-8")


def simulate(settings: Settings, spec: ObjectSpec, sample: str) -> Execution:
    """Write one simulated AppFlow execution into landing, laid out as AppFlow writes it to S3."""
    if sample not in samples(spec):
        raise AppFlowError(f"run option {sample!r} is not available for this object")
    af = spec.source.appflow_options
    kind = ("keys" if sample == "appflow_keys" else
            "initial" if sample == "appflow_initial" and flow_names(spec)["initial"] else "main")
    run_day = BASE_TIME + timedelta(days=0 if sample.endswith(("initial", "_1")) else 1)
    flow = local_flow_name(spec, kind)
    exe = execution_id(spec, sample)
    folder = local_root(settings, spec) / flow / run_day.strftime("%Y/%m/%d") / exe
    ext = "parquet" if af.file_type == "parquet" else "csv"
    if kind == "keys":
        idc = id_column(spec)
        if idc is None:
            raise AppFlowError("a keys snapshot needs the key to be the Id column")
        ids = [_value(spec.column(idc), i, 1, BASE_TIME) for i in range(1, 43) if i not in (4, 11)]
        header, rows = ["Id"], [[v] for v in ids]
    else:
        header, rows = fields(spec), _rows(spec, sample)
    path = folder / f"{exe}-part-00000.{ext}"
    _write(path, header, rows, af.file_type)
    return Execution(sample, kind, flow, exe, run_day, [path])


def executions_in_landing(settings: Settings, spec: ObjectSpec) -> list[tuple[str, Path]]:
    """Files in landing as (kind, path): the initial flow's runs first, then the main and keys flows' runs by day and
    then by when they were written, which stands in locally for the execution's data-pull end time (LUMEN reads that
    from DescribeFlowExecutionRecords)."""
    root = local_root(settings, spec)
    if not root.is_dir():
        return []
    kinds = {local_flow_name(spec, k): k for k in ("initial", "main", "keys") if flow_names(spec)[k]}
    out = []
    for path in root.rglob("*"):
        if not path.is_file() or path.suffix.lower() not in (".csv", ".parquet", ".gz"):
            continue
        rel = path.relative_to(root).parts
        kind = kinds.get(rel[0], "main") if rel else "main"
        out.append((kind, path))
    def when(kp: tuple[str, Path]) -> tuple[Any, ...]:
        day = kp[1].relative_to(root).parts[1:4]  # <flow>/<yyyy>/<mm>/<dd>/<execution id>/<file>
        return (0 if kp[0] == "initial" else 1, tuple(day), kp[1].stat().st_mtime_ns, kp[1].name)

    return sorted(out, key=when)


def _current_keys(settings: Settings, engine, spec: ObjectSpec) -> set[str]:
    """key_hash of every current datalake version (rows from before SCD2 have no flag and count as current)."""
    flag, cur = settings.scd2_flags["current"], settings.scd2("is_current")
    try:
        rows = engine.read_table(spec, "datalake")
    except Exception:  # noqa: BLE001 - no datalake table yet: nothing is current
        return set()
    return {r["key_hash"] for r in rows if r.get(cur) in (None, flag) and r.get("key_hash")}


def apply_keys(settings: Settings, spec: ObjectSpec, path: Path, engine, *, now: datetime,
               business_date: date | None = None, force: bool = False) -> dict[str, Any]:
    """Close current datalake versions whose Id the keys snapshot no longer lists (D107's key_compare), refused
    when it would close more than MAX_CLOSE_PCT of the current keys: a permissions change or a failed extract looks
    exactly like a mass delete."""
    from prism.connectors.file_csv.connector import file_sha256, read_table
    from prism.core.ledger import Ledger
    from prism.core.pipeline import FAILED, SKIPPED, SUCCEEDED, RunResult, make_batch_id
    from prism.core.run_log import log
    from prism.core.staging import key_hash

    idc = id_column(spec)
    file_hash = file_sha256(path)
    batch_id = make_batch_id(spec, file_hash, now)
    ledger = Ledger(settings.warehouse)
    result = RunResult(batch_id=batch_id, file=path.name, status=FAILED, started=now.isoformat(),
                       spec_version=spec.spec_version,
                       etl_business_date=(business_date or now.date()).isoformat(),
                       engine=getattr(engine, "name", ""))
    table = getattr(engine, "ledger_scope", "") + spec.table_name
    seen = None if force else ledger.loaded_before(table, file_hash)
    header, rows, _ = read_table(spec, path)
    if seen:
        result.status, result.message = SKIPPED, "keys snapshot already applied"
    elif idc is None or "Id" not in header:
        result.message = "the keys snapshot has no Id column, or the key is not the Id"
    else:
        at = header.index("Id")
        keys = {key_hash(spec, {idc: r[at].strip()}) for r in rows if len(r) > at and r[at].strip()}
        current_keys = _current_keys(settings, engine, spec)
        current = len(current_keys)
        close = getattr(engine, "close_missing_keys", None)
        would = len(current_keys - keys)
        if current and would * 100 > current * MAX_CLOSE_PCT:
            result.status = "stopped_tests_failed"
            result.message = (f"keys snapshot refused: it lists {len(keys)} Ids and would close {would} of {current} "
                              f"current keys, more than {MAX_CLOSE_PCT}%")
        elif close is None:
            result.message = "this engine cannot close keys"
        else:
            from prism.core.jdbc_source import close_missing_keys

            closed = close_missing_keys(engine, spec, keys, now, business_date, batch_id)
            result.status, result.message = SUCCEEDED, f"keys snapshot: {closed} record(s) deleted for good closed"
            result.rows = {"file": len(rows), "datalake": closed, "datalake_deleted": closed}
    result.finished = datetime.now(timezone.utc).isoformat()
    log(f"{path.name}: {result.status.replace('_', ' ')}: {result.message}",
        "info" if result.status in (SUCCEEDED, SKIPPED) else "warn")
    record = {"object": spec.object, "table": spec.table_name, **result.to_dict()}
    if result.status == SUCCEEDED:
        ledger.mark_loaded(table, file_hash, {"batch_id": batch_id, "file": path.name, "time": now.isoformat()})
    ledger.record_run(record)
    return result.to_dict()


def run(settings: Settings, spec: ObjectSpec, engine, *, sample: str | None, force: bool = False,
        business_date: date | None = None) -> list[dict[str, Any]]:
    """Run now for an AppFlow object: write a simulated execution when a sample is chosen, then load every
    execution in landing in data-pull order (loaded files are skipped unless force)."""
    from prism.core.pipeline import run_file
    from prism.core.run_log import log

    if sample not in (None, "landed"):
        exe = simulate(settings, spec, sample)
        log(f"AppFlow (simulated): flow {exe.flow_name} execution {exe.execution_id} wrote {len(exe.files)} file(s) "
            f"under {landing_prefix(spec)}")
        targets = [(exe.kind, p) for p in exe.files]
    else:
        targets = executions_in_landing(settings, spec)
    out = []
    for kind, path in targets:
        now = datetime.now(timezone.utc)
        if kind == "keys":
            out.append(apply_keys(settings, spec, path, engine, now=now, business_date=business_date, force=force))
            continue
        d = run_file(settings, spec, path, engine, force=force, business_date=business_date).to_dict()
        d["appflow"] = {"flow": kind, "execution_id": path.parent.name}
        out.append(d)
    return out
