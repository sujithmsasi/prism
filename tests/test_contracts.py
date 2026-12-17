"""The shared contract package (D157): schemas, golden samples, and PRISM's output checked against both.

contracts/prism_contracts is what LUMEN pins. These tests keep PRISM honest about it: everything PRISM writes for a
domain repository must meet the schema of its contract, and the generated parts of the package (spec schemas,
index, golden samples) must be what PRISM's code writes today.
"""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest
import yaml
from jsonschema import Draft202012Validator

import prism_contracts
from prism.core import catalog, domain_publish, job_bundle, modelling, run_groups
from prism.core.run_group_spec import RunGroupSpec
from prism_contracts import compare
from test_domain_publish import _run_checks, _write_repo, link

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTRACTS = REPO_ROOT / "contracts"
DOMAIN = "finance_accounting"
SPEC_CONTRACT = {"model.yaml": "prism-model-spec/v1", "group.yaml": "prism-run-group-spec/v1"}


def _script():
    spec = importlib.util.spec_from_file_location("_prism_contracts_script", REPO_ROOT / "scripts" / "contracts.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


def _ok(doc, name=None):
    found = prism_contracts.problems(doc, name)
    assert not found, "\n".join(found)


# The package -------------------------------------------------------------------------------------------------------

def test_generated_parts_are_what_prism_writes_today():
    """Spec schemas, index.json and every golden sample: a change to PRISM's output shows up here first."""
    script = _script()
    diff = script.differences(script.build())
    assert not diff, "\n".join(diff + ["Run python scripts/contracts.py, check the diff, and bump the contracts "
                                       "version when a schema changed (contracts/CHANGELOG.md)."])


def test_every_schema_is_a_valid_draft_2020_12_schema():
    files = sorted((CONTRACTS / "prism_contracts" / "schemas").glob("*.schema.json"))
    assert len(files) == len(prism_contracts.names()) == 9
    for path in files:
        Draft202012Validator.check_schema(json.loads(path.read_text(encoding="utf-8")))


def test_index_names_every_schema_with_its_digest_owner_and_readers():
    import hashlib

    index = prism_contracts.index()
    on_disk = {f"schemas/{p.name}" for p in (CONTRACTS / "prism_contracts" / "schemas").glob("*.json")}
    assert {e["schema"] for e in index["contracts"].values()} == on_disk
    for name, entry in index["contracts"].items():
        text = (CONTRACTS / "prism_contracts" / entry["schema"]).read_bytes()
        assert entry["sha256"] == hashlib.sha256(text).hexdigest(), name
        assert entry["owner"] in ("prism", "lumen", "iris") and entry["readers"]
        assert prism_contracts.schema(name)["title"].startswith(name)


def test_version_is_in_the_package_metadata_and_the_change_log():
    import tomllib

    meta = tomllib.loads((CONTRACTS / "pyproject.toml").read_text(encoding="utf-8"))["project"]
    assert re.fullmatch(r"\d+\.\d+\.\d+", meta["version"])
    assert prism_contracts.version() == meta["version"]
    log = (CONTRACTS / "CHANGELOG.md").read_text(encoding="utf-8")
    assert f"## {meta['version']}" in log, "add a change log entry for this version"


def test_contract_names_match_the_constants_prism_writes():
    names = set(prism_contracts.names())
    assert {job_bundle.JOB_CONTRACT, job_bundle.GROUP_CONTRACT, job_bundle.MODEL_CONTRACT,
            job_bundle.MODEL_SPEC_CONTRACT, job_bundle.LOCK_CONTRACT} <= names
    check = (REPO_ROOT / "prism" / "core" / "domain_repo_files" / "prism_check.py").read_text(encoding="utf-8")
    for name in re.findall(r'"((?:prism|iris)-[a-z-]+/v\d+)"', check):
        assert name in names, name


def test_package_is_company_free_and_installable_on_its_own():
    meta = (CONTRACTS / "pyproject.toml").read_text(encoding="utf-8")
    assert 'name = "prism-contracts"' in meta and "jsonschema" in meta
    text = "\n".join(p.read_text(encoding="utf-8", errors="ignore") for p in CONTRACTS.rglob("*") if p.is_file())
    assert not re.search(r"\b\d{12}\b", text), "an AWS account id-like number in the contract package"
    assert "example-org/" in text  # repository names in samples are placeholders


# The golden samples ------------------------------------------------------------------------------------------------

def _sample_docs():
    for case in prism_contracts.cases():
        folder = prism_contracts.fixture_dir(case)
        for path in sorted(folder.rglob("*")):
            if path.suffix in (".json", ".lock"):
                yield case, path, json.loads(path.read_text(encoding="utf-8")), None
            elif path.suffix == ".yaml":
                yield case, path, yaml.safe_load(path.read_text(encoding="utf-8")), SPEC_CONTRACT.get(
                    path.name, "prism-spec/v1")
            elif path.suffix == ".jsonl" and path.parent == folder:
                for line in path.read_text(encoding="utf-8").splitlines():
                    yield case, path, json.loads(line), None


def test_every_sample_file_meets_its_contract():
    seen = set()
    for case, path, doc, name in _sample_docs():
        _ok(doc, name)
        seen.add(name or prism_contracts.contract_of(doc))
    assert seen == set(prism_contracts.names()), "every contract has at least one sample"


def test_every_case_names_files_that_exist_and_says_what_to_expect():
    cases = prism_contracts.cases()
    assert {c["kind"] for c in cases} == {"run", "shape"}
    for case in cases:
        folder = prism_contracts.fixture_dir(case)
        assert case["contract"] in prism_contracts.names()
        named = list((case.get("files") or {}).values())
        for step in case.get("steps", []):
            named += [step["job"], step["spec"], *[f["file"] for f in step.get("land", [])],
                      *[i["rows"] for i in step.get("inputs", [])]]
            expect = step["expect"]
            named.append(expect.get("current_rows") or expect["rows"])
            rows = compare.read_jsonl(folder / (expect.get("current_rows") or expect["rows"]))
            assert len(rows) == expect.get("current_count", expect.get("count"))
            assert all(set(r) == set(expect["columns"]) for r in rows)
        for rel in named:
            assert (folder / rel).is_file(), f"{case['name']}: {rel}"


def test_two_file_sample_matches_the_demo_acceptance():
    case = next(c for c in prism_contracts.cases() if c["name"] == "object_file_two_files")
    steps = case["steps"]
    assert [s["expect"]["status"] for s in steps] == ["succeeded", "stopped_schema_change", "succeeded"]
    assert [s["expect"]["current_count"] for s in steps] == [20, 20, 40]
    after = compare.read_jsonl(prism_contracts.fixture_dir(case) / steps[2]["expect"]["current_rows"])
    assert sum(1 for r in after if r["bank_country"]) == 20
    job_v2 = json.loads((prism_contracts.fixture_dir(case) / "job_v2.json").read_text(encoding="utf-8"))
    assert job_v2["spec"]["version"] == 2 and job_v2["lumen"]["version"] == "0.3.0"


def test_model_samples_carry_the_compiled_block_with_a_true_digest():
    for name in ("model_mapping", "model_steps_stages"):
        job = json.loads((prism_contracts.fixture_dir(name) / "job.json").read_text(encoding="utf-8"))
        assert job["compiled"]["digest"] == job_bundle.compiled_digest(job["compiled"])
    stages = json.loads((prism_contracts.fixture_dir("model_steps_stages") / "job.json").read_text(encoding="utf-8"))
    places = stages["compiled"]["sql_params"]
    assert {p["name"] for p in places} >= {"business_date", "open_status"}
    sql = stages["compiled"]["sql"]
    assert all(sql[p["start"]:p["end"]] == f":{p['name']}" for p in places)


# PRISM's output, beyond the samples ---------------------------------------------------------------------------------

def test_every_seeded_object_on_every_engine_renders_a_valid_job_config(settings):
    link(settings, {"repo": "example-org/finance-accounting-aws", "lumen_version": "0.5.0",
                    "glue_connections": {"aps": "aps-postgres"}})
    repo_of = catalog.load_domain(settings, DOMAIN).repository_for
    rendered = 0
    for spec in catalog.live_specs(settings, DOMAIN):
        for adapter in (None, *job_bundle.ADAPTERS):
            for start in ("orchestrator", "file_arrival"):
                try:
                    bundle = job_bundle.render(settings, spec, repo_of(spec.source.system), adapter=adapter,
                                               start=start)
                except job_bundle.BundleError:
                    continue
                _ok(json.loads(next(f.content for f in bundle.files if f.kind == "job")))
                _ok(yaml.safe_load(next(f.content for f in bundle.files if f.kind == "spec")), "prism-spec/v1")
                _ok(json.loads(next(f.content for f in bundle.files if f.kind == "lock")))
                rendered += 1
    assert rendered > 40


def test_every_seeded_model_on_both_runners_renders_a_valid_job_config(settings):
    link(settings, {"repo": "example-org/finance-accounting-aws", "lumen_version": "0.3.0"})
    models = [m["model"] for m in modelling.list_models(settings, DOMAIN)]
    assert len(models) >= 3
    for model in models:
        for adapter in job_bundle.MODEL_ADAPTERS:
            bundle = domain_publish._model_bundle(settings, DOMAIN, model, adapter)[2]
            _ok(json.loads(next(f.content for f in bundle.files if f.kind == "model_job")))
            _ok(yaml.safe_load(next(f.content for f in bundle.files if f.kind == "model_spec")), "prism-model-spec/v1")


def test_a_saved_run_group_renders_a_valid_job_config(settings):
    link(settings, {"repo": "example-org/finance-accounting-aws", "lumen_version": "0.3.0"})
    for policy in ("continue", "stop_dependents", "stop_all"):
        group = RunGroupSpec.model_validate({"name": "daily", "domain": DOMAIN, "trigger": "on_inputs",
                                             "wait_limit_minutes": 30, "failure_policy": policy,
                                             "members": ["paninfo", {"object": "onetimetransaction",
                                                                     "after": ["paninfo"]}]})
        members = [catalog.load_object(settings, DOMAIN, m.object) for m in group.members]
        text = run_groups.dump_group(group)
        bundle = job_bundle.render_group(settings, group, text, members,
                                         catalog.load_domain(settings, DOMAIN).repository_for("aps"))
        _ok(json.loads(next(f.content for f in bundle.files if f.kind == "group_job")))
        _ok(yaml.safe_load(text), "prism-run-group-spec/v1")


def test_pull_request_check_evidence_meets_iris_evidence_including_failures(settings, tmp_path):
    link(settings, {"repo": "example-org/finance-accounting-aws", "lumen_version": "0.3.0"})
    spec = catalog.load_object(settings, DOMAIN, "adyen_settlement_detail")
    bundle = job_bundle.render(settings, spec, catalog.load_domain(settings, DOMAIN).repository_for("adyen"))
    repo_dir = tmp_path / "repo"
    _write_repo(bundle, repo_dir)
    (repo_dir / "prism/specs/adyen/adyen_settlement_detail.yaml").write_text("edited\n", encoding="utf-8")
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1 and events["spec_digest"]["check"]["state"] == "failed"
    for event in events.values():
        _ok(event)


def test_a_broken_job_config_is_named_precisely():
    job = json.loads((prism_contracts.fixture_dir("object_jdbc") / "job.json").read_text(encoding="utf-8"))
    job["spec"].pop("digest")
    job["surprise"] = 1
    job.pop("connection")
    found = prism_contracts.problems(job)
    assert any("spec: 'digest' is a required property" in p for p in found)
    assert any("surprise" in p for p in found)
    assert any("connection" in p for p in found)  # a jdbc job must say how to reach its database
    with pytest.raises(prism_contracts.ContractError):
        prism_contracts.validate(job)
    assert prism_contracts.problems({"no": "contract"}) == ["the document names no contract; pass the contract name"]


# Comparing rows ---------------------------------------------------------------------------------------------------

def test_canonical_values_are_the_same_whatever_engine_wrote_them():
    c = compare.canonical
    assert c(Decimal("10.500000")) == c(Decimal("10.50")) == c(10.5) == "10.5"
    assert c(5) == c(Decimal("5.00")) == "5" and c(Decimal("-0.00")) == "0" and c(Decimal("1E+3")) == "1000"
    assert c(True) is True and c(None) is None
    aware = datetime(2026, 11, 20, 11, 30, tzinfo=timezone(timedelta(hours=5, minutes=30)))
    assert c(aware) == c(datetime(2026, 11, 20, 6, 0)) == "2026-11-20T06:00:00Z"
    assert c(datetime(2026, 1, 1, 0, 0, 0, 120)) == "2026-01-01T00:00:00.000120Z"
    assert c(date(2026, 12, 1)) == "2026-12-01" and c([Decimal("1.0"), None]) == ["1", None]


def test_differences_name_the_row_and_column():
    expected = [{"id": "1", "amount": "10.5"}, {"id": "2", "amount": "3"}]
    same = [{"id": 2, "amount": Decimal("3.00")}, {"id": 1, "amount": Decimal("10.50")}]
    assert compare.differences(same, expected, columns=["id", "amount"], sort_by=["id"]) == []
    wrong = [{"id": 1, "amount": Decimal("10.51")}]
    found = compare.differences(wrong, expected, columns=["id", "amount"], sort_by=["id"])
    assert found[0] == "expected 2 rows, found 1"
    assert "column amount expected '10.5', found '10.51'" in found[1]
    lists = compare.differences([{"k": "a", "l": ["y", "x"]}], [{"k": "a", "l": ["x", "y"]}], columns=["k", "l"],
                                sort_by=["k"], unordered_lists=["l"])
    assert lists == []
