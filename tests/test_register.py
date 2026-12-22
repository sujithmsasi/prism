"""The table register (D183): one row per published table, who uses it, and flags where the speed looks wrong."""

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.cli import main
from prism.core import catalog, domains, lifecycle, modelling, register

D = "finance_accounting"


def rows(settings):
    return {(r["layer"], r["name"]): r for r in register.register(settings, D)["tables"]}


def codes(row, kind="speed"):
    return [f["code"] for f in row["flags"] if f["kind"] == kind]


def publish_object(settings, name, **over):
    spec = catalog.load_object(settings, D, name)
    lifecycle.publish_local(settings, {**spec.model_dump(mode="json"), **over}, spec, {"compatible": ["test"]})


def publish_model(settings, name, source="merchant_activity", **over):
    spec, _ = modelling.load_model(settings, D, source)
    modelling.save_model(settings, D, {**spec.model_dump(mode="json"), "model": name, **over})
    modelling.publish_model(settings, D, name)


def reader(ref, kind="object", column="transit_id"):
    """A one-input model on another table, to build chains with."""
    return {"inputs": [{"ref": ref, "alias": "src", "kind": kind}], "key": [column], "load": None, "params": [],
            "tests": {}, "build": {"mode": "sql", "sql": f"SELECT src.{column} AS {column} FROM src"}}


@pytest.fixture
def transit_key(settings):
    return catalog.load_object(settings, D, "payment_in_transit").key[0]


def test_every_published_table_is_listed_once(settings):
    """A3: objects, child tables, 1:1 base tables that are on, and models."""
    reg = register.register(settings, D)
    got = [(r["kind"], r["name"]) for r in reg["tables"]]
    want = []
    for spec in catalog.live_specs(settings, D):
        want += [("object", spec.object), *(("child_table", c.object) for c in spec.child_specs()),
                 *([("base_copy", spec.object)] if spec.base.enabled else [])]
    want += [("model", m) for m in modelling.model_names(settings, D)]
    assert sorted(got) == sorted(want) and len(set(got)) == len(got)
    assert reg["summary"]["tables"] == len(got)
    row = next(r for r in reg["tables"] if r["name"] == "payment_in_transit")
    assert (row["speed"], row["every"], row["allowed_delay"]) == ("intraday", "30 minutes", "15 minutes")
    assert row["system"] == "fin" and row["layer"] == "datalake"


def test_an_unused_intraday_object_is_flagged_until_its_speed_changes(settings):
    """A4 and A5."""
    row = rows(settings)["datalake", "payment_in_transit"]
    assert codes(row) == ["fast_unused"] and "End of day" in row["flags"][0]["message"]
    publish_object(settings, "payment_in_transit", freshness_tier="end_of_day")
    row = rows(settings)["datalake", "payment_in_transit"]
    assert codes(row) == [] and row["every"] == "1 day"


def test_a_table_is_used_through_the_models_in_between(settings, transit_key):
    publish_model(settings, "transit_base", layer="base", freshness_tier="intraday",
                  **reader("payment_in_transit", column=transit_key))
    assert codes(rows(settings)["datalake", "payment_in_transit"]) == ["fast_unused"]  # only a base model reads it
    publish_model(settings, "transit_mart", layer="mart", freshness_tier="intraday",
                  **reader("transit_base", "model", transit_key))
    got = rows(settings)
    source = got["datalake", "payment_in_transit"]
    assert codes(source) == [] == codes(got["base", "transit_base"]) == codes(got["mart", "transit_mart"])
    assert source["used_by"] == [{"model": "transit_base", "layer": "base"}]
    assert source["feeds"] == [{"model": "transit_mart", "layer": "mart"}]


def test_a_table_faster_than_all_its_users_is_flagged(settings, transit_key):
    publish_model(settings, "transit_mart", layer="mart", freshness_tier="end_of_day",
                  **reader("payment_in_transit", column=transit_key))
    row = rows(settings)["datalake", "payment_in_transit"]
    assert codes(row) == ["faster_than_users"]
    # A user with no speed yet may need it, so nothing is said until the speed is chosen.
    publish_model(settings, "transit_mart_2", layer="mart", freshness_tier=None,
                  **reader("payment_in_transit", column=transit_key))
    got = rows(settings)
    assert codes(got["datalake", "payment_in_transit"]) == []
    assert codes(got["mart", "transit_mart_2"], "details")[0] == "no_speed"
    assert got["mart", "transit_mart_2"]["every"] is None


def test_a_fast_model_on_slow_inputs_is_flagged(settings):
    """A6."""
    publish_model(settings, "merchant_activity", freshness_tier="intraday")
    row = rows(settings)["master", "merchant_activity"]
    assert codes(row) == ["slow_input"]
    assert "onetimetransaction (every 1 day)" in row["flags"][0]["message"]


def test_the_same_speed_with_a_longer_refresh_is_a_slow_input(settings, transit_key):
    publish_object(settings, "payment_in_transit", refresh={"every": "50 minutes"})
    publish_model(settings, "transit_mart", layer="mart", freshness_tier="intraday",
                  **reader("payment_in_transit", column=transit_key))
    assert codes(rows(settings)["mart", "transit_mart"]) == ["slow_input"]


def test_a_refresh_slower_than_the_limit_of_its_speed_is_flagged(settings):
    publish_object(settings, "payment_in_transit", refresh={"every": "4 hours"})
    assert "slower_than_speed" in codes(rows(settings)["datalake", "payment_in_transit"])


def test_a_limit_set_for_end_of_day_is_used_too(settings):
    settings.freshness = {"end_of_day": {"slowest": "1 week"}}
    publish_object(settings, "adyen_settlement_detail", refresh={"every": "1 month"})
    assert codes(rows(settings)["datalake", "adyen_settlement_detail"]) == ["slower_than_speed"]


def test_a_real_domain_owner_covers_the_placeholders(settings):
    """A7."""
    row = rows(settings)["datalake", "payment_in_transit"]
    assert row["owner"] is None and codes(row, "details") == ["no_owner"]
    dom = catalog.load_domain(settings, D)
    domains.update(settings, D, {"owner": "Payments data team", "description": dom.description,
                                 "steward": dom.steward, "classification": dom.classification, "tags": dom.tags})
    publish_object(settings, "paninfo", owner="Card data team")
    got = rows(settings)
    assert all("no_owner" not in codes(r, "details") for r in got.values())
    assert (got["datalake", "payment_in_transit"]["owner"], got["datalake", "payment_in_transit"]["owner_from"]) == (
        "Payments data team", "domain")
    assert (got["datalake", "paninfo"]["owner"], got["datalake", "paninfo"]["owner_from"]) == ("Card data team", "spec")


def test_one_used_child_table_justifies_the_speed_of_its_object(settings):
    """A10."""
    publish_object(settings, "customer", freshness_tier="intraday")
    spec = catalog.load_object(settings, D, "customer")
    child = spec.child_specs()[0]
    assert codes(rows(settings)["datalake", "customer"]) == ["fast_unused"]
    publish_model(settings, "contact_mart", layer="mart", freshness_tier="intraday",
                  **reader(child.object, column=child.key[0]))
    got = rows(settings)
    assert codes(got["datalake", "customer"]) == []
    assert got["datalake", child.object]["used_by"] == [{"model": "contact_mart", "layer": "mart"}]
    assert got["datalake", child.object]["speed"] == "intraday" and not got["datalake", child.object]["flags"]


def test_a_draft_model_is_named_but_not_listed(settings, transit_key):
    spec, _ = modelling.load_model(settings, D, "merchant_activity")
    modelling.save_model(settings, D, {**spec.model_dump(mode="json"), "model": "only_a_draft"})
    reg = register.register(settings, D)
    assert reg["draft_models"] == ["only_a_draft"]
    assert "only_a_draft" not in [r["name"] for r in reg["tables"]]


def test_an_unreadable_model_is_left_out(settings):
    path = settings.warehouse / "_prism" / "models" / D / "broken" / "published.yaml"
    path.parent.mkdir(parents=True)
    path.write_text("model: [", encoding="utf-8")
    assert "broken" not in [r["name"] for r in register.register(settings, D)["tables"]]


def test_the_exports_hold_one_line_per_table(settings, capsys):
    """A8 and A9: the API, the CLI and core give the same rows."""
    client = TestClient(create_app(settings))
    reg = client.get(f"/api/domains/{D}/register").json()
    res = client.get(f"/api/domains/{D}/register/export")
    assert res.headers["content-type"].startswith("text/csv") and f"{D}-register.csv" in res.headers["content-disposition"]
    lines = list(csv.DictReader(io.StringIO(res.text)))
    assert [r["name"] for r in lines] == [r["name"] for r in reg["tables"]]
    line = next(r for r in lines if r["name"] == "onetimetransaction")
    assert (line["refresh_every"], line["refresh_every_iso"], line["allowed_delay_iso"]) == ("1 day", "P1D", "PT4H")
    assert "merchant_activity" in line["masters_and_marts"]
    data = client.get(f"/api/domains/{D}/register/export?format=json").json()
    assert data["contract"] == "prism-register/v1" and len(data["tables"]) == len(lines)
    assert client.get(f"/api/domains/{D}/register/export?format=xml").status_code == 422
    assert client.get("/api/domains/nope/register").status_code == 404
    assert client.get("/api/domains/nope/register/export").status_code == 404
    assert client.get("/api/freshness/standards").json()["intraday"]["every"] == "30 minutes"
    assert register.export(settings, D, "csv") == res.text


def test_a_cell_never_runs_as_a_spreadsheet_formula():
    assert register._cell("=1+1") == "'=1+1"
    assert register._cell(["a", "b"]) == "a; b" and register._cell(None) == ""


def test_cli_prints_and_writes_the_register(tmp_path, capsys):
    assert main(["register", D]) == 0
    assert capsys.readouterr().out.startswith("domain,layer,table")
    out = tmp_path / "register.json"
    assert main(["register", D, "--format", "json", "--out", str(out)]) == 0
    assert json.loads(out.read_text(encoding="utf-8"))["domain"] == D
    assert main(["register", "nope"]) == 1
