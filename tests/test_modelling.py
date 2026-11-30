"""Model specs, the DuckDB model engine, the rule-based suggestion and the modelling agent (D50 to D52)."""

import json

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import catalog, llm, model_agent, modelling
from prism.core.model_spec import ModelSpec, compile_mapping
from prism.core.sample_data import sample_rows

D = "finance_accounting"


def mapping_spec(**over):
    spec = {
        "domain": D, "model": "m1", "layer": "base",
        "inputs": [{"ref": "gl_journal_line", "alias": "line"}, {"ref": "gl_account", "alias": "acct"}],
        "build": {"mode": "mapping", "mapping": {
            "primary": "line",
            "joins": [{"input": "acct", "how": "left", "on": [{"left": "line.account_id", "right": "account_id"}]}],
            "filters": [],
            "columns": [{"name": "journal_id", "expr": "line.journal_id"},
                        {"name": "line_number", "expr": "line.line_number"},
                        {"name": "account_name", "expr": "acct.account_name"}]}},
        "key": ["journal_id", "line_number"],
    }
    spec.update(over)
    return spec


# Spec ------------------------------------------------------------------------------------------

def test_mapping_compiles_to_one_select():
    spec = ModelSpec.model_validate(mapping_spec())
    sql = compile_mapping(spec.build.mapping)
    assert sql.startswith("SELECT\n  line.journal_id AS journal_id")
    assert "LEFT JOIN acct ON line.account_id = acct.account_id" in sql


@pytest.mark.parametrize("change, message", [
    ({"key": ["nope"]}, "not target columns"),
    ({"inputs": [{"ref": "gl_account", "alias": "a"}, {"ref": "currency", "alias": "a"}]}, "aliases must be unique"),
    ({"build": {"mode": "sql"}}, "build.sql is required"),
    ({"build": {"mode": "mapping", "mapping": {"primary": "zzz", "columns": [{"name": "a", "expr": "1"}]}}},
     "not an input alias"),
    ({"layer": "mart"}, "layer"),
])
def test_invalid_model_specs(change, message):
    with pytest.raises(ValidationError, match=message):
        ModelSpec.model_validate(mapping_spec(**change))


def test_repo_model_specs_validate_and_are_not_objects(settings):
    names = modelling.model_names(settings, D)
    assert {"settlement_entry", "gl_journal_entry"} <= set(names)
    assert "settlement_entry" not in catalog.baseline_paths(settings, D)


# Synthetic inputs ------------------------------------------------------------------------------

def test_sample_rows_are_seeded_with_unique_keys(settings):
    spec = catalog.load_object(settings, D, "gl_journal_line")
    rows = sample_rows(spec)
    assert rows == sample_rows(spec)
    keys = {(r["journal_id"], r["line_number"]) for r in rows}
    assert len(keys) == len(rows)
    currency = sample_rows(catalog.load_object(settings, D, "currency"))
    assert len({r["currency_code"] for r in currency}) == len(currency)


# Preview and run -------------------------------------------------------------------------------

def test_preview_on_synthetic_inputs_has_rows_and_tests(settings):
    result = modelling.preview(settings, D, mapping_spec())
    assert result["ok"], result
    assert result["row_count"] == 20 and len(result["rows"]) == 20
    assert {i["source"] for i in result["inputs"]} == {"synthetic"}
    assert [t["status"] for t in result["tests"]] == ["passed", "passed", "passed"]


def test_preview_reports_errors_instead_of_raising(settings):
    bad = mapping_spec(build={"mode": "sql", "sql": "SELECT nope FROM line"})
    assert "SQL failed" in modelling.preview(settings, D, bad)["error"]
    invalid = modelling.preview(settings, D, mapping_spec(key=[]))
    assert not invalid["ok"] and invalid["errors"][0]["path"] == "key"


@pytest.mark.parametrize("sql, message", [
    ("SELECT 1 AS journal_id; DROP TABLE line", "exactly one statement"),
    ("CREATE TABLE x AS SELECT 1", "must be a SELECT"),
    ("SELECT * FROM read_csv('/etc/hosts')", "disabled"),
])
def test_sql_is_one_select_without_file_access(settings, sql, message):
    result = modelling.preview(settings, D, mapping_spec(build={"mode": "sql", "sql": sql}, key=["journal_id"]))
    assert message in result["error"]


def test_join_warnings_fan_out(settings):
    cur = mapping_spec(inputs=[{"ref": "gl_journal_line", "alias": "line"}, {"ref": "gl_journal_line", "alias": "acct"}])
    cur["build"]["mapping"]["joins"][0]["on"] = [{"left": "line.journal_id", "right": "journal_id"}]
    cur["build"]["mapping"]["columns"][2] = {"name": "account_name", "expr": "acct.line_description"}
    result = modelling.preview(settings, D, cur)
    assert any(w["kind"] == "fan_out" for w in result["warnings"])
    assert next(t for t in result["tests"] if t["name"] == "key_unique")["status"] == "failed"


def test_business_rules_run_as_sql_with_samples(settings):
    spec = mapping_spec(tests={"business": [
        {"name": "has_name", "rule": "account_name IS NOT NULL", "status": "active"},
        {"name": "impossible", "rule": "journal_id < 0", "status": "to_confirm"},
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
    # the mapping's join to the synthetic currency table still finds most codes; the rest are reported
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
        {"name": "never", "rule": "journal_id < 0", "status": "active"}]}))
    run = modelling.run_model(settings, D, "m1")
    assert run["status"] == "failed" and "never" in run["message"]
    assert modelling.model_data(settings, D, "m1")["total"] == 0


def test_model_can_read_another_model(settings):
    spec = {"domain": D, "model": "m2", "layer": "master",
            "inputs": [{"ref": "gl_journal_entry", "alias": "je", "kind": "model"}],
            "build": {"mode": "sql", "sql": "SELECT account_code, count(*) AS lines FROM je GROUP BY account_code"},
            "key": ["account_code"]}
    result = modelling.preview(settings, D, spec)
    assert result["ok"], result
    assert result["inputs"][0]["source"] == "computed"


# Suggestion ------------------------------------------------------------------------------------

def test_suggest_joins_on_keys_and_stems(settings):
    out = modelling.suggest(settings, D, "s", "base", [{"ref": "adyen_settlement_detail"}, {"ref": "currency"}])
    join = out["spec"]["build"]["mapping"]["joins"][0]
    assert join["on"] == [{"left": "asd.gross_currency", "right": "currency_code"}]
    gl = modelling.suggest(settings, D, "g", "base",
                           [{"ref": "gl_journal_line"}, {"ref": "gl_journal_header"}, {"ref": "gl_account"}])
    pairs = [j["on"][0] for j in gl["spec"]["build"]["mapping"]["joins"]]
    assert pairs == [{"left": "gjl.journal_id", "right": "journal_id"}, {"left": "gjl.account_id", "right": "account_id"}]
    assert gl["spec"]["key"] == ["journal_id", "line_number"]
    assert modelling.preview(settings, D, gl["spec"])["ok"]


# Agent -----------------------------------------------------------------------------------------

def test_skills_are_listed_from_markdown():
    names = [s["name"] for s in model_agent.list_skills()]
    assert names == ["conform_and_join", "latest_record", "master_golden_record", "reconcile"]
    assert "LEFT JOIN" in model_agent.get_skill("conform_and_join")["instructions"]


def _reply(sql, key):
    return json.dumps({"requirements": ["One row per journal line."], "sql": sql, "key": key,
                       "description": "Lines with accounts.", "rationale": ["Lines drive the grain."],
                       "business_rules": [{"name": "has_account", "rule": "account_name IS NOT NULL"}]})


def test_agent_draft_retries_with_the_engine_error(settings, monkeypatch):
    calls = []
    replies = [_reply("SELECT nope FROM line", ["journal_id"]),
               _reply("SELECT line.journal_id, line.line_number, acct.account_name FROM line "
                      "LEFT JOIN acct ON acct.account_id = line.account_id", ["journal_id", "line_number"])]

    def complete(_llm, system, messages, max_tokens=0):
        calls.append(messages[-1]["content"])
        return replies.pop(0)

    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", complete)
    out = model_agent.draft_model(settings, llm.LLMSettings(), D, "lines", "base",
                                  [{"ref": "gl_journal_line", "alias": "line"}, {"ref": "gl_account", "alias": "acct"}],
                                  "conform_and_join", "lines with account names")
    assert out["drafter"] == "ai" and out["tries"] == 2
    assert "does not run" in calls[1] and "nope" in calls[1]
    assert out["spec"]["agent"]["requirements"] == ["One row per journal line."]
    assert out["spec"]["tests"]["business"][0]["status"] == "to_confirm"
    assert out["preview"]["ok"]
    assert '"alias": "line"' in calls[0] and "gl_journal_line" in calls[0]


def test_agent_falls_back_to_the_suggestion_without_a_connection(settings, monkeypatch):
    monkeypatch.setattr(llm, "status", lambda _l: {"available": False, "reason": "No API key."})
    out = model_agent.draft_model(settings, llm.LLMSettings(), D, "x", "base",
                                  [{"ref": "gl_journal_line"}, {"ref": "gl_account"}], "conform_and_join", "")
    assert out["drafter"] == "rules" and "No API key." in out["notice"]
    assert out["spec"]["build"]["mode"] == "mapping" and out["preview"]["ok"]


# API -------------------------------------------------------------------------------------------

def test_model_api_round_trip(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    base = f"/api/domains/{D}/models"
    assert {m["model"] for m in client.get(base).json()} >= {"settlement_entry", "gl_journal_entry"}
    picks = client.get(f"/api/domains/{D}/model-inputs").json()
    assert any(o["ref"] == "currency" and o["data"] == "synthetic" for o in picks["objects"])
    assert len(client.get("/api/model-skills").json()) == 4
    sugg = client.post(f"{base}/suggest", json={"model": "m1", "inputs": [{"ref": "gl_journal_line"}]}).json()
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
            "inputs": [{"ref": "gl_journal_line", "alias": "line"}],
            "build": {"mode": "sql", "sql": "SELECT journal_id, line_number, updated_at, "
                                            "updated_at + INTERVAL 1 DAY AS next_day FROM line"},
            "key": ["journal_id", "line_number"]}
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
            "inputs": [{"ref": "gl_journal_line", "alias": "line"}, {"ref": "gl_account", "alias": "acct"}],
            "build": {"mode": "sql", "sql": "select line.journal_id, line.line_number, acct.account_name, "
                                            "line.debit_amount from line left join acct on acct.account_id = line.account_id"},
            "key": ["journal_id", "line_number"]}
    draft = modelling.save_model(settings, D, spec)
    cols = {c["name"]: c for c in draft["spec"]["columns"]}
    assert list(cols) == ["journal_id", "line_number", "account_name", "debit_amount"]
    assert cols["debit_amount"]["type"] == "decimal(18,2)" and cols["journal_id"]["type"] == "bigint"
    assert cols["account_name"]["description"] is None or isinstance(cols["account_name"]["description"], str)
    published = modelling.publish_model(settings, D, "sql_model")
    assert [c["name"] for c in published["spec"]["columns"]] == list(cols)
    assert published["target_columns"] == published["spec"]["columns"]
    picks = modelling.input_catalog(settings, D)["models"]
    assert [c["name"] for c in next(m for m in picks if m["ref"] == "sql_model")["columns"]] == list(cols)


def test_publish_refuses_a_model_that_does_not_build(settings):
    spec = mapping_spec(build={"mode": "sql", "sql": "SELECT nope AS journal_id, 1 AS line_number FROM line"})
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
    spec = mapping_spec(build={"mode": "sql", "sql": "select line.journal_id, line.line_number from line"})
    assert modelling.preview(settings, D, spec)["sql"].startswith("SELECT\n  line.journal_id,")
