"""The LUMEN release per job (D96): the domain default, a job's own pin, and publishes that keep every job in step."""

import importlib.util
import json

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, domain_publish, job_bundle, lumen_pins, run_groups
from test_domain_publish import REPO, _run_checks
from test_run_groups import ADYEN, DOMAIN, _branch_files, _checkout, _new_version, _published_group, fake, link  # noqa: F401

OWN_JOB = "prism/generated/jobs/adyen/adyen_settlement_detail.json"
OWN_TEMPLATE = "prism/generated/cloudformation/adyen/adyen_settlement_detail.yaml"
PANINFO_JOB = "prism/generated/jobs/aps/paninfo.json"
GROUP_JOB = "prism/generated/jobs/_run_groups/daily_small.json"
GROUP_TEMPLATE = "prism/generated/cloudformation/_run_groups/daily_small.yaml"
LOCK = "prism/prism.lock"


def _default(settings, version):
    link(settings, {**REPO, "lumen_version": version})


def _template_version(text):
    props = next(iter(yaml.safe_load(text)["Resources"].values()))["Properties"]
    tags = props["Tags"]
    return tags["lumen:version"] if isinstance(tags, dict) else next(t["Value"] for t in tags if t["Key"] == "lumen:version")


def _repo_with_object_and_group(settings, fake):
    """A fin domain repository: an object with its own job and a run group that lists it, both merged."""
    link(settings, REPO)
    domain_publish.open_pull_request(settings, DOMAIN, ADYEN)
    fake.merge(1)
    _published_group(settings)
    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    fake.merge(2)
    assert json.loads(fake.commits["m"][OWN_JOB])["lumen"]["version"] == "0.3.1"


def _checks_pass(files, tmp_path):
    repo_dir = tmp_path / "repo"
    _checkout(files, repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    return events


# The bug: the default moved, the group was published, the member's own job stayed on the old release -----------

def test_group_publish_after_the_default_moves_moves_the_members_own_job(settings, fake, tmp_path):
    _repo_with_object_and_group(settings, fake)
    _default(settings, "0.3.2")

    preview = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    files = {f["path"]: f for f in preview["files"]}
    assert files[OWN_JOB]["status"] == "changed" and files[OWN_TEMPLATE]["status"] == "changed"
    assert "follows the domain's default LUMEN release: moved from 0.3.1 to 0.3.2" in files[OWN_JOB]["note"]
    assert preview["lumen_version"] == "0.3.2" and preview["lumen_source"] == "domain"

    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    files = _branch_files(fake, 3)
    assert json.loads(files[LOCK])["lumen"] == {"version": "0.3.2"} and "jobs" not in json.loads(files[LOCK])
    assert json.loads(files[OWN_JOB])["lumen"]["version"] == "0.3.2"
    assert json.loads(files[GROUP_JOB])["lumen"]["version"] == "0.3.2"
    assert _template_version(files[OWN_TEMPLATE]) == "0.3.2"
    assert "lumen/0.3.2/glue/lumen_glue_entry.py" in files[OWN_TEMPLATE]
    assert "moved from 0.3.1 to 0.3.2" in fake.pulls[2]["body"]
    _checks_pass(files, tmp_path)


def test_object_publish_after_the_default_moves_moves_the_group_and_other_objects(settings, fake, tmp_path):
    link(settings, REPO)
    domain_publish.open_pull_request(settings, DOMAIN, "paninfo")
    fake.merge(1)
    _published_group(settings)
    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    fake.merge(2)
    _default(settings, "0.3.2")
    _new_version(settings, ADYEN)

    domain_publish.open_pull_request(settings, DOMAIN, ADYEN)
    files = _branch_files(fake, 3)
    for path in (OWN_JOB, PANINFO_JOB, GROUP_JOB):
        assert json.loads(files[path])["lumen"]["version"] == "0.3.2", path
    assert _template_version(files[GROUP_TEMPLATE]) == "0.3.2"
    _checks_pass(files, tmp_path)


def test_no_default_change_reads_no_other_job(settings, fake):
    _repo_with_object_and_group(settings, fake)
    _new_version(settings, "paninfo")
    preview = domain_publish.preview(settings, DOMAIN, "paninfo")
    changed = {f["path"] for f in preview["files"] if f["status"] in ("new", "changed")}
    assert OWN_JOB not in changed and OWN_TEMPLATE not in changed


# A job's own pin -----------------------------------------------------------------------------------------------

def test_object_pinned_to_its_own_release(settings, fake, tmp_path):
    _default(settings, "0.3.2")
    lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, "0.3.1")
    preview = domain_publish.preview(settings, DOMAIN, ADYEN)
    assert preview["lumen_version"] == "0.3.1" and preview["lumen_source"] == "job"
    assert preview["lumen_default"] == "0.3.2"

    domain_publish.open_pull_request(settings, DOMAIN, ADYEN)
    files = _branch_files(fake, 1)
    assert json.loads(files[OWN_JOB])["lumen"]["version"] == "0.3.1"
    assert set(json.loads(files[OWN_JOB])["lumen"]) == {"version", "adapter", "entry_point"}  # LUMEN 0.1.0's shape
    assert json.loads(files[LOCK]) == {"contract": "prism-lock/v1", "description": job_bundle.GENERATED,
                                       "lumen": {"version": "0.3.2"}, "jobs": {OWN_JOB: {"version": "0.3.1"}}}
    assert _template_version(files[OWN_TEMPLATE]) == "0.3.1"
    assert "this job's own pin" in fake.pulls[0]["body"]
    _checks_pass(files, tmp_path)
    fake.merge(1)

    # The default moves again: a pinned job stays where it is, and its pin stays in the lock.
    _default(settings, "0.4.0")
    _published_group(settings, members=("paninfo",))
    link(settings, {**REPO, "lumen_version": "0.4.0"})
    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    files = _branch_files(fake, 2)
    assert json.loads(files[OWN_JOB])["lumen"]["version"] == "0.3.1"
    assert json.loads(files[LOCK])["jobs"] == {OWN_JOB: {"version": "0.3.1"}}
    _checks_pass(files, tmp_path)


def test_clearing_a_pin_moves_the_job_back_to_the_default(settings, fake, tmp_path):
    _default(settings, "0.3.2")
    lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, "0.3.1")
    domain_publish.open_pull_request(settings, DOMAIN, ADYEN)
    fake.merge(1)
    lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, None)
    preview = domain_publish.preview(settings, DOMAIN, ADYEN)
    assert preview["publishable"] and preview["lumen_source"] == "domain"
    domain_publish.open_pull_request(settings, DOMAIN, ADYEN)
    files = _branch_files(fake, 2)
    assert json.loads(files[OWN_JOB])["lumen"]["version"] == "0.3.2" and "jobs" not in json.loads(files[LOCK])
    _checks_pass(files, tmp_path)


def test_group_pinned_to_its_own_release_and_its_members_run_on_it(settings, fake, tmp_path):
    _default(settings, "0.3.2")
    _published_group(settings)
    _default(settings, "0.3.2")
    lumen_pins.set_pin(settings, DOMAIN, "run_groups", "daily_small", "0.3.1")
    lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, "0.3.0")
    preview = domain_publish.group_preview(settings, DOMAIN, "daily_small")
    assert preview["lumen_version"] == "0.3.1" and preview["lumen_source"] == "job"
    assert any("adyen_settlement_detail's own job is pinned to LUMEN 0.3.0" in w for w in preview["warnings"])
    domain_publish.open_group_pull_request(settings, DOMAIN, "daily_small")
    files = _branch_files(fake, 1)
    assert json.loads(files[GROUP_JOB])["lumen"]["version"] == "0.3.1"
    assert _template_version(files[GROUP_TEMPLATE]) == "0.3.1"
    assert json.loads(files[LOCK])["jobs"] == {GROUP_JOB: {"version": "0.3.1"}}
    _checks_pass(files, tmp_path)


def test_pins_are_validated_moved_on_rename_and_forgotten(settings):
    with pytest.raises(lumen_pins.PinError, match="release number"):
        lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, "latest")
    lumen_pins.set_pin(settings, DOMAIN, "objects", "x", "0.1.0")
    lumen_pins.rename(settings, DOMAIN, "objects", "x", "y")
    assert lumen_pins.override(settings, DOMAIN, "objects", "x") is None
    assert lumen_pins.override(settings, DOMAIN, "objects", "y") == "0.1.0"
    lumen_pins.forget(settings, DOMAIN, "objects", "y")
    assert lumen_pins.override(settings, DOMAIN, "objects", "y") is None


def test_describe_gives_the_default_the_pin_and_known_releases(settings):
    _default(settings, "0.3.2")
    assert lumen_pins.describe(settings, DOMAIN, "objects", ADYEN, "adyen")["source"] == "domain"
    lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, "0.3.10")
    lumen_pins.set_pin(settings, DOMAIN, "run_groups", "g", "0.2.0")
    out = lumen_pins.describe(settings, DOMAIN, "objects", ADYEN, "adyen")
    assert out["default"] == "0.3.2" and out["override"] == "0.3.10" and out["effective"] == "0.3.10"
    assert out["source"] == "job"
    known = out["known"]  # LUMEN's releases and the ones this domain uses, in order (D186)
    assert [v for v in known if v in ("0.2.0", "0.3.0", "0.3.2", "0.3.10")] == ["0.2.0", "0.3.0", "0.3.2", "0.3.10"]
    assert out["latest"] == "0.3.0"


# The check script ----------------------------------------------------------------------------------------------

def _check_module():
    spec = importlib.util.spec_from_file_location("prism_check", job_bundle.CHECK_SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_check_explains_a_job_that_missed_the_default_move(settings, fake, tmp_path):
    """What a fin domain repository showed: prism.lock and the group on the new default, the member's own job
    still on the old release."""
    _repo_with_object_and_group(settings, fake)
    files = dict(fake.commits["m"])
    files[LOCK] = json.dumps({"contract": "prism-lock/v1", "lumen": {"version": "0.3.2"}})
    repo_dir = tmp_path / "repo"
    _checkout(files, repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1
    reasons = [line for line in proc.stdout.splitlines() if "lumen_pin" in line and "failed" in line]
    assert any("adyen/adyen_settlement_detail" in r and "prism.lock says 0.3.2 (the domain's default" in r for r in reasons)
    assert any("moves every job that follows the default" in r for r in reasons)


def test_check_follows_a_jobs_own_pin_and_the_templates_release(settings, fake, tmp_path):
    _default(settings, "0.3.2")
    lumen_pins.set_pin(settings, DOMAIN, "objects", ADYEN, "0.3.1")
    domain_publish.open_pull_request(settings, DOMAIN, ADYEN)
    files = _branch_files(fake, 1)
    repo_dir = tmp_path / "repo"

    wrong_pin = dict(files, **{LOCK: json.dumps({"lumen": {"version": "0.3.2"}, "jobs": {OWN_JOB: {"version": "0.3.0"}}})})
    _checkout(wrong_pin, repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1 and "prism.lock pins adyen/adyen_settlement_detail to 0.3.0" in events["lumen_pin"]["check"]["reason"]

    template = files[OWN_TEMPLATE].replace("lumen:version: 0.3.1", "lumen:version: 0.3.2")
    _checkout(dict(files, **{OWN_TEMPLATE: template}), repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1 and "its template deploys 0.3.2" in events["lumen_pin"]["check"]["reason"]


def test_data_tests_wait_for_a_pinned_release(tmp_path, monkeypatch):
    mod = _check_module()
    fixtures = tmp_path / "prism/fixtures/adyen/x"
    fixtures.mkdir(parents=True)
    (fixtures / "in.csv").write_text("a\n1\n")
    monkeypatch.setattr(mod.importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(mod, "_installed_lumen", lambda: "0.3.2")
    ev = mod.Evidence("ci", "system")
    job = {"domain": DOMAIN, "system": "adyen", "object": "x", "spec": {"path": "s.yaml"}, "lumen": {"version": "0.3.1"}}
    mod.check_data_tests(ev, tmp_path, "prism", tmp_path / "job.json", job)
    check = ev.events[0]["check"]
    assert check["state"] == "deferred" and "runs on LUMEN 0.3.1, the workflow installed 0.3.2" in check["reason"]


# API -----------------------------------------------------------------------------------------------------------

def test_api_sets_and_clears_pins(settings):
    _default(settings, "0.3.2")
    client = TestClient(create_app(settings))
    url = f"/api/objects/{DOMAIN}/{ADYEN}/lumen-pin"
    assert client.get(url).json()["effective"] == "0.3.2"
    r = client.put(url, json={"version": "0.3.1"})
    assert r.status_code == 200 and r.json()["source"] == "job" and r.json()["effective"] == "0.3.1"
    assert client.put(url, json={"version": "nope"}).status_code == 400
    assert client.put(url, json={"version": None}).json()["source"] == "domain"
    _published_group(settings)
    gurl = f"/api/domains/{DOMAIN}/run-groups/daily_small/lumen-pin"
    assert client.put(gurl, json={"version": "0.3.0"}).json()["effective"] == "0.3.0"
    assert client.get(gurl).json()["override"] == "0.3.0"
    assert client.get(f"/api/objects/{DOMAIN}/nope/lumen-pin").status_code == 404


def test_deleting_a_group_forgets_its_pin(settings):
    _published_group(settings, members=("paninfo",))
    lumen_pins.set_pin(settings, DOMAIN, "run_groups", "daily_small", "0.3.0")
    run_groups.delete_group(settings, DOMAIN, "daily_small")
    assert lumen_pins.override(settings, DOMAIN, "run_groups", "daily_small") is None


def test_renaming_and_deleting_an_object_carry_its_pin(settings, tmp_path):
    from test_rerun_rename import _onboard_payouts

    _onboard_payouts(settings, tmp_path)
    lumen_pins.set_pin(settings, DOMAIN, "objects", "adyen_payout_summary", "0.3.0")
    catalog.rename_object(settings, DOMAIN, "adyen_payout_summary", "adyen_payouts")
    assert lumen_pins.override(settings, DOMAIN, "objects", "adyen_payouts") == "0.3.0"
    assert lumen_pins.override(settings, DOMAIN, "objects", "adyen_payout_summary") is None
    catalog.delete_object(settings, DOMAIN, "adyen_payouts")
    assert lumen_pins.override(settings, DOMAIN, "objects", "adyen_payouts") is None
