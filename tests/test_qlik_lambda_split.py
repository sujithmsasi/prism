"""Lambda staging, Glue datalake for heavy batches (D97): routing, job config, template, deploy files and checks."""

import json
import shutil
import subprocess

import pytest
import yaml

from prism.core import catalog, domain_publish, job_bundle
from prism.core.github_client import blob_sha
from test_domain_publish import (DOMAIN, REPO, _file, _run_checks, _write_repo,  # noqa: F401
                                 fake, link, repo_of)

CDC = "payment_in_transit"
SPLIT = job_bundle.SPLIT_ADAPTER
KEY = "landing/finance_accounting/fin/payment_in_transit/payment_in_transit__ct_*.csv"


def _config(settings, runtime):
    (settings.root / "config.yaml").write_text(yaml.safe_dump({"runtime": runtime}))


def _split(settings, adapter=None, **link_values):
    link(settings, {**REPO, **link_values})
    spec = catalog.load_object(settings, DOMAIN, CDC)
    return job_bundle.render(settings, spec, repo_of(settings), adapter=adapter)


def _template(bundle):
    return yaml.safe_load(_file(bundle, "infra").content)


# Routing -----------------------------------------------------------------------------------------------------------

def test_cdc_routes_to_the_split_on_a_lumen_release_that_runs_it(settings):
    bundle = _split(settings)  # REPO pins LUMEN 0.3.1
    assert bundle.adapter == SPLIT and "connector cdc -> lambda_glue_split" in bundle.reason
    assert bundle.publishable and not bundle.warnings


def test_older_lumen_skips_the_split_rule_and_says_why(settings):
    bundle = _split(settings, lumen_version="0.1.1")
    assert bundle.adapter == "glue_spark"
    assert "skipped: it needs LUMEN 0.3.0, the job is on 0.1.1" in bundle.reason
    assert "no rule matched -> default glue_spark" in bundle.reason
    # Other sources route as before.
    jdbc = catalog.load_object(settings, DOMAIN, "paninfo")
    assert job_bundle.route(settings, jdbc, lumen_version="0.1.1")[0] == "glue_spark"


def test_config_sets_the_release_that_runs_the_split(settings):
    _config(settings, {"adapter_since": {SPLIT: "0.5.0"}})
    assert _split(settings).adapter == "glue_spark"  # 0.3.1 < 0.5.0
    _config(settings, {"adapter_since": {SPLIT: "0.1.0"}})
    assert _split(settings, lumen_version="0.1.1").adapter == SPLIT


def test_a_picked_split_on_an_older_release_warns_but_still_renders(settings):
    bundle = _split(settings, adapter=SPLIT, lumen_version="0.1.0")
    assert bundle.adapter == SPLIT and bundle.publishable
    assert any("needs LUMEN 0.3.0 or later" in w and "Lambda image" in w for w in bundle.warnings)


def test_split_refuses_sources_that_do_not_land_files(settings):
    link(settings, REPO)
    spec = catalog.load_object(settings, DOMAIN, "paninfo")  # jdbc
    bundle = job_bundle.render(settings, spec, repo_of(settings), adapter=SPLIT)
    assert not bundle.publishable and "infra" not in {f.kind for f in bundle.files}
    assert any("not jdbc" in w for w in bundle.warnings)


# Job config ----------------------------------------------------------------------------------------------------------

def test_job_config_names_both_steps_and_the_limits(settings):
    job = json.loads(_file(_split(settings), "job").content)
    assert job["lumen"] == {"version": "0.3.1", "adapter": SPLIT, "entry_point": "lumen.entry.lambda_handler.handler"}
    split = job["split"]
    assert split["staging"] == {"adapter": "lambda_pyiceberg", "entry_point": "lumen.entry.lambda_handler.handler",
                                "layers": ["staging"]}
    assert split["datalake"]["adapter"] == "glue_spark" and split["datalake"]["entry_point"] == "lumen.entry.glue"
    assert split["datalake"]["layers"] == ["datalake", "base"]  # the seeded spec keeps a 1:1 base
    assert split["datalake"]["on_lambda_when"] == {"max_input_mb": 256, "max_rows_in": 2_000_000,
                                                   "max_target_rows": 5_000_000}
    assert split["whole_run_on_glue_above_mb"] == 512
    assert split["trigger"] == {"file_arrival": {"key": {"wildcard": KEY}, "bucket_parameter": "LandingBucket"},
                                "catch_up_minutes": 30}
    assert set(job["resources"]) == {"lambda", "glue"}
    assert job["deploy"]["datalake_job_name"] == "prism-finance-accounting-fin-payment-in-transit-datalake"
    assert len("preprod-" + job["deploy"]["resource_name"]) <= 64
    # Only split jobs carry the new section: the other job configs keep LUMEN 0.1.0's shape.
    glue = json.loads(_file(_split(settings, adapter="glue_spark"), "job").content)
    assert "split" not in glue and "datalake_job_name" not in glue["deploy"]


def test_limits_come_from_the_small_size_class_then_runtime_split(settings):
    _config(settings, {"size_classes": {"small": {"max_input_mb": 100, "max_target_rows": 900}},
                       "split": {"datalake_on_lambda": {"max_rows_in": 7}, "whole_run_on_glue_above_mb": 2048,
                                 "catch_up_minutes": 2}})
    split = json.loads(_file(_split(settings), "job").content)["split"]
    assert split["datalake"]["on_lambda_when"] == {"max_input_mb": 100, "max_rows_in": 7, "max_target_rows": 900}
    assert split["whole_run_on_glue_above_mb"] == 2048
    assert split["trigger"]["catch_up_minutes"] == 5  # held to at least 5 minutes
    _config(settings, {"split": {"whole_run_on_glue_above_mb": "big", "catch_up_minutes": True}})
    split = json.loads(_file(_split(settings), "job").content)["split"]
    assert split["whole_run_on_glue_above_mb"] == 512 and split["trigger"]["catch_up_minutes"] == 30


def test_landing_key_filter_falls_back_to_a_prefix():
    class Source:
        location = "/landing/x"
        file_pattern = "a_??.csv"

    class Spec:
        source = Source()

    assert job_bundle.landing_key_filter(Spec()) == {"prefix": "landing/x/"}
    Source.file_pattern = "a_*.csv"
    assert job_bundle.landing_key_filter(Spec()) == {"wildcard": "landing/x/a_*.csv"}


# Template ------------------------------------------------------------------------------------------------------------

def test_template_has_the_lambda_the_glue_job_and_the_triggers(settings):
    bundle = _split(settings)
    t = _template(bundle)
    assert list(t["Parameters"]) == job_bundle.PARAMETER_NAMES  # still one parameter file for every stack
    assert t["Parameters"]["LandingBucket"]["Default"] == ""
    assert set(t["Conditions"]) == {"HasArchiveUri", "HasLandingBucket"}
    res = t["Resources"]
    assert set(res) == {"DatalakeJob", "Function", "FileArrivalRule", "FileArrivalPermission", "CatchUpRule",
                        "CatchUpPermission"}
    fn = res["Function"]["Properties"]
    assert fn["Code"]["ImageUri"] == {"Fn::Sub": "${LumenImageUri}:0.3.1"}
    assert fn["Environment"]["Variables"]["LUMEN_DATALAKE_JOB_NAME"] == {"Ref": "DatalakeJob"}
    assert fn["Environment"]["Variables"]["LUMEN_LANDING_BUCKET"] == {"Ref": "LandingBucket"}
    assert "ReservedConcurrentExecutions" not in fn  # LUMEN serialises per object; new accounts cannot reserve
    glue = res["DatalakeJob"]["Properties"]
    assert glue["Name"] == {"Fn::Sub": "${Environment}-prism-finance-accounting-fin-payment-in-transit-datalake"}
    assert glue["ExecutionProperty"] == {"MaxConcurrentRuns": 1}
    args = glue["DefaultArguments"]
    assert args["--step"] == "datalake" and args["--job_config_uri"] == fn["Environment"]["Variables"]["PRISM_JOB_CONFIG_URI"]
    assert args["--landing_bucket"]["Fn::If"][0] == "HasLandingBucket"
    rule = res["FileArrivalRule"]
    assert rule["Condition"] == "HasLandingBucket" and res["FileArrivalPermission"]["Condition"] == "HasLandingBucket"
    assert rule["Properties"]["EventPattern"] == {
        "source": ["aws.s3"], "detail-type": ["Object Created"],
        "detail": {"bucket": {"name": [{"Ref": "LandingBucket"}]}, "object": {"key": [{"wildcard": KEY}]}}}
    catch_up = res["CatchUpRule"]["Properties"]
    assert catch_up["ScheduleExpression"] == "rate(30 minutes)"
    assert json.loads(catch_up["Targets"][0]["Input"]) == {"step": "catch_up"}
    # Both resources carry the LUMEN release, so the PR check reads it from either.
    assert glue["Tags"]["lumen:version"] == "0.3.1"
    assert {"Key": "lumen:version", "Value": "0.3.1"} in fn["Tags"]
    assert t["Metadata"]["prism"]["spec_digest"] == bundle.digest


def test_no_catch_up_schedule_when_it_is_off(settings):
    _config(settings, {"split": {"catch_up_minutes": 0}})
    res = _template(_split(settings))["Resources"]
    assert "CatchUpRule" not in res and "CatchUpPermission" not in res


@pytest.mark.skipif(not shutil.which("cfn-lint"), reason="cfn-lint is not installed")
def test_split_template_passes_cfn_lint(settings, tmp_path):
    path = tmp_path / "split.yaml"
    path.write_text(_file(_split(settings), "infra").content)
    proc = subprocess.run(["cfn-lint", str(path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# Deploy files ----------------------------------------------------------------------------------------------------------

def test_new_parameter_file_has_an_empty_landing_bucket(settings):
    params = json.loads(_file(_split(settings), "parameters").content)["Parameters"]
    assert params["LandingBucket"] == "" and list(params) == job_bundle.PARAMETER_NAMES


def test_existing_parameter_file_gains_landing_bucket_only_for_a_split_job(settings, fake):
    link(settings, {**REPO, "archive_uri": "s3://example-archive/a"})
    path = repo_of(settings).parameters_path()
    fake.commits["c0"][path] = json.dumps({"Parameters": {"Environment": "dev", "WarehouseUri": "s3://w/h"}})
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, CDC)["files"]}
    written = json.loads(files[path]["content"])["Parameters"]
    assert written == {"Environment": "dev", "WarehouseUri": "s3://w/h", "ArchiveUri": "s3://example-archive/a",
                       "LandingBucket": ""}
    assert "adds ArchiveUri" in files[path]["note"] and "adds an empty LandingBucket" in files[path]["note"]
    # A Glue object leaves LandingBucket out.
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, "adyen_settlement_detail")["files"]}
    assert "LandingBucket" not in json.loads(files[path]["content"])["Parameters"]
    # A value the team set is kept.
    fake.commits["c0"][path] = json.dumps({"Parameters": {"Environment": "dev", "ArchiveUri": "",
                                                          "LandingBucket": "team-landing"}})
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, CDC)["files"]}
    assert files[path]["status"] == "kept"


@pytest.mark.skipif(not (shutil.which("bash") and shutil.which("jq")), reason="needs bash and jq")
def test_buildspec_always_passes_landing_bucket(settings, tmp_path):
    bundle = _split(settings)
    repo_dir = tmp_path / "repo"
    _write_repo(bundle, repo_dir)
    params = repo_dir / "prism/deploy/parameters.json"
    values = json.loads(params.read_text())
    values["Parameters"].update(JobRoleArn="role", DomainArtifactUri="uri", WarehouseUri="wh")
    params.write_text(json.dumps(values))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "aws").write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$AWS_LOG"\n')
    (bin_dir / "aws").chmod(0o755)
    log = tmp_path / "aws.log"
    script = yaml.safe_load(_file(bundle, "buildspec").content)["phases"]["build"]["commands"][0]
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "AWS_LOG": str(log), "PRISM_PARAMETERS_FILE": "prism/deploy/parameters.json"}
    proc = subprocess.run(["bash", "-c", script], cwd=repo_dir, env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    deploy = next(c for c in log.read_text().splitlines() if c.startswith("cloudformation deploy"))
    # Passed even when empty, so clearing it removes the file-arrival rule instead of keeping the old value.
    assert "LandingBucket= " in deploy + " " and "ArchiveUri= " in deploy + " "
    assert "--stack-name dev-prism-finance-accounting-fin-payment-in-transit" in deploy


def test_earlier_unedited_buildspec_and_workflow_are_brought_up_to_date(settings, fake):
    link(settings, REPO)
    repo = repo_of(settings)
    fake.commits["c0"][repo.buildspec_path()] = job_bundle.render_buildspec(repo, landing=False)
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, CDC)["files"]}
    f = files[repo.buildspec_path()]
    assert f["status"] == "changed" and "LandingBucket" in f["note"]
    assert blob_sha(f["content"]) == blob_sha(job_bundle.render_buildspec(repo))
    assert "events PutRule" in f["content"]
    actions = repo.model_copy(update={"deploy": "github_actions"})
    assert job_bundle.render_workflow(actions, landing=False) in [
        x for b in job_bundle.repo_files(actions) if b.kind == "workflow" for x in b.legacy]


def test_workflow_passes_the_landing_bucket_and_starts_the_lambda(settings):
    text = _file(_split(settings, deploy="github_actions"), "workflow").content
    yaml.safe_load(text)
    assert 'LandingBucket="${{ vars.LANDING_BUCKET }}"' in text and "LANDING_BUCKET (optional, D97)" in text
    assert "lambda_pyiceberg|lambda_glue_split) aws lambda invoke" in text


# Preview, pull request and checks ------------------------------------------------------------------------------------

def test_preview_and_pull_request_explain_how_it_runs(settings, fake):
    link(settings, REPO)
    preview = domain_publish.preview(settings, DOMAIN, CDC)
    assert preview["adapter"] == SPLIT and preview["publishable"]
    assert SPLIT in {a["value"] for a in preview["adapters"]}
    assert any("LandingBucket in prism/deploy/parameters.json" in w for w in preview["warnings"])
    domain_publish.open_pull_request(settings, DOMAIN, CDC)
    body = fake.pulls[-1]["body"]
    assert "How it runs (D97)" in body and "256 MB" in body and KEY in body
    assert "prism-finance-accounting-fin-payment-in-transit-datalake" in body


def test_check_script_passes_on_a_split_bundle(settings, tmp_path):
    repo_dir = tmp_path / "repo"
    _write_repo(_split(settings), repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for name in ("spec_digest", "lumen_pin", "template_matches_job"):
        assert events[name]["check"]["state"] == "passed"
    assert events["cfn_lint"]["check"]["state"] in ("passed", "not_applicable")
