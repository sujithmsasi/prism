"""Model specs, the DuckDB model engine, the rule-based suggestion and the modelling agent (D50 to D52)."""

import contextlib
import json
from types import SimpleNamespace

import duckdb
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import catalog, grounding, llm, model_agent, modelling
from prism.core.model_spec import ModelSpec, compile_mapping
from prism.core.sample_data import sample_rows

D = "finance_accounting"


def mapping_spec(**over):
    spec = {
        "domain": D, "model": "m1", "layer": "base",
        "inputs": [{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "paninfo", "alias": "pan"}],
        "build": {"mode": "mapping", "mapping": {
            "primary": "txn",
            "joins": [{"input": "pan", "how": "left", "on": [{"left": "txn.pan_id", "right": "pan_id"}]}],
            "filters": [],
            "columns": [{"name": "transaction_id", "expr": "txn.transaction_id"},
                        {"name": "currency_code", "expr": "txn.currency_code"},
                        {"name": "pan_token", "expr": "pan.pan_token"}]}},
        "key": ["transaction_id", "currency_code"],
    }
    spec.update(over)
    return spec


# Spec ------------------------------------------------------------------------------------------

def test_mapping_compiles_to_one_select():
    spec = ModelSpec.model_validate(mapping_spec())
    sql = compile_mapping(spec.build.mapping)
    assert sql.startswith("SELECT\n  txn.transaction_id AS transaction_id")
    assert "LEFT JOIN pan ON txn.pan_id = pan.pan_id" in sql


@pytest.mark.parametrize("change, message", [
    ({"key": ["nope"]}, "not target columns"),
    ({"inputs": [{"ref": "paninfo", "alias": "a"}, {"ref": "onetimetransaction", "alias": "a"}]}, "aliases must be unique"),
    ({"build": {"mode": "sql"}}, "build.sql is required"),
    ({"build": {"mode": "mapping", "mapping": {"primary": "zzz", "columns": [{"name": "a", "expr": "1"}]}}},
     "not an input alias"),
    ({"layer": "gold"}, "layer"),
])
def test_invalid_model_specs(change, message):
    with pytest.raises(ValidationError, match=message):
        ModelSpec.model_validate(mapping_spec(**change))


def test_repo_model_specs_validate_and_are_not_objects(settings):
    names = modelling.model_names(settings, D)
    assert {"settlement_entry", "card_transaction"} <= set(names)
    assert "settlement_entry" not in catalog.baseline_paths(settings, D)


# Synthetic inputs ------------------------------------------------------------------------------

def test_sample_rows_are_seeded_with_unique_keys(settings):
    spec = catalog.load_object(settings, D, "adyen_settlement_detail")
    rows = sample_rows(spec)
    assert rows == sample_rows(spec)
    keys = {tuple(r[k] for k in spec.key) for r in rows}
    assert len(keys) == len(rows)
    pans = sample_rows(catalog.load_object(settings, D, "paninfo"))
    assert len({r["pan_id"] for r in pans}) == len(pans)


def test_sample_value_handles_double_underscore_names():
    """Qlik CDC header columns such as header__change_seq have empty name parts."""
    import random

    from prism.core.sample_data import _value

    value = _value("header__change_seq", "string", 3, random.Random(1), 0, None)
    assert value == "HC0003"

# Preview and run -------------------------------------------------------------------------------

def test_preview_on_synthetic_inputs_has_rows_and_tests(settings):
    result = modelling.preview(settings, D, mapping_spec())
    assert result["ok"], result
    assert result["row_count"] == 20 and len(result["rows"]) == 20
    assert {i["source"] for i in result["inputs"]} == {"synthetic"}
    assert [t["status"] for t in result["tests"]] == ["passed", "passed", "passed"]


def test_preview_reports_errors_instead_of_raising(settings):
    bad = mapping_spec(build={"mode": "sql", "sql": "SELECT nope FROM txn"})
    assert "SQL failed" in modelling.preview(settings, D, bad)["error"]
    invalid = modelling.preview(settings, D, mapping_spec(key=[]))
    assert not invalid["ok"] and invalid["errors"][0]["path"] == "key"


@pytest.mark.parametrize("sql, message", [
    ("SELECT 1 AS transaction_id; DROP TABLE txn", "exactly one statement"),
    ("CREATE TABLE x AS SELECT 1", "must be a SELECT"),
    ("SELECT * FROM read_csv('/etc/hosts')", "disabled"),
])
def test_sql_is_one_select_without_file_access(settings, sql, message):
    result = modelling.preview(settings, D, mapping_spec(build={"mode": "sql", "sql": sql}, key=["transaction_id"]))
    assert message in result["error"]


def test_join_warnings_fan_out(settings):
    cur = mapping_spec(inputs=[{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "onetimetransaction", "alias": "pan"}],
                       key=["transaction_id"])
    cur["build"]["mapping"]["columns"][2] = {"name": "pan_token", "expr": "pan.merchant_account"}
    result = modelling.preview(settings, D, cur)
    assert any(w["kind"] == "fan_out" for w in result["warnings"])
    assert next(t for t in result["tests"] if t["name"] == "key_unique")["status"] == "failed"


def test_business_rules_run_as_sql_with_samples(settings):
    spec = mapping_spec(tests={"business": [
        {"name": "has_name", "rule": "pan_token IS NOT NULL", "status": "active"},
        {"name": "impossible", "rule": "transaction_id < 0", "status": "to_confirm"},
        {"name": "broken", "rule": "no_such_column = 1"}]})
    tests = {t["name"]: t for t in modelling.preview(settings, D, spec)["tests"]}
    assert tests["has_name"]["status"] == "passed"
    assert tests["impossible"]["status"] == "warned" and len(tests["impossible"]["samples"]) == 5
    assert tests["broken"]["status"] == "error"


def test_datalake_input_is_latest_row_per_key(settings):
    adyen = catalog.load_object(settings, D, "adyen_settlement_detail")
    catalog.run_object(settings, adyen, sample="clean")
    catalog.run_object(settings, adyen, sample="resent", force=True)
    spec, _ = modelling.load_model(settings, D, "settlement_entry")
    result = modelling.preview(settings, D, spec.model_dump(mode="json"))
    sd = next(i for i in result["inputs"] if i["alias"] == "sd")
    assert sd["source"] == "datalake" and sd["rows"] == 40
    assert result["row_count"] == 40
    # the mapping's join to the synthetic APS transactions finds no references; that is reported
    assert all(w["kind"] == "unmatched" for w in result["warnings"])


def test_save_publish_run_and_rerun_keeps_created_ts(settings):
    detail = modelling.save_model(settings, D, mapping_spec())
    assert detail["status"] == "draft"
    assert modelling.publish_model(settings, D, "m1")["status"] == "published"
    first = modelling.run_model(settings, D, "m1")
    assert first["status"] == "passed" and first["rows_out"] == 20
    data = modelling.model_data(settings, D, "m1")
    assert data["total"] == 20 and {"key_hash", "created_ts", "updated_ts"} <= set(data["columns"])
    second = modelling.run_model(settings, D, "m1")
    assert "0 new keys, 20 kept" in second["message"]
    assert modelling.model_data(settings, D, "m1")["rows"][0]["created_ts"] == data["rows"][0]["created_ts"]
    assert [r["run_id"] for r in modelling.model_detail(settings, D, "m1")["runs"]] == [second["run_id"], first["run_id"]]


def test_failing_active_rule_stops_the_write(settings):
    modelling.save_model(settings, D, mapping_spec(tests={"business": [
        {"name": "never", "rule": "transaction_id < 0", "status": "active"}]}))
    run = modelling.run_model(settings, D, "m1")
    assert run["status"] == "failed" and "never" in run["message"]
    assert modelling.model_data(settings, D, "m1")["total"] == 0


def test_model_can_read_another_model(settings):
    spec = {"domain": D, "model": "m2", "layer": "master",
            "inputs": [{"ref": "card_transaction", "alias": "ct", "kind": "model"}],
            "build": {"mode": "sql", "sql": "SELECT card_scheme, count(*) AS txns FROM ct GROUP BY card_scheme"},
            "key": ["card_scheme"]}
    result = modelling.preview(settings, D, spec)
    assert result["ok"], result
    # card_transaction is built here from objects nothing has loaded yet, so it carries their names (D164)
    assert result["inputs"][0]["source"] == "computed from sample rows of onetimetransaction, paninfo"
    assert modelling.sample_inputs(result["inputs"]) == ["onetimetransaction", "paninfo"]


# Suggestion ------------------------------------------------------------------------------------

def test_suggest_joins_on_keys_and_stems(settings):
    out = modelling.suggest(settings, D, "s", "base", [{"ref": "onetimetransaction"}, {"ref": "paninfo"}])
    pairs = [j["on"][0] for j in out["spec"]["build"]["mapping"]["joins"]]
    primary = out["spec"]["build"]["mapping"]["primary"]
    assert pairs == [{"left": f"{primary}.pan_id", "right": "pan_id"}]
    assert out["spec"]["key"] == ["transaction_id"]
    assert modelling.preview(settings, D, out["spec"])["ok"]


# Agent -----------------------------------------------------------------------------------------

def test_skills_are_listed_from_markdown():
    names = {s["name"] for s in model_agent.list_skills()}  # the whole list and its order: tests/test_model_skills.py
    assert names >= {"conform_and_join", "latest_record", "master_golden_record", "reconcile", "star_schema"}
    assert "LEFT JOIN" in model_agent.get_skill("conform_and_join")["instructions"]


def _reply(sql, key):
    return json.dumps({"requirements": ["One row per journal line."], "sql": sql, "key": key,
                       "description": "Lines with accounts.", "rationale": ["Lines drive the grain."],
                       "business_rules": [{"name": "has_account", "rule": "account_name IS NOT NULL"}]})


def test_agent_draft_retries_with_the_engine_error(settings, monkeypatch):
    calls = []
    replies = [_reply("SELECT nope FROM txn", ["transaction_id"]),
               _reply("SELECT txn.transaction_id, pan.pan_token AS account_name FROM txn "
                      "LEFT JOIN pan ON pan.pan_id = txn.pan_id", ["transaction_id"])]

    def complete(_llm, system, messages, max_tokens=0):
        calls.append(llm.text_of(messages[-1]["content"]))
        return replies.pop(0)

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", complete)
    out = model_agent.draft_model(settings, llm.LLMSettings(), D, "lines", "base",
                                  [{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "paninfo", "alias": "pan"}],
                                  "conform_and_join", "transactions with card tokens")
    assert out["drafter"] == "ai" and out["tries"] == 2
    assert "does not run" in calls[1] and "nope" in calls[1]
    assert "The SQL names columns that no table here has: nope" in calls[1]  # grounding names it (D145)
    assert out["spec"]["agent"]["requirements"] == ["One row per journal line."]
    assert out["spec"]["tests"]["business"][0]["status"] == "to_confirm"
    assert out["preview"]["ok"]
    assert '"alias":"txn"' in calls[0] and "onetimetransaction" in calls[0]  # compact JSON (D145)


def test_agent_falls_back_to_the_suggestion_without_a_connection(settings, monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})
    out = model_agent.draft_model(settings, llm.LLMSettings(), D, "x", "base",
                                  [{"ref": "onetimetransaction"}, {"ref": "paninfo"}], "conform_and_join", "")
    assert out["drafter"] == "rules" and "No API key." in out["notice"]
    assert out["spec"]["build"]["mode"] == "mapping" and out["preview"]["ok"]


# API -------------------------------------------------------------------------------------------

def test_model_api_round_trip(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    base = f"/api/domains/{D}/models"
    assert {m["model"] for m in client.get(base).json()} >= {"settlement_entry", "card_transaction"}
    picks = client.get(f"/api/domains/{D}/model-inputs").json()
    assert any(o["ref"] == "paninfo" and o["data"] == "synthetic" for o in picks["objects"])
    assert len(client.get("/api/model-skills").json()) == 16
    sugg = client.post(f"{base}/suggest", json={"model": "m1", "inputs": [{"ref": "onetimetransaction"}]}).json()
    assert client.post(f"{base}/preview", json={"spec": sugg["spec"]}).json()["ok"]
    assert client.put(f"{base}/m1", json={"spec": sugg["spec"]}).json()["status"] == "draft"
    assert client.put(f"{base}/m1", json={"spec": {**sugg["spec"], "key": []}}).status_code == 422
    assert client.post(f"{base}/m1/publish").json()["status"] == "published"
    assert client.post(f"{base}/m1/run").json()["status"] == "passed"
    assert client.get(f"{base}/m1/data").json()["total"] == 20
    assert client.get(f"{base}/nope").status_code == 404
    assert client.post(f"{base}/m1/publish").status_code == 409


def test_run_writes_utc_when_duckdb_uses_a_local_time_zone(settings, monkeypatch):
    """On a laptop DuckDB starts in the local zone and returns timestamps in it; Iceberg only takes UTC."""
    import duckdb

    real = duckdb.connect

    def local_zone(*args, **kwargs):
        con = real(*args, **kwargs)
        con.execute("SET TimeZone = 'America/Chicago'")
        return con

    monkeypatch.setattr(duckdb, "connect", local_zone)
    spec = {"domain": D, "model": "ts_model", "layer": "base",
            "inputs": [{"ref": "onetimetransaction", "alias": "txn"}],
            "build": {"mode": "sql", "sql": "SELECT transaction_id, updated_at, "
                                            "updated_at + INTERVAL 1 DAY AS next_day FROM txn"},
            "key": ["transaction_id"]}
    preview = modelling.preview(settings, D, spec)
    types = {c["name"]: c["type"] for c in preview["columns"]}
    assert types["updated_at"] == types["next_day"] == "timestamp[us, tz=UTC]"
    modelling.save_model(settings, D, spec)
    run = modelling.run_model(settings, D, "ts_model")
    assert run["status"] == "passed", run
    assert modelling.model_data(settings, D, "ts_model")["total"] == 20


# Target columns and readable SQL (D54) -----------------------------------------------------------

def test_saved_and_published_models_carry_target_columns(settings):
    spec = {"domain": D, "model": "sql_model", "layer": "base",
            "inputs": [{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "paninfo", "alias": "pan"}],
            "build": {"mode": "sql", "sql": "select txn.transaction_id, txn.currency_code, pan.pan_token, "
                                            "txn.amount from txn left join pan on pan.pan_id = txn.pan_id"},
            "key": ["transaction_id"]}
    draft = modelling.save_model(settings, D, spec)
    cols = {c["name"]: c for c in draft["spec"]["columns"]}
    assert list(cols) == ["transaction_id", "currency_code", "pan_token", "amount"]
    assert cols["amount"]["type"] == "decimal(18,2)" and cols["transaction_id"]["type"] == "bigint"
    assert cols["pan_token"]["description"] is None or isinstance(cols["pan_token"]["description"], str)
    published = modelling.publish_model(settings, D, "sql_model")
    assert [c["name"] for c in published["spec"]["columns"]] == list(cols)
    assert published["target_columns"] == published["spec"]["columns"]
    picks = modelling.input_catalog(settings, D)["models"]
    assert [c["name"] for c in next(m for m in picks if m["ref"] == "sql_model")["columns"]] == list(cols)


def test_publish_refuses_a_model_that_does_not_build(settings):
    spec = mapping_spec(build={"mode": "sql", "sql": "SELECT nope AS transaction_id, 'EUR' AS currency_code FROM txn"})
    detail = modelling.save_model(settings, D, spec)
    assert detail["spec"]["columns"] == [] and detail["build_error"]
    with pytest.raises(modelling.ModelError, match="does not build"):
        modelling.publish_model(settings, D, "m1")


def test_repo_examples_show_target_columns_without_storing_them(settings):
    detail = modelling.model_detail(settings, D, "settlement_entry")
    names = [c["name"] for c in detail["target_columns"]]
    assert "gross_amount" in names and detail["build_error"] is None
    gross = next(c for c in detail["target_columns"] if c["name"] == "gross_amount")
    assert gross["description"].startswith("Gross credit minus gross debit")


def test_sql_is_formatted_for_reading(settings):
    from prism.core.model_spec import format_sql

    pretty = format_sql("select a.x, coalesce(a.y,0) as y from a left join b on b.id=a.id where a.x>1")
    assert pretty.splitlines() == ["SELECT", "  a.x,", "  COALESCE(a.y, 0) AS y", "FROM a", "LEFT JOIN b",
                                   "  ON b.id = a.id", "WHERE", "  a.x > 1"]
    assert format_sql("not sql at all (") == "not sql at all ("
    spec = mapping_spec(build={"mode": "sql", "sql": "select txn.transaction_id, txn.currency_code from txn"})
    assert modelling.preview(settings, D, spec)["sql"].startswith("SELECT\n  txn.transaction_id,")


# Delete and the mart layer (D132) ---------------------------------------------------------------

def test_mart_is_a_model_layer_and_runs_into_its_own_namespace(settings):
    spec = {"domain": D, "model": "merchant_day", "layer": "mart",
            "inputs": [{"ref": "onetimetransaction", "alias": "txn"}],
            "build": {"mode": "sql", "sql": "SELECT currency_code, count(*) AS txns FROM txn GROUP BY currency_code"},
            "key": ["currency_code"], "agent": {"skill": "star_schema"}}
    modelling.save_model(settings, D, spec)
    assert modelling.run_model(settings, D, "merchant_day")["status"] == "passed"
    assert modelling.model_data(settings, D, "merchant_day")["table"] == "mart.merchant_day"
    skill = next(s for s in model_agent.list_skills() if s["name"] == "star_schema")
    assert skill["layers"] == ["mart"]


def test_delete_a_ui_model_removes_draft_published_and_runs(settings):
    modelling.save_model(settings, D, mapping_spec())
    modelling.publish_model(settings, D, "m1")
    modelling.run_model(settings, D, "m1")
    out = modelling.delete_model(settings, D, "m1", actor="engineer")
    assert out == {"model": "m1", "deleted": True, "hidden_in_workspace": False}
    assert "m1" not in modelling.model_names(settings, D)
    assert not (settings.warehouse / "_prism" / "models" / D / "m1").exists()
    with pytest.raises(catalog.NotFound):
        modelling.delete_model(settings, D, "m1")
    from prism.core import activity
    entry = [e for e in activity._recorded(settings) if e["kind"] == "model_deleted"][-1]
    assert entry["actor"] == "engineer" and entry["model"] == "m1"


def test_delete_a_repo_model_hides_it_in_this_workspace_only(settings):
    repo_file = settings.specs / D / "models" / "settlement_entry.yaml"
    before = repo_file.read_text(encoding="utf-8")
    out = modelling.delete_model(settings, D, "settlement_entry")
    assert out["hidden_in_workspace"] is True
    assert "settlement_entry" not in [m["model"] for m in modelling.list_models(settings, D)]
    assert repo_file.read_text(encoding="utf-8") == before
    with pytest.raises(catalog.NotFound):
        modelling.load_model(settings, D, "settlement_entry")


def test_delete_refuses_a_model_another_model_reads(settings):
    reader = {"domain": D, "model": "m2", "layer": "master",
              "inputs": [{"ref": "card_transaction", "alias": "ct", "kind": "model"}],
              "build": {"mode": "sql", "sql": "SELECT card_scheme, count(*) AS txns FROM ct GROUP BY card_scheme"},
              "key": ["card_scheme"]}
    modelling.save_model(settings, D, reader)
    with pytest.raises(modelling.ModelError, match="model m2"):
        modelling.delete_model(settings, D, "card_transaction")
    assert "card_transaction" in modelling.model_names(settings, D)


def test_delete_refuses_a_model_a_workflow_runs(settings):
    users = modelling.model_users(settings, D, "merchant_activity")
    assert any(u.startswith("workflow ") for u in users), users
    with pytest.raises(modelling.ModelError, match="workflow"):
        modelling.delete_model(settings, D, "merchant_activity")


def test_model_delete_api(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    base = f"/api/domains/{D}/models"
    client.put(f"{base}/m1", json={"spec": mapping_spec()})
    assert client.delete(f"{base}/m1").json()["deleted"] is True
    assert client.delete(f"{base}/m1").status_code == 404
    assert client.delete(f"{base}/merchant_activity").status_code == 409


# Worked examples (D136) ------------------------------------------------------------------------------

def test_examples_run_on_their_own_rows_and_compare_expected_output(settings):
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    data = spec.model_dump(exclude_none=True)
    data["tests"]["examples"] = [
        {"name": "refund_is_negative", "covers": ["A1"],
         "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "refund", "amount": "25.50"},
                            {"transaction_id": 2, "transaction_type": "sale", "amount": 10}]},
         "expect": [{"transaction_id": 1, "signed_amount": "-25.50"}, {"transaction_id": 2, "signed_amount": 10}],
         "match": "exact"},
        {"name": "wrong_expectation", "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "sale", "amount": 5}]},
         "expect": [{"transaction_id": 1, "signed_amount": 6}]},
        {"name": "bad_column", "inputs": {"txn": [{"no_such_column": 1}]}, "expect": [{"transaction_id": "x"}]},
    ]
    spec = ModelSpec.model_validate(data)
    results = {r["name"]: r for r in (modelling.run_example(settings, spec, ex) for ex in spec.tests.examples)}
    assert results["refund_is_negative"]["status"] == "passed", results["refund_is_negative"]
    assert results["refund_is_negative"]["covers"] == ["A1"]
    assert results["wrong_expectation"]["status"] == "failed"
    assert results["wrong_expectation"]["samples"][0] == {"expected": {"transaction_id": 1, "signed_amount": 6}}
    assert results["bad_column"]["status"] == "error" and "no_such_column" in results["bad_column"]["message"]
    modelling.save_model(settings, D, data)  # examples survive save and run with every build
    out = modelling.preview(settings, D, modelling.load_model(settings, D, "card_transaction")[0].model_dump(exclude_none=True))
    assert {t["name"] for t in out["tests"] if t.get("kind") == "example"} == {"refund_is_negative", "wrong_expectation", "bad_column"}


def test_a_check_names_the_columns_the_table_no_longer_has(settings):
    """D201: a rule or example written for an earlier build says which columns it misses, not an engine error."""
    data = modelling.load_model(settings, D, "card_transaction")[0].model_dump(exclude_none=True)
    data["tests"]["business"] = [
        {"name": "old_rule", "rule": "NOT is_settled OR (Net_Amount IS NOT NULL AND transaction_id > 0)", "status": "active"},
        {"name": "old_warning", "rule": "total_fees >= 0", "status": "to_confirm"},
        {"name": "bad_type", "rule": "transaction_id + 'x'", "status": "active"},
        {"name": "good", "rule": "transaction_id IS NOT NULL", "status": "active"},
    ]
    data["tests"]["examples"] = [
        {"name": "old_example", "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "sale", "amount": 5}]},
         "expect": [{"transaction_id": 1, "net_amount": 5}]}]
    tests = {t["name"]: t for t in modelling.preview(settings, D, data)["tests"]}
    assert tests["old_rule"]["status"] == "error"
    assert tests["old_rule"]["missing_columns"] == ["is_settled", "Net_Amount"]
    assert tests["old_rule"]["message"] == "the table has no column is_settled, Net_Amount"
    assert tests["old_warning"]["missing_columns"] == ["total_fees"]
    assert "missing_columns" not in tests["bad_type"] and "does not run" in tests["bad_type"]["message"]
    assert tests["good"]["status"] == "passed"
    assert tests["old_example"]["missing_columns"] == ["net_amount"]


def test_missing_columns_leaves_alone_what_it_cannot_judge():
    columns = ["id", "amount"]
    assert grounding.missing_columns("ID > 0 AND amount IS NOT NULL", columns) == []
    assert grounding.missing_columns("list_sum(list_transform([amount], x -> x + 1)) > gone", columns) == ["gone"]
    assert grounding.missing_columns("id IN (SELECT other_id FROM other)", columns) == []
    assert grounding.missing_columns("id >", columns) == []
    assert grounding.missing_columns("len([x for x in [amount] if x > 0]) = 1", columns) == []
    assert grounding.missing_columns("rowid >= 0 AND user <> ''", columns) == []
    assert grounding.missing_columns("status = \"SETTLED\"", columns) == []


def test_a_rule_that_cannot_run_on_spark_is_a_result_and_not_a_crash(settings, monkeypatch):
    """Spark answers the tests through its own small class, which has fewer calls than DuckDB (D201)."""
    con = duckdb.connect()
    con.execute("CREATE VIEW __out AS SELECT 1 AS transaction_id")

    def answer(sql):
        try:
            return con.sql(sql).to_arrow_table()
        except duckdb.Error as exc:
            raise modelling.ModelError(str(exc)) from exc

    monkeypatch.setattr(modelling, "_spark_errors", contextlib.nullcontext)  # it needs PySpark; `answer` stands in
    engine = SimpleNamespace(spark=SimpleNamespace(sql=answer), to_arrow=lambda table: table)
    data = modelling.load_model(settings, D, "card_transaction")[0].model_dump(exclude_none=True)
    data["tests"] = {"generated": [], "business": [{"name": "old", "rule": "net_amount > 0", "status": "active"}]}
    [result] = modelling._tests(modelling._SparkQueries(engine), ModelSpec.model_validate(data), 1, [])
    assert result["status"] == "error" and result["missing_columns"] == ["net_amount"]


def test_a_model_can_read_a_child_table_of_a_json_object(settings):
    """The input picker offers child tables (D178), so a model that reads one can be saved."""
    child = catalog.load_object(settings, D, "customer").child_specs()[0]
    assert child.object in [o["ref"] for o in modelling.input_catalog(settings, D)["objects"]]
    key = child.key[0]
    detail = modelling.save_model(settings, D, {
        "model": "customer_contact", "layer": "base", "key": [key],
        "inputs": [{"ref": child.object, "alias": "c", "kind": "object"}],
        "build": {"mode": "sql", "sql": f"SELECT DISTINCT c.{key} AS {key} FROM c"}})
    assert detail["build_error"] is None and [c["name"] for c in detail["target_columns"]] == [key]
