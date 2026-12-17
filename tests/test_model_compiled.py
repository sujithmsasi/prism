"""PRISM ships each model's Spark SQL to LUMEN (D155): a `compiled` block in prism-model/v1 with the model as one
Spark SQL query, each input filter and active business rule as Spark SQL, the step names and a digest; each
declared parameter as a `--param_<name>` Glue argument; and the LUMEN release numbers in LUMEN's release order."""

from __future__ import annotations

import hashlib
import json

import pytest
import yaml

from prism.core import domain_publish, job_bundle, model_steps, modelling
from test_domain_publish import REPO, _run_checks, _write_repo, link

DOMAIN = "finance_accounting"
STEPS_MODEL = "merchant_activity"  # six typed steps, one declared parameter, one active business rule
SQL_MODEL = "card_transaction"     # build.mode sql, business rules still to confirm
JOB = "prism/generated/jobs/_models/{}.json"


def _bundle(settings, model, adapter=None):
    return domain_publish._model_bundle(settings, DOMAIN, model, adapter)[2]


def _republish(settings, model, change):
    spec, _ = modelling.load_model(settings, DOMAIN, model)
    data = spec.model_dump(mode="json", by_alias=True, exclude_none=True)
    change(data)
    modelling.save_model(settings, DOMAIN, data)
    modelling.publish_model(settings, DOMAIN, model)
    return data


def test_compiled_block_for_a_steps_model(settings):  # A1
    link(settings, REPO)
    job = _bundle(settings, STEPS_MODEL).job
    block = job["compiled"]
    assert set(block) == {"dialect", "sql", "steps", "inputs", "rules", "digest"}
    assert block["dialect"] == "spark"
    spec, _ = modelling.load_model(settings, DOMAIN, STEPS_MODEL, prefer_draft=False)
    assert block["steps"] == model_steps.used_steps(spec) and block["steps"][-1] == spec.build.output
    assert block["sql"].startswith("WITH latest_txn AS (") and "`signed_amount`" in block["sql"]
    assert block["inputs"] == [{"alias": "txn", "filter": None}, {"alias": "pan", "filter": None}]
    assert block["rules"] == [{"name": "open_not_more_than_all", "rule": "open_transactions <= transactions"}]
    assert job["spec"]["contract"] == "prism-model-spec/v1"


def test_compiled_sql_is_the_sql_verify_runs_on_spark(settings):  # A2: one compiler
    link(settings, REPO)
    for model in (STEPS_MODEL, SQL_MODEL):
        spec, _ = modelling.load_model(settings, DOMAIN, model, prefer_draft=False)
        want = modelling.spark_sql(model_steps.to_duckdb_params(modelling.planned_sql(settings, spec)))
        assert _bundle(settings, model).job["compiled"]["sql"] == want


def test_only_active_rules_and_no_steps_for_a_sql_model(settings):
    link(settings, REPO)
    block = _bundle(settings, SQL_MODEL).job["compiled"]
    spec, _ = modelling.load_model(settings, DOMAIN, SQL_MODEL, prefer_draft=False)
    assert spec.tests.business and all(r.status != "active" for r in spec.tests.business)
    assert block["steps"] == [] and block["rules"] == []
    assert block["sql"].lstrip().upper().startswith("SELECT")


def test_digest_is_sha256_of_the_canonical_json(settings):  # A3
    link(settings, REPO)
    block = _bundle(settings, STEPS_MODEL).job["compiled"]
    body = {k: v for k, v in block.items() if k != "digest"}
    text = json.dumps(body, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    assert block["digest"] == "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()
    assert job_bundle.compiled_digest(block) == block["digest"]
    assert job_bundle.compiled_digest({**block, "sql": block["sql"] + " "}) != block["digest"]


def test_filters_rules_and_parameters_become_spark_sql(settings):  # A4
    link(settings, REPO)

    def change(data):
        data["params"] = [{"name": "open_status", "type": "string", "default": "open"},
                          {"name": "min_amount", "type": "decimal", "default": 10},
                          {"name": "include_tests", "type": "boolean", "default": False},
                          {"name": "region", "type": "string"}]
        data["inputs"][0]["filter"] = "amount >= :min_amount AND created_at::date <= :business_date"
        data["tests"]["business"].append({"name": "currency_upper", "rule": "upper(\"merchant_account\") IS NOT NULL",
                                          "status": "active"})

    _republish(settings, STEPS_MODEL, change)
    bundle = _bundle(settings, STEPS_MODEL)
    block = bundle.job["compiled"]
    txn = block["inputs"][0]
    assert txn["alias"] == "txn"
    assert ":min_amount" in txn["filter"] and ":business_date" in txn["filter"] and "$" not in txn["filter"]
    assert "CAST(created_at AS DATE)" in txn["filter"]
    assert {"name": "currency_upper", "rule": "NOT UPPER(`merchant_account`) IS NULL"} in block["rules"]
    infra = next(f.content for f in bundle.files if f.kind == "infra")
    args = yaml.safe_load(infra)["Resources"]["Job"]["Properties"]["DefaultArguments"]
    assert args["--param_open_status"] == "open"
    assert args["--param_min_amount"] == "10"
    assert args["--param_include_tests"] == "false"
    assert "--param_region" not in args and "--param_business_date" not in args  # no default; built-ins are LUMEN's
    assert any("--param_region" in w and "scheduler must pass" in w for w in bundle.warnings)


def test_athena_steps_stay_out_of_the_spark_sql(settings):  # A5
    link(settings, REPO)
    data = _republish(settings, STEPS_MODEL, lambda d: d["build"]["steps"][0].update(compute="athena"))
    first = data["build"]["steps"][0]["name"]
    block = _bundle(settings, STEPS_MODEL).job["compiled"]
    assert first not in block["steps"]
    assert f"{first} AS (" not in block["sql"] and f"FROM {first}" in block["sql"]  # read as its scratch table


def test_a_model_that_does_not_compile_is_refused_with_a_plain_message(settings, monkeypatch):  # A6
    """Publish already refuses a model that does not build; SQL DuckDB runs but sqlglot cannot convert is refused at
    the domain repository step, before any file is written."""
    link(settings, REPO)

    def no_spark(sql):
        raise modelling.ModelError("SQL cannot be converted to Spark SQL: unsupported syntax")

    monkeypatch.setattr(modelling, "spark_sql", no_spark)
    with pytest.raises(domain_publish.PublishError, match="could not be turned into Spark SQL") as err:
        _bundle(settings, SQL_MODEL)
    assert "unsupported syntax" in str(err.value) and "run Verify" in str(err.value)


def test_model_runner_release_is_lumen_0_3_0_and_config_overrides_it(settings):  # A7
    link(settings, {**REPO, "lumen_version": "0.2.3"})
    warnings = _bundle(settings, SQL_MODEL).warnings
    assert any("LUMEN 0.3.0 is the first release that runs models" in w and "0.2.3" in w for w in warnings)
    link(settings, {**REPO, "lumen_version": "0.3.0"})
    assert not any("runs models" in w for w in _bundle(settings, SQL_MODEL).warnings)
    (settings.root / "config.yaml").write_text("runtime:\n  model_runner_since: 0.3.2\n")
    assert job_bundle.model_runner_since(settings) == "0.3.2"
    assert any("LUMEN 0.3.2 is the first release" in w for w in _bundle(settings, SQL_MODEL).warnings)


def test_release_numbers_follow_lumens_release_order(settings):  # A8
    assert job_bundle.ADAPTER_SINCE == {"lambda_glue_split": "0.2.1", "appflow": "0.5.0",
                                        "salesforce_bulk": "0.5.0", "salesforce_rest": "0.5.0"}
    from prism.core.repo_link import GLUE_LUMEN_SINCE, JDBC_SINCE, DomainRepo

    assert JDBC_SINCE == (0, 4, 0) and GLUE_LUMEN_SINCE == {"6.0": (0, 2, 0), "6.1": (0, 2, 3)}
    on_61 = DomainRepo(repo="a/b", lumen_version="0.2.2", glue_version="6.1")
    note = job_bundle.glue_notes(on_61, "glue_spark")
    assert len(note) == 1 and "LUMEN 0.2.3 is the first release tested on Glue 6.1" in note[0]
    assert job_bundle.glue_notes(on_61.model_copy(update={"glue_version": "6.0"}), "glue_spark") == []
    assert job_bundle.glue_notes(on_61.model_copy(update={"lumen_version": "0.2.3"}), "glue_spark") == []


def test_check_script_checks_the_compiled_digest(settings, tmp_path):  # A9
    link(settings, REPO)
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings, STEPS_MODEL), repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert events["compiled_sql"]["check"]["state"] == "passed"
    path = repo_dir / JOB.format(STEPS_MODEL)
    job = json.loads(path.read_text())
    job["compiled"]["sql"] = job["compiled"]["sql"].replace("SUM(", "MAX(", 1)
    path.write_text(json.dumps(job, indent=2) + "\n")
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1 and events["compiled_sql"]["check"]["state"] == "failed"
    assert "changed after PRISM wrote it" in events["compiled_sql"]["check"]["reason"]
    del job["compiled"]
    path.write_text(json.dumps(job, indent=2) + "\n")
    proc, events = _run_checks(repo_dir, tmp_path)
    assert events["compiled_sql"]["check"]["state"] == "failed"
    assert "Publish the model again" in events["compiled_sql"]["check"]["reason"]


# Spark: the compiled SQL runs as LUMEN will run it ----------------------------------------------------------------

@pytest.fixture(scope="module")
def spark():
    """PRISM's own Spark session (shared with the engine tests; never stopped here). The test uses plain temporary
    views only, as LUMEN binds a model's inputs."""
    from prism.engine.spark_iceberg import spark_status

    status = spark_status()
    if not status["available"]:
        pytest.skip(f"Spark engine not available: {status['reason']}")
    try:
        from prism.core.config import load_settings
        from prism.engine.spark_iceberg import get_session

        return get_session(load_settings())
    except Exception as exc:  # noqa: BLE001 - no Iceberg runtime jar reachable, for example
        pytest.skip(f"Spark session could not start: {exc}")


@pytest.mark.spark
@pytest.mark.xfail(strict=True, reason="Spark 4.1 with Iceberg's SQL extensions leaves :name parameters unbound "
                   "(UNBOUND_SQL_PARAMETER); how parameters are bound is open in D155")
def test_compiled_sql_runs_in_plain_spark_with_named_arguments(settings, spark):  # A10
    """Each input as a view under its alias with its compiled filter, the SQL with spark.sql(text, args=...), the
    rules as conditions on the output: the same rows as PRISM's local build on the same inputs."""
    import datetime as dt

    link(settings, REPO)
    _republish(settings, STEPS_MODEL, lambda d: d["inputs"][0].update(filter="amount >= :min_amount")
               or d.update(params=d["params"] + [{"name": "min_amount", "type": "decimal", "default": 0}]))
    spec, _ = modelling.load_model(settings, DOMAIN, STEPS_MODEL, prefer_draft=False)
    block = _bundle(settings, STEPS_MODEL).job["compiled"]
    args = {"business_date": dt.date(2026, 12, 17), "run_id": "test", "is_month_end": False,
            "open_status": "open", "min_amount": 0}
    for inp in block["inputs"]:
        ref = next(i.ref for i in spec.inputs if i.alias == inp["alias"])
        table = modelling.sample_input(settings, modelling.catalog.load_object(settings, DOMAIN, ref))
        df = spark.createDataFrame(table.to_pandas())
        if inp["filter"]:
            df.createOrReplaceTempView("__in")
            used = {k: v for k, v in args.items() if f":{k}" in inp["filter"]}
            # A view keeps the plan, not the bound arguments: resolve the filtered rows before registering them
            # (PRISM's engine does the same, D128).
            df = spark.sql(f"SELECT * FROM __in WHERE {inp['filter']}", args=used).localCheckpoint()
        df.createOrReplaceTempView(inp["alias"])
    used = {k: v for k, v in args.items() if f":{k}" in block["sql"]}
    out = spark.sql(block["sql"], args=used)
    local = modelling.preview(settings, DOMAIN, spec.model_dump(mode="json", by_alias=True, exclude_none=True))
    assert local["ok"], local.get("error")
    assert out.count() == local["row_count"] > 0
    out.createOrReplaceTempView("__out")
    for rule in block["rules"]:
        assert spark.sql(f"SELECT count(*) FROM __out WHERE NOT coalesce(({rule['rule']}), TRUE)").first()[0] == 0
