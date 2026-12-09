"""Workflows (D117): spec, conditions, checks, local runs, API."""

import copy
from datetime import date

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import conditions, jdbc_source, workflows
from prism.core.workflow_spec import WorkflowSpec

D = "finance_accounting"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    monkeypatch.setenv("PRISM_APS_URL", "")


@pytest.fixture
def aps(settings):
    jdbc_source.use_sample(settings, D, "aps")


def wf(**over):
    data = {
        "workflow": "w1", "domain": D,
        "params": [{"name": "open_status", "default": "open"}],
        "nodes": [
            {"name": "load_txn", "object": "onetimetransaction"},
            {"name": "load_pan", "object": "paninfo"},
            {"name": "master", "model": "merchant_activity", "after": ["load_txn", "load_pan"],
             "params": {"open_status": ":open_status"}},
            {"name": "gate", "gate": {"node": "master"}, "after": ["master"]},
            {"name": "month_end", "branch": [{"when": "calendar.is_month_end", "then": ["tell"]}, {"otherwise": []}],
             "after": ["gate"]},
            {"name": "tell", "notify": {"channel": "finance", "message": "Ready for :business_date"}},
            {"name": "legacy", "external_job": {"name": "old_glue_job"}, "after": ["gate"]},
        ],
    }
    data.update(over)
    return data


# Spec and conditions ---------------------------------------------------------------------------

@pytest.mark.parametrize("change, message", [
    (lambda d: d["nodes"].append({"name": "load_txn", "object": "paninfo"}), "unique"),
    (lambda d: d["nodes"][2].update(after=["nope"]), "not a node"),
    (lambda d: d["nodes"][0].update(model="card_transaction"), "exactly one of"),
    (lambda d: d["nodes"][0].update(params={"x": 1}), "only model nodes"),
    (lambda d: d["nodes"][5].update(after=["load_txn"]), "chosen by branch"),
    (lambda d: d.update(trigger={"type": "schedule"}), "cron"),
    (lambda d: d["nodes"][4].update(branch=[{"otherwise": []}]), "at least one case"),
])
def test_invalid_workflows(change, message):
    data = copy.deepcopy(wf())
    change(data)
    with pytest.raises(ValidationError, match=message):
        WorkflowSpec.model_validate(data)


def test_conditions_parse_check_and_evaluate():
    ctx = {"params": {"business_date": date(2026, 11, 30), "full": True, "n": 3},
           "calendar": conditions.calendar_facts(date(2026, 11, 30)),
           "nodes": {"m": {"status": "failed", "rows_written": 0, "max_severity": "warn"}}}
    assert conditions.evaluate("calendar.is_month_end and :full", ctx)
    assert conditions.evaluate("nodes.m.status == 'failed' or nodes.m.rows_written > 10", ctx)
    assert conditions.evaluate("nodes.m.controls.max_severity in ['warn', 'fail']", ctx)
    assert not conditions.evaluate("not (params.n >= 3)", ctx)
    assert conditions.evaluate("business_date == '2026-11-30'", ctx)
    assert conditions.check("nodes.x.status == 'failed'", params=set(), nodes={"m"}) == ["unknown node 'x'"]
    assert conditions.check(":nope", params={"a"}, nodes=set()) == ["unknown parameter 'nope'"]
    assert "unknown node field" in conditions.check("nodes.m.colour == 1", params=set(), nodes={"m"})[0]
    assert conditions.check("a ==", params=set(), nodes=set())  # does not parse
    with pytest.raises(conditions.ConditionError):
        conditions.parse("__import__('os')")


# Checks ----------------------------------------------------------------------------------------

def test_analyse_finds_order_derived_dependencies_and_problems(settings):
    spec = WorkflowSpec.model_validate(wf())
    found = workflows.analyse(settings, spec)
    assert found["problems"] == []
    assert found["order"][:3] == ["load_txn", "load_pan", "master"]
    assert found["levels"]["tell"] == 4

    derived = wf()
    derived["nodes"][2]["after"] = []  # master reads both loads: core adds them
    found = workflows.analyse(settings, WorkflowSpec.model_validate(derived))
    assert sorted(found["derived"]["master"]) == ["load_pan", "load_txn"]
    assert found["order"].index("master") > found["order"].index("load_txn")

    bad = wf()
    bad["nodes"][0]["object"] = "no_such_object"
    bad["nodes"][2]["params"] = {"nope": 1}
    bad["nodes"].append({"name": "x", "notify": {"channel": "c", "message": "m"}, "when": "nodes.ghost.status == 'failed'"})
    problems = workflows.analyse(settings, WorkflowSpec.model_validate(bad))["problems"]
    assert any("no_such_object" in p for p in problems)
    assert any("no parameter 'nope'" in p for p in problems)
    assert any("unknown node 'ghost'" in p for p in problems)


def test_cycle_is_refused(settings):
    data = wf()
    data["nodes"][0]["after"] = ["master"]
    found = workflows.analyse(settings, WorkflowSpec.model_validate(data))
    assert any("cycle" in p for p in found["problems"])


def test_external_inputs_are_listed(settings):
    data = wf(nodes=[{"name": "master", "model": "merchant_activity"}])
    found = workflows.analyse(settings, WorkflowSpec.model_validate(data))
    assert {e["ref"] for e in found["external_inputs"]} == {"onetimetransaction", "paninfo"}


def test_repo_example_is_valid(settings):
    spec, status = workflows.load_workflow(settings, D, "card_activity_daily")
    assert status == "baseline"
    assert workflows.analyse(settings, spec)["problems"] == []
    assert "card_activity_daily" in [w["workflow"] for w in workflows.list_workflows(settings, D)]


# Running ---------------------------------------------------------------------------------------

def test_local_run_month_end(settings, aps):
    workflows.save_draft(settings, D, "w1", wf())
    workflows.publish(settings, D, "w1")
    r = workflows.run_workflow(settings, D, "w1", business_date=date(2026, 11, 30))
    by = {n["name"]: n for n in r["nodes"]}
    assert r["contract"] == "prism-workflow-run/v1"
    assert by["load_txn"]["status"] == "succeeded" and by["load_txn"]["rows_written"]
    assert by["master"]["status"] == "succeeded" and by["master"]["rows_written"] > 0
    assert by["gate"]["status"] == "succeeded"
    assert by["month_end"]["chosen"] == ["tell"] and by["tell"]["status"] == "succeeded"
    assert "Ready for 2026-11-30" in by["tell"]["message"]
    assert by["legacy"]["status"] == "skipped"  # external jobs do not run locally
    assert r["status"] == "succeeded"
    assert workflows.detail(settings, D, "w1")["runs"][0]["run_id"] == r["run_id"]


def test_local_run_not_month_end_and_failure_policy(settings, aps):
    data = wf()
    data["nodes"].append({"name": "on_fail", "notify": {"channel": "c", "message": "m"},
                          "when": "nodes.master.status == 'failed'", "after": ["master"], "run_on": "any_finish"})
    workflows.save_draft(settings, D, "w1", data)
    r = workflows.run_workflow(settings, D, "w1", business_date=date(2026, 11, 10))
    by = {n["name"]: n for n in r["nodes"]}
    assert by["tell"]["reason"] == "not_chosen" and by["on_fail"]["reason"] == "condition"


def test_upstream_failure_skips_dependents(settings):
    # no APS connection: both loads fail, so the model and what follows are skipped
    workflows.save_draft(settings, D, "w1", wf())
    r = workflows.run_workflow(settings, D, "w1")
    by = {n["name"]: n for n in r["nodes"]}
    assert by["load_txn"]["status"] == "failed"
    assert by["master"]["reason"] == "upstream_failed" and by["gate"]["reason"] == "upstream_skipped"
    assert r["status"] == "failed"


def test_wait_node_and_rerun_from_node(settings, aps):
    data = wf(nodes=[{"name": "wait_txn", "wait": {"object": "onetimetransaction", "for": "any_data"}},
                     {"name": "master", "model": "merchant_activity", "after": ["wait_txn"]}])
    workflows.save_draft(settings, D, "w2", data)
    r = workflows.run_workflow(settings, D, "w2")
    assert r["nodes"][0]["status"] == "failed" and r["nodes"][0]["waiting"]
    assert r["nodes"][1]["reason"] == "upstream_failed"
    ignored = workflows.run_workflow(settings, D, "w2", ignore_waits=True)
    assert ignored["status"] == "succeeded"
    rerun = workflows.run_workflow(settings, D, "w2", start_at="master", ignore_waits=True)
    assert rerun["nodes"][0]["reason"] == "not_rerun" and rerun["nodes"][1]["status"] == "succeeded"


def test_save_refuses_problems(settings):
    data = wf()
    data["nodes"][0]["object"] = "no_such_object"
    with pytest.raises(workflows.WorkflowError, match="no_such_object"):
        workflows.save_draft(settings, D, "w1", data)


def test_api(settings, tmp_path, aps):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    base = f"/api/domains/{D}/workflows"
    assert "card_activity_daily" in [w["workflow"] for w in client.get(base).json()]
    pv = client.post(f"{base}/preview", json={"spec": wf()}).json()
    assert pv["ok"] and pv["order"][0] == "load_txn"
    assert client.post(f"{base}/preview", json={"spec": {"nodes": []}}).json()["errors"]
    assert client.put(f"{base}/w1", json={"spec": wf()}).json()["status"] == "draft"
    bad = wf()
    bad["nodes"][0]["object"] = "nope"
    assert client.put(f"{base}/w1", json={"spec": bad}).status_code == 409
    assert client.post(f"{base}/w1/publish").json()["status"] == "published"
    run = client.post(f"{base}/w1/run", json={"business_date": "2026-11-30"}).json()
    assert run["status"] == "succeeded"
    assert client.get(f"{base}/w1").json()["runs"][0]["run_id"] == run["run_id"]
    assert client.get(f"{base}/nope").status_code == 404


# Review follow-ups -------------------------------------------------------------------------------

def test_repo_example_round_trips_through_the_writer(settings):
    spec, _ = workflows.load_workflow(settings, D, "card_activity_daily")
    text = workflows.dump_workflow(spec)
    again = WorkflowSpec.model_validate(yaml.safe_load(text))
    assert again == spec
    assert workflows.dump_workflow(again) == text
    path = workflows._paths(settings, D, "card_activity_daily")["baseline"]
    assert path.read_text(encoding="utf-8") == text  # the example is what the writer writes


def test_analyse_refuses_two_writers_misplaced_gates_and_unknown_refs(settings):
    data = wf()
    data["nodes"].append({"name": "master_again", "model": "merchant_activity", "after": ["gate"]})
    data["nodes"].append({"name": "early_gate", "gate": {"node": "legacy"}})
    data["nodes"].append({"name": "m2", "model": "no_such_model"})
    data["nodes"].append({"name": "g2", "run_group": "no_such_group"})
    data["nodes"].append({"name": "w2", "wait": {"object": "no_such_object"}})
    found = workflows.analyse(settings, WorkflowSpec.model_validate(data))
    problems = found["problems"]
    assert any("written by both master and master_again" in p for p in problems)
    assert "legacy" in found["dependencies"]["early_gate"]  # a gate always runs after the step it checks
    assert any("no_such_model is not a model" in p for p in problems)
    assert any("no_such_group is not a run group" in p for p in problems)
    assert any("waits for no_such_object" in p for p in problems)


def test_rename_node_updates_every_reference():
    data = wf()
    data["nodes"].append({"name": "oncall", "notify": {"channel": "c", "message": "m"}, "after": ["master"],
                          "when": "nodes.master.status == 'failed' and params.note != 'nodes.master.status'"})
    out = workflows.rename_node(data, "master", "merchant_master")
    names = [n["name"] for n in out["nodes"]]
    assert "merchant_master" in names and "master" not in names
    assert out["nodes"][3]["gate"]["node"] == "merchant_master"
    assert out["nodes"][3]["after"] == ["merchant_master"]
    assert out["nodes"][-1]["when"] == "nodes.merchant_master.status == 'failed' and params.note != 'nodes.master.status'"
    branched = workflows.rename_node(wf(), "tell", "tell_finance")
    assert branched["nodes"][4]["branch"][0]["then"] == ["tell_finance"]
    assert conditions.rename_node("nodes.a.rows_written > 0 or nodes.ab.status == 'x'", "a", "b") == \
        "nodes.b.rows_written > 0 or nodes.ab.status == 'x'"
    assert conditions.rename_node("not (valid", "a", "b") == "not (valid"


def test_rename_node_api(settings):
    client = TestClient(create_app(settings))
    r = client.post(f"/api/domains/{D}/workflows/rename-node", json={"spec": wf(), "old": "gate", "new": "master_gate"})
    assert r.status_code == 200
    assert r.json()["spec"]["nodes"][4]["after"] == ["master_gate"]


def test_publish_records_versions(settings):
    workflows.save_draft(settings, D, "w1", wf())
    workflows.publish(settings, D, "w1")
    workflows.save_draft(settings, D, "w1", wf(description="second"))
    out = workflows.publish(settings, D, "w1")
    assert [v["version"] for v in out["versions"]] == [1, 2]
    assert out["versions"][-1]["published_by"]
    assert len(out["versions"][-1]["digest"]) > 8
