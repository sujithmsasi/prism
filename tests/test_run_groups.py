"""Run groups (D80, D91): the spec, membership checks, the local group run, and publishing a group."""

import json
import shutil
import subprocess

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import catalog, domain_publish, job_bundle, lumen_pins, run_groups, standard_columns
from prism.core import domains as domain_ops
from prism.core.config import Settings
from prism.core.github_client import blob_sha
from prism.core.lifecycle import LifecycleError
from prism.core.run_group_spec import RunGroupSpec, run_order, waits_on
from prism.core.spec_io import dump_object_spec
from test_domain_publish import REPO, FakeGitHub, _run_checks, _write_repo

DOMAIN = "finance_accounting"
ADYEN = "adyen_settlement_detail"


def group(**over):
    data = {"name": "daily_small", "domain": DOMAIN, "members": ["paninfo", "onetimetransaction"]}
    data.update(over)
    return data


@pytest.fixture
def fake(monkeypatch):
    from prism.core import domain_repos

    gh = FakeGitHub()
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    return gh


def link(settings, *repos):
    current = catalog.load_domain(settings, DOMAIN)
    domain_ops.update(settings, DOMAIN, {"owner": current.owner, "description": current.description,
                                         "repositories": list(repos)})


# The spec ----------------------------------------------------------------------------------------------------

def test_members_may_be_written_as_names_and_dump_back_short():
    spec = RunGroupSpec.model_validate(group(members=["a", {"object": "b", "after": ["a"]}]))
    assert [m.object for m in spec.members] == ["a", "b"] and spec.members[1].after == ["a"]
    text = run_groups.dump_group(spec)
    assert yaml.safe_load(text)["members"] == ["a", {"object": "b", "after": ["a"]}]
    assert RunGroupSpec.model_validate(yaml.safe_load(text)) == spec


@pytest.mark.parametrize("over, message", [
    ({"trigger": "schedule"}, "needs a schedule"),
    ({"schedule": "cron(0 6 * * ? *)"}, "only used with trigger schedule"),
    ({"trigger": "schedule", "schedule": "every day"}, "cron expression"),
    ({"wait_limit_minutes": 30}, "only used with trigger on_inputs"),
    ({"members": ["a", "a"]}, "listed twice"),
    ({"members": [{"object": "a", "after": ["a"]}]}, "cannot wait on itself"),
    ({"members": [{"object": "a", "after": ["zz"]}]}, "not a member"),
    ({"members": [{"object": "a", "after": ["b"]}, {"object": "b", "after": ["a"]}]}, "cycle"),
    ({"members": ["a", "b", "c"], "budget": {"max_members": 2}}, "max_members"),
    ({"members": []}, "at least 1"),
    ({"name": "Daily"}, "snake_case"),
    ({"failure_policy": "retry"}, "continue"),
    ({"max_parallel": 0}, "greater than or equal to 1"),
])
def test_spec_refuses(over, message):
    with pytest.raises(ValidationError, match=message):
        RunGroupSpec.model_validate(group(**over))


def test_triggers_that_are_valid():
    RunGroupSpec.model_validate(group(trigger="schedule", schedule="cron(0 6 * * ? *)"))
    RunGroupSpec.model_validate(group(trigger="schedule", schedule="0 6 * * *"))
    RunGroupSpec.model_validate(group(trigger="on_inputs", wait_limit_minutes=90))


def test_run_order_follows_after_then_the_listed_order():
    spec = RunGroupSpec.model_validate(group(members=[{"object": "c", "after": ["b"]}, "a",
                                                      {"object": "b", "after": ["a"]}, "d"]))
    assert run_order(spec) == ["a", "b", "c", "d"]
    assert waits_on(spec, "a") == {"b", "c"} and waits_on(spec, "d") == set()


# Membership and lifecycle ------------------------------------------------------------------------------------

def test_candidates_list_every_object_with_size_and_eligibility(settings):
    rows = {r["object"]: r for r in run_groups.candidates(settings, DOMAIN)}
    assert {"paninfo", ADYEN, "payment_in_transit", "eft_return"} <= set(rows)
    assert rows["paninfo"]["eligible"] and rows["paninfo"]["size"]["class"] == "unknown"
    assert rows["paninfo"]["connector"] == "jdbc" and rows["paninfo"]["system"] == "aps"


def test_size_class_and_streaming_rules():
    limits = {"small": 10, "medium": 100}
    never = {"last_run": None}
    assert run_groups.size_class(never, limits)["class"] == "unknown"
    ran = {"last_run": {"status": "succeeded"}}
    assert run_groups.size_class({**ran, "datalake_rows": 10}, limits)["class"] == "small"
    assert run_groups.size_class({**ran, "datalake_rows": 50}, limits)["class"] == "medium"
    large = run_groups.size_class({**ran, "datalake_rows": 101}, limits)
    assert large["class"] == "large" and "101" in large["basis"]
    assert "Too large" in run_groups.ineligible_reason({"connector": "file_csv"}, large)
    small = run_groups.size_class({**ran, "datalake_rows": 1}, limits)
    assert "Streaming" in run_groups.ineligible_reason({"connector": "kafka"}, small)
    assert "Streaming" in run_groups.ineligible_reason({"connector": "salesforce", "source": {"api": "pubsub_api"}}, small)
    assert "AppFlow" in run_groups.ineligible_reason({"connector": "salesforce", "source": {"api": "appflow"}}, small)
    assert run_groups.ineligible_reason({"connector": "salesforce", "source": {"api": "bulk_api"}}, small) is None


def test_save_publish_and_versions(settings):
    detail = run_groups.save_draft(settings, DOMAIN, "daily_small", group())
    assert detail["status"] == "draft" and detail["version"] == 1 and not detail["has_published"]
    assert detail["plan"]["order"] == ["paninfo", "onetimetransaction"]
    detail = run_groups.publish(settings, DOMAIN, "daily_small")
    assert detail["status"] == "published" and detail["live_version"] == 1
    assert detail["versions"][0]["version"] == 1 and detail["versions"][0]["digest"].startswith("sha256:")
    # Saving the same content again leaves no draft; a change is version 2.
    assert run_groups.save_draft(settings, DOMAIN, "daily_small", group())["status"] == "published"
    detail = run_groups.save_draft(settings, DOMAIN, "daily_small", group(max_parallel=2))
    assert detail["status"] == "draft" and detail["version"] == 2 and detail["live_version"] == 1
    run_groups.publish(settings, DOMAIN, "daily_small")
    assert run_groups.live_group(settings, DOMAIN, "daily_small").max_parallel == 2
    assert len(run_groups.group_detail(settings, DOMAIN, "daily_small")["versions"]) == 2
    assert [g["name"] for g in run_groups.list_groups(settings, DOMAIN)] == ["daily_small"]
    with pytest.raises(run_groups.RunGroupError, match="no draft"):
        run_groups.publish(settings, DOMAIN, "daily_small")


def test_save_refuses_unknown_and_already_grouped_members(settings):
    with pytest.raises(run_groups.RunGroupError, match="not an object"):
        run_groups.save_draft(settings, DOMAIN, "g1", group(members=["paninfo", "no_such_table"]))
    run_groups.save_draft(settings, DOMAIN, "g1", group())
    with pytest.raises(run_groups.RunGroupError, match="Already in run group g1"):
        run_groups.save_draft(settings, DOMAIN, "g2", group(members=["paninfo"]))
    rows = {r["object"]: r for r in run_groups.candidates(settings, DOMAIN, "g2")}
    assert rows["paninfo"]["run_group"] == "g1" and not rows["paninfo"]["eligible"]
    # Editing g1 itself does not trip over its own members; a disabled group frees them.
    run_groups.save_draft(settings, DOMAIN, "g1", group(enabled=False))
    run_groups.save_draft(settings, DOMAIN, "g2", group(members=["paninfo"]))


def test_discard_and_delete(settings):
    run_groups.save_draft(settings, DOMAIN, "g1", group())
    assert run_groups.discard_draft(settings, DOMAIN, "g1") is None
    assert run_groups.list_groups(settings, DOMAIN) == []
    run_groups.save_draft(settings, DOMAIN, "g1", group())
    run_groups.publish(settings, DOMAIN, "g1")
    assert run_groups.delete_group(settings, DOMAIN, "g1") == {"deleted": "g1"}
    with pytest.raises(catalog.NotFound):
        run_groups.group_detail(settings, DOMAIN, "g1")


@pytest.fixture
def repo_specs(tmp_path):
    """A copy of specs/ with a run group in the repo baseline."""
    specs = tmp_path / "specs"
    shutil.copytree(REPO_ROOT / "specs", specs)
    folder = specs / DOMAIN / "run_groups"
    folder.mkdir()
    (folder / "eft_daily.yaml").write_text(yaml.safe_dump(group(name="eft_daily", members=["eft_return", "eft_rejection"])))
    return Settings(root=tmp_path, landing=tmp_path / "landing", warehouse=tmp_path / "warehouse", specs=specs)


REPO_ROOT = __import__("pathlib").Path(__file__).resolve().parents[1]


def test_baseline_group_is_read_and_never_taken_for_an_object(repo_specs):
    assert "eft_daily" not in catalog.baseline_paths(repo_specs, DOMAIN)
    detail = run_groups.group_detail(repo_specs, DOMAIN, "eft_daily")
    assert detail["status"] == "baseline" and detail["baseline"] and detail["has_published"]
    with pytest.raises(run_groups.RunGroupError, match="defined in the repository"):
        run_groups.delete_group(repo_specs, DOMAIN, "eft_daily")
    # An edit from the UI is the next version after the baseline.
    assert run_groups.save_draft(repo_specs, DOMAIN, "eft_daily", group(members=["eft_return"]))["version"] == 2


def test_objects_in_a_group_cannot_be_renamed_or_deleted(settings):
    run_groups.save_draft(settings, DOMAIN, "g1", group(members=["eft_return"]))
    detail = catalog.object_detail(settings, DOMAIN, "eft_return")
    assert detail["run_group"] == "g1"
    assert not detail["delete"]["allowed"] and "run group g1" in detail["delete"]["reason"]
    with pytest.raises(LifecycleError, match="run group g1"):
        catalog.delete_object(settings, DOMAIN, "eft_return")


# Running locally ---------------------------------------------------------------------------------------------

def test_roll_up():
    def members(*statuses):
        return [{"status": s} for s in statuses]

    assert run_groups.roll_up(members("succeeded", "skipped", "no_input"))["status"] == "succeeded"
    partial = run_groups.roll_up(members("succeeded", "failed"))
    assert partial["status"] == "partial" and partial["job_result"] == "failed"
    assert run_groups.roll_up(members("succeeded", "failed"), "failed")["job_result"] == "succeeded"
    assert run_groups.roll_up(members("failed", "skipped_dependency", "no_input"))["status"] == "failed"
    assert run_groups.roll_up(members("no_input", "not_runnable_locally"))["status"] == "no_input"
    assert run_groups.roll_up(members("succeeded", "failed"))["counts"] == {
        "total": 2, "ok": 1, "failed": 1, "succeeded": 1}


def test_group_run_keeps_each_member_separate(settings):
    """paninfo fails (aps has no connection here), the adyen file loads, the CDC object has nothing to load."""
    run_groups.save_draft(settings, DOMAIN, "g1", group(members=["paninfo", ADYEN, "payment_in_transit"]))
    run = run_groups.run_group(settings, DOMAIN, "g1", inputs={ADYEN: "clean"})
    by = {m["object"]: m for m in run["members"]}
    assert by["paninfo"]["status"] == "failed" and "connection for aps is not set" in by["paninfo"]["message"]
    assert by[ADYEN]["status"] == "succeeded" and by[ADYEN]["rows"]["datalake"] == 40
    assert by["payment_in_transit"]["status"] == "no_input"
    assert run["status"] == "partial" and run["job_result"] == "failed" and run["engine"] == "local"
    assert run["contract"] == "prism-group-run/v1" and run["group_run_id"].startswith("grp_")
    # The member's own run is in the ledger, marked with its group run.
    runs = catalog.runs_with_groups(settings, catalog.load_object(settings, DOMAIN, ADYEN))
    assert runs[0]["batch_id"] == by[ADYEN]["batch_ids"][0]
    assert runs[0]["run_group"] == {"group": "g1", "group_run_id": run["group_run_id"]}
    assert run_groups.group_run(settings, DOMAIN, "g1", run["group_run_id"])["status"] == "partial"
    assert run_groups.list_groups(settings, DOMAIN)[0]["last_run"]["status"] == "partial"
    # Running again without reprocess skips the loaded file; reprocess loads it again.
    again = run_groups.run_group(settings, DOMAIN, "g1", inputs={ADYEN: "landed"}, only=[ADYEN])
    assert [m["object"] for m in again["members"]] == [ADYEN] and again["members"][0]["status"] == "skipped"
    assert again["run_type"] == "rerun_failed" and again["status"] == "succeeded"


@pytest.mark.parametrize("policy, expected", [
    ("continue", "succeeded"),
    ("stop_dependents", "skipped_dependency"),
    ("stop_all", "not_started"),
])
def test_failure_policy(settings, policy, expected):
    members = ["paninfo", {"object": ADYEN, "after": ["paninfo"]}]
    run_groups.save_draft(settings, DOMAIN, "g1", group(members=members, failure_policy=policy))
    run = run_groups.run_group(settings, DOMAIN, "g1", inputs={ADYEN: "clean"})
    assert run["members"][0]["status"] == "failed"
    assert run["members"][1]["status"] == expected


def test_stop_all_skips_unrelated_members_too(settings):
    run_groups.save_draft(settings, DOMAIN, "g1", group(members=["paninfo", ADYEN], failure_policy="stop_all"))
    run = run_groups.run_group(settings, DOMAIN, "g1", inputs={ADYEN: "clean"})
    assert run["members"][1]["status"] == "not_started" and run["members"][1]["reason"] == "stop_all"
    assert run["status"] == "failed"


def test_run_options_per_member(settings):
    run_groups.save_draft(settings, DOMAIN, "g1", group(members=["paninfo", ADYEN]))
    opts = {o["object"]: o for o in run_groups.run_options(settings, DOMAIN, "g1")}
    assert opts["paninfo"]["default"] == "extract" and opts[ADYEN]["default"] == "landed"
    assert any(o["value"] == "clean" for o in opts[ADYEN]["options"])


def test_rerun_refuses_non_members(settings):
    run_groups.save_draft(settings, DOMAIN, "g1", group())
    with pytest.raises(run_groups.RunGroupError, match="not members"):
        run_groups.run_group(settings, DOMAIN, "g1", only=[ADYEN])


# Publishing a group to the domain repository ------------------------------------------------------------------

def _published_group(settings, members=("paninfo", "onetimetransaction", ADYEN), **over):
    link(settings, REPO)
    data = group(members=list(members), trigger="schedule", schedule="cron(0 6 * * ? *)", **over)
    run_groups.save_draft(settings, DOMAIN, "daily_small", data)
    run_groups.publish(settings, DOMAIN, "daily_small")
    return run_groups.live_group(settings, DOMAIN, "daily_small")


def _group_bundle(settings):
    spec = run_groups.live_group(settings, DOMAIN, "daily_small")
    members = [catalog.load_object(settings, DOMAIN, m.object) for m in spec.members]
    repo = catalog.load_domain(settings, DOMAIN).repository_for("aps")
    return job_bundle.render_group(settings, spec, run_groups.dump_group(spec), members, repo)


def _job(bundle, kind):
    return json.loads(next(f.content for f in bundle.files if f.kind == kind))


def test_object_run_group_and_model_job_configs_name_the_same_columns(settings):
    """D181: one set of landing and history column names in every job config LUMEN reads, renamed ones included."""
    settings.landing_columns["load_timestamp"] = "loaded_at"
    settings.scd2_columns["effective_from"] = "valid_from"
    settings.scd2_flags["expired"] = "0"
    _published_group(settings)
    obj = catalog.load_object(settings, DOMAIN, ADYEN)
    repo = catalog.load_domain(settings, DOMAIN).repository_for(obj.source.system)
    obj_job = _job(job_bundle.render(settings, obj, repo), "job")
    group_job = _job(_group_bundle(settings), "group_job")
    model_job = _job(domain_publish._model_bundle(settings, DOMAIN, "settlement_entry", None)[2], "model_job")
    want = job_bundle.column_settings(settings)
    assert want["landing_columns"]["load_timestamp"] == "loaded_at"
    assert want["scd2"]["columns"]["effective_from"] == "valid_from" and want["scd2"]["flags"]["expired"] == "0"
    for job in (obj_job, group_job):
        assert job["settings"] == want
    assert model_job["settings"] == {"audit_columns": {"created": "created_ts", "updated": "updated_ts"}, **want}


def test_group_bundle_files_and_job_config(settings):
    _published_group(settings, members=["paninfo", {"object": ADYEN, "after": ["paninfo"]}], max_parallel=6)
    bundle = _group_bundle(settings)
    paths = {(f.kind, f.path) for f in bundle.files}
    assert ("group_spec", "prism/specs/_run_groups/daily_small.yaml") in paths
    assert ("group_job", "prism/generated/jobs/_run_groups/daily_small.json") in paths
    assert ("infra", "prism/generated/cloudformation/_run_groups/daily_small.yaml") in paths
    assert ("spec", "prism/specs/aps/paninfo.yaml") in paths and ("spec", "prism/specs/adyen/adyen_settlement_detail.yaml") in paths
    job = json.loads(next(f.content for f in bundle.files if f.kind == "group_job"))
    assert job["contract"] == "prism-run-group/v1" and job["group_key"] == f"{DOMAIN}.daily_small"
    assert job["lumen"] == {"version": "0.3.1", "adapter": "glue_spark", "entry_point": "lumen.entry.glue"}
    assert job["trigger"] == {"type": "schedule", "schedule": "cron(0 6 * * ? *)", "wait_limit_minutes": None}
    assert job["execution"]["max_parallel"] == 6 and job["execution"]["failure_policy"] == "continue"
    assert job["resources"] == {"worker_type": "G.1X.GRAVITON", "workers": 4, "timeout_minutes": 90}  # Glue 6.1 link (D135)
    assert [m["object"] for m in job["members"]] == ["paninfo", ADYEN] and job["members"][1]["after"] == ["paninfo"]
    adyen = catalog.load_object(settings, DOMAIN, ADYEN)
    assert job["members"][1]["spec"]["digest"] == job_bundle.spec_digest(dump_object_spec(adyen))
    assert job["spec"]["digest"] == bundle.digest
    assert job["deploy"]["stack"] == "prism-finance-accounting-rungroup-daily-small"
    template = yaml.safe_load(next(f.content for f in bundle.files if f.kind == "infra"))
    props = template["Resources"]["Job"]["Properties"]
    assert template["Resources"]["Job"]["Type"] == "AWS::Glue::Job"
    assert props["ExecutionProperty"] == {"MaxConcurrentRuns": 1} and props["NumberOfWorkers"] == 4
    assert props["DefaultArguments"]["--job_config_uri"] == {
        "Fn::Sub": "${DomainArtifactUri}/prism/generated/jobs/_run_groups/daily_small.json"}
    assert props["Tags"]["prism:run-group"] == "daily_small"
    assert template["Metadata"]["prism"]["contract"] == "prism-run-group/v1"
    text = "\n".join(f.content for f in bundle.files)
    assert not __import__("re").search(r"\b\d{12}\b", text)  # no account ids: everything comes in as parameters


def test_group_publish_opens_one_pull_request(settings, fake):
    _published_group(settings)
    preview = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    assert preview["publishable"] and preview["branch"] == "prism/finance_accounting/run-groups/daily_small-v1"
    assert [m["object"] for m in preview["members"]] == ["paninfo", "onetimetransaction", ADYEN]
    out = domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    entry = out["publish"]
    assert entry["number"] == 1 and entry["members"] == ["paninfo", "onetimetransaction", ADYEN]
    assert "prism/generated/jobs/_run_groups/daily_small.json" in entry["files"]
    body = fake.pulls[0]["body"]
    assert "run group **finance_accounting.daily_small**" in body and "cron(0 6 * * ? *)" in body
    assert "| 3 | `finance_accounting.adyen.adyen_settlement_detail` |" in body
    assert "Claude" not in body
    assert out["status"]["latest"]["state"] == "open"
    with pytest.raises(domain_publish.PublishError, match="already open"):
        domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    fake.merge(1)
    status = domain_publish.group_status(settings, DOMAIN, "daily_small")
    assert status["latest"]["state"] == "merged" and status["latest"]["deploy"]["state"] == "external"
    again = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    assert again["up_to_date"] and not again["publishable"]


def test_group_publish_into_an_empty_repository(settings, monkeypatch, tmp_path):
    from prism.core import domain_repos

    gh = FakeGitHub(empty=True)
    monkeypatch.setattr(domain_repos, "client", lambda s: gh)
    _published_group(settings)
    preview = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    assert preview["repo_empty"] and not preview["publishable"] and "is empty" in preview["repo_error"]
    with pytest.raises(domain_publish.PublishError, match="is empty"):
        domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    res = client.post(f"/api/domains/{DOMAIN}/run-groups/daily_small/domain-repo/initialize", json={})
    assert res.status_code == 200 and res.json()["branch"] == "main"
    assert domain_publish.group_preview(settings, DOMAIN, "daily_small")["publishable"]
    assert domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")["publish"]["number"] == 1


def test_group_needs_a_published_version_and_one_repository(settings, fake):
    link(settings, {**REPO, "name": "main", "default": True},
         {"repo": "example-org/aps-aws", "name": "aps", "systems": ["aps"]})
    run_groups.save_draft(settings, DOMAIN, "daily_small", group(members=["paninfo", ADYEN]))
    with pytest.raises(domain_publish.PublishError, match="no published version"):
        domain_publish.group_preview(settings, DOMAIN, "daily_small")
    run_groups.publish(settings, DOMAIN, "daily_small")
    with pytest.raises(domain_publish.PublishError, match="different repositories"):
        domain_publish.group_preview(settings, DOMAIN, "daily_small")
    assert domain_publish.group_preview(settings, DOMAIN, "daily_small", "aps")["repo"]["repo"] == "example-org/aps-aws"


def test_older_prism_buildspec_is_updated_and_an_edited_one_is_kept(settings, fake):
    _published_group(settings)
    repo = catalog.load_domain(settings, DOMAIN).repository_for("aps")
    path = repo.buildspec_path()
    fake.commits["c0"][path] = job_bundle.render_buildspec(repo, legacy=True)
    files = {f["path"]: f for f in domain_publish.group_preview(settings, DOMAIN, "daily_small")["files"]}
    assert files[path]["status"] == "changed" and "deploys run groups" in files[path]["note"]
    fake.commits["c0"][path] = "# the domain team's own buildspec\n"
    preview = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    files = {f["path"]: f for f in preview["files"]}
    assert files[path]["status"] == "kept"
    assert any("prism-run-group/v1" in w for w in preview["warnings"])
    assert blob_sha(job_bundle.render_buildspec(repo)) != fake.tree("r", "c0")[path]


def test_buildspec_deploys_group_and_object_stacks(settings, tmp_path):
    if not (shutil.which("bash") and shutil.which("jq")):
        pytest.skip("needs bash and jq")
    _published_group(settings)
    repo_dir = tmp_path / "repo"
    _write_repo(_group_bundle(settings), repo_dir)
    adyen = catalog.load_object(settings, DOMAIN, ADYEN)
    _write_repo(job_bundle.render(settings, adyen, catalog.load_domain(settings, DOMAIN).repository_for("adyen")),
                repo_dir)
    params = repo_dir / "prism/deploy/parameters.json"
    values = json.loads(params.read_text())
    values["Parameters"].update(JobRoleArn="role", DomainArtifactUri="uri", WarehouseUri="wh")
    params.write_text(json.dumps(values))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    (bin_dir / "aws").write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$AWS_LOG"\n')
    (bin_dir / "aws").chmod(0o755)
    script = yaml.safe_load((repo_dir / "prism/deploy/buildspec.yml").read_text())["phases"]["build"]["commands"][0]
    log = tmp_path / "aws.log"
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "AWS_LOG": str(log),
           "PRISM_PARAMETERS_FILE": "prism/deploy/parameters.json"}
    proc = subprocess.run(["bash", "-c", script], cwd=repo_dir, env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    stacks = [c.split("--stack-name ")[1].split()[0] for c in log.read_text().splitlines() if "cloudformation deploy" in c]
    assert sorted(stacks) == ["dev-prism-finance-accounting-adyen-adyen-settlement-detail",
                              "dev-prism-finance-accounting-rungroup-daily-small"]


def test_check_script_checks_a_group_and_its_member_specs(settings, tmp_path):
    _published_group(settings)
    repo_dir = tmp_path / "repo"
    _write_repo(_group_bundle(settings), repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for name in ("spec_digest", "member_specs", "lumen_pin", "template_matches_job"):
        assert events[name]["check"]["state"] == "passed", name
    assert events["member_specs"]["subject"]["run_group"] == "daily_small"
    assert "run group daily_small" in proc.stdout
    member = repo_dir / "prism/specs/aps/paninfo.yaml"
    member.write_text(member.read_text() + "# edited by hand\n")
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1 and events["member_specs"]["check"]["state"] == "failed"
    assert "paninfo" in events["member_specs"]["check"]["actual"]["problems"][0]


# Keeping a group and its members consistent (D92) --------------------------------------------------------------

def _new_version(settings, obj):
    from prism.core import lifecycle

    spec = catalog.load_object(settings, DOMAIN, obj)
    data = spec.model_dump(mode="json")
    data["description"] = (data.get("description") or "") + " (v2)"
    lifecycle.publish_local(settings, data, spec, {"note": "test"})
    return catalog.load_object(settings, DOMAIN, obj)


def _branch_files(fake, number):
    return fake.commits[fake.pulls[number - 1]["head"]["sha"]]


def _checkout(files, root):
    for path, content in files.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(content, encoding="utf-8", newline="\n")  # as GitHub stores it, on Windows too


GROUP_JOB = "prism/generated/jobs/_run_groups/daily_small.json"


def test_publishing_a_member_updates_its_group_in_the_same_pull_request(settings, fake, tmp_path):
    _published_group(settings)
    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    fake.merge(1)
    v2 = _new_version(settings, ADYEN)

    preview = domain_publish.preview(settings, DOMAIN, ADYEN)
    files = {f["path"]: f for f in preview["files"]}
    assert files[GROUP_JOB]["status"] == "changed" and files[GROUP_JOB]["kind"] == "group_job"
    assert "run group daily_small lists adyen_settlement_detail: updated from spec version 1 to 2" in files[GROUP_JOB]["note"]
    assert preview["publishable"]

    out = domain_publish.open_pull_request(settings, DOMAIN, ADYEN)
    assert GROUP_JOB in out["publish"]["files"]
    assert "Also updated" in fake.pulls[1]["body"] and GROUP_JOB in fake.pulls[1]["body"]
    files = _branch_files(fake, 2)
    job = json.loads(files[GROUP_JOB])
    adyen = next(m for m in job["members"] if m["object"] == ADYEN)
    assert adyen["spec"]["version"] == 2
    assert adyen["spec"]["digest"] == job_bundle.spec_digest(dump_object_spec(v2))
    paninfo = next(m for m in job["members"] if m["object"] == "paninfo")
    assert paninfo["spec"]["version"] == 1  # the rest of the group stays as it was published
    before = json.loads(fake.commits["m"][GROUP_JOB])
    assert {k: v for k, v in job.items() if k != "members"} == {k: v for k, v in before.items() if k != "members"}

    repo_dir = tmp_path / "repo"
    _checkout(files, repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_publishing_a_member_with_no_group_in_the_repository_writes_no_group_file(settings, fake):
    _published_group(settings)
    _new_version(settings, ADYEN)
    files = {f["path"] for f in domain_publish.preview(settings, DOMAIN, ADYEN)["files"]}
    assert GROUP_JOB not in files


def test_publishing_a_group_updates_a_members_own_job(settings, fake, tmp_path):
    link(settings, REPO)
    domain_publish.open_pull_request(settings, DOMAIN, ADYEN)
    fake.merge(1)
    _new_version(settings, ADYEN)
    _published_group(settings)

    preview = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    files = {f["path"]: f for f in preview["files"]}
    own_job = "prism/generated/jobs/adyen/adyen_settlement_detail.json"
    own_template = next(p for p, f in files.items() if f["kind"] == "infra" and "/adyen/" in p)
    assert files[own_job]["status"] == "changed" and files[own_template]["status"] == "changed"
    assert "also has its own job here: updated from spec version 1 to 2" in files[own_job]["note"]
    assert not any("again too" in w for w in preview["warnings"])

    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    files = _branch_files(fake, 2)
    before = json.loads(fake.commits["m"][own_job])
    after = json.loads(files[own_job])
    assert after["spec"]["version"] == 2 and after["routing"] == before["routing"]  # same engine as before

    repo_dir = tmp_path / "repo"
    _checkout(files, repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def _keep_in_staging(settings, obj, column):
    from prism.core import lifecycle

    spec = catalog.load_object(settings, DOMAIN, obj)
    data = spec.model_dump(mode="json")
    next(c for c in data["columns"] if c["name"] == column)["staging_only"] = True
    lifecycle.publish_local(settings, data, spec, {"note": "test"})


def test_a_group_waits_for_the_release_that_can_keep_a_column_in_staging(settings, fake):
    _published_group(settings)
    _keep_in_staging(settings, "paninfo", catalog.load_object(settings, DOMAIN, "paninfo").columns[-1].name)
    preview = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    assert not preview["publishable"] and "stay in staging only" in " ".join(preview["warnings"])
    with pytest.raises(domain_publish.PublishError, match="LUMEN can do this from release 0.4.0"):
        domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    lumen_pins.set_pin(settings, DOMAIN, "run_groups", "daily_small", "0.4.0")
    assert domain_publish.group_preview(settings, DOMAIN, "daily_small")["publishable"]


def test_an_object_waits_when_its_group_is_on_an_older_release(settings, fake):
    """The object's own release can keep a column in staging, but the group that also loads it cannot."""
    _published_group(settings)
    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    fake.merge(1)
    lumen_pins.set_pin(settings, DOMAIN, "objects", "paninfo", "0.4.0")
    assert domain_publish.preview(settings, DOMAIN, "paninfo")["publishable"]
    _keep_in_staging(settings, "paninfo", catalog.load_object(settings, DOMAIN, "paninfo").columns[-1].name)
    preview = domain_publish.preview(settings, DOMAIN, "paninfo")
    assert not preview["publishable"] and "this job uses 0.3.1" in " ".join(preview["warnings"])
    with pytest.raises(domain_publish.PublishError, match="this job uses 0.3.1"):
        domain_publish.open_pull_request(settings, DOMAIN, "paninfo")


def test_new_standard_names_wait_for_a_release_that_can_rename_loaded_tables(settings, fake):
    link(settings, REPO)
    domain_publish.open_pull_request(settings, DOMAIN, "paninfo")
    fake.merge(1)
    standard_columns.apply_names(settings, {"batch_id": "load_batch_id"})
    preview = domain_publish.preview(settings, DOMAIN, "paninfo")
    assert not preview["publishable"] and "names of standard columns changed after paninfo" in " ".join(preview["warnings"])
    with pytest.raises(domain_publish.PublishError, match="from release 0.4.0, and this job uses 0.3.1"):
        domain_publish.open_pull_request(settings, DOMAIN, "paninfo")
    assert domain_publish.preview(settings, DOMAIN, "onetimetransaction")["publishable"]  # it has no table in AWS yet
    lumen_pins.set_pin(settings, DOMAIN, "objects", "paninfo", "0.4.0")
    out = domain_publish.open_pull_request(settings, DOMAIN, "paninfo")
    job = json.loads(_branch_files(fake, out["publish"]["number"])["prism/generated/jobs/aps/paninfo.json"])
    assert job["settings"]["landing_columns"]["batch_id"] == "load_batch_id"
    assert job["settings"]["earlier_columns"] == {"batch_id": ["batch_id"]}


def _names_in(files):
    return {json.loads(files[p])["settings"]["landing_columns"]["batch_id"] for p in files
            if p.startswith("prism/generated/jobs/")}


def test_every_job_of_a_table_gets_new_standard_names_together(settings, fake, tmp_path):
    """An object with its own job and a run group: both load one table, so they never use different names (D182)."""
    _published_group(settings)
    domain_publish.open_pull_request(settings, DOMAIN, ADYEN)
    fake.merge(1)
    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    fake.merge(2)
    standard_columns.apply_names(settings, {"batch_id": "load_batch_id"})
    lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, "0.4.0")

    # The object's own release can rename, but its group is on an older one.
    preview = domain_publish.preview(settings, DOMAIN, ADYEN)
    assert not preview["publishable"] and "after daily_small was published" in " ".join(preview["warnings"])
    with pytest.raises(domain_publish.PublishError, match="after daily_small was published"):
        domain_publish.open_pull_request(settings, DOMAIN, ADYEN)

    lumen_pins.set_pin(settings, DOMAIN, "run_groups", "daily_small", "0.4.0")
    lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, None)
    preview = domain_publish.group_preview(settings, DOMAIN, "daily_small")  # now the member's own job is behind
    assert not preview["publishable"] and f"after {ADYEN} was published" in " ".join(preview["warnings"])

    lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, "0.4.0")
    out = domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    files = _branch_files(fake, out["publish"]["number"])
    assert _names_in(files) == {"load_batch_id"}
    own = json.loads(files["prism/generated/jobs/adyen/adyen_settlement_detail.json"])
    assert own["settings"]["earlier_columns"] == {"batch_id": ["batch_id"]} and own["lumen"]["version"] == "0.4.0"
    repo_dir = tmp_path / "repo"
    _checkout(files, repo_dir)
    proc, _ = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr


def test_check_explains_a_group_that_names_an_older_member_version(settings, fake, tmp_path):
    """What a domain repository saw before D92: the object published alone, the group left naming version 1."""
    _published_group(settings)
    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    fake.merge(1)
    v2 = _new_version(settings, ADYEN)
    files = dict(fake.commits["m"])
    bundle = job_bundle.render(settings, v2, catalog.load_domain(settings, DOMAIN).repository_for("adyen"))
    files.update({f.path: f.content for f in bundle.files if not f.bootstrap})
    repo_dir = tmp_path / "repo"
    _checkout(files, repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1
    check = events["member_specs"]["check"]
    assert check["state"] == "failed"
    assert "the spec file is version 2, but run group daily_small still names version 1" in check["reason"]
    assert "Publish run group daily_small again from PRISM" in check["reason"]
    assert "still names version 1" in proc.stdout  # the job summary's Note column


def test_every_failed_check_has_a_note(settings, tmp_path):
    _published_group(settings)
    repo_dir = tmp_path / "repo"
    _write_repo(_group_bundle(settings), repo_dir)
    (repo_dir / "prism/specs/_run_groups/daily_small.yaml").write_text("name: edited\n")
    member = repo_dir / "prism/specs/aps/paninfo.yaml"
    member.write_text(member.read_text() + "# edited by hand\n")
    (repo_dir / "prism/prism.lock").write_text(json.dumps({"lumen": {"version": "9.9.9"}}))
    (repo_dir / "prism/generated/cloudformation/_run_groups/daily_small.yaml").unlink()
    proc, events = _run_checks(repo_dir, tmp_path)
    failed = [e["check"] for e in events.values() if e["check"]["state"] == "failed"]
    assert {c["name"] for c in failed} == {"spec_digest", "member_specs", "lumen_pin", "template_matches_job"}
    assert all(c.get("reason") for c in failed), failed
    assert "edited outside PRISM" in events["member_specs"]["check"]["reason"]
    assert "prism.lock says 9.9.9" in events["lumen_pin"]["check"]["reason"]
    assert "is missing" in events["template_matches_job"]["check"]["reason"]


def test_check_never_leaves_a_failure_without_a_note():
    import importlib.util

    spec = importlib.util.spec_from_file_location("prism_check", job_bundle.CHECK_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    ev = mod.Evidence("ci", "system")
    ev.add({"object": "x"}, "X-01", "custom", "criterion", "failed", expected="a", actual={"b": 1})
    assert ev.events[0]["check"]["reason"] == 'expected a, found {"b": 1}'
    assert mod._cell("a | b\nc") == "a \\| b c"


# API ---------------------------------------------------------------------------------------------------------

def test_api_round_trip(settings, fake):
    link(settings, REPO)
    client = TestClient(create_app(settings))
    base = f"/api/domains/{DOMAIN}"
    assert client.get(f"{base}/run-groups").json() == []
    preview = client.post(f"{base}/run-groups-preview", json={"spec": {"name": "g1", "members": []}}).json()
    assert not preview["valid"] and preview["errors"][0]["path"] == "members"
    preview = client.post(f"{base}/run-groups-preview", json={"spec": {"name": "g1", "members": [ADYEN]}}).json()
    assert preview["valid"] and preview["plan"]["order"] == [ADYEN] and "adyen_settlement_detail" in preview["yaml"]
    bad = client.put(f"{base}/run-groups/g1", json={"spec": {"members": ["nope"]}})
    assert bad.status_code == 409 and "not an object" in bad.json()["detail"]
    bad = client.put(f"{base}/run-groups/g1", json={"spec": {"members": [ADYEN], "trigger": "schedule"}})
    assert bad.status_code == 422 and "schedule" in bad.json()["detail"][0]["message"]
    saved = client.put(f"{base}/run-groups/g1", json={"spec": {"members": [ADYEN]}}).json()
    assert saved["status"] == "draft"
    cands = client.get(f"{base}/run-groups-candidates", params={"group": "g1"}).json()
    assert next(c for c in cands if c["object"] == ADYEN)["eligible"]
    assert client.get(f"{base}/run-groups/g1/run-options").json()[0]["object"] == ADYEN
    ran = client.post(f"{base}/run-groups/g1/runs", json={"inputs": {ADYEN: "clean"}}).json()
    assert ran["run"]["status"] == "succeeded" and ran["group"]["runs"][0]["group_run_id"] == ran["run"]["group_run_id"]
    rid = ran["run"]["group_run_id"]
    assert client.get(f"{base}/run-groups/g1/runs/{rid}").json()["status"] == "succeeded"
    assert client.get(f"/api/objects/{DOMAIN}/{ADYEN}/runs").json()[0]["run_group"]["group"] == "g1"
    assert client.get(f"/api/objects/{DOMAIN}/{ADYEN}").json()["run_group"] == "g1"
    assert client.get(f"{base}/run-groups/g1/domain-repo/preview").status_code == 409  # not published yet
    assert client.post(f"{base}/run-groups/g1/publish").json()["status"] == "published"
    assert client.get(f"{base}/run-groups/g1/domain-repo/preview").json()["publishable"]
    opened = client.post(f"{base}/run-groups/g1/domain-repo/publish", json={}).json()
    assert opened["publish"]["number"] == 1
    assert client.get(f"{base}/run-groups/g1/domain-repo/status").json()["latest"]["number"] == 1
    assert client.post(f"{base}/run-groups/g1/runs", json={"engine": "nope"}).status_code == 422
    assert client.delete(f"{base}/run-groups/g1").json() == {"deleted": "g1"}
    assert client.get(f"{base}/run-groups/g1").status_code == 404
