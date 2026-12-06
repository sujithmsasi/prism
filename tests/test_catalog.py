from decimal import Decimal

import pytest

from prism.core import catalog
from prism.core.spec_io import parse_object_spec

DOMAIN, OBJ = "finance_accounting", "adyen_settlement_detail"


def test_lists_domain_and_objects(settings):
    domains = catalog.list_domains(settings)
    assert [d["domain"] for d in domains] == [DOMAIN]
    assert domains[0]["object_count"] == 13 and OBJ in domains[0]["objects"]
    overview = catalog.domain_overview(settings, DOMAIN)
    card = next(o for o in overview["objects"] if o["object"] == OBJ)
    assert card["object"] == OBJ and card["last_run"] is None and card["base_rows"] == 0
    assert card["tests"] == {"total": 0, "passed": 0, "failed": 0, "warned": 0}


def test_unknown_names_are_not_found(settings):
    with pytest.raises(catalog.NotFound):
        catalog.load_domain(settings, "nope")
    with pytest.raises(catalog.NotFound):
        catalog.load_object(settings, DOMAIN, "../_domain")
    with pytest.raises(catalog.NotFound):
        catalog.preview(settings, catalog.load_object(settings, DOMAIN, OBJ), "mart")


def test_samples_run_and_show_up_in_runs_tests_alerts_and_data(settings):
    spec = catalog.load_object(settings, DOMAIN, OBJ)
    assert catalog.run_object(settings, spec, sample="clean")[0]["status"] == "succeeded"
    assert catalog.run_object(settings, spec, sample="extra_column")[0]["status"] == "stopped_schema_change"

    runs = catalog.runs_for(settings, spec)
    assert [r["status"] for r in runs] == ["stopped_schema_change", "succeeded"]
    summary = catalog.object_summary(settings, spec)
    assert summary["last_run"]["status"] == "stopped_schema_change"
    assert summary["tests"]["failed"] == 0 and summary["tests"]["passed"] > 5
    assert summary["open_alerts"] == 1 and summary["base_rows"] == 40

    event = catalog.schema_events_for(settings, spec)[0]
    assert event["added"] == ["Acquirer Reference"]
    draft = catalog.draft_from_schema_event(settings, spec, event)
    assert draft["columns"][-1]["name"] == "acquirer_reference"
    assert catalog.preview_spec(draft)["valid"]

    data = catalog.preview(settings, spec, "base", limit=5)
    assert len(data["rows"]) == 5 and data["total"] == 40
    assert "key_hash" in data["columns"]
    amount = data["rows"][0]["net_credit"]
    assert amount is None or isinstance(amount, str)  # amounts stay exact, never floats
    assert catalog._json_value(Decimal("1.10")) == "1.10"


def test_run_without_sample_runs_landed_files_and_skips_loaded(settings):
    spec = catalog.load_object(settings, DOMAIN, OBJ)
    assert catalog.run_object(settings, spec) == []
    catalog.run_object(settings, spec, sample="clean")
    assert [r["status"] for r in catalog.run_object(settings, spec)] == ["skipped_already_loaded"]


def test_preview_spec_returns_yaml_or_field_errors(spec):
    data = spec.model_dump(mode="json")
    ok = catalog.preview_spec(data)
    assert ok["valid"] and parse_object_spec(ok["yaml"]) == spec

    data["columns"][0]["name"] = "Company Account"
    data["key"] = ["missing_col"]
    bad = catalog.preview_spec(data)
    assert not bad["valid"] and bad["yaml"] is None
    assert any(e["loc"] == ["columns", "0", "name"] and "snake_case" in e["msg"] for e in bad["errors"])


def test_reset_refuses_paths_outside_root(settings, tmp_path):
    settings.warehouse = tmp_path.parent / "elsewhere"
    with pytest.raises(PermissionError):
        catalog.reset_local_data(settings)


def test_snake_case():
    assert catalog.snake_case("Acquirer Reference") == "acquirer_reference"
    assert catalog.snake_case("Gross Debit (GC)") == "gross_debit_gc"
    assert catalog.snake_case("3DS") == "col_3ds"


def test_classify_change(spec):
    data = spec.model_dump(mode="json")
    assert catalog.preview_spec(data, spec)["change"]["kind"] == "none"

    data["columns"].append({"name": "acquirer_reference", "source": "Acquirer Reference", "type": "string"})
    data["tests"]["generated"] = data["tests"]["generated"][:-1]
    change = catalog.preview_spec(data, spec)["change"]
    assert change["kind"] == "compatible"
    assert "new optional column acquirer_reference" in change["compatible"] and "tests changed" in change["compatible"]

    data["columns"][1]["type"] = "int"
    data["key"] = data["key"][:3]
    data["columns"] = [c for c in data["columns"] if c["name"] != "markup"]
    change = catalog.preview_spec(data, spec)["change"]
    assert change["kind"] == "breaking"
    assert {"key changed", "column markup removed or renamed", "column merchant_account type string -> int"} \
        <= set(change["breaking"])


def test_parallel_requests_on_a_fresh_warehouse(settings):
    from concurrent.futures import ThreadPoolExecutor

    spec = catalog.load_object(settings, DOMAIN, OBJ)
    jobs = [lambda: catalog.domain_overview(settings, DOMAIN), lambda: catalog.object_summary(settings, spec),
            lambda: catalog.preview(settings, spec, "base")] * 3
    with ThreadPoolExecutor(max_workers=9) as pool:
        for f in [pool.submit(j) for j in jobs]:
            f.result()
