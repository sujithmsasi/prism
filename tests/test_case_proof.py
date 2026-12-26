"""Publish says when the pinned LUMEN release has not passed the shared test cases an object needs (D222)."""

import json

import pytest

from prism.core import case_proof, case_rules, catalog, job_bundle, lumen_releases, shared_cases
from prism.core.repo_link import DomainRepo
from prism.core.run_groups import RunGroupSpec
from tests.test_lumen_releases import REPO, FakeGitHub, github, manifest  # noqa: F401

D = "finance_accounting"
INDEX = shared_cases.read_index()
DIGESTS = {entry.name: entry.digest for entry in INDEX.cases}


def release(version, passed=None):
    """A release file. `passed` is the cases it lists; None leaves the block out."""
    data = json.loads(manifest(version, runners=["glue_spark", "lambda_glue_split", "run_group"], sources=["file_csv", "cdc"]))
    if passed is not None:
        data["shared_cases"] = {"contract": shared_cases.CONTRACT, "prism_commit": "0" * 40, "passed": passed}
    return json.dumps(data).encode()


def known(settings, github, files):
    github(FakeGitHub(files))
    lumen_releases.save_location(settings, {"location": REPO})


@pytest.fixture
def transit(settings):
    return catalog.load_object(settings, D, "payment_in_transit")


def bundle(settings, spec, version):
    return job_bundle.render(settings, spec, DomainRepo(repo="o/r", lumen_version=version), adapter="glue_spark")


def about_cases(warnings):
    return [w for w in warnings if "shared test case" in w]


def test_the_release_file_says_which_cases_passed(settings, github):
    known(settings, github, {"0.5.0": release("0.5.0", {"qlik_two_days": "abc"}), "0.4.0": release("0.4.0")})
    found = {r["version"]: r["cases"] for r in lumen_releases.releases(settings)}
    assert found == {"0.5.0": {"qlik_two_days": "abc"}, "0.4.0": None}


def test_a_block_of_another_contract_is_not_read(settings, github):
    raw = json.loads(release("0.5.0", DIGESTS))
    raw["shared_cases"]["contract"] = "prism-shared-cases/v2"
    known(settings, github, {"0.5.0": json.dumps(raw).encode()})
    assert lumen_releases.releases(settings)[0]["cases"] is None


def test_the_cases_of_an_object_are_the_ones_whose_rules_it_uses(settings, github, transit):
    known(settings, github, {"0.5.0": release("0.5.0", {})})
    needed = case_proof.proof(settings, transit, "0.5.0").needed
    assert "qlik_older_file_comes_again" in needed and "qlik_two_days" in needed
    assert "qlik_change_stories_base_history" not in needed  # its base keeps history, and this object's does not
    assert "qlik_two_days_by_arrival" not in needed  # its versions are dated by the load, and this object's by a column
    assert not [name for name in needed if name.startswith(("file_", "full_file", "dms_"))]


def test_a_release_that_lists_nothing_gets_a_note(settings, github, transit):
    known(settings, github, {"0.5.0": release("0.5.0")})
    got = bundle(settings, transit, "0.5.0")
    assert about_cases(got.warnings) == [
        "LUMEN 0.5.0 does not say which shared test cases it passed. So nobody has shown that payment_in_transit gets "
        "the same rows in AWS as in PRISM."]
    assert got.publishable


def test_a_case_that_did_not_pass_is_named(settings, github, transit):
    passed = {k: v for k, v in DIGESTS.items() if k != "qlik_older_file_comes_again"}
    known(settings, github, {"0.5.0": release("0.5.0", passed)})
    got = bundle(settings, transit, "0.5.0")
    note, = about_cases(got.warnings)
    assert note.startswith("LUMEN 0.5.0 has not passed 1 of the ")
    assert note.endswith("shared test cases for a load like payment_in_transit. The rows in AWS can differ from the rows in "
                         "PRISM. Not passed: qlik_older_file_comes_again.")
    assert got.publishable


def test_an_older_version_of_a_case_does_not_count(settings, github, transit):
    known(settings, github, {"0.5.0": release("0.5.0", {**DIGESTS, "qlik_two_days": "an older digest"})})
    assert case_proof.proof(settings, transit, "0.5.0").not_passed == ["qlik_two_days"]


def test_a_proven_object_has_no_note(settings, github, transit):
    known(settings, github, {"0.5.0": release("0.5.0", DIGESTS)})
    found = case_proof.proof(settings, transit, "0.5.0")
    assert found.listed and found.not_passed == [] and found.not_covered == []
    assert about_cases(bundle(settings, transit, "0.5.0").warnings) == []


def test_the_setting_turns_the_note_into_a_stop(settings, github, transit):
    known(settings, github, {"0.5.0": release("0.5.0", {})})
    (settings.root / "config.yaml").write_text("runtime:\n  require_cases: true\n", encoding="utf-8")
    got = bundle(settings, transit, "0.5.0")
    assert not got.publishable
    assert got.refusal.startswith("LUMEN 0.5.0 has not passed ")
    assert got.refusal.endswith("So it cannot be published yet. It still runs in PRISM.")
    assert not [f for f in got.files if f.kind == "infra"]


def test_a_rule_without_a_case_is_named(settings, github, transit):
    known(settings, github, {"0.5.0": release("0.5.0", DIGESTS)})
    columns = [c.model_copy(update={"staging_only": c.name == "value_date"}) for c in transit.columns]
    spec = transit.model_copy(update={"columns": columns})
    found = case_proof.proof(settings, spec, "0.5.0")
    assert found.not_covered == ["columns:staging_only"]
    assert case_proof.notes(settings, [spec], "0.5.0") == [
        "No shared test case covers this yet for payment_in_transit: columns that stay in staging only. So nothing "
        "shows that AWS loads it as PRISM does."]


def test_every_rule_has_plain_words(settings):
    rules = {rule for entry in INDEX.cases for rule in entry.rules}
    for path in (settings.specs / D).rglob("*.yaml"):
        if "models" not in path.parts and not path.name.startswith("_"):
            try:
                rules |= set(case_rules.rules_of(catalog.load_object(settings, D, path.stem)))
            except catalog.NotFound:
                pass
    assert [rule for rule in sorted(rules) if case_rules.words(rule) == rule] == []


def test_a_run_group_is_held_only_with_the_setting(settings, github, transit):
    known(settings, github, {"0.5.0": release("0.5.0", {})})
    group = RunGroupSpec.model_validate({"domain": D, "name": "evening", "members": [{"object": "payment_in_transit"}],
                                         "budget": {"max_minutes": 30}})
    repo = DomainRepo(repo="o/r", lumen_version="0.5.0")
    assert about_cases(job_bundle.render_group(settings, group, "x", [transit], repo).warnings) == []
    (settings.root / "config.yaml").write_text("runtime:\n  require_cases: true\n", encoding="utf-8")
    held = job_bundle.render_group(settings, group, "x", [transit], repo)
    assert len(about_cases(held.warnings)) == 1 and not held.publishable


def test_without_the_pack_nothing_is_said(settings, github, transit, monkeypatch, tmp_path):
    known(settings, github, {"0.5.0": release("0.5.0")})
    monkeypatch.setattr(shared_cases, "PACK", tmp_path / "nothing here")
    assert case_proof.proof(settings, transit, "0.5.0") is None
    assert case_proof.notes(settings, [transit], "0.5.0") == []
    assert case_proof.reasons(settings, [transit], "0.5.0") == []


def test_without_the_pack_the_setting_still_holds_the_object_back(settings, github, transit, monkeypatch, tmp_path):
    known(settings, github, {"0.5.0": release("0.5.0", DIGESTS)})
    monkeypatch.setattr(shared_cases, "PACK", tmp_path / "nothing here")
    (settings.root / "config.yaml").write_text("runtime:\n  require_cases: true\n", encoding="utf-8")
    got = bundle(settings, transit, "0.5.0")
    assert not got.publishable
    assert got.refusal == ("This PRISM has no shared test cases to compare with, so nothing shows that payment_in_transit is "
                           "loaded in AWS as in PRISM. So it cannot be published yet. It still runs in PRISM.")
