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
    assert set(block) == {"dialect", "sql", "sql_params", "steps", "stages", "inputs", "rules", "params", "digest"}
    assert block["dialect"] == "spark"
    spec, _ = modelling.load_model(settings, DOMAIN, STEPS_MODEL, prefer_draft=False)
    assert block["steps"] == model_steps.used_steps(spec) and block["steps"][-1] == spec.build.output
    assert block["sql"].startswith("WITH latest_txn AS (") and "`signed_amount`" in block["sql"]
    assert block["inputs"] == [{"alias": "txn", "filter": None, "filter_params": []},
                               {"alias": "pan", "filter": None, "filter_params": []}]
    assert block["rules"] == [{"name": "open_not_more_than_all", "rule": "open_transactions <= transactions",
                               "rule_params": []}]
    assert block["params"] == {"business_date": "date", "open_status": "string"}
    assert block["sql_params"] and all(block["sql"][m["start"]:m["end"]] == f":{m['name']}"
                                       for m in block["sql_params"])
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
    assert [m["name"] for m in txn["filter_params"]] == ["min_amount", "business_date"]
    assert all(txn["filter"][m["start"]:m["end"]] == f":{m['name']}" for m in txn["filter_params"])
    assert {"name": "currency_upper", "rule": "NOT UPPER(`merchant_account`) IS NULL", "rule_params": []} in block["rules"]
    assert block["params"] == {"business_date": "date", "min_amount": "decimal", "open_status": "string"}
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
                                        "salesforce_bulk": "0.5.0", "salesforce_rest": "0.5.0", "rest_pull": "0.8.0",
                                        "json_split": "0.7.0"}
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


def test_pr_check_refuses_a_model_job_config_without_the_column_names_its_object_inputs_need(settings, tmp_path):
    """D181: a model published before the column names were added fails the check, with the fix; a model that reads
    no object passes without them."""
    link(settings, REPO)
    repo_dir = tmp_path / "repo"
    _write_repo(_bundle(settings, STEPS_MODEL), repo_dir)
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert events["column_settings"]["check"]["state"] == "passed"
    path = repo_dir / JOB.format(STEPS_MODEL)
    job = json.loads(path.read_text())
    assert any(i["kind"] == "object" for i in job["inputs"])
    job["settings"] = {"audit_columns": job["settings"]["audit_columns"]}
    path.write_text(json.dumps(job, indent=2) + "\n")
    proc, events = _run_checks(repo_dir, tmp_path)
    assert proc.returncode == 1 and events["column_settings"]["check"]["state"] == "failed"
    assert "Publish the model again" in events["column_settings"]["check"]["reason"]
    assert "`scd2.flags.current`" in events["column_settings"]["check"]["reason"]
    job["inputs"] = [{**i, "kind": "model"} for i in job["inputs"]]
    path.write_text(json.dumps(job, indent=2) + "\n")
    proc, events = _run_checks(repo_dir, tmp_path)
    assert events["column_settings"]["check"]["state"] == "not_applicable"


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
def test_compiled_sql_runs_in_spark_with_values_written_at_the_marked_places(settings, spark):  # A10
    """As LUMEN runs it, in a session with Iceberg's SQL extensions: each input as a view under its alias with its
    compiled filter, every marked `:name` replaced by a typed literal, the rules as conditions on the output. The
    same rows as PRISM's local build on the same inputs."""
    import datetime as dt

    link(settings, REPO)
    _republish(settings, STEPS_MODEL, lambda d: d["inputs"][0].update(filter="amount >= :min_amount")
               or d.update(params=d["params"] + [{"name": "min_amount", "type": "decimal", "default": 0}]))
    spec, _ = modelling.load_model(settings, DOMAIN, STEPS_MODEL, prefer_draft=False)
    block = _bundle(settings, STEPS_MODEL).job["compiled"]
    args = {"business_date": dt.date(2026, 12, 17), "run_id": "test", "is_month_end": False,
            "open_status": "open", "min_amount": 0}
    types = block["params"]
    for inp in block["inputs"]:
        ref = next(i.ref for i in spec.inputs if i.alias == inp["alias"])
        table = modelling.sample_input(settings, modelling.catalog.load_object(settings, DOMAIN, ref))
        df = spark.createDataFrame(table)  # Arrow straight in, as the engine does; pandas is not a dependency
        if inp["filter"]:
            df.createOrReplaceTempView("__in")
            where = model_steps.bind_spark(inp["filter"], inp["filter_params"], args, types)
            df = spark.sql(f"SELECT * FROM __in WHERE {where}")
        df.createOrReplaceTempView(inp["alias"])
    out = spark.sql(model_steps.bind_spark(block["sql"], block["sql_params"], args, types))
    local = modelling.preview(settings, DOMAIN, spec.model_dump(mode="json", by_alias=True, exclude_none=True))
    assert local["ok"], local.get("error")
    assert out.count() == local["row_count"] > 0
    out.createOrReplaceTempView("__out")
    for rule in block["rules"]:
        cond = model_steps.bind_spark(rule["rule"], rule["rule_params"], args, types)
        assert spark.sql(f"SELECT count(*) FROM __out WHERE NOT coalesce(({cond}), TRUE)").first()[0] == 0


@pytest.mark.spark
def test_spark_reads_each_literal_back_as_the_value_and_type(spark):  # A12
    values = {"s": "O'Brien \\ it's :x", "d": "2026-12-31", "n": "-12.345", "i": 42, "b": True, "e": None}
    types = {"s": "string", "d": "date", "n": "decimal", "i": "integer", "b": "boolean", "e": "string"}
    text = "SELECT :s AS s, :d AS d, :n AS n, :i AS i, :b AS b, :e AS e, ':s' AS q"
    row = spark.sql(model_steps.bind_spark(text, model_steps.spark_markers(text), values, types)).first()
    import datetime as dt
    from decimal import Decimal

    assert row["s"] == values["s"] and row["q"] == ":s"
    assert row["d"] == dt.date(2026, 12, 31) and Decimal(row["n"]) == Decimal("-12.345")
    assert row["i"] == 42 and row["b"] is True and row["e"] is None


def test_parameter_places_skip_quotes_names_and_comments():  # A11
    text = "SELECT ':x', `a:b`, 'it\\'s :y' -- :c\n, :p1 /* :z */ FROM t WHERE d = :business_date AND x::INT > :p2"
    places = model_steps.spark_markers(text)
    assert [m["name"] for m in places] == ["p1", "business_date", "p2"]
    assert all(text[m["start"]:m["end"]] == f":{m['name']}" for m in places)
    bound = model_steps.bind_spark(text, places, {"p1": "a'b", "business_date": "2026-12-17", "p2": 3},
                                   {"p1": "string", "business_date": "date", "p2": "integer"})
    assert bound.endswith("WHERE d = DATE '2026-12-17' AND x::INT > 3") and ", 'a\\'b' /* :z */" in bound
    with pytest.raises(model_steps.StepError, match="does not hold :p1"):
        model_steps.bind_spark(text, [{"name": "p1", "start": 0, "end": 3}], {"p1": 1}, {"p1": "integer"})
    with pytest.raises(model_steps.StepError, match="no value for parameter :p2"):
        model_steps.bind_spark(text, places, {"p1": 1, "business_date": "2026-12-17"},
                               {"p1": "integer", "business_date": "date"})
    assert model_steps.spark_literal("decimal", "10.50") == "10.50BD"
    assert model_steps.spark_literal("date", None) == "CAST(NULL AS DATE)"
