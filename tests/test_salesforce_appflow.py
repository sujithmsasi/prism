"""Salesforce objects copied by Amazon AppFlow (D112): the spec's appflow block, the flow PRISM generates into the
object's stack with the split load, the job config LUMEN reads, the PR check, and the local run on simulated
AppFlow output. Everything runs against the stand-in org; nothing calls AWS."""

import json
import shutil
import subprocess

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.connectors.file_csv import read_file
from prism.connectors.salesforce import forget_tokens
from prism.core import appflow, catalog, domain_publish, domains as domain_ops, job_bundle, salesforce_source, \
    source_types
from prism.core.domain_repo_files import prism_check
from prism.core.spec import AppFlowOptions, ObjectSpec, SalesforceSource
from prism.core.spec_io import dump_object_spec, parse_object_spec

D = "finance_accounting"
REF = "PRISM_CRM_URL"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv(REF, "")
    forget_tokens()
    yield
    forget_tokens()


@pytest.fixture
def crm(settings):
    source_types.add_system(settings, D, "crm", "salesforce")
    salesforce_source.use_demo_org(settings, D, "crm")
    return settings


def link(settings, **over):
    current = catalog.load_domain(settings, D)
    repo = {"repo": "example-org/finance-accounting-aws", "lumen_version": "0.4.0",
            "appflow_connections": {"crm": "${Environment}-crm"}, **over}
    domain_ops.update(settings, D, {"owner": current.owner, "description": current.description,
                                    "repositories": [repo]})


def imported(settings, name="Account", **source):
    salesforce_source.import_objects(settings, D, "crm", [{"name": name, "api": "appflow"}], publish=True)
    obj = salesforce_source.column_name(name)
    if source:
        spec = catalog.load_object(settings, D, obj)
        data = spec.model_dump(mode="json", exclude_none=True)
        data["source"].update(source)
        data["spec_version"] = spec.spec_version
        return ObjectSpec.model_validate(data)
    return catalog.load_object(settings, D, obj)


def template(bundle) -> dict:
    text = next(f.content for f in bundle.files if f.kind == "infra")
    return yaml.safe_load(text)


# Spec -------------------------------------------------------------------------------------------------------------

def test_schedule_is_written_as_appflow_writes_it():
    assert AppFlowOptions(schedule="rate(1 hour)").schedule == "rate(1hours)"
    assert AppFlowOptions(schedule="rate(15minutes)").schedule == "rate(15minutes)"
    assert AppFlowOptions(schedule="cron(0 2 * * ? *)").schedule == "cron(0 2 * * ? *)"
    with pytest.raises(ValueError, match="rate"):
        AppFlowOptions(schedule="every hour")


def test_appflow_rules_follow_what_appflow_can_do():
    base = {"system": "crm", "sobject": "Account", "api": "appflow"}
    with pytest.raises(ValueError, match="needs appflow.schedule"):
        SalesforceSource(**base)
    with pytest.raises(ValueError, match="incrementally only on a schedule"):
        SalesforceSource(**base, extract="incremental", watermark_column="system_modstamp",
                         appflow={"trigger": "on_demand"})
    with pytest.raises(ValueError, match="on-demand flow has no schedule"):
        SalesforceSource(**base, appflow={"trigger": "on_demand", "schedule": "rate(1days)"})
    with pytest.raises(ValueError, match="existing AppFlow flow needs its flow_name"):
        SalesforceSource(**base, appflow={"flow": "existing", "landing_prefix": "crm/account"})
    with pytest.raises(ValueError, match="landing_prefix, where it writes"):
        SalesforceSource(**base, flow_name="crm-account", appflow={"flow": "existing"})
    with pytest.raises(ValueError, match="appflow objects only"):
        SalesforceSource(system="crm", sobject="Account", appflow={"schedule": "rate(1days)"})
    with pytest.raises(ValueError, match="landing_prefix is a path"):
        AppFlowOptions(landing_prefix="s3://bucket/x")
    ok = SalesforceSource(**base, appflow={"trigger": "on_demand"}, deletes="key_compare")
    assert ok.deletes == "key_compare" and ok.appflow_options.data_transfer_api == "bulkv2"
    existing = SalesforceSource(**base, flow_name="crm-account", appflow={"flow": "existing",
                                                                          "landing_prefix": "/crm/account/"})
    assert existing.appflow.landing_prefix == "crm/account"


def test_filters_must_name_columns(crm):
    with pytest.raises(ValueError, match="nope is not a column"):
        imported(crm, appflow={"schedule": "rate(1days)", "filters": [
            {"column": "nope", "operator": "equal_to", "value": "x"}]})


# Import -----------------------------------------------------------------------------------------------------------

def test_a_full_appflow_block_round_trips_through_the_writer(crm):
    spec = imported(crm, appflow={
        "schedule": "rate(6hours)", "schedule_offset_minutes": 15, "data_transfer_api": "rest", "file_type": "parquet",
        "initial_from": "2025-01-01", "deactivate_after_failures": 3, "description": "Opportunity copy",
        "landing_prefix": "crm/opportunity",
        "filters": [{"column": "created_date", "operator": "between", "value": "2025-01-01", "value_to": "2026-01-01"}]})
    text = dump_object_spec(spec)
    again = parse_object_spec(text)
    assert again == spec and dump_object_spec(again) == text
    assert again.source.appflow.filters[0].value_to == "2026-01-01"


def test_edit_domain_api_round_trips_appflow_connections(crm):
    client = TestClient(create_app(crm))
    current = client.get(f"/api/domains/{D}").json()
    repo = {"repo": "example-org/finance-accounting-aws", "appflow_connections": {"crm": "${Environment}-crm"}}
    saved = client.put(f"/api/domains/{D}", json={"owner": current["owner"], "repositories": [repo]})
    assert saved.status_code == 200, saved.text
    assert saved.json()["repositories"][0]["appflow_connections"] == {"crm": "${Environment}-crm"}
    bad = client.put(f"/api/domains/{D}", json={"owner": current["owner"],
                                               "repositories": [{**repo, "appflow_connections": {"crm": "a b"}}]})
    assert bad.status_code == 422


def test_import_drafts_an_appflow_object_from_the_describe(crm):
    spec = imported(crm)
    src = spec.source
    assert src.api == "appflow" and src.extract == "incremental" and src.watermark_column == "system_modstamp"
    assert src.deletes == "query_all" and src.appflow.schedule == "rate(1days)" and src.appflow.flow == "generated"
    assert spec.datalake.effective_date == "column"
    summary = catalog.object_summary(crm, spec)
    assert summary["runnable"] and summary["source"]["landing_prefix"] == "appflow/finance_accounting/crm/account"


def test_wizard_draft_defaults_to_a_generated_daily_flow(crm):
    draft = source_types.draft_object(crm, D, "crm", "crm_case", {"connector": "salesforce", "api": "appflow",
                                                                   "sobject": "Case"}, columns=["Id", "Subject"])
    assert draft["valid"], draft["errors"]
    assert draft["spec"]["source"]["appflow"] == {"schedule": "rate(1days)"}
    on_demand = source_types.draft_object(crm, D, "crm", "crm_task", {
        "connector": "salesforce", "api": "appflow", "sobject": "Task", "appflow": {"trigger": "on_demand"}},
        columns=["Id"])
    assert on_demand["valid"] and on_demand["spec"]["source"]["appflow"] == {"trigger": "on_demand"}


# Publish ----------------------------------------------------------------------------------------------------------

def test_publish_generates_the_flow_and_the_split_load(crm):
    imported(crm)
    link(crm)
    bundle = domain_publish._bundle(crm, D, "account", None)[2]
    assert bundle.adapter == "appflow" and bundle.publishable, bundle.warnings
    doc = template(bundle)
    res = doc["Resources"]
    assert {"Flow", "InitialFlow", "KeysFlow", "Function", "DatalakeJob", "FlowRunRule", "FlowRunPermission",
            "CatchUpRule"} <= set(res)
    assert "FileArrivalRule" not in res  # an execution loads as one batch, when AppFlow says the run is complete

    flow = res["Flow"]["Properties"]
    assert res["Flow"]["Condition"] == "HasLandingBucket"
    assert flow["FlowName"] == {"Fn::Sub": "${Environment}-prism-finance-accounting-crm-account"}
    assert flow["FlowStatus"] == "Active"
    assert "FlowStatus" not in res["InitialFlow"]["Properties"]  # on-demand flows are Active by default
    assert res["KeysFlow"]["Properties"]["FlowStatus"] == "Active"
    src = flow["SourceFlowConfig"]
    assert src["ConnectorProfileName"] == {"Fn::Sub": "${Environment}-crm"}
    assert src["SourceConnectorProperties"]["Salesforce"] == {
        "Object": "Account", "EnableDynamicFieldUpdate": False, "IncludeDeletedRecords": True,
        "DataTransferApi": "BULKV2"}
    assert src["IncrementalPullConfig"] == {"DatetimeTypeFieldName": "SystemModstamp"}
    assert flow["TriggerConfig"] == {"TriggerType": "Scheduled", "TriggerProperties": {
        "ScheduleExpression": "rate(1days)", "DataPullMode": "Incremental"}}
    s3 = flow["DestinationFlowConfigList"][0]["DestinationConnectorProperties"]["S3"]
    assert s3["BucketName"] == {"Ref": "LandingBucket"} and s3["BucketPrefix"] == "appflow/finance_accounting/crm/account"
    assert s3["S3OutputFormatConfig"]["FileType"] == "CSV"
    assert s3["S3OutputFormatConfig"]["PrefixConfig"]["PathPrefixHierarchy"] == ["EXECUTION_ID"]
    spec = catalog.load_object(crm, D, "account")
    projection = flow["Tasks"][0]
    assert projection["ConnectorOperator"] == {"Salesforce": "PROJECTION"}
    assert projection["SourceFields"] == [c.source for c in spec.columns]
    assert {t["DestinationField"] for t in flow["Tasks"] if t["TaskType"] == "Map"} == set(projection["SourceFields"])
    assert "BillingAddress" not in projection["SourceFields"]  # Bulk API 2.0 returns no compound fields

    initial = res["InitialFlow"]["Properties"]
    assert initial["TriggerConfig"] == {"TriggerType": "OnDemand"} and "IncrementalPullConfig" not in initial[
        "SourceFlowConfig"]
    keys = res["KeysFlow"]["Properties"]
    assert keys["Tasks"][0]["SourceFields"] == ["Id"]
    assert keys["TriggerConfig"]["TriggerProperties"] == {"ScheduleExpression": "rate(7days)", "DataPullMode": "Complete"}

    rule = res["FlowRunRule"]["Properties"]
    assert rule["EventPattern"]["detail-type"] == ["AppFlow End Flow Run Report"]
    assert {"Fn::Sub": "${Environment}-prism-finance-accounting-crm-account"} in rule["EventPattern"]["detail"]["flow-name"]
    assert rule["Targets"][0]["Arn"] == {"Fn::GetAtt": ["Function", "Arn"]}

    job = bundle.job
    assert job["lumen"]["adapter"] == "appflow" and job["lumen"]["entry_point"] == "lumen.entry.lambda_handler.handler"
    assert job["split"]["trigger"]["appflow_run"]["flow_names"][0] == "${Environment}-prism-finance-accounting-crm-account"
    assert job["appflow"]["load"]["unit"] == "execution" and job["appflow"]["key_compare"]["max_close_pct"] == 5
    assert job["salesforce"]["connection"]["ref"] == REF
    # Moving the job to another LUMEN release renders the same stack from the job config alone (D96).
    assert job_bundle.render_job_template(job, domain_publish._bundle(crm, D, "account", None)[1],
                                          bundle.job_path) == next(f.content for f in bundle.files if f.kind == "infra")
    notes = " ".join(bundle.warnings)
    assert "appflow.amazonaws.com" in notes and "Start the initial flow once" in notes
    assert "UseConnectorProfile" in notes and "DescribeFlowExecutionRecords and StartFlow" in notes


def test_without_an_appflow_connection_publish_is_blocked(crm):
    imported(crm)
    link(crm, appflow_connections={})
    bundle = domain_publish._bundle(crm, D, "account", None)[2]
    assert not bundle.publishable and "AppFlow connections in Edit domain" in " ".join(bundle.warnings)


def test_another_engine_cannot_publish_an_appflow_object(crm):
    imported(crm)
    link(crm)
    bundle = domain_publish._bundle(crm, D, "account", "glue_spark")[2]
    assert not bundle.publishable and "publishes with the AppFlow adapter" in " ".join(bundle.warnings)


def test_an_older_lumen_keeps_appflow_and_says_which_release_it_needs(crm):
    imported(crm)
    link(crm, lumen_version="0.1.0")
    bundle = domain_publish._bundle(crm, D, "account", None)[2]
    assert bundle.adapter == "appflow"  # no stand-in: nothing else loads what the flow writes
    assert any("needs LUMEN 0.4.0" in w for w in bundle.warnings)


@pytest.mark.skipif(not shutil.which("cfn-lint"), reason="cfn-lint is not installed")
def test_appflow_templates_pass_cfn_lint(crm, tmp_path):
    imported(crm)
    link(crm)
    scheduled = domain_publish._bundle(crm, D, "account", None)[2]
    spec = imported(crm, extract="full", watermark_column=None, deletes="key_compare", appflow={
        "trigger": "on_demand", "file_type": "parquet",
        "filters": [{"column": "created_date", "operator": "between", "value": "2026-01-01", "value_to": "2026-07-01"}]})
    on_demand = job_bundle.render(crm, spec, domain_publish._bundle(crm, D, "account", None)[1])
    for i, bundle in enumerate((scheduled, on_demand)):
        path = tmp_path / f"appflow-{i}.yaml"
        path.write_text(next(f.content for f in bundle.files if f.kind == "infra"))
        proc = subprocess.run(["cfn-lint", str(path)], capture_output=True, text=True)
        assert proc.returncode == 0, proc.stdout + proc.stderr


def test_on_demand_full_flow_with_filters(crm):
    spec = imported(crm, extract="full", watermark_column=None, deletes="none", appflow={
        "trigger": "on_demand", "file_type": "parquet", "data_transfer_api": "rest", "filters": [
            {"column": "industry", "operator": "equal_to", "value": "Banking"},
            {"column": "created_date", "operator": "between", "value": "2026-01-01",
             "value_to": "2026-07-01T00:00:00Z"}]})
    link(crm)
    _, repo, _ = domain_publish._bundle(crm, D, "account", None)
    bundle = job_bundle.render(crm, spec, repo)
    res = template(bundle)["Resources"]
    assert "InitialFlow" not in res and "KeysFlow" not in res
    flow = res["Flow"]["Properties"]
    assert flow["TriggerConfig"] == {"TriggerType": "OnDemand"}
    assert "FlowStatus" not in flow
    assert flow["SourceFlowConfig"]["SourceConnectorProperties"]["Salesforce"]["DataTransferApi"] == "REST_SYNC"
    s3 = flow["DestinationFlowConfigList"][0]["DestinationConnectorProperties"]["S3"]["S3OutputFormatConfig"]
    assert s3["FileType"] == "PARQUET" and s3["PreserveSourceDataTyping"] is True
    filters = [t for t in flow["Tasks"] if t["TaskType"] == "Filter"][1:]
    assert filters[0] == {"TaskType": "Filter", "SourceFields": ["Industry"],
                          "ConnectorOperator": {"Salesforce": "EQUAL_TO"},
                          "TaskProperties": [{"Key": "DATA_TYPE", "Value": "string"},
                                             {"Key": "VALUE", "Value": "Banking"}]}
    assert filters[1]["ConnectorOperator"] == {"Salesforce": "BETWEEN"}
    assert filters[1]["TaskProperties"] == [{"Key": "DATA_TYPE", "Value": "datetime"},
                                            {"Key": "LOWER_BOUND", "Value": "1767225600000"},
                                            {"Key": "UPPER_BOUND", "Value": "1782864000000"}]
    assert bundle.job["appflow"]["orchestration"] == "controlm"


def test_an_existing_flow_gets_only_the_load_and_its_rule(crm):
    spec = imported(crm, flow_name="crm-account-to-s3", deletes="none",
                    appflow={"flow": "existing", "landing_prefix": "salesforce/account"})
    link(crm, appflow_connections={})  # not needed: the flow is not PRISM's
    _, repo, _ = domain_publish._bundle(crm, D, "account", None)
    bundle = job_bundle.render(crm, spec, repo)
    assert bundle.publishable, bundle.warnings
    res = template(bundle)["Resources"]
    assert not {"Flow", "InitialFlow", "KeysFlow"} & set(res)
    assert res["FlowRunRule"]["Properties"]["EventPattern"]["detail"]["flow-name"] == ["crm-account-to-s3"]
    assert bundle.job["appflow"]["landing"]["prefix"] == "salesforce/account"


def test_pr_check_needs_a_landing_bucket_for_appflow_jobs(tmp_path):
    params = tmp_path / "prism" / "deploy" / "parameters.json"
    params.parent.mkdir(parents=True)
    ev = prism_check.Evidence("ci", "system")
    prism_check.check_landing_bucket(ev, tmp_path, params, {"LandingBucket": ""}, ["crm/account"])
    prism_check.check_landing_bucket(ev, tmp_path, params, {"LandingBucket": "landing-dev"}, ["crm/account"])
    prism_check.check_landing_bucket(ev, tmp_path, params, {}, [])
    states = [e["result"]["state"] if "result" in e else e.get("state") for e in ev.events]
    text = json.dumps(ev.events)
    assert "PRISM-DEPLOY-02" in text and "crm/account write their files to it" in text
    assert len(ev.failed) == 1 and len(states) == 3


# Loading AppFlow output -------------------------------------------------------------------------------------------

def test_isdeleted_rows_are_deletes_only_with_query_all(crm, tmp_path):
    spec = imported(crm)
    exe = appflow.simulate(crm, spec, "appflow_run_2")
    read = read_file(crm, spec, exe.files[0], "b1", __import__("datetime").datetime.now())
    ops = {r["id"]: r["op_type"] for r in read.rows}
    assert list(ops.values()).count("D") == 1
    keep = spec.model_copy(update={"source": spec.source.model_copy(update={"deletes": "none"})})
    assert {r["op_type"] for r in read_file(crm, keep, exe.files[0], "b1", __import__("datetime").datetime.now()).rows} == {"I"}


def test_local_run_loads_simulated_executions_in_order(crm):
    spec = imported(crm)
    assert [o["value"] for o in catalog.run_options(crm, spec)] == ["landed", "appflow_initial", "appflow_run_2",
                                                                    "appflow_keys"]
    first = catalog.run_object(crm, spec, sample="appflow_initial")[0]
    assert first["status"] == "succeeded" and first["rows"]["datalake_inserted"] == 40
    assert first["appflow"]["flow"] == "initial"
    second = catalog.run_object(crm, spec, sample="appflow_run_2")[0]
    # 3 changed + 1 delete as updates, 2 new, and the record touched without a change adds no version
    assert second["rows"]["datalake_inserted"] == 2 and second["rows"]["datalake_updated"] == 4
    assert second["rows"]["datalake_deleted"] == 1 and second["rows"]["datalake_skipped"] == 1
    again = catalog.run_object(crm, spec, sample="appflow_run_2")[0]
    assert again["status"] == "skipped_already_loaded"
    keys = catalog.run_object(crm, spec, sample="appflow_keys")[0]
    assert keys["status"] == "succeeded" and keys["rows"]["datalake_deleted"] == 1
    assert catalog.object_summary(crm, spec)["datalake_rows"] == 40
    landed = catalog.landed_files(crm, spec)
    assert len(landed) == 2 and all("prism-finance-accounting-crm-account" in str(p) for p in landed)
    assert "/2026/12/01/" in landed[0].as_posix()
    rerun = catalog.run_object(crm, spec, sample="landed")
    assert [r["status"] for r in rerun] == ["skipped_already_loaded"] * 3  # two executions, then the keys


def test_a_keys_snapshot_that_would_close_too_many_is_refused(crm):
    spec = imported(crm)
    catalog.run_object(crm, spec, sample="appflow_initial")
    exe = appflow.simulate(crm, spec, "appflow_keys")
    exe.files[0].write_text("Id\na0X000000000000001\n", encoding="utf-8")  # a failed or filtered extract
    out = catalog.run_object(crm, spec, sample="landed")
    assert out[-1]["status"] == "stopped_tests_failed" and "would close 39 of 40" in out[-1]["message"]
    assert catalog.object_summary(crm, spec)["datalake_rows"] == 40


def test_new_ids_in_a_keys_snapshot_do_not_hide_missing_ones(crm):
    spec = imported(crm)
    catalog.run_object(crm, spec, sample="appflow_initial")
    exe = appflow.simulate(crm, spec, "appflow_keys")
    ids = [f"a0X{i:015d}" for i in range(6, 101)]  # 5 of the 40 loaded are gone, 60 created since the last load
    exe.files[0].write_text("Id\n" + "\n".join(ids) + "\n", encoding="utf-8")
    out = catalog.run_object(crm, spec, sample="landed")
    assert out[-1]["status"] == "stopped_tests_failed" and "would close 5 of 40" in out[-1]["message"]


def test_query_all_on_appflow_needs_an_isdeleted_column(crm):
    spec = imported(crm)
    data = spec.model_dump(mode="json", exclude_none=True)
    data["columns"] = [c for c in data["columns"] if c["source"] != "IsDeleted"]
    with pytest.raises(ValueError, match="needs a column with source IsDeleted"):
        ObjectSpec.model_validate(data)
    data["source"]["deletes"] = "key_compare"
    ObjectSpec.model_validate(data)


def test_full_extracts_close_keys_missing_from_the_snapshot(crm):
    spec = imported(crm, extract="full", watermark_column=None, deletes="none")
    data = spec.model_dump(mode="json", exclude_none=True)
    data["load_mode"] = "full_file"
    data.pop("datalake", None)
    spec = ObjectSpec.model_validate(data)
    assert [o["value"] for o in catalog.run_options(crm, spec)][1:] == ["appflow_full_1", "appflow_full_2"]
    catalog.run_object(crm, spec, sample="appflow_full_1")
    second = catalog.run_object(crm, spec, sample="appflow_full_2")[0]
    assert second["rows"]["datalake_deleted"] == 1 and second["rows"]["datalake_inserted"] == 1


def test_pubsub_objects_still_do_not_run_locally(crm):
    """Bulk API and REST API objects pull records on Run now since D120 (tests/test_salesforce_pull.py)."""
    salesforce_source.import_objects(crm, D, "crm", [{"name": "Contact", "api": "pubsub_api"}], publish=True)
    spec = catalog.load_object(crm, D, "contact")
    assert not catalog.runs_locally(spec) and catalog.run_options(crm, spec) == []
    with pytest.raises(catalog.NotRunnable):
        catalog.run_object(crm, spec)


def test_api_import_and_run(crm, tmp_path):
    client = TestClient(create_app(crm, web_dist=tmp_path / "no-dist"))
    base = f"/api/domains/{D}/systems/crm/salesforce"
    out = client.post(f"{base}/import", json={"objects": [{"name": "Opportunity", "api": "appflow"}],
                                              "publish": True}).json()
    assert out["results"][0]["status"] == "published", out
    options = client.get(f"/api/objects/{D}/opportunity/run-options").json()
    assert options[1]["value"] == "appflow_initial"
    ran = client.post(f"/api/objects/{D}/opportunity/runs", json={"sample": "appflow_initial"}).json()
    assert ran["results"][0]["status"] == "succeeded" and ran["summary"]["datalake_rows"] == 40
    bad = client.post(f"/api/objects/{D}/opportunity/runs", json={"sample": "qlik_initial"})
    assert bad.status_code == 404


def test_a_flow_run_started_load_sends_failures_to_the_alert_topic(crm):
    """No orchestrator watches a load that a finished flow run starts (D113): the stack wires the alert topic."""
    imported(crm)
    link(crm)
    bundle = domain_publish._bundle(crm, D, "account", None)[2]
    job = bundle.job
    assert job["split"]["trigger"]["alerts"] == {"topic_parameter": "AlertTopicArn"}
    assert job_bundle.trigger_start(job["split"]["trigger"]) == "file_arrival"
    res = template(bundle)["Resources"]
    assert {"FunctionEventInvokeConfig", "DatalakeFailureRule"} <= set(res)
    assert "FileArrivalRule" not in res
