"""Landing archive location (D93): ArchiveUri in the templates, the parameter file, the link and the PR checks."""

import json
import shutil
import subprocess

import pytest
import yaml
from pydantic import ValidationError

from prism.core import catalog, domain_publish, job_bundle, run_groups
from prism.core.repo_link import DomainRepo
from test_domain_publish import (DOMAIN, OBJ, REPO, _bundle, _file, _run_checks, _write_repo,  # noqa: F401
                                 fake, link, repo_of)

ARCHIVE = "s3://example-archive/landing-archive"


def _template(bundle):
    return yaml.safe_load(_file(bundle, "infra").content)


# The link --------------------------------------------------------------------------------------------------------

def test_link_archive_location_is_optional_and_checked():
    assert DomainRepo(repo="a/b").archive_uri == ""
    assert DomainRepo(repo="a/b", archive_uri=" s3://example-archive/landing/ ").archive_uri == "s3://example-archive/landing"
    for bad in ("https://example-archive/x", "s3://Upper/x", "s3://ab", "s3://bucket/a b", "s3://bucket/x/*",
                "s3://bucket/../x", "example-archive/landing"):
        with pytest.raises(ValidationError):
            DomainRepo(repo="a/b", archive_uri=bad)


def test_archiving_starts_with_lumen_0_1_1():
    assert not DomainRepo(repo="a/b", lumen_version="0.1.0").archives()
    assert DomainRepo(repo="a/b", lumen_version="0.1.1").archives()
    assert DomainRepo(repo="a/b", lumen_version="0.1.1-rc1").archives()
    assert DomainRepo(repo="a/b", lumen_version="0.10.0").archives()


def test_link_keeps_the_archive_location_on_the_domain(settings):
    link(settings, {**REPO, "archive_uri": ARCHIVE})
    assert repo_of(settings).archive_uri == ARCHIVE


# Templates ---------------------------------------------------------------------------------------------------------

def test_glue_template_passes_archive_uri_only_when_set(settings):
    template = _template(_bundle(settings))
    assert template["Parameters"]["ArchiveUri"]["Default"] == ""
    assert list(template["Parameters"]) == job_bundle.PARAMETER_NAMES  # still one parameter set for every stack
    assert template["Conditions"] == {"HasArchiveUri": {"Fn::Not": [{"Fn::Equals": [{"Ref": "ArchiveUri"}, ""]}]}}
    args = template["Resources"]["Job"]["Properties"]["DefaultArguments"]
    assert args["--archive_uri"] == {"Fn::If": ["HasArchiveUri", {"Ref": "ArchiveUri"}, {"Ref": "AWS::NoValue"}]}
    # The value is never baked into the template or the job config: it is per environment (and LUMEN 0.1.0's job
    # config model refuses unknown fields).
    with_link = _bundle(settings, archive_uri=ARCHIVE)
    assert ARCHIVE not in _file(with_link, "infra").content and ARCHIVE not in _file(with_link, "job").content


def test_archive_pattern_accepts_empty_and_s3_locations(settings):
    import re

    pattern = re.compile(_template(_bundle(settings))["Parameters"]["ArchiveUri"]["AllowedPattern"])
    assert pattern.match("") and pattern.match(ARCHIVE) and pattern.match("s3://bucket")
    assert not pattern.match("https://bucket/x") and not pattern.match("bucket/x")


def test_lambda_template_has_the_parameter_but_no_condition(settings):
    link(settings, REPO)
    spec = catalog.load_object(settings, DOMAIN, "eft_payment_instruction")
    template = _template(job_bundle.render(settings, spec, repo_of(settings), adapter="lambda_pyiceberg"))
    assert "ArchiveUri" in template["Parameters"] and "Conditions" not in template
    assert "ARCHIVE" not in json.dumps(template["Resources"]["Function"]["Properties"]["Environment"])


def test_run_group_template_passes_archive_uri(settings):
    from test_run_groups import _group_bundle, _published_group

    _published_group(settings)
    template = yaml.safe_load(next(f.content for f in _group_bundle(settings).files if f.kind == "infra"))
    assert "HasArchiveUri" in template["Conditions"] and "ArchiveUri" in template["Parameters"]
    assert template["Resources"]["Job"]["Properties"]["DefaultArguments"]["--archive_uri"]["Fn::If"][0] == "HasArchiveUri"


@pytest.mark.skipif(not shutil.which("cfn-lint"), reason="cfn-lint is not installed")
def test_templates_pass_cfn_lint(settings, tmp_path):
    path = tmp_path / "job.yaml"
    path.write_text(_file(_bundle(settings, archive_uri=ARCHIVE), "infra").content)
    proc = subprocess.run(["cfn-lint", str(path)], capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr


# Parameter file and deploy files ------------------------------------------------------------------------------------

def test_parameter_starter_takes_the_links_archive_location(settings):
    params = json.loads(_file(_bundle(settings), "parameters").content)["Parameters"]
    assert params["ArchiveUri"] == "" and list(params) == job_bundle.PARAMETER_NAMES
    params = json.loads(_file(_bundle(settings, archive_uri=ARCHIVE), "parameters").content)["Parameters"]
    assert params["ArchiveUri"] == ARCHIVE


def _deploy_args(settings, tmp_path, archive):
    """Run the buildspec with a recording aws and return the deploy command line."""
    bundle = _bundle(settings)
    repo_dir = tmp_path / "repo"
    _write_repo(bundle, repo_dir)
    params = repo_dir / "prism/deploy/parameters.json"
    values = json.loads(params.read_text())
    values["Parameters"].update(JobRoleArn="role", DomainArtifactUri="uri", WarehouseUri="wh", ArchiveUri=archive)
    params.write_text(json.dumps(values))
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(exist_ok=True)
    (bin_dir / "aws").write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> "$AWS_LOG"\n')
    (bin_dir / "aws").chmod(0o755)
    log = tmp_path / "aws.log"
    log.unlink(missing_ok=True)
    script = yaml.safe_load(_file(bundle, "buildspec").content)["phases"]["build"]["commands"][0]
    env = {"PATH": f"{bin_dir}:/usr/bin:/bin", "AWS_LOG": str(log), "PRISM_PARAMETERS_FILE": "prism/deploy/parameters.json"}
    proc = subprocess.run(["bash", "-c", script], cwd=repo_dir, env=env, capture_output=True, text=True)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return next(c for c in log.read_text().splitlines() if c.startswith("cloudformation deploy"))


@pytest.mark.skipif(not (shutil.which("bash") and shutil.which("jq")), reason="needs bash and jq")
def test_buildspec_always_passes_archive_uri_so_clearing_it_turns_archiving_off(settings, tmp_path):
    assert f"ArchiveUri={ARCHIVE}" in _deploy_args(settings, tmp_path, ARCHIVE)
    cleared = _deploy_args(settings, tmp_path, "")
    # An empty value is passed, not skipped: a skipped one would keep the stack's previous value.
    assert "ArchiveUri= " in cleared + " " and "LumenImageUri" not in cleared


def test_workflow_passes_the_archive_variable(settings):
    workflow = _file(_bundle(settings, deploy="github_actions"), "workflow")
    assert 'ArchiveUri="${{ vars.ARCHIVE_URI }}"' in workflow.content and "ARCHIVE_URI (optional" in workflow.content
    yaml.safe_load(workflow.content)


def test_earlier_unedited_deploy_files_are_brought_up_to_date(settings, fake):
    link(settings, REPO)
    repo = repo_of(settings)
    path = repo.buildspec_path()
    fake.commits["c0"][path] = job_bundle.render_buildspec(repo, archive=False)
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, OBJ)["files"]}
    assert files[path]["status"] == "changed" and "ArchiveUri" in files[path]["note"]
    assert blob_sha_of(files[path]["content"]) == blob_sha_of(job_bundle.render_buildspec(repo))


def blob_sha_of(text):
    from prism.core.github_client import blob_sha

    return blob_sha(text)


def test_existing_parameter_file_gains_archive_uri_and_keeps_its_values(settings, fake):
    link(settings, {**REPO, "archive_uri": ARCHIVE})
    path = repo_of(settings).parameters_path()
    fake.commits["c0"][path] = json.dumps({"Parameters": {"Environment": "preprod", "WarehouseUri": "s3://w/h"},
                                           "Tags": {"team": "fin"}})
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, OBJ)["files"]}
    assert files[path]["status"] == "changed" and "adds ArchiveUri" in files[path]["note"]
    written = json.loads(files[path]["content"])
    assert written == {"Parameters": {"Environment": "preprod", "WarehouseUri": "s3://w/h", "ArchiveUri": ARCHIVE},
                       "Tags": {"team": "fin"}}
    domain_publish.open_pull_request(settings, DOMAIN, OBJ)
    assert path in fake.calls[-1][2]
    assert "Deploy files brought up to date" in fake.pulls[-1]["body"]


def test_parameter_file_value_set_by_the_team_is_never_changed(settings, fake):
    link(settings, {**REPO, "archive_uri": ARCHIVE})
    path = repo_of(settings).parameters_path()
    fake.commits["c0"][path] = json.dumps({"Parameters": {"Environment": "prod", "ArchiveUri": ""}})
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, OBJ)["files"]}
    assert files[path]["status"] == "kept" and "keeps ArchiveUri = (empty)" in files[path]["note"]


def test_no_link_archive_location_leaves_the_parameter_file_alone(settings, fake):
    link(settings, REPO)
    path = repo_of(settings).parameters_path()
    fake.commits["c0"][path] = json.dumps({"Parameters": {"Environment": "prod"}})
    files = {f["path"]: f for f in domain_publish.preview(settings, DOMAIN, OBJ)["files"]}
    assert files[path]["status"] == "kept" and not files[path]["note"]


def test_parameter_change_alone_does_not_open_a_pull_request(settings, fake):
    link(settings, REPO)
    domain_publish.open_pull_request(settings, DOMAIN, OBJ)
    fake.merge(1)
    path = repo_of(settings).parameters_path()
    fake.commits["m"][path] = json.dumps({"Parameters": {"Environment": "dev"}})  # written before D93
    link(settings, {**REPO, "archive_uri": ARCHIVE})  # the object is already in the repository
    preview = domain_publish.preview(settings, DOMAIN, OBJ)
    files = {f["path"]: f for f in preview["files"]}
    assert files[path]["status"] == "kept" and "next publish" in files[path]["note"]
    assert preview["up_to_date"]
    with pytest.raises(domain_publish.PublishError, match="nothing to publish"):
        domain_publish.open_pull_request(settings, DOMAIN, OBJ)


def test_preview_explains_when_files_will_not_move_yet(settings, fake):
    link(settings, {**REPO, "lumen_version": "0.1.0", "archive_uri": ARCHIVE})
    warnings = " ".join(domain_publish.preview(settings, DOMAIN, OBJ)["warnings"])
    assert "LUMEN 0.1.0 does not archive" in warnings
    link(settings, {**REPO, "lumen_version": "0.1.1", "archive_uri": ARCHIVE, "glue_version": "5.1"})  # no Glue 6 note (D135)
    # The one note left is about the shared test cases, which no release lists yet (D224)
    assert not [w for w in domain_publish.preview(settings, DOMAIN, OBJ)["warnings"] if "shared test cases" not in w]
    notes = job_bundle.archive_notes(DomainRepo(repo="a/b", lumen_version="0.1.1", archive_uri=ARCHIVE,
                                                deploy="github_actions"), "lambda_pyiceberg")
    assert any("ARCHIVE_URI" in n for n in notes) and any("Glue jobs only" in n for n in notes)


def test_group_preview_carries_the_archive_note(settings, fake):
    from test_run_groups import _published_group

    _published_group(settings)
    link(settings, {**REPO, "lumen_version": "0.1.0", "archive_uri": ARCHIVE})
    preview = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    assert any("does not archive" in w for w in preview["warnings"])
    assert run_groups.live_group(settings, DOMAIN, "daily_small")  # the note does not block the group


# PR checks ---------------------------------------------------------------------------------------------------------

def _checks_with(settings, tmp_path, **params):
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings), repo_dir)
    path = repo_dir / "prism/deploy/parameters.json"
    values = json.loads(path.read_text())
    values["Parameters"].update(params)
    path.write_text(json.dumps(values))
    return _run_checks(repo_dir, tmp_path)


def test_check_accepts_an_empty_or_valid_archive_uri(settings, tmp_path):
    proc, events = _checks_with(settings, tmp_path)
    assert proc.returncode == 0 and events["archive_uri"]["check"]["state"] == "not_applicable"
    proc, events = _checks_with(settings, tmp_path, WarehouseUri="s3://example-wh/warehouse",
                                ArchiveUri="s3://example-wh/archive")
    assert proc.returncode == 0, proc.stdout
    assert events["archive_uri"]["check"]["state"] == "passed"
    assert events["archive_uri"]["subject"] == {"parameters_file": "prism/deploy/parameters.json"}


@pytest.mark.parametrize("value, why", [("example-wh/archive", "not an s3:// location"),
                                        ("s3://example-wh/warehouse/archive", "inside WarehouseUri")])
def test_check_fails_a_bad_archive_uri_with_a_note(settings, tmp_path, value, why):
    proc, events = _checks_with(settings, tmp_path, WarehouseUri="s3://example-wh/warehouse", ArchiveUri=value)
    assert proc.returncode == 1
    check = events["archive_uri"]["check"]
    assert check["state"] == "failed" and why in check["reason"]
    assert why in proc.stdout  # the summary table shows the note
