"""Multi-step models (D94, D115): typed steps, parameters, per-step preview, declared load and audit."""

import copy

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import model_steps, modelling
from prism.core.model_spec import ModelSpec

D = "finance_accounting"


def steps_spec(**over):
    spec = {
        "domain": D, "model": "ms", "layer": "master",
        "inputs": [{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "paninfo", "alias": "pan"}],
        "params": [{"name": "open_status", "type": "string", "default": "open"}],
        "build": {"mode": "steps", "output": "totals", "steps": [
            {"name": "latest", "type": "latest_per_key", "from": "txn", "partition_by": ["transaction_id"],
             "order_by": ["updated_at DESC"]},
            {"name": "signed", "type": "derive", "from": "latest",
             "columns": [{"name": "amount", "expr": "-amount"}, {"name": "is_open", "expr": "status = :open_status"}],
             "drop": ["psp_reference"]},
            {"name": "with_card", "type": "join", "primary": "signed",
             "joins": [{"input": "pan", "on": [{"left": "signed.pan_id", "right": "pan_id"}]}]},
            {"name": "totals", "type": "aggregate", "from": "with_card", "group_by": ["merchant_account"],
             "measures": [{"name": "n", "expr": "COUNT(*)"},
                          {"name": "open_n", "expr": "COUNT(*)", "where": "is_open"},
                          {"name": "schemes", "list_distinct": "card_scheme"}]},
        ]},
        "key": ["merchant_account"],
    }
    spec.update(over)
    return spec


# Spec ------------------------------------------------------------------------------------------

def test_steps_spec_validates_and_defaults_output_to_last_step():
    data = steps_spec()
    data["build"].pop("output")
    spec = ModelSpec.model_validate(data)
    assert spec.build.output == "totals"
    assert spec.build.steps[0].source == "txn"
    dumped = spec.model_dump(mode="json")
    assert dumped["build"]["steps"][0]["from"] == "txn"  # written as `from`, as in the design


@pytest.mark.parametrize("change, message", [
    (lambda b: b["steps"].append({"name": "latest", "type": "sql", "sql": "SELECT 1"}), "step names must be unique"),
    (lambda b: b.update(output="nope"), "is not a step"),
    (lambda b: b["steps"][1].update({"from": "later"}), "not an input or an earlier step"),
    (lambda b: b["steps"].insert(0, {"name": "txn", "type": "sql", "sql": "SELECT 1"}), "same name as an input"),
    (lambda b: b["steps"][3]["measures"].append({"name": "x"}), "exactly one of expr or list_distinct"),
    (lambda b: b.update(steps=[]), "at least one step"),
])
def test_invalid_steps(change, message):
    data = copy.deepcopy(steps_spec())
    change(data["build"])
    with pytest.raises(ValidationError, match=message):
        ModelSpec.model_validate(data)


def test_builtin_parameter_names_are_reserved():
    with pytest.raises(ValidationError, match="built-in"):
        ModelSpec.model_validate(steps_spec(params=[{"name": "business_date", "type": "date"}]))


def test_params_are_rewritten_outside_strings_and_casts():
    sql = "SELECT ':x' AS a, b::int, :x AS c, \"col:y\" -- :z\nFROM t WHERE d = :y"
    assert model_steps.params_used(sql) == ["x", "y"]
    assert model_steps.to_duckdb_params(sql) == "SELECT ':x' AS a, b::int, $x AS c, \"col:y\" -- :z\nFROM t WHERE d = $y"


def test_param_values_are_typed_and_unknown_ones_refused():
    spec = ModelSpec.model_validate(steps_spec(params=[{"name": "n", "type": "integer", "default": 3},
                                                       {"name": "flag", "type": "boolean", "default": "yes"}]))
    vals = model_steps.resolve_params(spec, {"business_date": "2026-01-31"})
    assert vals["n"] == 3 and vals["flag"] is True and vals["is_month_end"] is True
    with pytest.raises(model_steps.StepError, match="must be a integer"):
        model_steps.resolve_params(spec, {"n": "three"})
    with pytest.raises(model_steps.StepError, match="unknown parameters"):
        model_steps.resolve_params(spec, {"nope": 1})


def test_pivot_and_union_compile():
    spec = ModelSpec.model_validate(steps_spec(build={"mode": "steps", "steps": [
        {"name": "p", "type": "pivot", "from": "txn", "group_by": ["merchant_account"], "pivot_column": "currency_code",
         "values": {"EUR": "eur", "USD": "usd"}, "measures": [{"name": "amount", "expr": "SUM(amount)"}]},
        {"name": "u", "type": "union", "inputs": ["p", "p"]},
    ]}))
    cols = {"txn": ["merchant_account", "currency_code", "amount"], "p": ["merchant_account", "eur_amount", "usd_amount"]}
    pivot = model_steps.compile_step(spec.build.steps[0], cols.__getitem__)
    assert "SUM(amount) FILTER (WHERE (currency_code = 'EUR')) AS \"eur_amount\"" in pivot
    union = model_steps.compile_step(spec.build.steps[1], cols.__getitem__)
    assert union.count("UNION ALL") == 1


# Build and preview -----------------------------------------------------------------------------

def test_preview_reports_every_step(settings):
    r = modelling.preview(settings, D, steps_spec())
    assert r["ok"], r
    assert [s["name"] for s in r["steps"]] == ["latest", "signed", "with_card", "totals"]
    assert all(s["rows"] for s in r["steps"])
    signed = next(s for s in r["steps"] if s["name"] == "signed")
    assert "psp_reference" not in signed["columns"] and "is_open" in signed["columns"]
    assert len(signed["sample"]) == modelling.STEP_SAMPLE_ROWS
    assert r["sql"].startswith("WITH latest AS")
    assert all(row["schemes"] is not None for row in r["rows"])
    assert r["params"]["open_status"] == "open"


def test_preview_binds_test_values(settings):
    base = modelling.preview(settings, D, steps_spec())
    none_open = modelling.preview(settings, D, steps_spec(), params={"open_status": "no such status"})
    assert sum(r["open_n"] for r in base["rows"]) > 0
    assert sum(r["open_n"] for r in none_open["rows"]) == 0


def test_undeclared_parameter_is_an_error(settings):
    data = steps_spec()
    data["build"]["steps"][1]["columns"][1]["expr"] = "status = :missing"
    r = modelling.preview(settings, D, data)
    assert not r["ok"] and ":missing" in r["error"]


def test_step_error_names_the_step(settings):
    data = steps_spec()
    data["build"]["steps"][2]["joins"][0]["on"][0]["right"] = "no_such_column"
    r = modelling.preview(settings, D, data)
    assert not r["ok"] and "step with_card (join) does not build" in r["error"]


def test_join_step_reports_fan_out(settings):
    data = steps_spec(key=["transaction_id"])
    data["build"]["output"] = "with_card"
    data["build"]["steps"][2]["joins"] = [{"input": "pan", "on": [{"left": "1", "right": "1"}]}]
    r = modelling.preview(settings, D, data)
    assert any(w["kind"] == "fan_out" and w["step"] == "with_card" for w in r["warnings"])


def test_step_when_false_is_empty_with_columns(settings):
    data = steps_spec(params=[{"name": "open_status", "default": "open"}, {"name": "on", "type": "boolean", "default": False}])
    data["build"]["steps"][3]["when"] = ":on"
    r = modelling.preview(settings, D, data)
    assert r["ok"] and r["row_count"] == 0 and [c["name"] for c in r["columns"]] == ["merchant_account", "n", "open_n", "schemes"]


def test_unused_step_is_flagged(settings):
    data = steps_spec()
    data["build"]["steps"].append({"name": "spare", "type": "sql", "sql": "SELECT * FROM txn"})
    r = modelling.preview(settings, D, data)
    assert r["ok"] and any(s.get("unused") for s in r["steps"])


def test_input_filter_applies_at_read(settings):
    data = steps_spec()
    data["inputs"][0]["filter"] = "status = :open_status"
    r = modelling.preview(settings, D, data)
    assert r["ok"] and all(row["n"] == row["open_n"] for row in r["rows"])


def test_repo_master_example_builds(settings):
    spec, status = modelling.load_model(settings, D, "merchant_activity")
    assert status == "baseline" and spec.build.mode == "steps"
    r = modelling.preview(settings, D, spec.model_dump(mode="json"))
    assert r["ok"], r.get("error")
    assert all(t["status"] == "passed" for t in r["tests"])
    detail = modelling.model_detail(settings, D, "merchant_activity")
    assert detail["sql"].startswith("WITH latest_txn AS") and "AGG(DISTINCT" in detail["sql"].upper()
    assert ":open_status" in detail["sql"] and "$" not in detail["sql"]
    assert "from: txn" in detail["yaml"] and "checkpoint" not in detail["yaml"]


# Run: declared load and audit ------------------------------------------------------------------

def _save_publish(settings, data):
    modelling.save_model(settings, D, data)
    modelling.publish_model(settings, D, data["model"])


def test_merge_keeps_unchanged_rows_and_counts_changes(settings):
    data = steps_spec(load={"pattern": "merge"})
    _save_publish(settings, data)
    first = modelling.run_model(settings, D, "ms")
    assert first["status"] == "passed" and first["counts"]["inserted"] == first["rows_out"]
    assert first["audit"]["status"] == "passed" and first["message"].startswith("Audited")
    assert [s["name"] for s in first["steps"]] == ["latest", "signed", "with_card", "totals"]
    second = modelling.run_model(settings, D, "ms")
    assert second["counts"] == {"inserted": 0, "updated": 0, "unchanged": first["rows_out"], "deleted": 0}
    table = modelling.model_data(settings, D, "ms")
    assert "record_hash" in table["columns"] and table["total"] == first["rows_out"]


def test_merge_keeps_keys_not_produced_unless_delete_missing(settings):
    data = steps_spec(load={"pattern": "merge"})
    _save_publish(settings, data)
    full = modelling.run_model(settings, D, "ms")
    data["inputs"][0]["filter"] = "transaction_id <= 5"
    _save_publish(settings, data)
    kept = modelling.run_model(settings, D, "ms")
    assert kept["counts"]["deleted"] == 0 and modelling.model_data(settings, D, "ms")["total"] == full["rows_out"]
    data["load"]["delete_missing"] = True
    _save_publish(settings, data)
    dropped = modelling.run_model(settings, D, "ms")
    assert dropped["counts"]["deleted"] == full["rows_out"] - dropped["rows_out"]
    assert modelling.model_data(settings, D, "ms")["total"] == dropped["rows_out"]


def test_append_adds_rows(settings):
    data = steps_spec(load={"pattern": "append"}, tests={"generated": ["key_not_null"]})
    _save_publish(settings, data)
    a = modelling.run_model(settings, D, "ms")
    modelling.run_model(settings, D, "ms")
    assert modelling.model_data(settings, D, "ms")["total"] == 2 * a["rows_out"]


@pytest.mark.parametrize("when, status", [("skip", "skipped"), ("fail", "failed")])
def test_no_rows(settings, when, status):
    data = steps_spec(load={"when_no_rows": when})
    data["inputs"][0]["filter"] = "FALSE"
    _save_publish(settings, data)
    r = modelling.run_model(settings, D, "ms")
    assert r["status"] == status and "no rows" in r["message"]
    assert modelling.model_data(settings, D, "ms")["total"] == 0


def test_failed_audit_publishes_nothing(settings):
    data = steps_spec(load={"pattern": "merge"},
                      tests={"business": [{"name": "never", "rule": "n < 0", "status": "active"}]})
    _save_publish(settings, data)
    r = modelling.run_model(settings, D, "ms")
    assert r["status"] == "failed" and r["message"].startswith("Audit failed, nothing published")
    assert r["audit"]["failed"] == ["never"]
    assert modelling.model_data(settings, D, "ms")["total"] == 0


def test_api_preview_params_and_run_business_date(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    base = f"/api/domains/{D}/models"
    r = client.post(f"{base}/preview", json={"spec": steps_spec(), "params": {"open_status": "closed"}}).json()
    assert r["ok"] and r["params"]["open_status"] == "closed" and len(r["steps"]) == 4
    data = steps_spec(load={"pattern": "merge"})
    assert client.put(f"{base}/ms", json={"spec": data}).status_code == 200
    assert client.post(f"{base}/ms/publish").status_code == 200
    run = client.post(f"{base}/ms/run", params={"business_date": "2026-11-30"}).json()
    assert run["status"] == "passed" and run["params"]["business_date"] == "2026-11-30"
    assert run["params"]["is_month_end"] is True
