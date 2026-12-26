"""What PRISM writes into a domain repository when an object is published there (D86).

For one published spec version the bundle is:

- the spec, as canonical YAML (the same text whose digest LUMEN checks before it runs);
- a job config (`prism-job/v1`, JSON): which spec by path and digest, the LUMEN release and adapter, the naming
  standard from config, sizing, and the names the deploy uses;
- an infrastructure template for that job (CloudFormation today: a Glue job for `glue_spark`, a Lambda function
  from the LUMEN image for `lambda_pyiceberg`, and for `lambda_glue_split` both: a Lambda that loads staging, started
  when a file lands, and a Glue job for the datalake of heavy batches, D97; `json_split` has the same two, and its
  Lambda splits the JSON file first, D180). Buckets, roles and the warehouse are
  parameters, never created here: shared infrastructure (often Terraform) owns them, and the domain repository
  passes them in.

Plus, once per repository and only when the repository does not have them yet, the deploy files for the link's
deploy mode (D87): a CodeBuild buildspec and a CloudFormation parameter file for an AWS CodePipeline on the base
branch, or a GitHub Actions workflow with OIDC. And, when the link asks for them, pull request checks: a GitHub
Actions workflow with no AWS access that runs PRISM's check script (kept current on every publish), cfn-lint and
LUMEN's data tests, and writes the results as `iris-evidence/v1` check results.
Rendering is pure: same spec version, registry entry and LUMEN release list, same bytes.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import yaml

from prism.core import appflow, case_proof, day_check_job, job_start, lifecycle, live_job, lumen_releases, model_history, surrogate_keys, table_format
from prism.core.config import Settings
from prism.core.domain_repos import _config
from prism.core.repo_link import GLUE_LUMEN_SINCE, GRAVITON_SINCE, JDBC_SINCE, DomainRepo, glue_release, lumen_release
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec

JOB_CONTRACT = "prism-job/v1"
GROUP_CONTRACT = "prism-run-group/v1"
MODEL_CONTRACT = "prism-model/v1"
MODEL_SPEC_CONTRACT = "prism-model-spec/v1"  # the model spec file's contract, named in the job config (D155)
# Job configs the deploy files create a stack for. Before model publish (D129) the deploy files named only the first
# two; a model job with no template (EMR Serverless) is skipped by the deploy files.
DEPLOYED_CONTRACTS = (JOB_CONTRACT, GROUP_CONTRACT, MODEL_CONTRACT)
PRE_MODEL_CONTRACTS = (JOB_CONTRACT, GROUP_CONTRACT)
LOCK_CONTRACT = "prism-lock/v1"
WORKFLOW_PATH = ".github/workflows/prism-deploy.yml"
CHECKS_WORKFLOW_PATH = ".github/workflows/prism-checks.yml"
ADAPTERS = {
    "glue_spark": {"label": "AWS Glue (Spark)", "entry_point": "lumen.entry.glue", "iac": True},
    "lambda_pyiceberg": {"label": "AWS Lambda (PyIceberg)", "entry_point": "lumen.entry.lambda_handler.handler",
                         "iac": True},
    "emr_serverless_spark": {"label": "EMR Serverless (Spark streaming)", "entry_point": "lumen.entry.emr",
                             "iac": False},
    # D112: an AppFlow flow copies a Salesforce object into landing; when AppFlow reports a finished run, the D97
    # split loads that execution (staging on the Lambda, the datalake there or on Glue by size).
    "appflow": {"label": "Amazon AppFlow, then Lambda staging and Glue (Spark) datalake for heavy runs",
                "entry_point": "lumen.entry.lambda_handler.handler", "iac": True},
    # D107: Bulk API 2.0 query windows (submit, poll and download, load) as steps in LUMEN's Lambda image. No
    # template yet (LUMEN 0.5.0), so publish refuses it rather than writing a Glue job with no Salesforce extract.
    "salesforce_bulk": {"label": "Salesforce Bulk API 2.0 windows (Lambda steps, then the split load)",
                        "entry_point": "lumen.entry.lambda_handler.handler", "iac": False},
    # D120: REST query pages for small objects, the same windows and load as Bulk; no template yet either.
    "salesforce_rest": {"label": "Salesforce REST API query windows (Lambda, then the split load)",
                        "entry_point": "lumen.entry.lambda_handler.handler", "iac": False},
    # D178, D180: a Lambda splits a large JSON file into parts of new and changed records, then the split load.
    "json_split": {"label": "Large JSON files (Lambda splits the file, then the split load)",
                   "entry_point": "lumen.entry.lambda_handler.handler", "iac": True},
    # D176: a Lambda pulls the API page by page into landing, then the D97 split loads it. No template yet (it waits
    # for LUMEN's rest_pull runner), so publish refuses it. No other adapter can read an API.
    "rest_pull": {"label": "REST API pull (Lambda, then the split load)",
                  "entry_point": "lumen.entry.lambda_handler.handler", "iac": False},
    # D97: a Lambda loads each landing file into staging; the datalake runs on the same Lambda when the batch is
    # small and on a Glue job when it is heavy. The job's entry point is the Lambda's: it is what starts a run.
    "lambda_glue_split": {"label": "AWS Lambda staging, then Glue (Spark) datalake for heavy batches",
                          "entry_point": "lumen.entry.lambda_handler.handler", "iac": True},
}
SPLIT_ADAPTER = "lambda_glue_split"
SPLIT_CONNECTORS = ("cdc", "file_csv")  # the split starts from files in landing
JSON_ADAPTER = "json_split"
# First match wins (D79's routing, without size classes yet). config.yaml runtime.routing replaces these. A rule
# whose adapter the job's LUMEN release cannot run yet is skipped (D90), so CDC objects stay on Glue until then.
DEFAULT_ROUTING = [
    {"match": {"connector": "salesforce", "api": "appflow"}, "adapter": "appflow"},
    {"match": {"connector": "salesforce", "api": "bulk_api"}, "adapter": "salesforce_bulk"},
    {"match": {"connector": "salesforce", "api": "rest_api"}, "adapter": "salesforce_rest"},
    {"match": {"connector": "salesforce", "api": "pubsub_api"}, "adapter": "emr_serverless_spark"},
    {"match": {"connector": "rest_api"}, "adapter": "rest_pull"},
    {"match": {"connector": "kafka"}, "adapter": "emr_serverless_spark"},
    {"match": {"connector": "file_json"}, "adapter": "json_split"},
    {"match": {"connector": "cdc"}, "adapter": SPLIT_ADAPTER},
    {"match": {"connector": "jdbc"}, "adapter": "glue_spark"},
]
DEFAULT_ADAPTER = "glue_spark"
# Salesforce APIs only one adapter can run: when config.yaml's own rules match none, these apply instead of the
# default, because the default Glue job has no Salesforce extract (D114).
ONLY_ADAPTER = {"appflow": "appflow", "bulk_api": "salesforce_bulk", "rest_api": "salesforce_rest"}
# The first LUMEN release that runs an adapter, as planned. Once a release comes out with the adapter, its own release
# file says so and wins (lumen_releases, D186); config.yaml runtime.adapter_since wins over both. LUMEN shipped
# lambda_glue_split in 0.2.1; Salesforce Bulk API, REST API and AppFlow are planned for 0.5.0 (D155), JSON files for
# 0.7.0 and rest_pull for 0.8.0 (D185).
ADAPTER_SINCE = {SPLIT_ADAPTER: "0.2.1", "appflow": "0.5.0", "salesforce_bulk": "0.5.0", "salesforce_rest": "0.5.0",
                 "json_split": "0.7.0", "rest_pull": "0.8.0"}
# The first LUMEN release that keeps a column in staging only (D182), proposed. A release file that names the capability
# wins (D186), and runtime.staging_only_since wins over both.
STAGING_ONLY_SINCE = "0.4.0"
STAGING_ONLY = "spec_field:staging_only"
# The first LUMEN release that writes a change list (D187), proposed. A release file that names the capability wins, and
# when 0.9.0 comes out without it the job keeps waiting. runtime.change_list_since wins over both.
CHANGE_LIST_SINCE = "0.9.0"
CHANGE_LIST = "spec_field:change_list"
# The first LUMEN release that builds only the changed rows of a model (D192), proposed: it reads the change lists, so
# it comes after them. A release file that names the capability wins, and runtime.rebuild_changed_since wins over both.
REBUILD_CHANGED_SINCE = "0.10.0"
REBUILD_CHANGED = "load_rebuild:changed"
# The first LUMEN release that writes tables in Iceberg format 3 (D198), proposed. A release file that names the capability
# wins, and runtime.table_format_since wins over both.
TABLE_FORMAT_SINCE = "0.11.0"
TABLE_FORMAT = "table_format:3"
FORMAT_3_GLUE = (5, 1)  # the first Glue version whose Spark writes it
# Adapters with no stand-in: a rule that names one is kept even when the job's LUMEN cannot run it yet, and the
# preview says which release it needs (nothing else can load what an AppFlow flow writes).
NO_FALLBACK = {"appflow", "salesforce_bulk", "salesforce_rest", "rest_pull", "json_split"}
# Adapters PRISM will not publish before the job's LUMEN release can run them: no part of an older release could load
# the object, so a merged pull request would only deploy a job that always fails (D180).
HELD_BACK = {JSON_ADAPTER}
SPLIT_LIKE = (SPLIT_ADAPTER, "appflow", JSON_ADAPTER)  # adapters whose stack is the D97 split (Lambda staging, Glue datalake)
RESOURCES = {
    "glue_spark": {"worker_type": "G.1X", "workers": 2, "timeout_minutes": 60},
    "lambda_pyiceberg": {"memory_mb": 3008, "timeout_seconds": 900, "ephemeral_storage_mb": 4096},
}
RESOURCES[SPLIT_ADAPTER] = {"lambda": dict(RESOURCES["lambda_pyiceberg"]), "glue": dict(RESOURCES["glue_spark"])}
RESOURCES["appflow"] = {"lambda": dict(RESOURCES["lambda_pyiceberg"]), "glue": dict(RESOURCES["glue_spark"])}
# Reading one large JSON file takes minutes, so this Lambda gets the longest time AWS allows, and disk for the index of
# known records (about 150 bytes a record, D180).
RESOURCES[JSON_ADAPTER] = {
    "lambda": {**RESOURCES["lambda_pyiceberg"], "timeout_seconds": 1800, "ephemeral_storage_mb": 10240},
    "glue": dict(RESOURCES["glue_spark"])}
# runtime.json_split overrides these (D180): (default, least, most).
JSON_SPLIT_LIMITS = {
    # then the Lambda saves its place and answers "more"; two minutes before AWS stops it at the latest
    "save_place_after_seconds": (1500, 60, RESOURCES[JSON_ADAPTER]["lambda"]["timeout_seconds"] - 120),
    # first load only: Lambdas that prepare one part each; an account runs 1,000 at the same time for all its jobs
    "parts_at_the_same_time": (20, 1, 100),
}
JSON_PART_MB = 256  # the largest part on AWS: its rows have to fit in the Lambda's memory
MORE_EXIT_CODE = 42  # lumen-launch ends with it when there is more to do, and Control-M runs the job again (D107)
# When the datalake step stays on the Lambda (D97). The batch limits default to the small size class (D81,
# runtime.size_classes.small), which is already set at a third of the Lambda limits; runtime.split overrides any.
SPLIT_DEFAULTS: dict[str, Any] = {
    "datalake_on_lambda": {"max_input_mb": 256, "max_rows_in": 2_000_000, "max_target_rows": 5_000_000},
    "whole_run_on_glue_above_mb": 512,  # a file bigger than this is not staged on the Lambda: Glue loads both layers
    "catch_up_minutes": 30,             # file arrival only (D113): how often the Lambda looks for work a lost event
                                        # or a busy job left; 0 = never
}
GENERATED = "Generated by PRISM. Do not edit by hand: change the spec in PRISM and publish it again."


class BundleError(ValueError):
    """The object cannot be rendered for this domain repository; the message is safe to show."""


@dataclass
class BundleFile:
    path: str
    content: str
    kind: str  # spec | group_spec | model_spec | job | group_job | model_job | infra | lock | workflow | buildspec | parameters | checks | check_script
    bootstrap: bool = False  # written only when the repository lacks the file
    # Earlier PRISM renderings of a bootstrap file: a repository still holding one of them, unedited, gets the
    # current one (the domain team never changed it), for example the buildspec from before run groups (D91).
    legacy: list[str] = field(default_factory=list)
    # Why PRISM writes a file that is not the object's or group's own, for example a run group's job config that
    # names this spec (D92); shown beside the file in the preview.
    note: str | None = None
    # Written only alongside the object's or group's own changes, never as the sole reason for a pull request, for
    # example ArchiveUri added to the repository's parameter file (D93).
    rides_along: bool = False

    def as_dict(self) -> dict[str, Any]:
        return {"path": self.path, "kind": self.kind, "bootstrap": self.bootstrap, "content": self.content}


@dataclass
class Bundle:
    domain: str
    system: str
    object: str
    version: int
    digest: str
    adapter: str
    reason: str
    lumen_version: str
    files: list[BundleFile] = field(default_factory=list)
    job: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    lumen_source: str = "domain"  # "job": this job's own LUMEN pin; "domain": the link's default (D96)
    blocked: bool = False  # the picked adapter cannot run this source (D97)

    @property
    def publishable(self) -> bool:
        return ADAPTERS[self.adapter]["iac"] and not self.blocked

    @property
    def refusal(self) -> str | None:
        """Why it cannot be published. render writes the reason first, before the notes."""
        return self.warnings[0] if not self.publishable and self.warnings else None

    @property
    def job_path(self) -> str:
        return next(f.path for f in self.files if f.kind == "job")


# Routing -------------------------------------------------------------------------------------------------------

def _facts(spec: ObjectSpec) -> dict[str, Any]:
    src = spec.source
    return {"connector": src.connector, "api": getattr(src, "api", None), "system": src.system,
            "domain": spec.domain, "object": spec.object}


def _matches(rule: dict[str, Any], facts: dict[str, Any]) -> bool:
    for key, want in (rule.get("match") or {}).items():
        allowed = want if isinstance(want, list) else [want]
        if facts.get(key) not in allowed:
            return False
    return True


def adapter_since(settings: Settings) -> dict[str, str]:
    """The first LUMEN release that runs each adapter that needs one (D97): config's own number, else what the
    releases say, else the planned number (D186)."""
    out = {name: lumen_releases.since(settings, f"runner:{name}", planned) for name, planned in ADAPTER_SINCE.items()}
    extra = (_config(settings).get("runtime") or {}).get("adapter_since")
    if isinstance(extra, dict):
        out.update({str(k): str(v) for k, v in extra.items() if k in ADAPTERS and v})
    return out


def lacks_adapter(settings: Settings, adapter: str, lumen_version: str | None) -> str | None:
    """The first release that runs `adapter` when `lumen_version` is older than it, else None."""
    since = adapter_since(settings).get(adapter)
    if since and lumen_version and lumen_release(lumen_version) < lumen_release(since):
        return since
    return None


def _standards_since(settings: Settings) -> str:
    """The first LUMEN release that knows staging-only columns and renamed standard columns (D182)."""
    return str((_config(settings).get("runtime") or {}).get("staging_only_since")
               or lumen_releases.first_with(settings, STAGING_ONLY) or STAGING_ONLY_SINCE)


def earlier_columns(settings: Settings, lumen_version: str) -> dict[str, Any]:
    """The names the standard columns had before, so that a job renames them in the tables it finds (D182). Only
    there once a name changed, and only for a release that knows the setting."""
    if not settings.earlier_columns or lumen_release(lumen_version) < lumen_release(_standards_since(settings)):
        return {}
    return {"earlier_columns": {k: list(v) for k, v in settings.earlier_columns.items()}}


def standard_names(job: dict[str, Any]) -> tuple[dict[str, str], dict[str, str]]:
    """The load and history column names a job config uses."""
    held = job.get("settings") or {}
    return held.get("landing_columns") or {}, (held.get("scd2") or {}).get("columns") or {}


def with_standard_names(settings: Settings, job: dict[str, Any]) -> dict[str, Any]:
    """The job config with the names in use now, for its own LUMEN release (D182)."""
    held = {k: v for k, v in (job.get("settings") or {}).items() if k != "earlier_columns"}
    version = (job.get("lumen") or {}).get("version") or "0"
    return {**job, "settings": {**held, "landing_columns": dict(settings.landing_columns),
                                "scd2": {**(held.get("scd2") or {}), "columns": dict(settings.scd2_columns)},
                                **earlier_columns(settings, version)}}


def renamed_reason(settings: Settings, job: dict[str, Any], before: dict[str, Any]) -> str | None:
    """Why a job config cannot replace the one in the repository (D182), else None: its standard columns have new
    names, and its LUMEN release cannot rename them in the tables it already loaded."""
    since, version = _standards_since(settings), (job.get("lumen") or {}).get("version") or "0"
    if standard_names(job) == standard_names(before) or lumen_release(version) >= lumen_release(since):
        return None
    return (f"The names of standard columns changed after {job.get('object') or job.get('group')} was published. LUMEN "
            f"can rename them in its tables from release {since}, and this job uses {version}. So it cannot be "
            "published yet. Use that release, or change the names back in Settings > Standards.")


def staging_only_reason(settings: Settings, specs: list[ObjectSpec], lumen_version: str) -> str | None:
    """Why specs with columns that stay in staging cannot be published on this LUMEN release (D182), else None: an
    older release refuses the setting, or would send those columns to the datalake."""
    names = [s.object for s in specs
             if any(c.staging_only for c in [*s.columns, *(c for t in s.child_tables for c in t.columns)])]
    since = _standards_since(settings)
    if not names or lumen_release(lumen_version) >= lumen_release(since):
        return None
    return (f"Some columns of {', '.join(names)} stay in staging only. LUMEN can do this from release {since}, and "
            f"this job uses {lumen_version}. So it cannot be published yet. It still runs in PRISM.")


def change_list_reason(settings: Settings, specs: list[ObjectSpec], lumen_version: str) -> str | None:
    """Why specs with a change list cannot be published on this LUMEN release (D187), else None: an older release
    does not write the list, so a model that reads it would miss every change."""
    names = [s.object for s in specs if s.datalake.change_list]
    since = str((_config(settings).get("runtime") or {}).get("change_list_since")
                or lumen_releases.since(settings, CHANGE_LIST, CHANGE_LIST_SINCE))
    if not names or lumen_release(lumen_version) >= lumen_release(since):
        return None
    return (f"The change list is on for {', '.join(names)}. LUMEN can write it from release {since}, and this job uses "
            f"{lumen_version}. So it cannot be published yet. It still runs in PRISM. To publish now, turn the change "
            "list off.")


def table_format_reason(settings: Settings, names: list[str], lumen_version: str) -> str | None:
    """Why tables in Iceberg format 3 cannot be published on this LUMEN release (D198), else None: an older release refuses
    the setting, or would make the tables in format 2."""
    since = str((_config(settings).get("runtime") or {}).get("table_format_since")
                or lumen_releases.since(settings, TABLE_FORMAT, TABLE_FORMAT_SINCE))
    if not names or lumen_release(lumen_version) >= lumen_release(since):
        return None
    return (f"{', '.join(names)} asks for Iceberg table format 3. LUMEN can write it from release {since}, and this job uses "
            f"{lumen_version}. So it cannot be published yet. It still runs in PRISM. To publish now, choose format 2.")


def format_3_reasons(settings: Settings, spec: Any, repo: DomainRepo, adapter: str) -> list[str]:
    """Why an object or a model whose tables are, or may be, in Iceberg format 3 cannot be published with this engine and
    link (D198): the engine cannot write them, or a model reads them in an Athena step."""
    why = table_format.why(settings, spec)
    if why is None:
        return []
    out = []
    if adapter == "lambda_pyiceberg":
        out.append(f"{why}. {ADAPTERS[adapter]['label']} can write only format 2. Pick an engine that runs Spark.")
    elif adapter in ("glue_spark", GROUP_ADAPTER, *SPLIT_LIKE) and glue_release(repo.glue_version) < FORMAT_3_GLUE:
        out.append(f"{why}. Glue can write it from version {'.'.join(map(str, FORMAT_3_GLUE))}, and this link runs Glue "
                   f"{repo.glue_version}. Set a later Glue version on the link.")
    kind, names = ("object", {s.object for s in (spec, *spec.child_specs())}) if isinstance(spec, ObjectSpec) else \
        ("model", {spec.model})
    if models := table_format.athena_models(settings, spec.domain, kind, names):
        out.append(f"{why}. Athena cannot read that, and an Athena step reads it in {', '.join(models)}. Run that step in "
                   "Spark.")
    return out


def day_check_block(block: dict[str, Any] | None) -> dict[str, Any]:
    """The end of day check of a job config, with its own digest (D210). Nothing without the setting, so any other job config
    stays as it is."""
    return {"day_check": with_digest(block)} if block else {}


def day_check_notes(settings: Settings, specs: list[Any], blocks: list[dict[str, Any] | None], lumen_version: str) -> list[str]:
    """The block is written for every release. A release file that names the capability wins over the proposed release, and
    runtime.day_check_since wins over both."""
    since = str((_config(settings).get("runtime") or {}).get("day_check_since")
                or lumen_releases.since(settings, day_check_job.CAPABILITY, day_check_job.SINCE))
    return day_check_job.notes(settings, specs, blocks, since, lumen_release(lumen_version) < lumen_release(since), lumen_version)


def spec_reasons(settings: Settings, specs: list[ObjectSpec], lumen_version: str) -> list[str]:
    """What these specs ask for that the LUMEN release cannot do."""
    found = (staging_only_reason(settings, specs, lumen_version), change_list_reason(settings, specs, lumen_version),
             table_format_reason(settings, [s.object for s in specs if table_format.wants(s)], lumen_version))
    return [r for r in found if r]


def split_settings(settings: Settings) -> dict[str, Any]:
    """The split's limits (D97): runtime.split from config, else the small size class, else SPLIT_DEFAULTS."""
    runtime = _config(settings).get("runtime") or {}
    small = ((runtime.get("size_classes") or {}).get("small") or {})
    split = runtime.get("split") or {}
    on_lambda = dict(SPLIT_DEFAULTS["datalake_on_lambda"])
    for source in (small, split.get("datalake_on_lambda") or {}):
        for key in on_lambda:
            value = source.get(key) if isinstance(source, dict) else None
            if isinstance(value, int) and not isinstance(value, bool) and value > 0:
                on_lambda[key] = value
    out: dict[str, Any] = {"datalake_on_lambda": on_lambda}
    for key in ("whole_run_on_glue_above_mb", "catch_up_minutes"):
        value = split.get(key)
        ok = isinstance(value, int) and not isinstance(value, bool) and (value >= 0 if key == "catch_up_minutes"
                                                                          else value > 0)
        out[key] = value if ok else SPLIT_DEFAULTS[key]
    if out["catch_up_minutes"]:
        out["catch_up_minutes"] = max(5, min(1440, out["catch_up_minutes"]))
    return out


def routing_rules(settings: Settings) -> tuple[list[dict[str, Any]], str]:
    runtime = _config(settings).get("runtime") or {}
    rules = runtime.get("routing")
    default = str(runtime.get("default") or DEFAULT_ADAPTER)
    if not isinstance(rules, list):
        rules = DEFAULT_ROUTING
    rules = [r for r in rules if isinstance(r, dict) and r.get("adapter") in ADAPTERS
             and not set((r.get("match") or {})) - {"connector", "api", "system", "domain", "object"}]
    return rules, default if default in ADAPTERS else DEFAULT_ADAPTER


def route(settings: Settings, spec: ObjectSpec, picked: str | None = None, picked_by: str | None = None,
          lumen_version: str | None = None) -> tuple[str, str]:
    """The adapter for this spec and why, as a sentence. A person's pick wins over the rules. A rule whose adapter
    the job's LUMEN release cannot run yet is skipped, and the reason says so (D90, D97)."""
    if picked:
        if picked not in ADAPTERS:
            raise BundleError(f"unknown adapter {picked!r}; one of {sorted(ADAPTERS)}")
        return picked, f"picked by {picked_by or 'the publisher'} at publish"
    facts = _facts(spec)
    rules, default = routing_rules(settings)
    skipped = []
    for n, rule in enumerate(rules, start=1):
        if _matches(rule, facts):
            since = lacks_adapter(settings, rule["adapter"], lumen_version)
            if since and rule["adapter"] not in NO_FALLBACK:
                skipped.append(f"rule {n} ({rule['adapter']}) skipped: it needs LUMEN {since}, the job is on "
                               f"{lumen_version}")
                continue
            what = ", ".join(f"{k} {v}" for k, v in (rule.get("match") or {}).items())
            return rule["adapter"], "; ".join(skipped + [f"{what} -> {rule['adapter']} (routing rule {n})"])
    if facts["connector"] == "file_json":  # the Glue job reads CSV; only the split opens JSON records (D178)
        return "json_split", "; ".join(skipped + ["connector file_json: no rule matched; only json_split runs it"])
    if facts["connector"] == "rest_api":
        return "rest_pull", "; ".join(skipped + ["connector rest_api: only rest_pull reads an API -> rest_pull"])
    only = ONLY_ADAPTER.get(facts.get("api") or "") if facts["connector"] == "salesforce" else None
    if only:
        return only, "; ".join(skipped + [f"connector salesforce, api {facts['api']}: no rule matched; only {only} "
                                          f"runs it -> {only}"])
    return default, "; ".join(skipped + [f"connector {facts['connector']}: no rule matched -> default {default}"])


# Names ---------------------------------------------------------------------------------------------------------

def resource_name(domain: str, system: str, obj: str, limit: int | None = None) -> str:
    """Base name of a job's stack and resources, without the environment prefix. Glue job names (255) and stack
    names (128) need no limit; a Lambda function name allows 64 characters, so for Lambda the base is held to 48,
    with a short hash when cut, to leave room for an environment prefix such as "preprod-"."""
    name = "-".join(["prism", domain, system, obj]).replace("_", "-").lower()
    if limit is None or len(name) <= limit:
        return name
    digest = hashlib.sha1(name.encode()).hexdigest()[:8]
    return f"{name[:limit - 9].rstrip('-')}-{digest}"


LAMBDA_NAME_LIMIT = 48


def spec_digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


# Database connections (D99) -------------------------------------------------------------------------------------

def connection_refs(settings: Settings, domain: str, connector: str = "jdbc") -> dict[str, str]:
    """Each system's connection_ref in the domain spec (the secret name in AWS), by system name: the
    connection_ref of its JDBC method (D104), or of its Salesforce method (D110)."""
    from prism.core import catalog

    try:
        systems = catalog.load_domain(settings, domain).source_systems
    except Exception:  # a domain that cannot be read renders without references; the preview says so
        return {}
    refs = {s.name: ref for s in systems if (ref := s.connection_ref_for(connector))}
    if connector == "salesforce":  # named connections (D124) as "<system>/<name>"
        for s in systems:
            for c in ((s.method("salesforce").connections or []) if s.method("salesforce") else []):
                refs[f"{s.name}/{c.name}"] = c.connection_ref
    return refs


def connection_block(spec: ObjectSpec, repo: DomainRepo, refs: dict[str, str]) -> dict[str, Any] | None:
    """What a jdbc job needs to reach its database in AWS (D99): `ref`, the name of the Secrets Manager secret that
    holds the connection (the system's connection_ref, the same name PRISM reads from .env locally), and
    `glue_connection`, the Glue connection the job attaches for its network path (None: no connection, so only a
    database reachable from the internet). Credentials are never in the job config."""
    if spec.source.connector != "jdbc":
        return None
    system = spec.source.system
    return {"ref": refs.get(system), "glue_connection": repo.glue_connections.get(system)}


def salesforce_block(settings: Settings, spec: ObjectSpec, refs: dict[str, str]) -> dict[str, Any] | None:
    """What a Salesforce job needs to sign in (D110): `connection.ref`, the Secrets Manager secret holding the
    connection JSON (the method's connection_ref, the same name PRISM reads from .env locally), and the REST
    `api_version` the job's queries use (D107). Credentials are never in the job config."""
    if spec.source.connector != "salesforce":
        return None
    from prism.core.salesforce_source import api_version

    key = f"{spec.source.system}/{spec.source.connection}" if spec.source.connection else spec.source.system
    return {"connection": {"ref": refs.get(key)}, "api_version": api_version(settings)}


def salesforce_notes(jobs: list[dict[str, Any]]) -> list[str]:
    """What the publish preview says about Salesforce jobs (D110): the secret they read, or that none is named."""
    sf = [j for j in jobs if j.get("salesforce")]
    if not sf:
        return []
    out = []
    no_ref = sorted({j["system"] for j in sf if not j["salesforce"]["connection"].get("ref")})
    if no_ref:
        out.append(f"{', '.join(no_ref)} has no Salesforce connection_ref, so the job cannot name the Secrets "
                   "Manager secret that holds its sign-in.")
    refs = sorted({j["salesforce"]["connection"]["ref"] for j in sf if j["salesforce"]["connection"].get("ref")})
    if refs:
        out.append(f"In AWS the job signs in to Salesforce with the Secrets Manager secret {', '.join(refs)}: the "
                   "same JSON as the local connection (flow, instance_url, client_id and the flow's secret). The job "
                   "role needs secretsmanager:GetSecretValue on it.")
    return out


def _glue_connections(names: list[str | None]) -> dict[str, Any] | None:
    """The Glue job's Connections property for these connection names (${Environment} filled in), or None."""
    unique = sorted({n for n in names if n})
    if not unique:
        return None
    return {"Connections": [_sub(n) if "${" in n else n for n in unique]}


def connection_notes(settings: Settings, repo: DomainRepo, adapter: str, jobs: list[dict[str, Any]],
                     lumen_version: str | None = None) -> list[str]:
    """What the publish preview says about the database jobs in this publish (D99): a missing Glue connection or
    secret name, and whether the pinned LUMEN runs JDBC yet. `jobs` are (member) job configs with a connection."""
    db = [j for j in jobs if j.get("connection")]
    if not db:
        return []
    out = []
    systems = sorted({j["system"] for j in db})
    no_ref = sorted({j["system"] for j in db if not j["connection"].get("ref")})
    no_conn = sorted({j["system"] for j in db if not j["connection"].get("glue_connection")})
    if no_ref:
        out.append(f"{', '.join(no_ref)} has no connection_ref, so the job cannot name the Secrets Manager secret "
                   "that holds its database connection.")
    if adapter == "lambda_pyiceberg":
        out.append("PRISM attaches Glue connections to Glue jobs only: this Lambda function gets no network path "
                   "to the database.")
    elif no_conn:
        out.append(f"No Glue connection for {', '.join(no_conn)} on this repository link, so the Glue job can "
                   "reach only a database open to the internet. Set one under Glue connections in Edit domain "
                   "to reach a database inside a VPC.")
    refs = sorted({j["connection"]["ref"] for j in db if j["connection"].get("ref")})
    if refs:
        out.append(f"In AWS the job reads its database connection from the Secrets Manager secret "
                   f"{', '.join(refs)}; the job role needs secretsmanager:GetSecretValue on it.")
    version = lumen_version or repo.lumen_version
    since = lumen_releases.since(settings, "source_type:jdbc", ".".join(str(n) for n in JDBC_SINCE))
    if lumen_release(version) < lumen_release(since):
        when = "from" if lumen_releases.first_with(settings, "source_type:jdbc") else "planned for"
        out.append(f"LUMEN {version} does not run JDBC extracts yet ({when} {since}): the job for "
                   f"{', '.join(systems)} deploys, but a run fails until it runs on that release.")
    return out


# Rendering -----------------------------------------------------------------------------------------------------

def _version_meta(settings: Settings, spec: ObjectSpec) -> dict[str, Any]:
    for v in lifecycle.published_versions(settings, spec.domain, spec.object):
        if v["version"] == spec.spec_version:
            return {"by": v.get("approved_by"), "at": v.get("published_at")}
    return {"by": None, "at": None}  # the repo baseline: version 1 as committed


def column_settings(settings: Settings) -> dict[str, Any]:
    """The landing and history column names from config.yaml, in every job config LUMEN reads: an object job writes
    them, and a run group or a model reads an object's table by them (current rows, batch and load time)."""
    open_end = settings.scd2_open_end.isoformat() if settings.scd2_open_end else None
    return {"landing_columns": dict(settings.landing_columns),
            "scd2": {"columns": dict(settings.scd2_columns), "flags": dict(settings.scd2_flags), "open_end": open_end}}


def job_config(settings: Settings, spec: ObjectSpec, repo: DomainRepo, *, spec_path: str, infra_path: str,
               digest: str, adapter: str, reason: str, lumen_version: str | None = None,
               refs: dict[str, str] | None = None, start: str = "orchestrator",
               datalake_every: int | None = None) -> dict[str, Any]:
    system = spec.source.system
    stack = resource_name(spec.domain, system, spec.object)
    name = resource_name(spec.domain, system, spec.object,
                         LAMBDA_NAME_LIMIT if adapter in ("lambda_pyiceberg", *SPLIT_LIKE) else None)
    deploy = {"iac": repo.iac, "template": infra_path, "stack": stack, "resource_name": name}
    extra: dict[str, Any] = {}
    if adapter in SPLIT_LIKE:
        deploy["datalake_job_name"] = f"{stack}-datalake"
        extra["split"] = split_block(settings, spec, start, datalake_every)
    if adapter == JSON_ADAPTER and spec.is_json:
        del extra["split"]["whole_run_on_glue_above_mb"]  # Glue loads staged rows; it never opens the JSON file
        extra["json"] = json_block(settings, spec)
    if adapter == "appflow" and appflow.is_appflow(spec):
        # A finished AppFlow run starts the load (D112), not the orchestrator, so it gets D113's alerts.
        extra["split"]["trigger"] = {**appflow.split_trigger(spec),
                                     "catch_up_minutes": split_settings(settings)["catch_up_minutes"],
                                     "alerts": {"topic_parameter": "AlertTopicArn"}}
        extra["appflow"] = appflow.job_block(spec, repo)
    resources = glue_resources(RESOURCES.get(adapter, {}), repo)
    connection = connection_block(spec, repo, refs if refs is not None else connection_refs(settings, spec.domain))
    salesforce = salesforce_block(settings, spec, connection_refs(settings, spec.domain, "salesforce"))
    return {
        "contract": JOB_CONTRACT,
        "description": GENERATED,
        "object_key": f"{spec.domain}.{system}.{spec.object}",
        "domain": spec.domain,
        "system": system,
        "object": spec.object,
        "connector": spec.source.connector,
        # Only jdbc jobs carry it (D99), so a file job's config keeps the shape LUMEN 0.1.0 accepts.
        **({"connection": connection} if connection else {}),
        # Only Salesforce jobs carry it (D110), for the same reason.
        **({"salesforce": salesforce} if salesforce else {}),
        "spec": {"version": spec.spec_version, "path": spec_path, "digest": digest},
        "lumen": {"version": lumen_version or repo.lumen_version, "adapter": adapter,
                  "entry_point": ADAPTERS[adapter]["entry_point"]},
        "routing": {"adapter": adapter, "reason": reason},
        "settings": {**column_settings(settings), **earlier_columns(settings, lumen_version or repo.lumen_version)},
        "resources": {k: dict(v) if isinstance(v, dict) else v for k, v in resources.items()},
        **extra,
        **day_check_block(day_check_job.object_block(settings, spec)),
        "deploy": deploy,
        "schedule": {"orchestrator": "external", "freshness_tier": spec.freshness_tier},
        "published": {"spec_version": spec.spec_version, **_version_meta(settings, spec)},
    }


def landing_key_filter(spec: ObjectSpec) -> dict[str, str]:
    """The EventBridge filter on the S3 object key for this object's landing files: the spec's location plus its
    file pattern as a wildcard when the pattern uses only `*`, else the location as a prefix (EventBridge's
    wildcard knows no `?` or `[...]`)."""
    location = str(getattr(spec.source, "location", "") or "").lstrip("/")
    if location and not location.endswith("/"):
        location += "/"
    pattern = str(getattr(spec.source, "file_pattern", "") or "")
    if pattern and not set(pattern) & set("?[]{}\\"):
        return {"wildcard": location + pattern}
    return {"prefix": location}


def split_block(settings: Settings, spec: ObjectSpec, start: str = "orchestrator",
                datalake_every: int | None = None) -> dict[str, Any]:
    """The `split` section of a lambda_glue_split job config (D97): which step runs where, when LUMEN keeps the
    datalake on the Lambda, and how the Lambda starts (D113): invoked by the orchestrator (the default), or by a new
    landing file, with a catch-up schedule and failure alerts. Only this adapter's job configs carry it, and only
    LUMEN releases that run the adapter read them, so job configs for the other adapters keep their LUMEN 0.1.0
    shape. `datalake_every` is the clock of the datalake step (D213): in between, the rows wait in staging."""
    limits = split_settings(settings)
    trigger: dict[str, Any] = {"start": start, "landing": {"bucket_parameter": "LandingBucket"}}
    if start == "file_arrival":
        trigger.update({"file_arrival": {"key": landing_key_filter(spec), "bucket_parameter": "LandingBucket"},
                        "catch_up_minutes": limits["catch_up_minutes"],
                        "alerts": {"topic_parameter": "AlertTopicArn"}})
    downstream = ["datalake"] + (["base"] if spec.base.enabled else [])
    on_lambda = dict(limits["datalake_on_lambda"])
    if table_format.why(settings, spec):  # a Lambda cannot write format 3, so no load is small enough for it (D198)
        on_lambda = dict.fromkeys(on_lambda, 0)
    return {
        "staging": {"adapter": "lambda_pyiceberg", "entry_point": ADAPTERS["lambda_pyiceberg"]["entry_point"],
                    "layers": ["staging"]},
        "datalake": {"adapter": "glue_spark", "entry_point": ADAPTERS["glue_spark"]["entry_point"],
                     "layers": downstream, "on_lambda_when": on_lambda,
                     **({"every_minutes": datalake_every} if datalake_every else {})},
        "whole_run_on_glue_above_mb": limits["whole_run_on_glue_above_mb"],
        "trigger": trigger,
    }


def json_block(settings: Settings, spec: ObjectSpec) -> dict[str, Any]:
    """The `json` section of a json_split job config (D180): how the Lambda splits the file, where its parts and its
    index of known records are kept, when it saves its place, and how a first load runs. The parts and the index are
    outside the object's landing folder, so the object's file pattern never picks one up."""
    from prism.core import json_source

    given = (_config(settings).get("runtime") or {}).get("json_split")
    limits = {}
    for key, (default, least, most) in JSON_SPLIT_LIMITS.items():
        value = given.get(key) if isinstance(given, dict) else None
        ok = isinstance(value, int) and not isinstance(value, bool) and value > 0
        limits[key] = min(most, max(least, value)) if ok else default
    part_records, part_bytes = json_source.part_limits(settings)
    folder = f"_prism/json/{spec.domain}/{spec.source.system}/{spec.object}"
    return {
        "landing": {"bucket_parameter": "LandingBucket"},
        "split": {"part_records": part_records, "part_mb": min(JSON_PART_MB, part_bytes // 2**20), "parts_prefix": f"{folder}/parts/",
                  "index_key": f"{folder}/index.db"},
        "save_place_after_seconds": limits["save_place_after_seconds"],
        "more_exit_code": MORE_EXIT_CODE,
        "first_load": {"when": "tables_empty", "parts_at_the_same_time": limits["parts_at_the_same_time"]},
    }


def _sub(text: str) -> dict[str, str]:
    return {"Fn::Sub": text}


def _ref(name: str) -> dict[str, str]:
    return {"Ref": name}


# Every template takes the same parameters, so one parameter file (a CodePipeline template configuration) serves
# every stack in the repository; a parameter a job does not use has an empty default.
COMMON_PARAMETERS = {
    "Environment": {"Type": "String", "Default": "dev", "AllowedPattern": "^[a-z][a-z0-9]{0,14}$",
                    "Description": "Environment name; prefixes every resource name"},
    "JobRoleArn": {"Type": "String", "Description": "IAM role the job runs as (owned by shared infrastructure)"},
    "DomainArtifactUri": {"Type": "String",
                          "Description": "s3:// prefix where the deploy workflow uploads this repository's specs and job configs"},
    "WarehouseUri": {"Type": "String", "Description": "s3:// location of the Iceberg warehouse"},
    "LumenArtifactBucket": {"Type": "String", "Default": "",
                            "Description": "S3 bucket holding LUMEN's Glue releases (Glue jobs)"},
    "LumenImageUri": {"Type": "String", "Default": "",
                      "Description": "ECR repository URI of LUMEN's Lambda image, without a tag (Lambda jobs)"},
    # D93: where LUMEN moves each landing file once it is loaded or skipped as already loaded. A value per domain
    # and environment, like WarehouseUri, so it is a stack parameter and never in the job config (LUMEN 0.1.0's
    # job config model refuses unknown fields). Empty: no --archive_uri argument, and files stay in landing.
    "ArchiveUri": {"Type": "String", "Default": "",
                   "AllowedPattern": "^(s3://[a-z0-9][a-z0-9.-]{1,61}[a-z0-9](/.*)?)?$",
                   "ConstraintDescription": "an s3:// location such as s3://bucket/archive, or empty",
                   "Description": "Optional s3:// location LUMEN moves loaded landing files to (Glue jobs, "
                                  "LUMEN 0.1.1 and later); empty = files stay in landing"},
    # D97: the bucket landing files arrive in, where a Lambda staging job looks for them. Per environment like
    # WarehouseUri, so a stack parameter. For a job that starts when a file lands (D113) it is also the bucket the
    # file-arrival rule watches; empty = no rule.
    "LandingBucket": {"Type": "String", "Default": "",
                      "AllowedPattern": "^([a-z0-9][a-z0-9.-]{1,61}[a-z0-9])?$",
                      "ConstraintDescription": "an S3 bucket name (no s3://), or empty",
                      "Description": "S3 bucket the landing files arrive in (Lambda staging jobs, D97). For a job "
                                     "that starts when a file lands (D113), the bucket its EventBridge rule watches"},
    # D113: the SNS topic the operations team receives, for jobs no orchestrator watches (file-arrival starts). A
    # Lambda that fails after its retries and a failed datalake Glue run publish there. Empty: no alerts.
    "AlertTopicArn": {"Type": "String", "Default": "",
                      "AllowedPattern": "^(arn:aws[a-z-]*:sns:[a-z0-9-]+:[0-9]{12}:[A-Za-z0-9_-]{1,256})?$",
                      "ConstraintDescription": "an SNS topic ARN, or empty",
                      "Description": "Optional SNS topic for failure alerts of jobs that start when a file lands "
                                     "(D113); the operations team subscribes to it"},
}
PARAMETER_NAMES = list(COMMON_PARAMETERS)
REQUIRED_PARAMETERS = ["JobRoleArn", "DomainArtifactUri", "WarehouseUri"]
# The Glue job passes --archive_uri only when ArchiveUri is set, so a job without it runs exactly as before (D93).
ARCHIVE_CONDITIONS = {"HasArchiveUri": {"Fn::Not": [{"Fn::Equals": [{"Ref": "ArchiveUri"}, ""]}]}}
ARCHIVE_ARGUMENT = {"Fn::If": ["HasArchiveUri", {"Ref": "ArchiveUri"}, {"Ref": "AWS::NoValue"}]}


# What each Glue 6 version runs, for the publish note (AWS Glue migration guides, checked 2026-12-10).
GLUE_RUNTIMES = {"6.0": "Spark 4.1.1, Python 3.13", "6.1": "Spark 4.1.3, Python 3.14"}


def glue_resources(resources: dict[str, Any], repo: DomainRepo) -> dict[str, Any]:
    """A copy of a job's resources with every Glue worker size (also the split's nested `glue` block) written as the
    link's WorkerType, so the job config and the template agree: G.1X.GRAVITON on Glue 6.0+ Graviton links (D135)."""
    out: dict[str, Any] = {}
    for key, value in resources.items():
        if isinstance(value, dict):
            out[key] = glue_resources(value, repo)
        elif key == "worker_type" and isinstance(value, str):
            out[key] = repo.glue_worker_type(value)
        else:
            out[key] = value
    return out


def glue_notes(repo: DomainRepo, adapter: str, lumen_version: str | None = None) -> list[str]:
    """What the publish preview says about the Glue version (D135, D155): each Glue 6 version has a first LUMEN
    release tested on it, and Glue 6 runs Spark 4.1 with ANSI mode on. `lumen_version` is the job's own release
    when it has one."""
    runs_glue = adapter in ("glue_spark", GROUP_ADAPTER, *SPLIT_LIKE)
    if not runs_glue or glue_release(repo.glue_version) < GRAVITON_SINCE:
        return []
    first = GLUE_LUMEN_SINCE.get(repo.glue_version) or max(GLUE_LUMEN_SINCE.values())
    version = lumen_version or repo.lumen_version
    if lumen_release(version) >= first:
        return []
    since = ".".join(str(n) for n in first)
    workers = (" on Graviton (arm64) workers; set Glue workers to x86 on the link if a library has no arm64 build"
               if repo.graviton() else "")
    runtime = GLUE_RUNTIMES.get(repo.glue_version)
    return [f"This link runs Glue {repo.glue_version}{f' ({runtime})' if runtime else ''}{workers}. LUMEN {since} is "
            f"the first release tested on Glue {repo.glue_version}, and this job is on LUMEN {version}. Pin {since} "
            f"or later, or set an older Glue version on the link until then."]


LANDING_CONDITIONS = {"HasLandingBucket": {"Fn::Not": [{"Fn::Equals": [{"Ref": "LandingBucket"}, ""]}]}}
ALERT_CONDITIONS = {"HasAlertTopic": {"Fn::Not": [{"Fn::Equals": [{"Ref": "AlertTopicArn"}, ""]}]}}


def render_cloudformation(job: dict[str, Any], repo: DomainRepo, job_path: str) -> str:
    adapter = job["lumen"]["adapter"]
    version = job["lumen"]["version"]  # the job's own release (D96), which may differ from the link's default
    name = job["deploy"]["resource_name"]
    res = job["resources"]
    tags = {"prism:domain": job["domain"], "prism:system": job["system"], "prism:object": job["object"],
            "prism:spec-version": str(job["spec"]["version"]), "lumen:version": version, "lumen:adapter": adapter}
    params = dict(COMMON_PARAMETERS)
    job_config_uri = _sub("${DomainArtifactUri}/" + job_path)
    if adapter == "glue_spark":
        resources = {"Job": {"Type": "AWS::Glue::Job", "Properties": {
            "Name": _sub("${Environment}-" + name),
            "Description": f"{job['object_key']} v{job['spec']['version']} on LUMEN {version}. {GENERATED}",
            "Role": _ref("JobRoleArn"),
            "GlueVersion": repo.glue_version,
            "WorkerType": res["worker_type"],
            "NumberOfWorkers": res["workers"],
            "Timeout": res["timeout_minutes"],
            "ExecutionProperty": {"MaxConcurrentRuns": 1},
            "Command": {"Name": "glueetl", "PythonVersion": "3",
                        "ScriptLocation": _sub(f"s3://${{LumenArtifactBucket}}/lumen/{version}/glue/lumen_glue_entry.py")},
            "DefaultArguments": {
                "--additional-python-modules": _sub(
                    f"s3://${{LumenArtifactBucket}}/lumen/{version}/glue/lumen-{version}-py3-none-any.whl"),
                "--datalake-formats": "iceberg",
                "--enable-continuous-cloudwatch-log": "true",
                "--job_config_uri": job_config_uri,
                "--environment": _ref("Environment"),
                "--warehouse_uri": _ref("WarehouseUri"),
                "--archive_uri": ARCHIVE_ARGUMENT,
            },
            "Tags": tags,
        }}}
        # A database job attaches its system's Glue connection: the network path into the VPC (D99).
        connections = _glue_connections([(job.get("connection") or {}).get("glue_connection")])
        if connections:
            resources["Job"]["Properties"]["Connections"] = connections
        conditions = ARCHIVE_CONDITIONS
        outputs = {"JobName": {"Value": _ref("Job")}}
    elif adapter == "lambda_pyiceberg":
        resources = {"Function": {"Type": "AWS::Lambda::Function", "Properties": {
            "FunctionName": _sub("${Environment}-" + name),
            "Description": f"{job['object_key']} v{job['spec']['version']} on LUMEN {version}"[:256],
            "PackageType": "Image",
            "Code": {"ImageUri": _sub("${LumenImageUri}:" + version)},
            "ImageConfig": {"Command": [ADAPTERS[adapter]["entry_point"]]},
            "Role": _ref("JobRoleArn"),
            "MemorySize": res["memory_mb"],
            "Timeout": res["timeout_seconds"],
            "EphemeralStorage": {"Size": res["ephemeral_storage_mb"]},
            "Environment": {"Variables": {"PRISM_JOB_CONFIG_URI": job_config_uri,
                                          "LUMEN_ENVIRONMENT": _ref("Environment"),
                                          "LUMEN_WAREHOUSE_URI": _ref("WarehouseUri")}},
            "Tags": [{"Key": k, "Value": v} for k, v in tags.items()],
        }}}
        conditions = None  # LUMEN archives from Glue jobs only so far (D93)
        outputs = {"FunctionName": {"Value": _ref("Function")}}
    elif adapter in (SPLIT_ADAPTER, JSON_ADAPTER):
        resources, conditions, outputs = _split_resources(job, repo, name, version, tags, job_config_uri)
    elif adapter == "appflow" and job.get("appflow"):
        resources, conditions, outputs = appflow.resources(job, repo, name, version, tags, job_config_uri)
    else:
        raise BundleError(f"no CloudFormation template for {adapter} yet")
    template = {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": f"PRISM job {job['object_key']} v{job['spec']['version']} ({adapter}). {GENERATED}",
        "Metadata": {"prism": {"contract": JOB_CONTRACT, "job_config": job_path, "spec_digest": job["spec"]["digest"]},
                     # The shared parameter set leaves one LUMEN parameter unused in each template, on purpose.
                     "cfn-lint": {"config": {"ignore_checks": ["W2001"]}}},
        "Parameters": params,
        **({"Conditions": dict(conditions)} if conditions else {}),
        "Resources": resources,
        "Outputs": outputs,
    }
    return f"# {GENERATED}\n" + yaml.safe_dump(template, sort_keys=False, width=200)


def _split_resources(job: dict[str, Any], repo: DomainRepo, name: str, version: str, tags: dict[str, str],
                     job_config_uri: dict[str, str]) -> tuple[dict, dict, dict]:
    """lambda_glue_split (D97): the Lambda that loads staging (and the datalake of a small batch) and the Glue job
    for the datalake of a heavy batch. The orchestrator invokes the Lambda (D113); an object that starts when a file
    lands also gets the file-arrival rule, the catch-up schedule and failure alerts."""
    split = job["split"]
    lam, glue = job["resources"]["lambda"], job["resources"]["glue"]
    datalake_name = job["deploy"]["datalake_job_name"]
    resources: dict[str, Any] = {
        "DatalakeJob": {"Type": "AWS::Glue::Job", "Properties": {
            "Name": _sub("${Environment}-" + datalake_name),
            "Description": (f"{job['object_key']} v{job['spec']['version']}: datalake of heavy batches, started by "
                            f"the staging Lambda, on LUMEN {version}. {GENERATED}")[:2048],
            "Role": _ref("JobRoleArn"),
            "GlueVersion": repo.glue_version,
            "WorkerType": glue["worker_type"],
            "NumberOfWorkers": glue["workers"],
            "Timeout": glue["timeout_minutes"],
            # One datalake run at a time: it applies every staged batch in order, so two runs must never overlap.
            "ExecutionProperty": {"MaxConcurrentRuns": 1},
            "Command": {"Name": "glueetl", "PythonVersion": "3",
                        "ScriptLocation": _sub(f"s3://${{LumenArtifactBucket}}/lumen/{version}/glue/lumen_glue_entry.py")},
            "DefaultArguments": {
                "--additional-python-modules": _sub(
                    f"s3://${{LumenArtifactBucket}}/lumen/{version}/glue/lumen-{version}-py3-none-any.whl"),
                "--datalake-formats": "iceberg",
                "--enable-continuous-cloudwatch-log": "true",
                "--job_config_uri": dict(job_config_uri),  # a copy: YAML aliases are refused
                "--environment": _ref("Environment"),
                "--warehouse_uri": _ref("WarehouseUri"),
                "--step": "datalake",  # the Lambda passes --step all for a file too big to stage on Lambda
                "--landing_bucket": {"Fn::If": ["HasLandingBucket", _ref("LandingBucket"), _ref("AWS::NoValue")]},
                "--archive_uri": ARCHIVE_ARGUMENT,
            },
            "Tags": {**tags, "prism:step": "datalake"},
        }},
        "Function": {"Type": "AWS::Lambda::Function", "Properties": {
            "FunctionName": _sub("${Environment}-" + name),
            "Description": f"{job['object_key']} v{job['spec']['version']}: staging, on LUMEN {version}"[:256],
            "PackageType": "Image",
            "Code": {"ImageUri": _sub("${LumenImageUri}:" + version)},
            "ImageConfig": {"Command": [ADAPTERS[job["lumen"]["adapter"]]["entry_point"]]},
            "Role": _ref("JobRoleArn"),
            "MemorySize": lam["memory_mb"],
            "Timeout": lam["timeout_seconds"],
            "EphemeralStorage": {"Size": lam["ephemeral_storage_mb"]},
            "Environment": {"Variables": {"PRISM_JOB_CONFIG_URI": dict(job_config_uri),
                                          "LUMEN_ENVIRONMENT": _ref("Environment"),
                                          "LUMEN_WAREHOUSE_URI": _ref("WarehouseUri"),
                                          "LUMEN_LANDING_BUCKET": _ref("LandingBucket"),
                                          "LUMEN_ARCHIVE_URI": _ref("ArchiveUri"),
                                          "LUMEN_DATALAKE_JOB_NAME": _ref("DatalakeJob")}},
            "Tags": [{"Key": k, "Value": v} for k, v in {**tags, "prism:step": "staging"}.items()],
        }},
    }
    conditions = {**ARCHIVE_CONDITIONS, **LANDING_CONDITIONS}
    outputs = {"FunctionName": {"Value": _ref("Function")}, "DatalakeJobName": {"Value": _ref("DatalakeJob")}}
    if trigger_start(split["trigger"]) == "file_arrival":
        resources.update(_file_arrival_resources(job, split["trigger"]))
        resources["Function"]["Properties"]["Environment"]["Variables"]["LUMEN_ALERT_TOPIC_ARN"] = _ref("AlertTopicArn")
        conditions.update(ALERT_CONDITIONS)
    return resources, conditions, outputs


def trigger_start(trigger: dict[str, Any] | None) -> str:
    """How a split job starts (D113). A job config published under D97 has no `start` but carries `file_arrival`;
    it was deployed to start when a file lands, so it keeps doing so when PRISM re-renders its template. An AppFlow
    job's load is started by a finished flow run (D112), an event too, so it gets the same failure alerts."""
    trigger = trigger or {}
    if trigger.get("start") in ("orchestrator", "file_arrival"):
        return trigger["start"]
    return "file_arrival" if trigger.get("file_arrival") or trigger.get("appflow_run") else "orchestrator"


def _file_arrival_resources(job: dict[str, Any], trigger: dict[str, Any]) -> dict[str, Any]:
    """A Lambda staging job that starts when a file lands (D113): the EventBridge rule on the landing bucket (only
    with LandingBucket set), a catch-up schedule for work a lost event or a busy Glue run left, and failure alerts.
    No orchestrator watches such a job, so a Lambda run that still fails after its retries goes to AlertTopicArn
    through its on-failure destination, and so does a failed or timed-out datalake Glue run."""
    key = job["object_key"]
    resources: dict[str, Any] = {
        "FileArrivalRule": {"Type": "AWS::Events::Rule", "Condition": "HasLandingBucket", "Properties": {
            "Description": f"A new landing file for {key} starts its staging Lambda (PRISM D113)",
            "State": "ENABLED",
            "EventPattern": {"source": ["aws.s3"], "detail-type": ["Object Created"],
                             "detail": {"bucket": {"name": [_ref("LandingBucket")]},
                                        "object": {"key": [dict(trigger["file_arrival"]["key"])]}}},
            "Targets": [{"Id": "staging", "Arn": {"Fn::GetAtt": ["Function", "Arn"]}}],
        }},
        "FileArrivalPermission": {"Type": "AWS::Lambda::Permission", "Condition": "HasLandingBucket", "Properties": {
            "Action": "lambda:InvokeFunction", "FunctionName": _ref("Function"),
            "Principal": "events.amazonaws.com", "SourceArn": {"Fn::GetAtt": ["FileArrivalRule", "Arn"]},
        }},
        # Events and the catch-up invoke the Lambda asynchronously: two retries, then the on-failure destination.
        "FunctionEventInvokeConfig": {"Type": "AWS::Lambda::EventInvokeConfig", "Properties": {
            "FunctionName": _ref("Function"),
            "Qualifier": "$LATEST",
            "MaximumRetryAttempts": 2,
            "MaximumEventAgeInSeconds": 21600,
            "DestinationConfig": {"Fn::If": ["HasAlertTopic", {"OnFailure": {"Destination": _ref("AlertTopicArn")}},
                                             _ref("AWS::NoValue")]},
        }},
        "DatalakeFailureRule": {"Type": "AWS::Events::Rule", "Condition": "HasAlertTopic", "Properties": {
            "Description": f"A failed datalake Glue run of {key} goes to the alert topic (PRISM D113)",
            "State": "ENABLED",
            "EventPattern": {"source": ["aws.glue"], "detail-type": ["Glue Job State Change"],
                             "detail": {"jobName": [_ref("DatalakeJob")], "state": ["FAILED", "TIMEOUT", "ERROR"]}},
            "Targets": [{"Id": "alerts", "Arn": _ref("AlertTopicArn")}],
        }},
    }
    minutes = trigger.get("catch_up_minutes") or 0
    if minutes:
        resources["CatchUpRule"] = {"Type": "AWS::Events::Rule", "Properties": {
            "Description": f"Every {minutes} minutes the staging Lambda of {key} picks up files and staged batches "
                           "still waiting (PRISM D113)",
            "State": "ENABLED",
            "ScheduleExpression": f"rate({minutes} minutes)",
            "Targets": [{"Id": "catch-up", "Arn": {"Fn::GetAtt": ["Function", "Arn"]},
                         "Input": json.dumps({"step": "catch_up"})}],
        }}
        resources["CatchUpPermission"] = {"Type": "AWS::Lambda::Permission", "Properties": {
            "Action": "lambda:InvokeFunction", "FunctionName": _ref("Function"),
            "Principal": "events.amazonaws.com", "SourceArn": {"Fn::GetAtt": ["CatchUpRule", "Arn"]},
        }}
    return resources


IAC_RENDERERS: dict[str, Callable[[dict[str, Any], DomainRepo, str], str]] = {
    "cloudformation": render_cloudformation,
}


def _contract_test(legacy: bool, indent: str, models: bool = True) -> str:
    """The shell lines that keep only PRISM job configs with a template. Before run groups (D91) it named one
    contract; before model publish (D129) two, and every job config had a template."""
    if legacy:
        return f'{indent}[ "$(jq -r \'.contract // empty\' "$job")" = "{JOB_CONTRACT}" ] || continue'
    line = (f'{indent}case "$(jq -r \'.contract // empty\' "$job")" in '
            f'{"|".join(DEPLOYED_CONTRACTS if models else PRE_MODEL_CONTRACTS)}) ;; *) continue ;; esac')
    if models:  # an EMR Serverless model job has no stack: lumen-launch starts its runs (D103)
        line += f'\n{indent}[ -n "$(jq -r \'.deploy.template // empty\' "$job")" ] || continue'
    return line


def render_workflow(repo: DomainRepo, legacy: bool = False, archive: bool = True, landing: bool = True,
                    alerts: bool = True, models: bool = True) -> str:
    """The domain repository's deploy workflow: GitHub Actions with OIDC into AWS. Every name comes from
    repository variables, so nothing about an account is written here. legacy renders the copy from before run
    groups, archive=False the one from before ArchiveUri (D93), landing=False the one from before LandingBucket
    (D97), alerts=False the one from before AlertTopicArn (D113) and models=False the one from before model jobs
    (D129), to recognise them in a repository."""
    landing = landing and archive and not legacy
    alerts = alerts and landing
    models = models and alerts
    archive_var = " ARCHIVE_URI (optional, D93)," if archive and not legacy else ""
    archive_var += " LANDING_BUCKET (optional, D97)," if landing else ""
    archive_override = (' \\\n                ArchiveUri="${{ vars.ARCHIVE_URI }}"' if archive and not legacy else "")
    archive_override += ' LandingBucket="${{ vars.LANDING_BUCKET }}"' if landing else ""
    archive_var += " ALERT_TOPIC_ARN (optional, D113)," if alerts else ""
    archive_override += ' AlertTopicArn="${{ vars.ALERT_TOPIC_ARN }}"' if alerts else ""
    lambda_case = "lambda_pyiceberg|lambda_glue_split" if landing else "lambda_pyiceberg"
    upload = "\n".join(
        f'          aws s3 sync "{d}" "${{DOMAIN_ARTIFACT_URI}}/{d}" --delete --only-show-errors'
        for d in repo.managed_dirs())
    jobs_root = repo.jobs_root()
    return f"""# {GENERATED}
# Deploys PRISM jobs after a pull request from PRISM is merged: uploads specs and job configs to S3, then
# deploys one CloudFormation stack per job. Run it by hand to deploy everything and optionally start one job.
#
# Repository variables (Settings > Secrets and variables > Actions > Variables):
#   AWS_REGION, AWS_DEPLOY_ROLE_ARN (role trusted for this repository through GitHub OIDC),
#   PRISM_ENVIRONMENT (dev by default), DOMAIN_ARTIFACT_URI (s3://<bucket>/<prefix>),
#   JOB_ROLE_ARN, WAREHOUSE_URI,{archive_var} LUMEN_ARTIFACT_BUCKET (Glue jobs), LUMEN_IMAGE_URI (Lambda jobs)
name: PRISM deploy

on:
  push:
    branches: [{repo.base_branch}]
  workflow_dispatch:
    inputs:
      run_object:
        description: "Optional: start one job after the deploy, as <system>/<object>"
        required: false
      business_date:
        description: "Business date for that run (YYYY-MM-DD); empty = today"
        required: false

permissions:
  id-token: write
  contents: read

concurrency:
  group: prism-deploy-${{{{ github.ref }}}}
  cancel-in-progress: false

jobs:
  deploy:
    runs-on: ubuntu-latest
    environment: ${{{{ vars.PRISM_ENVIRONMENT || 'dev' }}}}
    env:
      ENVIRONMENT: ${{{{ vars.PRISM_ENVIRONMENT || 'dev' }}}}
      DOMAIN_ARTIFACT_URI: ${{{{ vars.DOMAIN_ARTIFACT_URI }}}}
    steps:
      - uses: actions/checkout@v5
      - uses: aws-actions/configure-aws-credentials@v5
        with:
          role-to-assume: ${{{{ vars.AWS_DEPLOY_ROLE_ARN }}}}
          aws-region: ${{{{ vars.AWS_REGION }}}}
      - name: Upload specs and job configs
        run: |
{upload}
      - name: Deploy one stack per job
        run: |
          set -euo pipefail
          find "{jobs_root}" -name '*.json' -print0 | while IFS= read -r -d '' job; do
{_contract_test(legacy, "            ", models)}
            template=$(jq -r .deploy.template "$job")
            stack="$ENVIRONMENT-$(jq -r .deploy.stack "$job")"
            adapter=$(jq -r .lumen.adapter "$job")
            echo "Deploying $stack ($adapter) from $template"
            aws cloudformation deploy --no-fail-on-empty-changeset \\
              --stack-name "$stack" --template-file "$template" \\
              --parameter-overrides Environment="$ENVIRONMENT" JobRoleArn="${{{{ vars.JOB_ROLE_ARN }}}}" \\
                DomainArtifactUri="$DOMAIN_ARTIFACT_URI" WarehouseUri="${{{{ vars.WAREHOUSE_URI }}}}" \\
                LumenArtifactBucket="${{{{ vars.LUMEN_ARTIFACT_BUCKET }}}}" LumenImageUri="${{{{ vars.LUMEN_IMAGE_URI }}}}"{archive_override} \\
              --tags managed-by=prism
          done
      - name: Start one job
        if: ${{{{ github.event_name == 'workflow_dispatch' && inputs.run_object != '' }}}}
        env:
          RUN_OBJECT: ${{{{ inputs.run_object }}}}
          BUSINESS_DATE: ${{{{ inputs.business_date }}}}
        run: |
          set -euo pipefail
          job=""
          while IFS= read -r -d '' f; do
            if [ "$(jq -r '(.system // "") + "/" + (.object // "")' "$f")" = "$RUN_OBJECT" ]; then job="$f"; fi
          done < <(find "{jobs_root}" -name '*.json' -print0)
          [ -n "$job" ] || {{ echo "No job config for $RUN_OBJECT"; exit 1; }}
          name="$ENVIRONMENT-$(jq -r .deploy.resource_name "$job")"
          date="${{BUSINESS_DATE:-$(date -u +%F)}}"
          case "$(jq -r .lumen.adapter "$job")" in
            glue_spark) aws glue start-job-run --job-name "$name" --arguments "{{\\"--business_date\\":\\"$date\\"}}" ;;
            {lambda_case}) aws lambda invoke --function-name "$name" --invocation-type Event \\
                --cli-binary-format raw-in-base64-out --payload "{{\\"business_date\\":\\"$date\\"}}" /dev/null ;;
          esac
"""


def render(settings: Settings, spec: ObjectSpec, repo: DomainRepo, *, adapter: str | None = None,
           picked_by: str | None = None, reason: str | None = None, lumen_version: str | None = None,
           start: str | None = None) -> Bundle:
    """An object's files. `reason` keeps the routing reason of a job config PRISM brings up to date with a run
    group's publish (D92), where the adapter comes from the repository rather than from a person's pick.
    `lumen_version` is the job's own LUMEN pin (D96); without one the job runs on the link's default. `start` is
    how a Lambda staging job starts (D113); without it, the object's own setting, else the orchestrator."""
    system = spec.source.system
    spec_text = dump_object_spec(spec)
    digest = spec_digest(spec_text)
    chosen, why = route(settings, spec, adapter, picked_by, lumen_version or repo.lumen_version)
    reason = reason or why
    if spec.is_json and chosen != JSON_ADAPTER:
        raise_split = f"{ADAPTERS[chosen]['label']} cannot open JSON files yet. Keep the engine that splits them."
    elif chosen == JSON_ADAPTER and not spec.is_json:
        raise_split = f"This engine loads JSON files only, not {spec.source.connector}. Pick another engine."
    elif chosen == SPLIT_ADAPTER and spec.source.connector not in SPLIT_CONNECTORS:
        raise_split = (f"{ADAPTERS[SPLIT_ADAPTER]['label']} starts from files in landing, so it suits file and CDC "
                       f"sources, not {spec.source.connector}. Pick another engine.")
    elif spec.source.connector == "rest_api" and chosen != "rest_pull":
        raise_split = (f"{ADAPTERS[chosen]['label']} cannot read a REST API. Only {ADAPTERS['rest_pull']['label']} "
                       "can.")
    else:
        raise_split = appflow.blocked_reason(spec, repo, chosen)
    spec_path = repo.path(repo.spec_path, spec.domain, system, spec.object)
    job_path = repo.path(repo.job_path, spec.domain, system, spec.object)
    infra_path = repo.path(repo.infra_path, spec.domain, system, spec.object)
    if len({spec_path, job_path, infra_path}) < 3:
        raise BundleError("the spec, job and infra paths must differ")
    clock = job_start.datalake_every(settings, spec)
    every = clock if chosen == SPLIT_ADAPTER else None
    if chosen == SPLIT_ADAPTER and start is None:
        start = job_start.mode(settings, spec.domain, spec.object)
    job = job_config(settings, spec, repo, spec_path=spec_path, infra_path=infra_path, digest=digest,
                     adapter=chosen, reason=reason, lumen_version=lumen_version, start=start or "orchestrator",
                     datalake_every=every, refs=connection_refs(settings, spec.domain) if spec.source.connector == "jdbc" else {})
    bundle = Bundle(domain=spec.domain, system=system, object=spec.object, version=spec.spec_version, digest=digest,
                    adapter=chosen, reason=reason, lumen_version=job["lumen"]["version"], job=job,
                    lumen_source="job" if lumen_version else "domain")
    bundle.files.append(BundleFile(spec_path, spec_text, "spec"))
    bundle.files.append(BundleFile(job_path, json.dumps(job, indent=2) + "\n", "job"))
    held = [raise_split] if raise_split else [*spec_reasons(settings, [spec], bundle.lumen_version),
                                              *format_3_reasons(settings, spec, repo, chosen),
                                              *clock_reasons(settings, job),
                                              *case_proof.reasons(settings, [spec], bundle.lumen_version)]
    if held:
        bundle.blocked = True
        bundle.warnings += held
    elif ADAPTERS[chosen]["iac"]:
        bundle.files.append(BundleFile(infra_path, IAC_RENDERERS[repo.iac](job, repo, job_path), "infra"))
        since = lacks_adapter(settings, chosen, job["lumen"]["version"]) if chosen in HELD_BACK else None
        if since:
            bundle.blocked = True
            bundle.warnings.append(
                f"Loading JSON files on AWS needs LUMEN {since} or later, and this job is on {job['lumen']['version']}. "
                "The files below show what PRISM will write. The object runs in PRISM, but it cannot be published to "
                "the domain repository before that.")
        else:
            bundle.warnings.extend(adapter_notes(settings, chosen, job["lumen"]["version"]))
        bundle.warnings.extend(appflow.notes(spec, repo))
    elif chosen == "rest_pull":
        bundle.warnings.append(f"{ADAPTERS[chosen]['label']} cannot be published yet. It needs LUMEN "
                               f"{adapter_since(settings)['rest_pull']} or later. Until then, use Run now in PRISM.")
    else:
        bundle.warnings.append(f"{ADAPTERS[chosen]['label']} has no {repo.iac} template yet, so this object cannot be "
                               "published to the domain repository. Pick another engine or wait for that adapter.")
    if clock and not every:
        bundle.warnings.append(live_job.no_clock_note(spec.object, clock))
    bundle.warnings.extend(speed_notes(spec))
    bundle.warnings.extend(day_check_notes(settings, [spec], [job.get("day_check")], bundle.lumen_version))
    if not case_proof.required(settings):  # with the setting they are reasons above, and the object is held back (D222)
        bundle.warnings.extend(case_proof.notes(settings, [spec], bundle.lumen_version))
    bundle.files.extend(repo_files(repo, {job_path: lumen_version}))
    return bundle


MODEL_FIELDS = ("freshness_tier", "refresh", "day_check")  # model spec fields added by D183 and D209


def speed_notes(spec: Any, new_fields: tuple[str, ...] = ("refresh", "day_check")) -> list[str]:
    """The newer spec fields (D183, D204, D209) that this spec uses. A LUMEN release that does not know them refuses the spec."""
    used = [f"`{name}`" for name in new_fields if getattr(spec, name) is not None]
    if not used:
        return []
    return [f"This spec sets {' and '.join(used)}. Older LUMEN releases do not know "
            f"{'this field' if len(used) == 1 else 'these fields'} and can refuse the spec. Check your LUMEN release "
            "before you merge."]


def adapter_notes(settings: Settings, adapter: str, lumen_version: str) -> list[str]:
    """What the publish preview says about an adapter beyond its files (D97): the LUMEN release it needs."""
    since = lacks_adapter(settings, adapter, lumen_version)
    if not since:
        return []
    return [f"{ADAPTERS[adapter]['label']} needs LUMEN {since} or later, and this job is on {lumen_version}: pin "
            f"this job (or the domain) to {since} or later before merging. The stack also needs LUMEN's Lambda "
            f"image for the pinned release in ECR (LumenImageUri)."]


def split_notes(repo: DomainRepo, adapter: str, job: dict[str, Any] | None = None) -> list[str]:
    """What the publish preview says about starting a Lambda staging job (D97, D113) or a JSON job (D180)."""
    if adapter not in (SPLIT_ADAPTER, JSON_ADAPTER):
        return []
    github = repo.deploy == "github_actions"
    landing = "the repository variable LANDING_BUCKET" if github else f"LandingBucket in {repo.parameters_path()}"
    if adapter == JSON_ADAPTER:
        return [f"Control-M starts this job through lumen-launch. Exit code {MORE_EXIT_CODE} means a very large file is "
                f"not finished: Control-M runs the job again, and it carries on. {landing[0].upper()}{landing[1:]} "
                "names the bucket the files arrive in.",
                "The first load prepares many parts at the same time, so the job role needs lambda:InvokeFunction on "
                "this job's own Lambda. It also reads, writes and deletes files under _prism/json/ in the landing "
                "bucket."]
    alerts = "the repository variable ALERT_TOPIC_ARN" if github else f"AlertTopicArn in {repo.parameters_path()}"
    split = (job or {}).get("split") or {}
    every = (split.get("datalake") or {}).get("every_minutes")
    clock = [f"The datalake step runs at most every {every} minutes. In between, new rows wait in staging. The first start of the "
             "Lambda after that time loads them, also when there is no new file."] if every else []
    if trigger_start(split.get("trigger")) != "file_arrival":
        return [*clock, f"The orchestrator (Control-M through lumen-launch) invokes this job's Lambda, which loads the files "
                f"waiting in landing or exits; {landing} names the bucket it looks in. To start it when a file lands "
                "instead, change Starts on the object page."]
    return [*clock, f"A new landing file starts this job once {landing} names the landing bucket and that bucket sends "
            "events to Amazon EventBridge. No orchestrator watches it, so set "
            f"{alerts} to the operations team's SNS topic: a Lambda run that fails after its retries and a failed "
            "datalake Glue run are published there."]


def repo_files(repo: DomainRepo, pins: dict[str, str | None] | None = None) -> list[BundleFile]:
    """The files every publish carries besides the object's or group's own: prism.lock, the PR checks and, once
    per repository, the deploy files for the link's deploy mode."""
    files = [BundleFile(repo.lock_path(), render_lock(repo, pins), "lock")]
    if repo.include_checks:
        files.append(BundleFile(repo.check_script_path(), render_check_script(), "check_script"))
        files.append(BundleFile(CHECKS_WORKFLOW_PATH, render_checks_workflow(repo), "checks", bootstrap=True))
    if repo.include_workflow and repo.deploy == "github_actions":
        files.append(BundleFile(WORKFLOW_PATH, render_workflow(repo), "workflow", bootstrap=True,
                                legacy=[render_workflow(repo, legacy=True), render_workflow(repo, archive=False),
                                        render_workflow(repo, landing=False), render_workflow(repo, alerts=False),
                                        render_workflow(repo, models=False)]))
    elif repo.include_workflow:
        files.append(BundleFile(repo.buildspec_path(), render_buildspec(repo), "buildspec", bootstrap=True,
                                legacy=[render_buildspec(repo, legacy=True), render_buildspec(repo, archive=False),
                                        render_buildspec(repo, landing=False), render_buildspec(repo, alerts=False),
                                        render_buildspec(repo, models=False)]))
        files.append(BundleFile(repo.parameters_path(), render_parameters(repo), "parameters", bootstrap=True))
    return files


def render_lock(repo: DomainRepo, pins: dict[str, str | None] | None = None) -> str:
    """prism.lock: the LUMEN release the jobs in this repository run on (D83). `lumen.version` is the domain's
    default; `jobs` lists the jobs pinned to a release of their own, by job config path (D96). Only PRISM's
    checks and the checks workflow read it, never LUMEN at run time, so the job config keeps its LUMEN 0.1.0 shape.
    Spec digests live in each job config rather than here, so two open pull requests for different objects never
    conflict on this file; it changes only when the default or a job's own pin changes."""
    lock: dict[str, Any] = {"contract": LOCK_CONTRACT, "description": GENERATED, "lumen": {"version": repo.lumen_version}}
    jobs = {path: {"version": v} for path, v in sorted((pins or {}).items()) if v}
    if jobs:
        lock["jobs"] = jobs
    return json.dumps(lock, indent=2) + "\n"


def lock_pins(text: str | None) -> tuple[str | None, dict[str, str]]:
    """The default and the per-job pins of a prism.lock, as written by render_lock (an older lock has no jobs)."""
    try:
        data = json.loads(text or "")
    except ValueError:
        return None, {}
    if not isinstance(data, dict):
        return None, {}
    jobs = data.get("jobs") if isinstance(data.get("jobs"), dict) else {}
    return ((data.get("lumen") or {}).get("version"),
            {str(p): str(v.get("version")) for p, v in jobs.items() if isinstance(v, dict) and v.get("version")})


def archive_notes(repo: DomainRepo, adapter: str, lumen_version: str | None = None) -> list[str]:
    """Why a link's archive location will not move files yet (D93), shown in the publish preview. `lumen_version`
    is the job's own release when it has one (D96)."""
    if lumen_version:
        repo = repo.model_copy(update={"lumen_version": lumen_version})
    if not repo.archive_uri:
        return []
    out = []
    if repo.deploy == "github_actions":
        out.append("This link deploys with GitHub Actions, which takes the archive location from the repository "
                   "variable ARCHIVE_URI, not from the link.")
    if not repo.archives():
        out.append(f"The link sets an archive location, but LUMEN {repo.lumen_version} does not archive: files stay "
                   "in landing until the job runs on LUMEN 0.1.1 or later.")
    if adapter == "lambda_pyiceberg":
        out.append("LUMEN archives from Glue jobs only, so this Lambda job leaves its files in landing.")
    return out


# CodePipeline (D87) -------------------------------------------------------------------------------------------

def render_parameters(repo: DomainRepo | None = None) -> str:
    """The parameter file every stack deploys with, in CodePipeline's template configuration format, so the same
    file serves the buildspec and a CloudFormation deploy action. The domain team fills in the empty values once;
    PRISM writes it only when the repository has none. ArchiveUri starts as the link's archive location (D93);
    after that PRISM only adds ArchiveUri to a file that lacks it (domain_publish), and never changes a value."""
    params = {name: ("dev" if name == "Environment" else "") for name in PARAMETER_NAMES}
    params["ArchiveUri"] = repo.archive_uri if repo else ""
    return json.dumps({"Parameters": params, "Tags": {"managed-by": "prism"}}, indent=2) + "\n"


EMPTY_TOO = ("# Empty values keep the template default, except ArchiveUri: it is always passed, so clearing it\n"
             "# turns archiving off (D93).")
ROLE_EXTRA_LANDING = ("\n# Lambda staging jobs (D97) also need: events PutRule, PutTargets, RemoveTargets, DeleteRule and\n"
                      "# DescribeRule on their rules, lambda AddPermission and RemovePermission, and ECR read of LUMEN's image.")
ROLE_EXTRA_ALERTS = ("\n# Lambda staging jobs (D97) also need: ECR read of LUMEN's image and, for jobs that start when a\n"
                     "# file lands (D113), events PutRule, PutTargets, RemoveTargets, DeleteRule and DescribeRule on\n"
                     "# their rules, lambda AddPermission, RemovePermission and the event invoke config calls.")
EMPTY_TOO_ALERTS = ("# Empty values keep the template default, except ArchiveUri, LandingBucket and AlertTopicArn: they\n"
                    "# are always passed, so clearing one turns archiving (D93), the file-arrival rule (D97) or the\n"
                    "# failure alerts (D113) off.")
EMPTY_TOO_LANDING = ("# Empty values keep the template default, except ArchiveUri and LandingBucket: they are always\n"
                     "# passed, so clearing one turns archiving (D93) or the file-arrival start (D97) off.")
BUILDSPEC = """# @GENERATED@
# CodeBuild step for an AWS CodePipeline that sources this repository's @BRANCH@ branch (D87). It uploads the
# specs and job configs to S3, then deploys one CloudFormation stack per job config, so a new object needs no
# change to the pipeline. Stack parameters come from @PARAMS@ (fill it in once);
# for another environment, copy that file and set PRISM_PARAMETERS_FILE on that stage's CodeBuild action.@EMPTY_TOO@
# The CodeBuild service role needs: s3 sync to DomainArtifactUri, cloudformation deploy and describe on the
# *-prism-* stacks, iam:PassRole on JobRoleArn, and create and update of the Glue jobs or Lambda functions.@ROLE_EXTRA@
version: 0.2

env:
  shell: bash
  variables:
    PRISM_PARAMETERS_FILE: "@PARAMS@"

phases:
  install:
    commands:
      - command -v jq >/dev/null || dnf install -y jq || yum install -y jq
  build:
    commands:
      - |
        set -euo pipefail
        params="$PRISM_PARAMETERS_FILE"
        value() { jq -r --arg k "$1" '.Parameters[$k] // ""' "$params"; }
        for k in @REQUIRED@; do
          [ -n "$(value "$k")" ] || { echo "Set $k in $params"; exit 1; }
        done
        ENVIRONMENT="$(value Environment)"; ENVIRONMENT="${ENVIRONMENT:-dev}"
        DOMAIN_ARTIFACT_URI="$(value DomainArtifactUri)"
@UPLOAD@
        mapfile -t overrides < <(jq -r '.Parameters | to_entries[] @SELECT@| "\\(.key)=\\(.value)"' "$params")
        mapfile -t tags < <(jq -r '(.Tags // {}) | to_entries[] | "\\(.key)=\\(.value)"' "$params")
        tag_args=()
        if [ "${#tags[@]}" -gt 0 ]; then tag_args=(--tags "${tags[@]}"); fi
        while IFS= read -r -d '' job; do
@CONTRACT_TEST@
          template=$(jq -r .deploy.template "$job")
          stack="$ENVIRONMENT-$(jq -r .deploy.stack "$job")"
          echo "Deploying $stack from $template"
          aws cloudformation deploy --no-fail-on-empty-changeset \\
            --stack-name "$stack" --template-file "$template" \\
            --parameter-overrides "${overrides[@]}" "${tag_args[@]}"
        done < <(find "@JOBS@" -name '*.json' -print0 | sort -z)
"""


def render_buildspec(repo: DomainRepo, legacy: bool = False, archive: bool = True, landing: bool = True,
                     alerts: bool = True, models: bool = True) -> str:
    """legacy renders the copy from before run groups (D91), archive=False the one from before D93, which
    skipped empty parameters: an existing stack then kept the previous value, so a cleared ArchiveUri would have
    gone on archiving; and landing=False the one from before D97, which did the same to LandingBucket, so clearing
    it would have left the file-arrival rule in place; and alerts=False the one from before D113, which did not
    always pass AlertTopicArn, and models=False the one from before model jobs (D129), which named two contracts."""
    current = archive and not legacy
    landing = landing and current
    alerts = alerts and landing
    models = models and alerts
    select = ('| select(.value != "" or .key == "ArchiveUri" or .key == "LandingBucket" or .key == "AlertTopicArn") '
              if alerts else
              '| select(.value != "" or .key == "ArchiveUri" or .key == "LandingBucket") ' if landing
              else '| select(.value != "" or .key == "ArchiveUri") ' if current else '| select(.value != "") ')
    upload = "\n".join(
        f'        aws s3 sync "{d}" "$DOMAIN_ARTIFACT_URI/{d}" --delete --only-show-errors' for d in repo.managed_dirs())
    return (BUILDSPEC.replace("@GENERATED@", GENERATED).replace("@BRANCH@", repo.base_branch)
            .replace("@PARAMS@", repo.parameters_path()).replace("@REQUIRED@", " ".join(REQUIRED_PARAMETERS))
            .replace("@UPLOAD@", upload).replace("@CONTRACT_TEST@", _contract_test(legacy, "          ", models))
            .replace("@JOBS@", repo.jobs_root())
            .replace("@SELECT@", select)
            .replace("@ROLE_EXTRA@", ROLE_EXTRA_ALERTS if alerts else ROLE_EXTRA_LANDING if landing else "")
            .replace("@EMPTY_TOO@", "\n" + (EMPTY_TOO_ALERTS if alerts else EMPTY_TOO_LANDING if landing else EMPTY_TOO)
                     if current else ""))


def codepipeline_action(bundle: Bundle, repo: DomainRepo) -> dict[str, Any]:
    """A CloudFormation deploy action for this one object, for a pipeline that deploys one stack per action
    instead of running the buildspec. Shown in the pull request description."""
    deploy = bundle.job.get("deploy") or {}
    return {
        "stack": f"<environment>-{deploy.get('stack')}",
        "template": f"SourceArtifact::{deploy.get('template')}",
        "template_configuration": f"SourceArtifact::{repo.parameters_path()}",
    }


# Pull request checks (D87) ------------------------------------------------------------------------------------

CHECK_SCRIPT = Path(__file__).with_name("domain_repo_files") / "prism_check.py"


def render_check_script() -> str:
    """The check script the checks workflow runs. A generated file: PRISM keeps it current on every publish."""
    return CHECK_SCRIPT.read_text(encoding="utf-8")


CHECKS_WORKFLOW = """# @GENERATED@
# Pull request checks for PRISM's files (D87). No AWS access. On every pull request that touches @WHERE@
# it checks each job config against its spec digest, prism.lock and template, lints the templates with cfn-lint,
# and runs the spec's data tests on @ROOTSLASH@fixtures/<system>/<object>/ with the pinned LUMEN release. Results
# appear as this check, in the job summary, and as iris-evidence/v1 check results in the "iris-evidence" artifact.
#
# Optional, for the data tests: secret LUMEN_PIP_INDEX_URL (a pip index URL, with its token, that serves LUMEN)
# and variable LUMEN_PACKAGE (default lumen). Without them the data tests are reported as deferred.
name: PRISM checks

on:
  pull_request:
    paths: [@PATHS@]
  workflow_dispatch:

permissions:
  contents: read

jobs:
  check:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v5
      - uses: actions/setup-python@v5
        with:
          python-version: "3.12"
      - name: Install the checkers
        run: pip install pyyaml cfn-lint
      - name: Install LUMEN at the pinned release
        env:
          LUMEN_PIP_INDEX_URL: ${{ secrets.LUMEN_PIP_INDEX_URL }}
          LUMEN_PACKAGE: ${{ vars.LUMEN_PACKAGE || 'lumen' }}
        run: |
          if [ -z "$LUMEN_PIP_INDEX_URL" ]; then echo "No LUMEN index set: the data tests are deferred"; exit 0; fi
          version=$(jq -r .lumen.version "@LOCK@")
          pip install --index-url "$LUMEN_PIP_INDEX_URL" "$LUMEN_PACKAGE==$version"
      - name: Run the PRISM checks
        run: >-
          python "@SCRIPT@" --root "@ROOT@" --jobs "@JOBS@" --lock "@LOCK@"
          --evidence prism-check-evidence.jsonl
      - uses: actions/upload-artifact@v4
        if: always()
        with:
          name: iris-evidence
          path: prism-check-evidence.jsonl
          if-no-files-found: ignore
"""


def render_checks_workflow(repo: DomainRepo) -> str:
    where = f"{repo.root}/" if repo.root else "the repository"
    paths = f'"{repo.root}/**", "{CHECKS_WORKFLOW_PATH}"' if repo.root else '"**"'
    return (CHECKS_WORKFLOW.replace("@GENERATED@", GENERATED).replace("@WHERE@", where)
            .replace("@ROOTSLASH@", f"{repo.root}/" if repo.root else "").replace("@PATHS@", paths)
            .replace("@LOCK@", repo.lock_path()).replace("@SCRIPT@", repo.check_script_path())
            .replace("@ROOT@", repo.root).replace("@JOBS@", repo.jobs_root()))


# Run groups (D91) ---------------------------------------------------------------------------------------------

GROUP_ADAPTER = "glue_spark"  # a group is one Spark execution: Glue's minimum and start-up time are what it saves


@dataclass
class GroupBundle:
    domain: str
    group: str
    version: int
    digest: str
    adapter: str
    reason: str
    lumen_version: str
    files: list[BundleFile] = field(default_factory=list)
    job: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    member_specs: list[Any] = field(default_factory=list)  # the members' ObjectSpecs, for keeping their jobs in step
    lumen_source: str = "domain"  # "job": the group's own LUMEN pin; "domain": the link's default (D96)

    @property
    def job_path(self) -> str:
        return next(f.path for f in self.files if f.kind == "group_job")

    @property
    def publishable(self) -> bool:
        return ADAPTERS[self.adapter]["iac"] and not self.warnings

    @property
    def refusal(self) -> str | None:
        """Why the group cannot be published."""
        return " ".join(self.warnings) or None


def group_resources(group: Any) -> dict[str, Any]:
    """Glue sizing for a group: two G.1X workers up to four members at once, then one more per two; the job
    timeout is twice the group's budget so one slow day does not kill it (each member still has its own)."""
    workers = 2 if group.max_parallel <= 4 else min(10, group.max_parallel // 2 + 1)
    return {"worker_type": "G.1X", "workers": workers,
            "timeout_minutes": max(30, min(2880, group.budget.max_minutes * 2))}


def group_job_config(settings: Settings, group: Any, members: list[ObjectSpec], repo: DomainRepo, *,
                     spec_path: str, infra_path: str, digest: str, published: dict[str, Any],
                     lumen_version: str | None = None) -> dict[str, Any]:
    from prism.core.run_group_spec import run_order

    stack = resource_name(group.domain, "rungroup", group.name)
    by_name = {m.object: m for m in members}
    after = {m.object: m.after for m in group.members}
    refs = connection_refs(settings, group.domain) if any(m.source.connector == "jdbc" for m in members) else {}
    sf_refs = (connection_refs(settings, group.domain, "salesforce")
               if any(m.source.connector == "salesforce" for m in members) else {})
    items = []
    for position, name in enumerate(run_order(group), start=1):
        spec = by_name[name]
        text = dump_object_spec(spec)
        items.append({
            "position": position,
            "object_key": f"{spec.domain}.{spec.source.system}.{spec.object}",
            "system": spec.source.system, "object": spec.object, "connector": spec.source.connector,
            **({"connection": c} if (c := connection_block(spec, repo, refs)) else {}),
            **({"salesforce": b} if (b := salesforce_block(settings, spec, sf_refs)) else {}),
            "after": after[name],
            "spec": {"version": spec.spec_version,
                     "path": repo.path(repo.spec_path, spec.domain, spec.source.system, spec.object),
                     "digest": spec_digest(text)},
            "freshness_tier": spec.freshness_tier,
            **day_check_block(day_check_job.object_block(settings, spec)),
        })
    return {
        "contract": GROUP_CONTRACT,
        "description": GENERATED,
        "group_key": f"{group.domain}.{group.name}",
        "domain": group.domain,
        "group": group.name,
        "spec": {"version": group.spec_version, "path": spec_path, "digest": digest},
        "lumen": {"version": lumen_version or repo.lumen_version, "adapter": GROUP_ADAPTER,
                  "entry_point": ADAPTERS[GROUP_ADAPTER]["entry_point"]},
        "routing": {"adapter": GROUP_ADAPTER, "reason": "run group: one Spark execution for every member (D80)"},
        "trigger": {"type": group.trigger, "schedule": group.schedule, "wait_limit_minutes": group.wait_limit_minutes},
        "execution": {"max_parallel": group.max_parallel, "failure_policy": group.failure_policy,
                      "job_fails_on": group.job_fails_on, "member_timeout_minutes": group.member_timeout_minutes,
                      "budget": group.budget.model_dump()},
        "members": items,
        "settings": {**column_settings(settings), **earlier_columns(settings, lumen_version or repo.lumen_version)},
        "resources": glue_resources(group_resources(group), repo),
        "deploy": {"iac": repo.iac, "template": infra_path, "stack": stack, "resource_name": stack},
        "schedule": {"orchestrator": "external", "trigger": group.trigger},
        "published": {"spec_version": group.spec_version, **published},
    }


def render_group_cloudformation(job: dict[str, Any], repo: DomainRepo, job_path: str) -> str:
    version = job["lumen"]["version"]  # every member runs on the group's release inside the group's job (D96)
    name = job["deploy"]["resource_name"]
    res = job["resources"]
    tags = {"prism:domain": job["domain"], "prism:run-group": job["group"],
            "prism:spec-version": str(job["spec"]["version"]), "prism:members": str(len(job["members"])),
            "lumen:version": version, "lumen:adapter": GROUP_ADAPTER}
    resources = {"Job": {"Type": "AWS::Glue::Job", "Properties": {
        "Name": _sub("${Environment}-" + name),
        "Description": (f"Run group {job['group_key']} v{job['spec']['version']} ({len(job['members'])} members) on "
                        f"LUMEN {version}. {GENERATED}")[:2048],
        "Role": _ref("JobRoleArn"),
        "GlueVersion": repo.glue_version,
        "WorkerType": res["worker_type"],
        "NumberOfWorkers": res["workers"],
        "Timeout": res["timeout_minutes"],
        # One execution of the group at a time: two runs of the same members must never write at once.
        "ExecutionProperty": {"MaxConcurrentRuns": 1},
        "Command": {"Name": "glueetl", "PythonVersion": "3",
                    "ScriptLocation": _sub(f"s3://${{LumenArtifactBucket}}/lumen/{version}/glue/lumen_glue_entry.py")},
        "DefaultArguments": {
            "--additional-python-modules": _sub(
                f"s3://${{LumenArtifactBucket}}/lumen/{version}/glue/lumen-{version}-py3-none-any.whl"),
            "--datalake-formats": "iceberg",
            "--enable-continuous-cloudwatch-log": "true",
            "--job_config_uri": _sub("${DomainArtifactUri}/" + job_path),
            "--environment": _ref("Environment"),
            "--warehouse_uri": _ref("WarehouseUri"),
            # Each member archives its own files (D93).
            "--archive_uri": ARCHIVE_ARGUMENT,
        },
        "Tags": tags,
    }}}
    # The group's one job attaches every database member's Glue connection (D99).
    connections = _glue_connections([(m.get("connection") or {}).get("glue_connection") for m in job["members"]])
    if connections:
        resources["Job"]["Properties"]["Connections"] = connections
    template = {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": f"PRISM run group {job['group_key']} v{job['spec']['version']} ({GROUP_ADAPTER}). {GENERATED}",
        "Metadata": {"prism": {"contract": GROUP_CONTRACT, "job_config": job_path, "spec_digest": job["spec"]["digest"],
                               "members": [m["object_key"] for m in job["members"]]},
                     "cfn-lint": {"config": {"ignore_checks": ["W2001"]}}},
        "Parameters": dict(COMMON_PARAMETERS),
        "Conditions": dict(ARCHIVE_CONDITIONS),
        "Resources": resources,
        "Outputs": {"JobName": {"Value": _ref("Job")}},
    }
    return f"# {GENERATED}\n" + yaml.safe_dump(template, sort_keys=False, width=200)


def render_group(settings: Settings, group: Any, group_text: str, members: list[ObjectSpec], repo: DomainRepo,
                 published: dict[str, Any] | None = None, lumen_version: str | None = None) -> GroupBundle:
    """The files a run group adds to a domain repository: its spec, a prism-run-group/v1 job config naming every
    member's spec by path and digest, one Glue job template, and each member's spec (so the group's pull request
    carries everything LUMEN reads), plus prism.lock, the checks and the deploy files as for an object."""
    digest = spec_digest(group_text)
    spec_path = repo.group_path("spec", group.name)
    job_path = repo.group_path("job", group.name)
    infra_path = repo.group_path("infra", group.name)
    job = group_job_config(settings, group, members, repo, spec_path=spec_path, infra_path=infra_path,
                           digest=digest, published=published or {"by": None, "at": None},
                           lumen_version=lumen_version)
    bundle = GroupBundle(domain=group.domain, group=group.name, version=group.spec_version, digest=digest,
                         adapter=GROUP_ADAPTER, reason=job["routing"]["reason"], lumen_version=job["lumen"]["version"],
                         job=job, member_specs=list(members), lumen_source="job" if lumen_version else "domain")
    if json_members := [m.object for m in members if m.is_json]:
        bundle.warnings.append(f"The Glue job of a run group cannot open JSON files yet: {', '.join(json_members)}. "
                               "Take them out of the group to publish it.")
    # Any warning holds a run group back, so the shared test cases are named only when the setting asks for proof (D222)
    bundle.warnings += [*spec_reasons(settings, members, job["lumen"]["version"]),
                        *(r for m in members for r in format_3_reasons(settings, m, repo, GROUP_ADAPTER)),
                        *case_proof.reasons(settings, members, job["lumen"]["version"])]
    bundle.files.append(BundleFile(spec_path, group_text, "group_spec"))
    bundle.files.append(BundleFile(job_path, json.dumps(job, indent=2) + "\n", "group_job"))
    bundle.files.append(BundleFile(infra_path, render_group_cloudformation(job, repo, job_path), "infra"))
    for m in members:
        bundle.files.append(BundleFile(repo.path(repo.spec_path, m.domain, m.source.system, m.object),
                                       dump_object_spec(m), "spec"))
    bundle.files.extend(repo_files(repo, {job_path: lumen_version}))
    return bundle


def render_job_template(job: dict[str, Any], repo: DomainRepo, job_path: str) -> str:
    """A job config's template, for either contract: what PRISM re-renders when it moves a job already in the
    repository to another LUMEN release (D96)."""
    if job.get("contract") == GROUP_CONTRACT:
        return render_group_cloudformation(job, repo, job_path)
    if job.get("contract") == MODEL_CONTRACT:
        return render_model_cloudformation(job, repo, job_path)
    return IAC_RENDERERS[repo.iac](job, repo, job_path)


# Models (D129) -------------------------------------------------------------------------------------------------
#
# A published model is one job of its own (D94): its spec, a prism-model/v1 job config and, on Glue, one Glue job
# template, on a branch of its own. The runner is a runtime setting picked at publish, never in the spec (D103):
# Glue by default, or EMR Serverless, which creates no stack (lumen-launch starts a job run on the domain's
# application). Steps marked `compute: athena` become an Athena phase that runs before the Spark job.

MODEL_ADAPTERS = {
    "glue_spark": "AWS Glue (one Spark job)",
    "emr_serverless_spark": "EMR Serverless (a job run on the domain's application; no stack)",
}
MODEL_ADAPTER = "glue_spark"
MODEL_RESOURCES = {
    "glue_spark": {"worker_type": "G.1X", "workers": 2, "timeout_minutes": 60},
    "emr_serverless_spark": {"driver": {"cpu": "4vCPU", "memory": "16GB"},
                             "executor": {"cpu": "4vCPU", "memory": "16GB"}, "max_executors": 10,
                             "timeout_minutes": 60},
}
MODEL_AUDIT_COLUMNS = {"created": "created_ts", "updated": "updated_ts"}
ATHENA_SCRATCH = {"database_parameter": "ScratchDatabase", "uri_parameter": "ScratchUri", "retention_days": 7}
# The first LUMEN release with the model runner, in LUMEN's release order (D155); config.yaml
# runtime.model_runner_since overrides it.
MODEL_RUNNER_SINCE = "0.3.0"
PARAM_ARGUMENT = "--param_"  # a model parameter's Glue job argument: --param_<name> (D155)


@dataclass
class ModelBundle:
    domain: str
    model: str
    layer: str
    version: int
    digest: str
    adapter: str
    reason: str
    lumen_version: str
    files: list[BundleFile] = field(default_factory=list)
    job: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    lumen_source: str = "domain"  # "job": the model's own LUMEN pin; "domain": the link's default (D96)

    @property
    def job_path(self) -> str:
        return next(f.path for f in self.files if f.kind == "model_job")

    @property
    def publishable(self) -> bool:
        return True


def model_runner_since(settings: Settings) -> str:
    """The first LUMEN release with the model runner (prism-model/v1): config.yaml runtime.model_runner_since, else
    the release LUMEN plans for it."""
    value = (_config(settings).get("runtime") or {}).get("model_runner_since")
    return str(value) if value else lumen_releases.since(settings, "model_runner", MODEL_RUNNER_SINCE)


def compiled_digest(block: dict[str, Any]) -> str:
    """The digest of a compiled block (D155): SHA-256 of its canonical JSON (keys sorted, no spaces, UTF-8), with
    the digest field itself left out. LUMEN and the pull request checks compute the same."""
    body = {k: v for k, v in block.items() if k != "digest"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def with_digest(compiled: dict[str, Any]) -> dict[str, Any]:
    block = {k: v for k, v in compiled.items() if k != "digest"}
    return {**block, "digest": compiled_digest(block)}


def param_argument(value: Any) -> str:
    """A parameter default as a Glue job argument value: Glue arguments are text."""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def route_model(adapter: str | None, picked_by: str | None = None) -> tuple[str, str]:
    """The runner for a model and why. Models run on Spark: Glue unless the publisher picks EMR Serverless."""
    if adapter:
        if adapter not in MODEL_ADAPTERS:
            raise BundleError(f"a model runs on {' or '.join(MODEL_ADAPTERS)}, not {adapter!r}")
        return adapter, f"picked by {picked_by or 'the publisher'} at publish"
    return MODEL_ADAPTER, f"model: default runner {MODEL_ADAPTER} (Glue)"


def live_since(settings: Settings) -> str:
    """The first LUMEN release that reads rows which wait in staging (D213). A release file that names the capability wins over
    the proposed release, and runtime.live_since wins over both."""
    return str((_config(settings).get("runtime") or {}).get("live_since")
               or lumen_releases.since(settings, live_job.CAPABILITY, live_job.SINCE))


def clock_reasons(settings: Settings, job: dict[str, Any]) -> list[str]:
    """Why the LUMEN release of an object's job cannot give its datalake step a clock of its own."""
    every = ((job.get("split") or {}).get("datalake") or {}).get("every_minutes")
    version, since = (job.get("lumen") or {}).get("version") or "0", live_since(settings)
    if not every or lumen_release(version) >= lumen_release(since):
        return []
    return [live_job.object_reason(job["object"], every, since, version)]


def history_since(settings: Settings) -> str:
    """The first LUMEN release that keeps versions in a model's table (D214). runtime.model_history_since wins."""
    return str((_config(settings).get("runtime") or {}).get("model_history_since")
               or lumen_releases.since(settings, model_history.CAPABILITY, model_history.SINCE))


def model_requires(spec: Any, adapter: str, live: bool = False) -> list[str]:
    """Capability ids the model needs from its LUMEN release (D90), so a catalogue gate can refuse one it lacks."""
    out = {f"runner:{adapter}", "model_runner"}
    if spec.build.mode == "steps":
        out |= {f"step_type:{st.type}" for st in spec.build.steps}
        if any(st.compute == "athena" for st in spec.build.steps):
            out.add("step_compute:athena")
    if spec.load is not None:
        out.add(f"load_pattern:{spec.load.pattern}")
        if spec.load.rebuild == "changed":
            out.add(REBUILD_CHANGED)
        if table_format.wants(spec):
            out.add(TABLE_FORMAT)
    if any(i.read == "changes" for i in spec.inputs):
        out.add("input_read:changes")
    if live:  # it reads rows that wait in staging
        out.add(live_job.CAPABILITY)
    if spec.keeps_history or surrogate_keys.adds_columns(spec) or any(i.kind == "model" and i.read == "history" for i in spec.inputs):
        out.add(model_history.CAPABILITY)
    return sorted(out)


def model_reasons(settings: Settings, spec: Any, lumen_version: str, repo: DomainRepo, adapter: str) -> list[str]:
    """What a model asks for that its LUMEN release cannot do, or that gives wrong rows (D192)."""
    out = []
    changes = [i.alias for i in spec.inputs if i.read == "changes"]
    if changes:
        out.append(f"Input {', '.join(changes)} reads only its changed rows (read: changes). A total over only those rows "
                   "would replace the right total. So the model cannot be published this way. Set the input to read its "
                   "current rows, and set Rebuild to \"Only the changed rows\" in the model's load settings.")
    since = live_since(settings)
    if reason := live_job.reason(settings, spec, since, lumen_release(lumen_version) < lumen_release(since), lumen_version):
        out.append(reason)
    since = str((_config(settings).get("runtime") or {}).get("rebuild_changed_since")
                or lumen_releases.since(settings, REBUILD_CHANGED, REBUILD_CHANGED_SINCE))
    if spec.load is not None and spec.load.rebuild == "changed" and lumen_release(lumen_version) < lumen_release(since):
        out.append(f"This model builds only its changed rows. LUMEN can do this from release {since}, and this job uses "
                   f"{lumen_version}. So it cannot be published yet. It still runs in PRISM. To publish now, set Rebuild "
                   "to \"All rows\".")
    since = history_since(settings)
    if lumen_release(lumen_version) < lumen_release(since):
        can = f"LUMEN can do this from release {since}, and this job uses {lumen_version}. So it cannot be published yet. It still runs in PRISM"
        every = [i.ref for i in spec.inputs if i.kind == "model" and i.read == "history"]
        if spec.keeps_history:
            out.append(f"This model keeps history{' and has a surrogate key' if spec.surrogate_key else ''}. {can}.")
        elif spec.surrogate_key or spec.links:
            has = "has a surrogate key" if spec.surrogate_key else "links to the surrogate key of another model"
            out.append(f"This model {has}. {can}.")
        elif spec.codes:
            out.append(f"This model has columns from a code list. {can}.")
        elif every:
            out.append(f"This model reads the old versions of {', '.join(every)}. {can}.")
    if table_format.wants(spec) and (reason := table_format_reason(settings, [spec.model], lumen_version)):
        out.append(reason)
    out += format_3_reasons(settings, spec, repo, adapter)
    for (kind, name), steps in table_format.athena_reads(spec).items():
        if why := table_format.why_input(settings, spec.domain, kind, name):
            out.append(f"{why}. Athena cannot read that, and this model reads it with Athena in the step "
                       f"{', '.join(steps)}. Run that step in Spark.")
    return out


def model_phases(spec: Any, adapter: str) -> list[dict[str, Any]] | None:
    """An Athena phase (steps marked `compute: athena`) before the Spark phase (D103); None without Athena steps."""
    if spec.build.mode != "steps":
        return None
    athena = [st.name for st in spec.build.steps if st.compute == "athena"]
    if not athena:
        return None
    spark = [st.name for st in spec.build.steps if st.compute != "athena"]
    return [{"name": "athena", "steps": athena, "workgroup_parameter": "AthenaWorkGroup", "scratch": dict(ATHENA_SCRATCH)},
            {"name": "spark", "adapter": adapter, "steps": spark}]


def model_job_config(settings: Settings, spec: Any, repo: DomainRepo, *, spec_path: str, infra_path: str | None, digest: str,
                     adapter: str, reason: str, inputs: list[dict[str, Any]], published: dict[str, Any],
                     compiled: dict[str, Any], lumen_version: str | None = None, code_lists: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    stack = resource_name(spec.domain, "model", spec.model)
    if adapter == "glue_spark":
        deploy: dict[str, Any] = {"iac": repo.iac, "template": infra_path, "stack": stack, "resource_name": stack}
    else:  # D103: no compute of its own; lumen-launch starts a job run on the domain's application
        deploy = {"iac": "none", "resource_name": stack,
                  "emr_serverless": {"application_parameter": "EmrApplicationId", "job_role_parameter": "EmrJobRoleArn",
                                     "entry_point": ADAPTERS[adapter]["entry_point"]}}
    steps = spec.build.steps if spec.build.mode == "steps" else []
    phases = model_phases(spec, adapter)
    return {
        "contract": MODEL_CONTRACT,
        "description": GENERATED,
        "model_key": f"{spec.domain}.{spec.model}",
        "domain": spec.domain,
        "model": spec.model,
        "layer": spec.layer,
        "spec": {"contract": MODEL_SPEC_CONTRACT, "version": spec.spec_version, "path": spec_path, "digest": digest},
        "lumen": {"version": lumen_version or repo.lumen_version, "adapter": adapter,
                  "entry_point": ADAPTERS[adapter]["entry_point"]},
        "routing": {"adapter": adapter, "reason": reason},
        "target": {"table": f"{spec.layer}.{spec.table_name}", "key": list(spec.key)},
        "inputs": inputs,
        "build": {"mode": spec.build.mode,
                  **({"steps": {"count": len(steps), "types": sorted({st.type for st in steps}),
                                "checkpoints": [st.name for st in steps if st.kept() == "table"]}} if steps else {})},
        **({"phases": phases} if phases else {}),
        # The Spark SQL LUMEN runs, compiled by PRISM with its own digest (D155).
        "compiled": with_digest(compiled),
        **({"code_lists": code_lists} if code_lists else {}),  # the copies whose values are in the SQL (D219)
        **day_check_block(day_check_job.model_block(settings, spec)),
        "load": spec.load.model_dump(mode="json") if spec.load is not None else {"pattern": "rebuild"},
        "params": [p.model_dump(mode="json", exclude_none=True) for p in spec.params],
        "requires": model_requires(spec, adapter, live=bool(compiled.get("live"))),
        # The same column names as an object job config, so LUMEN reads an object input's current rows (D181).
        "settings": {"audit_columns": dict(MODEL_AUDIT_COLUMNS), **column_settings(settings)},
        "resources": glue_resources(MODEL_RESOURCES[adapter], repo),
        "deploy": deploy,
        "schedule": {"orchestrator": "external"},
        "published": {"spec_version": spec.spec_version, **published},
    }


def render_model_cloudformation(job: dict[str, Any], repo: DomainRepo, job_path: str) -> str:
    """One Glue job for a model (D129): LUMEN's Glue entry point reads the prism-model/v1 job config."""
    version = job["lumen"]["version"]
    name = job["deploy"]["resource_name"]
    res = job["resources"]
    tags = {"prism:domain": job["domain"], "prism:model": job["model"], "prism:layer": job["layer"],
            "prism:spec-version": str(job["spec"]["version"]), "lumen:version": version,
            "lumen:adapter": job["lumen"]["adapter"]}
    resources = {"Job": {"Type": "AWS::Glue::Job", "Properties": {
        "Name": _sub("${Environment}-" + name),
        "Description": f"Model {job['model_key']} v{job['spec']['version']} on LUMEN {version}. {GENERATED}"[:2048],
        "Role": _ref("JobRoleArn"),
        "GlueVersion": repo.glue_version,
        "WorkerType": res["worker_type"],
        "NumberOfWorkers": res["workers"],
        "Timeout": res["timeout_minutes"],
        # One writer per table (D94): two runs of the same model must never write at once.
        "ExecutionProperty": {"MaxConcurrentRuns": 1},
        "Command": {"Name": "glueetl", "PythonVersion": "3",
                    "ScriptLocation": _sub(f"s3://${{LumenArtifactBucket}}/lumen/{version}/glue/lumen_glue_entry.py")},
        "DefaultArguments": {
            "--additional-python-modules": _sub(
                f"s3://${{LumenArtifactBucket}}/lumen/{version}/glue/lumen-{version}-py3-none-any.whl"),
            "--datalake-formats": "iceberg",
            "--enable-continuous-cloudwatch-log": "true",
            "--job_config_uri": _sub("${DomainArtifactUri}/" + job_path),
            "--environment": _ref("Environment"),
            "--warehouse_uri": _ref("WarehouseUri"),
            # Each declared parameter with a default, so a scheduler can override it per run (D155).
            **{f"{PARAM_ARGUMENT}{p['name']}": param_argument(p["default"])
               for p in job.get("params") or [] if p.get("default") is not None},
        },
        "Tags": tags,
    }}}
    template = {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": f"PRISM model {job['model_key']} v{job['spec']['version']} ({job['lumen']['adapter']}). {GENERATED}",
        "Metadata": {"prism": {"contract": MODEL_CONTRACT, "job_config": job_path, "spec_digest": job["spec"]["digest"]},
                     "cfn-lint": {"config": {"ignore_checks": ["W2001"]}}},
        "Parameters": dict(COMMON_PARAMETERS),
        "Resources": resources,
        "Outputs": {"JobName": {"Value": _ref("Job")}},
    }
    return f"# {GENERATED}\n" + yaml.safe_dump(template, sort_keys=False, width=200)


def model_notes(settings: Settings, bundle: ModelBundle, repo: DomainRepo) -> list[str]:
    """What the publish preview says about a model job beyond its files."""
    out = []
    since = model_runner_since(settings)
    if lumen_release(bundle.lumen_version) < lumen_release(since):
        out.append(f"LUMEN {since} is the first release that runs models (model runner, prism-model/v1), and this "
                   f"job is on LUMEN {bundle.lumen_version}. Pin this model, or the domain, to {since} or later before "
                   "you merge. Until then the job does not run.")
    no_default = [p["name"] for p in bundle.job.get("params") or [] if p.get("default") is None]
    if no_default and bundle.adapter == "glue_spark":
        names = ", ".join(f"{PARAM_ARGUMENT}{n}" for n in no_default)
        out.append(f"These parameters have no default, so the Glue job gets no argument for them: {names}. The "
                   "scheduler must pass them on every run.")
    if bundle.adapter == "emr_serverless_spark":
        where = ("the repository variables" if repo.deploy == "github_actions" else
                 f"the launcher's settings (not {repo.parameters_path()})")
        out.append("EMR Serverless creates no stack in this repository: lumen-launch (D95) starts a job run on the "
                   "domain's EMR Serverless application with the job role, both owned by shared infrastructure "
                   f"(EmrApplicationId and EmrJobRoleArn, set in {where}). The deploy files upload the job config "
                   "and skip it.")
    phases = bundle.job.get("phases")
    if phases:
        athena = ", ".join(phases[0]["steps"])
        out.append(f"Steps {athena} run in Athena before the Spark job (D103), into scratch tables named by run. They "
                   "need the domain's Athena workgroup and scratch database (AthenaWorkGroup, ScratchDatabase, "
                   "ScratchUri), which are not in the shared stack parameters yet; the Athena phase runs once LUMEN "
                   "runs Athena steps and those parameters are added.")
    return out


def render_model(settings: Settings, spec: Any, spec_text: str, repo: DomainRepo, *, inputs: list[dict[str, Any]],
                 compiled: dict[str, Any], adapter: str | None = None, picked_by: str | None = None, reason: str | None = None,
                 published: dict[str, Any] | None = None, lumen_version: str | None = None,
                 code_lists: list[dict[str, Any]] | None = None) -> ModelBundle:
    """The files a model adds to a domain repository: its spec, a prism-model/v1 job config, a Glue job template
    (none on EMR Serverless), plus prism.lock, the checks and the deploy files as for an object."""
    chosen, why = route_model(adapter, picked_by)
    reason = reason or why
    digest = spec_digest(spec_text)
    spec_path = repo.model_path("spec", spec.model)
    job_path = repo.model_path("job", spec.model)
    infra_path = repo.model_path("infra", spec.model) if chosen == "glue_spark" else None
    job = model_job_config(settings, spec, repo, spec_path=spec_path, infra_path=infra_path, digest=digest,
                           adapter=chosen, reason=reason, inputs=inputs,
                           published=published or {"by": None, "at": None}, compiled=compiled,
                           lumen_version=lumen_version, code_lists=code_lists)
    bundle = ModelBundle(domain=spec.domain, model=spec.model, layer=spec.layer, version=spec.spec_version,
                         digest=digest, adapter=chosen, reason=reason, lumen_version=job["lumen"]["version"], job=job,
                         lumen_source="job" if lumen_version else "domain")
    bundle.files.append(BundleFile(spec_path, spec_text, "model_spec"))
    bundle.files.append(BundleFile(job_path, json.dumps(job, indent=2) + "\n", "model_job"))
    if infra_path:
        bundle.files.append(BundleFile(infra_path, render_model_cloudformation(job, repo, job_path), "infra"))
    bundle.files.extend(repo_files(repo, {job_path: lumen_version}))
    bundle.warnings.extend(model_notes(settings, bundle, repo))
    bundle.warnings.extend(speed_notes(spec, MODEL_FIELDS))
    bundle.warnings.extend(live_job.notes(spec, late=lumen_release(bundle.lumen_version) < lumen_release(live_since(settings))))
    bundle.warnings.extend(day_check_notes(settings, [spec], [job.get("day_check")], bundle.lumen_version))
    return bundle
