"""Lambda staging, Glue datalake for heavy batches (D97) and how the Lambda starts (D113): routing, job config,
template, deploy files and checks."""

import json
import shutil
import subprocess

import pytest
import yaml

from prism.core import catalog, domain_publish, job_bundle, job_start
from prism.core.github_client import blob_sha
from test_domain_publish import (DOMAIN, REPO, _file, _run_checks, _write_repo,  # noqa: F401
                                 fake, link, repo_of)

CDC = "payment_in_transit"
SPLIT = job_bundle.SPLIT_ADAPTER
KEY = "landing/finance_accounting/fin/payment_in_transit/payment_in_transit__ct_*.csv"


def _config(settings, runtime):
    (settings.root / "config.yaml").write_text(yaml.safe_dump({"runtime": runtime}))


def _split(settings, adapter=None, start=None, **link_values):
    link(settings, {**REPO, **link_values})
    spec = catalog.load_object(settings, DOMAIN, CDC)
    return job_bundle.render(settings, spec, repo_of(settings), adapter=adapter, start=start)


ARRIVAL = "file_arrival"


def _template(bundle):
    return yaml.safe_load(_file(bundle, "infra").content)


# Routing -----------------------------------------------------------------------------------------------------------

def test_cdc_routes_to_the_split_on_a_lumen_release_that_runs_it(settings):
    bundle = _split(settings)  # REPO pins LUMEN 0.3.1
    assert bundle.adapter == SPLIT and "connector cdc -> lambda_glue_split" in bundle.reason
    # The one note is about the shared test cases, which no release lists yet (D224)
    assert bundle.publishable and not [w for w in bundle.warnings if "shared test cases" not in w]


def test_older_lumen_skips_the_split_rule_and_says_why(settings):
    bundle = _split(settings, lumen_version="0.1.1")
    assert bundle.adapter == "glue_spark"
    assert "skipped: it needs LUMEN 0.2.1, the job is on 0.1.1" in bundle.reason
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
    assert any("needs LUMEN 0.2.1 or later" in w and "Lambda image" in w for w in bundle.warnings)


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
    # The orchestrator invokes the Lambda by default (D113): no file-arrival section.
    assert split["trigger"] == {"start": "orchestrator", "landing": {"bucket_parameter": "LandingBucket"}}
    arrival = json.loads(_file(_split(settings, start=ARRIVAL), "job").content)["split"]["trigger"]
    assert arrival == {"start": ARRIVAL, "landing": {"bucket_parameter": "LandingBucket"},
                       "file_arrival": {"key": {"wildcard": KEY}, "bucket_parameter": "LandingBucket"},
                       "catch_up_minutes": 30, "alerts": {"topic_parameter": "AlertTopicArn"}}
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
    split = json.loads(_file(_split(settings, start=ARRIVAL), "job").content)["split"]
    assert split["datalake"]["on_lambda_when"] == {"max_input_mb": 100, "max_rows_in": 7, "max_target_rows": 900}
    assert split["whole_run_on_glue_above_mb"] == 2048
    assert split["trigger"]["catch_up_minutes"] == 5  # held to at least 5 minutes
    _config(settings, {"split": {"whole_run_on_glue_above_mb": "big", "catch_up_minutes": True}})
    split = json.loads(_file(_split(settings, start=ARRIVAL), "job").content)["split"]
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

def test_default_start_is_the_orchestrator(settings):
    bundle = _split(settings)
    t = _template(bundle)
    assert list(t["Parameters"]) == job_bundle.PARAMETER_NAMES  # still one parameter file for every stack
    assert t["Parameters"]["LandingBucket"]["Default"] == "" and t["Parameters"]["AlertTopicArn"]["Default"] == ""
    assert set(t["Resources"]) == {"DatalakeJob", "Function"}  # no EventBridge, no schedule: Control-M invokes it
    assert set(t["Conditions"]) == {"HasArchiveUri", "HasLandingBucket"}
    fn = t["Resources"]["Function"]["Properties"]
    assert fn["Code"]["ImageUri"] == {"Fn::Sub": "${LumenImageUri}:0.3.1"}
    env = fn["Environment"]["Variables"]
    assert env["LUMEN_DATALAKE_JOB_NAME"] == {"Ref": "DatalakeJob"}
    assert env["LUMEN_LANDING_BUCKET"] == {"Ref": "LandingBucket"}  # where it looks for files, in either mode
    assert "LUMEN_ALERT_TOPIC_ARN" not in env
    assert "ReservedConcurrentExecutions" not in fn  # LUMEN serialises per object; new accounts cannot reserve
    glue = t["Resources"]["DatalakeJob"]["Properties"]
    assert glue["Name"] == {"Fn::Sub": "${Environment}-prism-finance-accounting-fin-payment-in-transit-datalake"}
    assert glue["ExecutionProperty"] == {"MaxConcurrentRuns": 1}
    args = glue["DefaultArguments"]
    assert args["--step"] == "datalake" and args["--job_config_uri"] == env["PRISM_JOB_CONFIG_URI"]
    assert args["--landing_bucket"]["Fn::If"][0] == "HasLandingBucket"
    # Both resources carry the LUMEN release, so the PR check reads it from either.
    assert glue["Tags"]["lumen:version"] == "0.3.1"
    assert {"Key": "lumen:version", "Value": "0.3.1"} in fn["Tags"]
    assert t["Metadata"]["prism"]["spec_digest"] == bundle.digest


def test_file_arrival_adds_the_rule_catch_up_and_alerts(settings):
    t = _template(_split(settings, start=ARRIVAL))
    assert set(t["Conditions"]) == {"HasArchiveUri", "HasLandingBucket", "HasAlertTopic"}
    res = t["Resources"]
    assert set(res) == {"DatalakeJob", "Function", "FileArrivalRule", "FileArrivalPermission", "CatchUpRule",
                        "CatchUpPermission", "FunctionEventInvokeConfig", "DatalakeFailureRule"}
    rule = res["FileArrivalRule"]
    assert rule["Condition"] == "HasLandingBucket" and res["FileArrivalPermission"]["Condition"] == "HasLandingBucket"
    assert rule["Properties"]["EventPattern"] == {
        "source": ["aws.s3"], "detail-type": ["Object Created"],
        "detail": {"bucket": {"name": [{"Ref": "LandingBucket"}]}, "object": {"key": [{"wildcard": KEY}]}}}
    catch_up = res["CatchUpRule"]["Properties"]
    assert catch_up["ScheduleExpression"] == "rate(30 minutes)"
    assert json.loads(catch_up["Targets"][0]["Input"]) == {"step": "catch_up"}
    # Failures reach the operations team's topic: the Lambda after its retries, and a failed Glue run.
    invoke = res["FunctionEventInvokeConfig"]["Properties"]
    assert invoke["MaximumRetryAttempts"] == 2 and invoke["Qualifier"] == "$LATEST"
    assert invoke["DestinationConfig"] == {
        "Fn::If": ["HasAlertTopic", {"OnFailure": {"Destination": {"Ref": "AlertTopicArn"}}}, {"Ref": "AWS::NoValue"}]}
    failure = res["DatalakeFailureRule"]
    assert failure["Condition"] == "HasAlertTopic"
    assert failure["Properties"]["EventPattern"]["detail"] == {"jobName": [{"Ref": "DatalakeJob"}],
                                                               "state": ["FAILED", "TIMEOUT", "ERROR"]}
    assert failure["Properties"]["Targets"] == [{"Id": "alerts", "Arn": {"Ref": "AlertTopicArn"}}]
    env = res["Function"]["Properties"]["Environment"]["Variables"]
    assert env["LUMEN_ALERT_TOPIC_ARN"] == {"Ref": "AlertTopicArn"}


def test_the_objects_own_setting_picks_the_start(settings):
    link(settings, REPO)
    assert job_start.mode(settings, DOMAIN, CDC) == "orchestrator"
    job_start.set_mode(settings, DOMAIN, CDC, ARRIVAL)
    spec = catalog.load_object(settings, DOMAIN, CDC)
    assert "FileArrivalRule" in _template(job_bundle.render(settings, spec, repo_of(settings)))["Resources"]
    job_start.set_mode(settings, DOMAIN, CDC, "")
    assert job_start.mode(settings, DOMAIN, CDC) == "orchestrator"
    assert "FileArrivalRule" not in _template(job_bundle.render(settings, spec, repo_of(settings)))["Resources"]
    with pytest.raises(job_start.StartError):
        job_start.set_mode(settings, DOMAIN, "paninfo", ARRIVAL)  # jdbc reads no landing files
    with pytest.raises(job_start.StartError):
        job_start.set_mode(settings, DOMAIN, CDC, "cron")


def test_start_mode_follows_a_rename_and_goes_with_a_delete(settings):
    job_start.set_mode(settings, DOMAIN, CDC, ARRIVAL)
    job_start.rename(settings, DOMAIN, CDC, "pit")
    assert job_start.mode(settings, DOMAIN, "pit") == ARRIVAL and job_start.mode(settings, DOMAIN, CDC) == "orchestrator"
    job_start.forget(settings, DOMAIN, "pit")
    assert job_start.mode(settings, DOMAIN, "pit") == "orchestrator"


def test_job_start_api_round_trip(settings, fake):
    from fastapi.testclient import TestClient

    from prism.api.app import create_app

    link(settings, REPO)
    client = TestClient(create_app(settings))
    url = f"/api/objects/{DOMAIN}/{CDC}/job-start"
    got = client.get(url).json()
    assert got["start"] == "orchestrator" and got["applies"] and len(got["options"]) == 2
    assert client.put(url, json={"start": ARRIVAL}).json()["start"] == ARRIVAL
    preview = client.get(f"/api/objects/{DOMAIN}/{CDC}/domain-repo/preview").json()
    infra = next(f for f in preview["files"] if f["kind"] == "infra")
    assert "FileArrivalRule" in infra["content"]
    assert any("AlertTopicArn" in w for w in preview["warnings"])
    refused = client.put(f"/api/objects/{DOMAIN}/paninfo/job-start", json={"start": ARRIVAL})
    assert refused.status_code == 400 and "jdbc" in refused.json()["detail"]
    assert client.get(f"/api/objects/{DOMAIN}/paninfo/job-start").json()["applies"] is False
    assert client.get(f"/api/objects/{DOMAIN}/nope/job-start").status_code == 404


def test_no_catch_up_schedule_when_it_is_off(settings):
    _config(settings, {"split": {"catch_up_minutes": 0}})
    res = _template(_split(settings, start=ARRIVAL))["Resources"]
    assert "CatchUpRule" not in res and "CatchUpPermission" not in res and "FileArrivalRule" in res


@pytest.mark.skipif(not shutil.which("cfn-lint"), reason="cfn-lint is not installed")
@pytest.mark.parametrize("start", ["orchestrator", ARRIVAL])
def test_split_template_passes_cfn_lint(settings, tmp_path, start):
    path = tmp_path / "split.yaml"
    path.write_text(_file(_split(settings, start=start), "infra").content)
    proc = subprocess.run(["cfn-lint", str(path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# Deploy files ----------------------------------------------------------------------------------------------------------

def test_new_parameter_file_has_an_empty_landing_bucket_and_alert_topic(settings):
    params = json.loads(_file(_split(settings), "parameters").content)["Parameters"]
    assert params["LandingBucket"] == "" and params["AlertTopicArn"] == ""
    assert list(params) == job_bundle.PARAMETER_NAMES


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


def test_file_arrival_publish_adds_an_empty_alert_topic(settings, fake):
    link(settings, REPO)
    path = repo_of(settings).parameters_path()
    fake.commits["c0"][path] = json.dumps({"Parameters": {"Environment": "dev"}})
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, CDC)["files"]}
    assert "AlertTopicArn" not in json.loads(files[path]["content"])["Parameters"]  # orchestrator: Control-M alerts
    job_start.set_mode(settings, DOMAIN, CDC, ARRIVAL)
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, CDC)["files"]}
    assert json.loads(files[path]["content"])["Parameters"] == {"Environment": "dev", "AlertTopicArn": "",
                                                                "LandingBucket": ""}
    assert "adds an empty AlertTopicArn" in files[path]["note"]


@pytest.mark.skipif(not (shutil.which("bash") and shutil.which("jq")), reason="needs bash and jq")
def test_buildspec_always_passes_landing_bucket_and_alert_topic(settings, tmp_path):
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
    # Passed even when empty, so clearing one removes the rule or the alerts instead of keeping the old value.
    assert "LandingBucket= " in deploy + " " and "ArchiveUri= " in deploy + " " and "AlertTopicArn= " in deploy + " "
    assert "--stack-name dev-prism-finance-accounting-fin-payment-in-transit" in deploy


def test_earlier_unedited_buildspec_and_workflow_are_brought_up_to_date(settings, fake):
    link(settings, REPO)
    repo = repo_of(settings)
    for earlier in (job_bundle.render_buildspec(repo, landing=False), job_bundle.render_buildspec(repo, alerts=False)):
        fake.commits["c0"][repo.buildspec_path()] = earlier
        files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, CDC)["files"]}
        f = files[repo.buildspec_path()]
        assert f["status"] == "changed" and "AlertTopicArn" in f["note"]
        assert blob_sha(f["content"]) == blob_sha(job_bundle.render_buildspec(repo))
    assert "events PutRule" in f["content"] and "AlertTopicArn" in f["content"]
    actions = repo.model_copy(update={"deploy": "github_actions"})
    legacy = [x for b in job_bundle.repo_files(actions) if b.kind == "workflow" for x in b.legacy]
    assert job_bundle.render_workflow(actions, landing=False) in legacy
    assert job_bundle.render_workflow(actions, alerts=False) in legacy


def test_workflow_passes_the_landing_bucket_and_starts_the_lambda(settings):
    text = _file(_split(settings, deploy="github_actions"), "workflow").content
    yaml.safe_load(text)
    assert 'LandingBucket="${{ vars.LANDING_BUCKET }}"' in text and "LANDING_BUCKET (optional, D97)" in text
    assert 'AlertTopicArn="${{ vars.ALERT_TOPIC_ARN }}"' in text and "ALERT_TOPIC_ARN (optional, D113)" in text
    assert "lambda_pyiceberg|lambda_glue_split) aws lambda invoke" in text


# Preview, pull request and checks ------------------------------------------------------------------------------------

def test_preview_and_pull_request_explain_how_it_runs(settings, fake):
    link(settings, REPO)
    preview = domain_publish.preview(settings, DOMAIN, CDC)
    assert preview["adapter"] == SPLIT and preview["publishable"]
    assert SPLIT in {a["value"] for a in preview["adapters"]}
    assert any("Control-M" in w and "LandingBucket in prism/deploy/parameters.json" in w for w in preview["warnings"])
    domain_publish.open_pull_request(settings, DOMAIN, CDC)
    body = fake.pulls[-1]["body"]
    assert "How it runs (D97)" in body and "256 MB" in body and "Started by the orchestrator (D113)" in body
    assert "prism-finance-accounting-fin-payment-in-transit-datalake" in body and KEY not in body
    job_start.set_mode(settings, DOMAIN, CDC, ARRIVAL)
    text = domain_publish._split_text(_split(settings), repo_of(settings))
    assert "Starts when a file lands (D113)" in text and KEY in text and "AlertTopicArn" in text


def test_check_script_passes_on_a_split_bundle(settings, tmp_path):
    repo_dir = tmp_path / "repo"
    _write_repo(_split(settings), repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for name in ("spec_digest", "lumen_pin", "template_matches_job"):
        assert events[name]["check"]["state"] == "passed"
    assert events["cfn_lint"]["check"]["state"] in ("passed", "not_applicable")


def test_check_needs_an_alert_topic_for_file_arrival(settings, tmp_path):
    repo_dir = tmp_path / "repo"
    _write_repo(_split(settings, start=ARRIVAL), repo_dir)
    params = repo_dir / "prism/deploy/parameters.json"
    values = json.loads(params.read_text())

    def run(**changes):
        values["Parameters"].update(changes)
        params.write_text(json.dumps(values))
        return _run_checks(repo_dir, tmp_path)

    proc, events = run()  # no LandingBucket: no rule deployed, nothing unwatched
    assert events["alert_topic"]["check"]["state"] == "not_applicable" and proc.returncode == 0
    proc, events = run(LandingBucket="example-landing")
    assert events["alert_topic"]["check"]["state"] == "failed" and proc.returncode == 1
    assert "fin/payment_in_transit" in events["alert_topic"]["check"]["reason"]
    proc, events = run(AlertTopicArn="not-an-arn")
    assert events["alert_topic"]["check"]["state"] == "failed"
    proc, events = run(AlertTopicArn="arn:aws:sns:us-east-2:000000000000:data-alerts")
    assert events["alert_topic"]["check"]["state"] == "passed" and proc.returncode == 0
    # An orchestrator-started job needs no topic: Control-M raises the incident.
    _write_repo(_split(settings), repo_dir)
    proc, events = run(LandingBucket="example-landing", AlertTopicArn="")
    assert events["alert_topic"]["check"]["state"] == "not_applicable"


def test_a_d97_job_config_without_start_still_starts_on_file_arrival(settings, tmp_path):
    """A job config published under D97 carries `file_arrival` but no `start`: re-rendering its template (a LUMEN
    move, D96) keeps the rule, and the check still asks for an alert topic."""
    bundle = _split(settings, start=ARRIVAL)
    job = json.loads(_file(bundle, "job").content)
    del job["split"]["trigger"]["start"]
    assert job_bundle.trigger_start(job["split"]["trigger"]) == ARRIVAL
    assert job_bundle.trigger_start({"landing": {}}) == "orchestrator"
    resources = yaml.safe_load(job_bundle.render_job_template(job, repo_of(settings), bundle.job_path))["Resources"]
    assert {"FileArrivalRule", "FunctionEventInvokeConfig"} <= set(resources)

    repo_dir = tmp_path / "repo"
    _write_repo(bundle, repo_dir)
    (repo_dir / bundle.job_path).write_text(json.dumps(job), encoding="utf-8", newline="\n")
    params = repo_dir / "prism/deploy/parameters.json"
    values = json.loads(params.read_text())
    values["Parameters"]["LandingBucket"] = "example-landing"
    params.write_text(json.dumps(values))
    _, events = _run_checks(repo_dir, tmp_path)
    assert events["alert_topic"]["check"]["state"] == "failed"
