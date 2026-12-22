"""Publishing a JSON file object to a domain repository (D180): job config, template, deploy files, and the refusal
until a LUMEN release can load it."""

import json
import shutil
import subprocess

import pytest
import yaml

from prism.core import catalog, domain_publish, job_bundle, job_start, lumen_pins
from prism.core.repo_link import DomainRepo
from test_domain_publish import DOMAIN, REPO, _file, _run_checks, _write_repo, fake, link, repo_of  # noqa: F401
from test_run_groups import _published_group

JSON = "json_split"
READY = "0.8.0"  # the first LUMEN release that can run it
WHERE = "_prism/json/finance_accounting/customer_mdm/customer"


def _config(settings, runtime):
    (settings.root / "config.yaml").write_text(yaml.safe_dump({"runtime": runtime}))


def _bundle(settings, lumen_version=READY, adapter=None, **link_values):
    link(settings, {**REPO, "lumen_version": lumen_version, **link_values})
    spec = catalog.load_object(settings, DOMAIN, "customer")
    return job_bundle.render(settings, spec, repo_of(settings), adapter=adapter)


def _template(bundle):
    return yaml.safe_load(_file(bundle, "infra").content)


# The release that can run it ------------------------------------------------------------------------------------

def test_an_older_release_shows_the_files_but_cannot_be_published(settings, fake):
    bundle = _bundle(settings, lumen_version="0.7.0")
    assert bundle.adapter == JSON and bundle.blocked and not bundle.publishable
    assert {"spec", "job", "infra"} <= {f.kind for f in bundle.files}
    assert "LUMEN 0.8.0" in bundle.warnings[0] and "0.7.0" in bundle.warnings[0]
    assert "cannot be published" in bundle.warnings[0]
    shown = domain_publish.preview(settings, DOMAIN, "customer")
    assert not shown["publishable"] and shown["refusal"] == bundle.warnings[0]
    assert len(shown["warnings"]) > 1  # what the AWS side needs is told too, as notes
    with pytest.raises(domain_publish.PublishError, match="LUMEN 0.8.0"):
        domain_publish.open_pull_request(settings, DOMAIN, "customer")


def test_the_release_that_can_run_it_publishes(settings, fake):
    bundle = _bundle(settings)
    assert bundle.publishable and not bundle.blocked
    shown = domain_publish.preview(settings, DOMAIN, "customer")
    assert shown["publishable"] and shown["refusal"] is None


def test_the_job_can_be_ahead_of_the_domain(settings):
    link(settings, REPO)
    spec = catalog.load_object(settings, DOMAIN, "customer")
    assert job_bundle.render(settings, spec, repo_of(settings), lumen_version=READY).publishable
    assert not job_bundle.render(settings, spec, repo_of(settings)).publishable


def test_only_json_objects_use_it(settings):
    link(settings, {**REPO, "lumen_version": READY})
    csv = catalog.load_object(settings, DOMAIN, "adyen_settlement_detail")
    bundle = job_bundle.render(settings, csv, repo_of(settings), adapter=JSON)
    assert not bundle.publishable and "infra" not in {f.kind for f in bundle.files}
    assert "JSON files" in bundle.warnings[0]
    other = _bundle(settings, adapter="lambda_glue_split")
    assert not other.publishable and "cannot open JSON files" in " ".join(other.warnings)


# Job config -----------------------------------------------------------------------------------------------------

def test_job_config_says_how_the_file_is_split_and_loaded(settings):
    job = json.loads(_file(_bundle(settings), "job").content)
    assert job["connector"] == "file_json" and job["lumen"]["adapter"] == JSON
    assert job["json"] == {
        "landing": {"bucket_parameter": "LandingBucket"},
        "split": {"part_records": 20000, "part_mb": 128, "parts_prefix": f"{WHERE}/parts/",
                  "index_key": f"{WHERE}/index.db"},
        "save_place_after_seconds": 1500, "more_exit_code": 42,
        "first_load": {"when": "tables_empty", "parts_at_the_same_time": 20},
    }
    split = job["split"]
    assert split["trigger"] == {"start": "orchestrator", "landing": {"bucket_parameter": "LandingBucket"}}
    assert split["datalake"]["on_lambda_when"]["max_input_mb"] == 256
    assert "whole_run_on_glue_above_mb" not in split  # Glue never opens the JSON file, whatever its size
    assert job["resources"]["lambda"] == {"memory_mb": 3008, "timeout_seconds": 1800, "ephemeral_storage_mb": 10240}
    assert job["deploy"]["datalake_job_name"].endswith("-datalake")


def test_the_working_files_are_outside_the_landing_folder(settings):
    """A pattern such as customer_*.json.gz must never pick up a part."""
    spec = catalog.load_object(settings, DOMAIN, "customer")
    job = json.loads(_file(_bundle(settings), "job").content)
    for where in (job["json"]["split"]["parts_prefix"], job["json"]["split"]["index_key"]):
        assert not where.startswith(spec.source.location.strip("/") + "/") and not where.startswith("/")


def test_config_changes_the_limits(settings):
    _config(settings, {"json_split": {"parts_at_the_same_time": 5, "save_place_after_seconds": 600}})
    job = _bundle(settings).job
    assert job["json"]["first_load"]["parts_at_the_same_time"] == 5
    assert job["json"]["save_place_after_seconds"] == 600


@pytest.mark.parametrize("bad", [0, -3, "many", True, None])
def test_a_wrong_limit_keeps_the_default(settings, bad):
    _config(settings, {"json_split": {"parts_at_the_same_time": bad}})
    assert _bundle(settings).job["json"]["first_load"]["parts_at_the_same_time"] == 20


def test_the_lambda_always_has_time_to_save_its_place(settings):
    _config(settings, {"json_split": {"save_place_after_seconds": 5000}})
    job = _bundle(settings).job
    assert job["json"]["save_place_after_seconds"] <= job["resources"]["lambda"]["timeout_seconds"] - 120


def test_the_other_split_jobs_keep_their_shape(settings):
    link(settings, REPO)
    cdc = job_bundle.render(settings, catalog.load_object(settings, DOMAIN, "payment_in_transit"), repo_of(settings))
    assert "json" not in cdc.job and cdc.job["split"]["whole_run_on_glue_above_mb"] == 512
    assert cdc.job["resources"]["lambda"]["timeout_seconds"] == 900


# Template -------------------------------------------------------------------------------------------------------

def test_the_stack_is_one_lambda_and_one_glue_job(settings):
    template = _template(_bundle(settings))
    assert set(template["Resources"]) == {"DatalakeJob", "Function"}
    function = template["Resources"]["Function"]["Properties"]
    assert function["Timeout"] == 1800 and function["EphemeralStorage"] == {"Size": 10240}
    assert function["Environment"]["Variables"]["LUMEN_LANDING_BUCKET"] == {"Ref": "LandingBucket"}
    assert template["Resources"]["DatalakeJob"]["Properties"]["DefaultArguments"]["--step"] == "datalake"


@pytest.mark.skipif(not shutil.which("cfn-lint"), reason="cfn-lint is not installed")
def test_the_template_passes_cfn_lint(settings, tmp_path):
    path = tmp_path / "json.yaml"
    path.write_text(_file(_bundle(settings), "infra").content)
    proc = subprocess.run(["cfn-lint", str(path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# Start, notes and deploy files ----------------------------------------------------------------------------------

def test_a_json_job_is_started_by_the_orchestrator_only(settings):
    assert not job_start.describe(settings, DOMAIN, "customer")["applies"]
    with pytest.raises(job_start.StartError):
        job_start.set_mode(settings, DOMAIN, "customer", "file_arrival")


def test_the_preview_says_what_the_aws_side_needs(settings, fake):
    _bundle(settings)
    notes = " ".join(domain_publish.preview(settings, DOMAIN, "customer")["warnings"])
    assert "LandingBucket" in notes and "lambda:InvokeFunction" in notes and "42" in notes


def test_the_pull_request_explains_how_the_job_runs(settings):
    bundle = _bundle(settings)
    text = domain_publish._split_text(bundle, repo_of(settings))
    assert "splits" in text and "42" in text and "first load" in text.lower()
    assert "20,000 records" in text and "128 MB" in text and "-datalake" in text


def test_the_workflow_does_not_start_a_json_job():
    """Its one call is not watched, so nothing would run the job again when a large file is not finished."""
    text = job_bundle.render_workflow(DomainRepo(repo="a/b", deploy="github_actions"))
    assert "lambda_pyiceberg|lambda_glue_split) aws lambda invoke" in text and JSON not in text


def test_pull_request_checks_accept_the_files(settings, tmp_path):
    bundle = _bundle(settings)
    root = tmp_path / "repo"
    _write_repo(bundle, root)
    proc, _ = _run_checks(root, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# Other ways into a domain repository ----------------------------------------------------------------------------

def test_a_run_group_with_a_json_member_cannot_be_published(settings, fake):
    _published_group(settings, members=("customer", "adyen_settlement_detail"))
    link(settings, {**REPO, "lumen_version": READY})
    shown = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    assert not shown["publishable"] and "customer" in shown["refusal"]
    assert shown["warnings"][0] == shown["refusal"]
    with pytest.raises(domain_publish.PublishError, match="cannot open JSON files yet: customer"):
        domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    assert not fake.pulls


def test_lowering_the_domains_release_never_moves_a_json_job_below_what_it_needs(settings, fake):
    link(settings, {**REPO, "lumen_version": READY})
    domain_publish.open_pull_request(settings, DOMAIN, "customer")
    fake.merge(1)
    link(settings, {**REPO, "lumen_version": "0.7.0"})
    for step in (domain_publish.preview, domain_publish.open_pull_request):
        with pytest.raises(domain_publish.PublishError, match="customer_mdm/customer needs LUMEN 0.8.0"):
            step(settings, DOMAIN, "adyen_settlement_detail")
    assert len(fake.pulls) == 1
    # The way out that the message names.
    lumen_pins.set_pin(settings, DOMAIN, "objects", "customer", READY)
    domain_publish.open_pull_request(settings, DOMAIN, "customer")
    fake.merge(2)
    domain_publish.open_pull_request(settings, DOMAIN, "adyen_settlement_detail")
    job = json.loads(fake.commits["m"]["prism/generated/jobs/customer_mdm/customer.json"])
    assert job["lumen"]["version"] == READY


def test_too_large_limits_are_cut(settings):
    (settings.root / "config.yaml").write_text(yaml.safe_dump(
        {"runtime": {"json_split": {"parts_at_the_same_time": 100000, "save_place_after_seconds": 5}}}))
    settings.json_files["part_mb"] = 5000
    job = _bundle(settings).job["json"]
    assert job["first_load"]["parts_at_the_same_time"] == 100 and job["split"]["part_mb"] == 256
    assert job["save_place_after_seconds"] == 60
