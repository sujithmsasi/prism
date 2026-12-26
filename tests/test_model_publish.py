"""Publish a model to the domain repository (D129): a prism-model/v1 job config, a Glue template (none on EMR
Serverless), an Athena phase for `compute: athena` steps, the LUMEN pin, PR checks and the deploy files."""

from __future__ import annotations

import json
import re
import shutil
import subprocess

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, changed_check, domain_publish, job_bundle, legacy_import, lumen_pins, modelling
from test_domain_publish import REPO, FakeGitHub, _run_checks, _write_repo, link

DOMAIN = "finance_accounting"
MODEL = "settlement_entry"
JOB = "prism/generated/jobs/_models/settlement_entry.json"
SPEC = "prism/specs/_models/settlement_entry.yaml"
INFRA = "prism/generated/cloudformation/_models/settlement_entry.yaml"


@pytest.fixture
def fake(monkeypatch):
    from prism.core import domain_repos

    gh = FakeGitHub()
    monkeypatch.setattr(domain_repos, "client", lambda settings: gh)
    return gh


def _bundle(settings, model=MODEL, adapter=None):
    return domain_publish._model_bundle(settings, DOMAIN, model, adapter)[2]


def test_model_bundle_files_job_config_and_glue_template(settings):
    link(settings, REPO)
    bundle = _bundle(settings)
    paths = {(f.kind, f.path) for f in bundle.files}
    assert {("model_spec", SPEC), ("model_job", JOB), ("infra", INFRA)} <= paths
    assert ("lock", "prism/prism.lock") in paths
    job = json.loads(next(f.content for f in bundle.files if f.kind == "model_job"))
    assert job["contract"] == "prism-model/v1" and job["model_key"] == f"{DOMAIN}.{MODEL}"
    assert job["layer"] == "base" and job["target"]["table"] == "base.settlement_entry"
    assert job["lumen"] == {"version": "0.3.1", "adapter": "glue_spark", "entry_point": "lumen.entry.glue"}
    assert job["routing"]["reason"].startswith("model: default runner glue_spark")
    spec, _ = modelling.load_model(settings, DOMAIN, MODEL, prefer_draft=False)
    assert job["spec"] == {"contract": "prism-model-spec/v1", "version": 1, "path": SPEC,
                           "digest": job_bundle.spec_digest(modelling.dump_model(spec))}
    by_alias = {i["alias"]: i for i in job["inputs"]}
    assert by_alias["sd"]["table"] == "datalake.fin_adyen_settlement_detail" and by_alias["sd"]["read"] == "current"
    assert by_alias["sd"]["spec_path"] == "prism/specs/adyen/adyen_settlement_detail.yaml"
    assert job["load"] == {"pattern": "rebuild"} and "runner:glue_spark" in job["requires"]
    assert job["deploy"]["stack"] == "prism-finance-accounting-model-settlement-entry"
    template = yaml.safe_load(next(f.content for f in bundle.files if f.kind == "infra"))
    props = template["Resources"]["Job"]["Properties"]
    assert template["Resources"]["Job"]["Type"] == "AWS::Glue::Job"
    assert props["ExecutionProperty"] == {"MaxConcurrentRuns": 1}
    assert props["DefaultArguments"]["--job_config_uri"] == {"Fn::Sub": "${DomainArtifactUri}/" + JOB}
    assert props["Tags"]["prism:model"] == MODEL and props["Tags"]["lumen:version"] == "0.3.1"
    assert template["Metadata"]["prism"] == {"contract": "prism-model/v1", "job_config": JOB,
                                             "spec_digest": job["spec"]["digest"]}
    assert set(template["Parameters"]) == set(job_bundle.COMMON_PARAMETERS)  # one parameter file serves every stack
    assert not any("model runner" in w for w in bundle.warnings)  # 0.3.1 is past LUMEN's model runner (0.3.0)
    text = "\n".join(f.content for f in bundle.files)
    assert not re.search(r"\b\d{12}\b", text)


def test_model_job_config_names_the_landing_and_history_columns_of_its_inputs(settings):
    """D181: LUMEN reads an object input's current rows by the history flag and the batch and load time columns, so
    the model job config carries the same column settings as an object job config, with the model's audit columns."""
    link(settings, REPO)
    settings.landing_columns["batch_id"] = "load_batch"
    settings.scd2_columns["is_current"] = "is_latest"
    settings.scd2_flags["current"] = "1"
    job = json.loads(next(f.content for f in _bundle(settings).files if f.kind == "model_job"))
    assert job["settings"]["audit_columns"] == {"created": "created_ts", "updated": "updated_ts"}
    assert job["settings"]["landing_columns"] == dict(settings.landing_columns)
    assert job["settings"]["landing_columns"]["batch_id"] == "load_batch"
    assert job["settings"]["scd2"] == {"columns": dict(settings.scd2_columns), "flags": dict(settings.scd2_flags),
                                       "open_end": settings.scd2_open_end.isoformat()}
    assert job["settings"]["scd2"]["columns"]["is_current"] == "is_latest"
    assert job["settings"]["scd2"]["flags"]["current"] == "1"


def test_emr_serverless_writes_no_template(settings):
    link(settings, REPO)
    bundle = _bundle(settings, adapter="emr_serverless_spark")
    assert not [f for f in bundle.files if f.kind == "infra"]
    job = bundle.job
    assert job["lumen"]["adapter"] == "emr_serverless_spark" and job["lumen"]["entry_point"] == "lumen.entry.emr"
    assert "template" not in job["deploy"]
    assert job["deploy"]["emr_serverless"]["application_parameter"] == "EmrApplicationId"
    assert job["resources"]["max_executors"] == 10
    assert any("EMR Serverless creates no stack" in w for w in bundle.warnings)
    with pytest.raises(domain_publish.PublishError, match="a model runs on"):
        _bundle(settings, adapter="lambda_pyiceberg")


def test_athena_steps_become_a_phase_before_spark(settings):
    link(settings, REPO)
    spec, _ = modelling.load_model(settings, DOMAIN, "merchant_activity")
    data = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["build"]["steps"][0]["compute"] = "athena"
    modelling.save_model(settings, DOMAIN, data)
    modelling.publish_model(settings, DOMAIN, "merchant_activity")
    bundle = _bundle(settings, "merchant_activity")
    first = data["build"]["steps"][0]["name"]
    phases = bundle.job["phases"]
    assert phases[0] == {"name": "athena", "steps": [first], "workgroup_parameter": "AthenaWorkGroup",
                         "scratch": dict(job_bundle.ATHENA_SCRATCH)}
    assert phases[1]["name"] == "spark" and first not in phases[1]["steps"] and phases[1]["adapter"] == "glue_spark"
    assert "step_compute:athena" in bundle.job["requires"] and "step_type:pivot" in bundle.job["requires"]
    assert bundle.job["build"]["steps"]["count"] == len(data["build"]["steps"])
    assert any("run in Athena before the Spark job" in w for w in bundle.warnings)


def test_publishing_a_model_bumps_its_version_and_records_who(settings):
    spec, _ = modelling.load_model(settings, DOMAIN, MODEL)
    data = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["description"] = "Settlement entries (v2)"
    modelling.save_model(settings, DOMAIN, data)
    detail = modelling.publish_model(settings, DOMAIN, MODEL)
    assert modelling.load_model(settings, DOMAIN, MODEL, prefer_draft=False)[0].spec_version == 2
    assert detail is not None
    versions = modelling.model_versions(settings, DOMAIN, MODEL)
    assert [v["version"] for v in versions] == [2] and versions[0]["published_at"]
    modelling.save_model(settings, DOMAIN, data)
    modelling.publish_model(settings, DOMAIN, MODEL)
    assert modelling.load_model(settings, DOMAIN, MODEL, prefer_draft=False)[0].spec_version == 3


def test_model_publish_opens_a_pull_request_and_follows_it(settings, fake):
    link(settings, REPO)
    preview = domain_publish.model_preview(settings, DOMAIN, MODEL)
    assert preview["publishable"] and preview["branch"] == "prism/finance_accounting/models/settlement_entry-v1"
    assert [a["value"] for a in preview["adapters"]] == ["glue_spark", "emr_serverless_spark"]
    assert any("Not published to this repository yet: adyen_settlement_detail, onetimetransaction" in w
               for w in preview["warnings"])
    out = domain_publish.open_model_pull_request(settings, DOMAIN, MODEL)
    entry = out["publish"]
    assert entry["number"] == 1 and JOB in entry["files"] and INFRA in entry["files"]
    body = fake.pulls[0]["body"]
    assert "model **finance_accounting.settlement_entry** (base), version 1" in body
    assert "| `sd` | object `adyen_settlement_detail` | `datalake.fin_adyen_settlement_detail` | current |" in body
    assert "Claude" not in body
    with pytest.raises(domain_publish.PublishError, match="already open"):
        domain_publish.open_model_pull_request(settings, DOMAIN, MODEL)
    fake.merge(1)
    status = domain_publish.model_status(settings, DOMAIN, MODEL)
    assert status["latest"]["state"] == "merged" and status["latest"]["deploy"]["state"] == "external"
    assert not status["latest"]["behind"]
    again = domain_publish.model_preview(settings, DOMAIN, MODEL)
    assert again["up_to_date"] and not again["publishable"]


def test_a_republish_keeps_the_runner_in_the_repository(settings, fake):
    link(settings, REPO)
    domain_publish.open_model_pull_request(settings, DOMAIN, MODEL, adapter="emr_serverless_spark")
    fake.merge(1)
    lumen_pins.set_model_pin(settings, DOMAIN, MODEL, "0.4.0")
    preview = domain_publish.model_preview(settings, DOMAIN, MODEL)
    assert preview["adapter"] == "emr_serverless_spark" and "kept from the repository" in preview["reason"]
    assert preview["lumen_version"] == "0.4.0" and preview["lumen_source"] == "job"
    files = {f["path"]: f for f in preview["files"]}
    assert files[JOB]["status"] == "changed" and INFRA not in files
    lock = json.loads(files["prism/prism.lock"]["content"])
    assert lock["jobs"] == {JOB: {"version": "0.4.0"}}


def test_moving_the_default_moves_an_emr_model_job_without_a_template(settings, fake):
    link(settings, REPO)
    domain_publish.open_model_pull_request(settings, DOMAIN, MODEL, adapter="emr_serverless_spark")
    fake.merge(1)
    link(settings, {**REPO, "lumen_version": "0.4.0"})
    adyen = catalog.load_object(settings, DOMAIN, "adyen_settlement_detail")
    preview = domain_publish.preview(settings, DOMAIN, adyen.object)
    files = {f["path"]: f for f in preview["files"]}
    assert json.loads(files[JOB]["content"])["lumen"]["version"] == "0.4.0"
    assert "model settlement_entry follows the domain's default" in files[JOB]["note"]


def test_model_needs_a_published_version(settings, fake):
    link(settings, REPO)
    spec, _ = modelling.load_model(settings, DOMAIN, MODEL)
    data = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
    data["model"] = "draft_only"
    modelling.save_model(settings, DOMAIN, data)
    with pytest.raises(domain_publish.PublishError, match="no published version"):
        domain_publish.model_preview(settings, DOMAIN, "draft_only")


def test_check_script_checks_a_model_job(settings, tmp_path):
    link(settings, REPO)
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings), repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    for name in ("spec_digest", "lumen_pin", "template_matches_job"):
        assert events[name]["check"]["state"] == "passed", name
    assert events["spec_digest"]["subject"]["model"] == MODEL and "model settlement_entry" in proc.stdout
    spec = repo_dir / SPEC
    spec.write_text(spec.read_text() + "# edited by hand\n")
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1 and events["spec_digest"]["check"]["state"] == "failed"
    assert "edited outside PRISM" in events["spec_digest"]["check"]["reason"]


def test_check_script_on_an_emr_model_has_no_template_to_check(settings, tmp_path):
    link(settings, REPO)
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings, adapter="emr_serverless_spark"), repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert events["template_matches_job"]["check"]["state"] == "not_applicable"


def test_buildspec_deploys_a_glue_model_and_skips_an_emr_one(settings, tmp_path):
    if not (shutil.which("bash") and shutil.which("jq")):
        pytest.skip("needs bash and jq")
    link(settings, REPO)
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings), repo_dir)
    emr = domain_publish._model_bundle(settings, DOMAIN, "card_transaction", "emr_serverless_spark")[2]
    _write_repo(emr, repo_dir)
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
    assert stacks == ["dev-prism-finance-accounting-model-settlement-entry"]


def test_buildspec_from_before_models_is_brought_up_to_date(settings, fake):
    link(settings, REPO)
    repo = catalog.load_domain(settings, DOMAIN).repository_for("")
    fake.commits["c0"][repo.buildspec_path()] = job_bundle.render_buildspec(repo, models=False)
    files = {f["path"]: f for f in domain_publish.model_preview(settings, DOMAIN, MODEL)["files"]}
    f = files[repo.buildspec_path()]
    assert f["status"] == "changed" and "models" in f["note"]
    assert "prism-model/v1" in f["content"] and "prism-model/v1" not in job_bundle.render_buildspec(repo, models=False)


def test_api_round_trip(settings, fake):
    link(settings, REPO)
    client = TestClient(create_app(settings))
    base = f"/api/domains/{DOMAIN}/models/{MODEL}"
    preview = client.get(f"{base}/domain-repo/preview", params={"adapter": "emr_serverless_spark"}).json()
    assert preview["adapter"] == "emr_serverless_spark" and preview["model"] == MODEL
    assert client.get(f"{base}/domain-repo/preview", params={"adapter": "nope"}).status_code == 409
    pin = client.put(f"{base}/lumen-pin", json={"version": "0.4.0"}).json()
    assert pin["effective"] == "0.4.0" and pin["source"] == "job"
    assert client.get(f"{base}/lumen-pin").json()["override"] == "0.4.0"
    assert client.put(f"{base}/lumen-pin", json={"version": "x"}).status_code == 400
    opened = client.post(f"{base}/domain-repo/publish", json={}).json()
    assert opened["publish"]["number"] == 1 and opened["publish"]["lumen_version"] == "0.4.0"
    assert client.get(f"{base}/domain-repo/status").json()["latest"]["number"] == 1
    assert client.get(f"/api/domains/{DOMAIN}/models/nope/domain-repo/status").status_code == 404
    client.put(f"{base}/lumen-pin", json={"version": None})
    assert client.get(f"{base}/lumen-pin").json()["source"] == "domain"


# Models that build only their changed rows (D192) ---------------------------------------------------------------

CARD = "card_transaction"


def _changed_rows(settings, lumen: str, check: bool = True):
    """The seeded card model, set to build only its changed rows, on a job of this LUMEN release."""
    link(settings, {**REPO, "lumen_version": lumen})
    data = modelling.load_model(settings, DOMAIN, CARD)[0].model_dump(mode="json")
    data, why = modelling.with_changed_rows(settings, DOMAIN, data)
    assert why is None
    modelling.save_model(settings, DOMAIN, data)
    modelling.publish_model(settings, DOMAIN, CARD)
    if check:
        assert changed_check.check(settings, DOMAIN, CARD, rounds=2)["passed"]


def test_changed_rows_wait_for_the_lumen_release_that_builds_them(settings, fake):
    _changed_rows(settings, "0.4.0")
    preview = domain_publish.model_preview(settings, DOMAIN, CARD)
    said = "LUMEN can do this from release 0.10.0, and this job uses 0.4.0"
    assert not preview["publishable"] and said in preview["warnings"][0]
    with pytest.raises(domain_publish.PublishError, match=said):
        domain_publish.open_model_pull_request(settings, DOMAIN, CARD)
    (settings.root / "config.yaml").write_text("runtime:\n  rebuild_changed_since: 0.4.0\n")
    assert domain_publish.model_preview(settings, DOMAIN, CARD)["publishable"]


def test_changed_rows_are_not_published_before_the_check_passed(settings, fake):
    _changed_rows(settings, "0.10.0", check=False)
    preview = domain_publish.model_preview(settings, DOMAIN, CARD)
    assert not preview["publishable"] and "Check changed rows has not passed" in preview["warnings"][0]
    changed_check.check(settings, DOMAIN, CARD, rounds=2)
    assert domain_publish.model_preview(settings, DOMAIN, CARD)["publishable"]


def test_changed_rows_are_not_published_when_the_check_failed(settings, fake):
    _changed_rows(settings, "0.10.0", check=False)
    data = modelling.load_model(settings, DOMAIN, CARD)[0].model_dump(mode="json")
    data["inputs"][1]["touches"] = "SELECT pan.pan_id AS transaction_id FROM pan"  # wrong on purpose
    modelling.save_model(settings, DOMAIN, data)
    modelling.publish_model(settings, DOMAIN, CARD)
    assert not changed_check.check(settings, DOMAIN, CARD)["passed"]
    preview = domain_publish.model_preview(settings, DOMAIN, CARD)
    assert not preview["publishable"] and "Check changed rows has not passed" in preview["warnings"][0]


def test_the_job_config_has_what_lumen_needs_to_build_only_the_changed_rows(settings):
    import sqlglot

    _changed_rows(settings, "0.10.0")
    job = _bundle(settings, CARD).job
    assert "load_rebuild:changed" in job["requires"] and job["load"]["rebuild"] == "changed"
    block = job["compiled"]["changed_rows"]
    assert (block["key"], block["full_every"], block["limit"]) == (["transaction_id"], "7 days", 0.1)
    (name, touched), = block["sets"].items()
    assert touched["inputs"] == ["txn", "pan"] and touched["columns"] == ["transaction_id"]
    txn, pan = block["inputs"]
    assert name in txn["filters"][name] and pan["filters"][name] is None  # the cards are read in full
    for sql in (txn["touches"], pan["touches"], f"SELECT * FROM txn AS i WHERE {txn['filters'][name]}",
                f"SELECT * FROM out AS i WHERE {touched['rows']}"):
        sqlglot.parse_one(sql, read="spark")
    assert job["compiled"]["digest"] == job_bundle.compiled_digest(job["compiled"])


def test_a_model_without_the_setting_is_published_as_before(settings):
    link(settings, REPO)
    job = _bundle(settings, CARD).job
    assert "changed_rows" not in job["compiled"] and "load_rebuild:changed" not in job["requires"]
    assert "rebuild" not in job["load"]


@pytest.mark.parametrize("lumen", ["0.4.0", "0.10.0"])
def test_an_input_that_reads_only_its_changes_is_not_published(settings, fake, lumen):
    link(settings, {**REPO, "lumen_version": lumen})
    data = modelling.load_model(settings, DOMAIN, MODEL)[0].model_dump(mode="json")
    data["inputs"][1]["read"] = "changes"
    modelling.save_model(settings, DOMAIN, data)
    modelling.publish_model(settings, DOMAIN, MODEL)
    preview = domain_publish.model_preview(settings, DOMAIN, MODEL)
    assert not preview["publishable"] and 'set Rebuild to "Only the changed rows"' in preview["warnings"][0]


def test_an_imported_job_that_marked_its_rows_builds_only_changed_rows(settings):
    script = '''
df = spark.sql("SELECT transaction_id, status FROM prod.onetimetransaction WHERE processed_flag = 'N'")
df.createOrReplaceTempView("new_rows")
spark.sql("""MERGE INTO prod.card_state t USING new_rows s ON t.transaction_id = s.transaction_id
WHEN MATCHED THEN UPDATE SET t.status = s.status WHEN NOT MATCHED THEN INSERT *""")
'''
    r = legacy_import.analyse(settings, DOMAIN, script, model="card_state")
    assert r["ready"], r
    assert r["spec"]["load"]["rebuild"] == "changed"
    assert r["spec"]["inputs"][0]["touches"] == {"transaction_id": "transaction_id"}
    saved = legacy_import.create_draft(settings, DOMAIN, script, model="card_state", key=["status"])["spec"]
    assert saved["key"] == ["status"] and saved["inputs"][0]["touches"] == {"status": "status"}
