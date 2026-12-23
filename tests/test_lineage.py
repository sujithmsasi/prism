"""The lineage of a domain (D193): where every column comes from, what uses it, and what a change reaches."""

import csv
import io
import json

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.cli import main
from prism.core import catalog, lineage, local_overrides, modelling, standard_columns
from prism.core.spec import ObjectSpec

D = "finance_accounting"
TXN = f"{D}.onetimetransaction@datalake"
PAN = f"{D}.paninfo@datalake"


def save(settings, name, *, publish=True, source="merchant_activity", **over):
    spec, _ = modelling.load_model(settings, D, source)
    modelling.save_model(settings, D, {**spec.model_dump(mode="json"), "model": name, "load": None, "params": [],
                                       "tests": {}, "columns": [], **over})
    if publish:
        modelling.publish_model(settings, D, name)


def reads(ref, sql, key, kind="object", **more):
    return {"inputs": [{"ref": ref, "alias": "src", "kind": kind, **more}], "key": [key],
            "build": {"mode": "sql", "sql": sql}}


def comes_from(g, table, column):
    return {(e.source[0], e.source[1]): e.kind for e in g.into.get((table, column), [])}


def edit(settings, name, change):
    """The impact of a changed spec of an object, as the editor's preview gives it."""
    live = catalog.load_object(settings, D, name)
    data = live.model_dump(mode="json")
    change(data)
    seen = catalog.preview_spec(data, live, settings)
    assert seen["valid"], seen["errors"]
    return seen["impact"]


def test_every_datalake_column_leads_back_to_its_source_field(settings):
    """A1, for every kind of source in the seeds, child tables included."""
    g = lineage.graph(settings, D)
    for spec in catalog.live_tables(settings, D):
        owner = catalog.table_owner(settings, D, spec.object)
        for c in spec.in_datalake().columns:
            if c.name == "parent_key_hash":
                continue
            before = lineage._reach([(f"{D}.{spec.object}@datalake", c.name)],
                                    lambda n: [e.source for e in g.into.get(n, []) if e.kind != "transform"])
            ends = [n for n in before if n not in g.into]
            assert len(ends) == 1 and ends[0][0] == f"{D}.{owner}@source", (spec.object, c.name, ends)


def test_an_edge_never_names_a_table_or_column_that_is_not_there(settings):
    g = lineage.graph(settings, D)
    have = {(i, c["name"]) for i, t in g.tables.items() for c in t["columns"]}
    assert all(e.source in have and e.target in have for e in g.edges)
    assert all(r.source in have and r.table in g.tables for r in g.rules)
    assert len(set(g.edges)) == len(g.edges)


def test_a_file_column_is_renamed_or_given_a_type(settings):
    g = lineage.graph(settings, D)
    staging, source = f"{D}.adyen_settlement_detail@staging", f"{D}.adyen_settlement_detail@source"
    assert comes_from(g, staging, "psp_reference") == {(source, "Psp Reference"): "rename"}
    assert comes_from(g, staging, "gross_debit") == {(source, "Gross Debit (GC)"): "cast"}
    # The database already has a decimal, so the type does not change
    assert comes_from(g, f"{D}.onetimetransaction@staging", "amount") == {(f"{D}.onetimetransaction@source", "amount"): "copy"}


def test_a_child_table_shows_the_path_from_the_top_of_the_record(settings):
    g = lineage.graph(settings, D)
    table, source = f"{D}.customer_address@staging", f"{D}.customer@source"
    assert comes_from(g, table, "city") == {(source, "$.attributes.Address[].value.City"): "rename"}
    assert comes_from(g, table, "customer_uri") == {(source, "$.uri"): "rename"}


def test_a_time_zone_column_of_a_child_table_has_the_same_path(settings):
    data = catalog.load_object(settings, D, "customer").model_dump(mode="json")
    child = next(t for t in data["child_tables"] if t["name"] == "address")
    child["columns"] += [{"name": "zone", "source": "$.value.Zone", "type": "string"},
                         {"name": "moved_at", "source": "$.value.Moved", "type": "timestamp", "time_zone_from": "zone"}]
    tables, edges = lineage._object_part(
        ObjectSpec.model_validate(data).model_dump_json(),
        tuple((c.id, standard_columns.name(settings, c)) for c in standard_columns.COLUMNS))
    have = {c["name"] for c in next(t for t in tables if t["layer"] == "source")["columns"]}
    used = {e.source[1] for e in edges if e.target[1] == "moved_at" and e.source[0].endswith("@source")}
    assert used == {"$.attributes.Address[].value.Moved", "$.attributes.Address[].value.Zone"} and used <= have


def test_the_columns_prism_adds_say_what_they_are_made_from(settings):
    g = lineage.graph(settings, D)
    lake, staging = f"{D}.payment_in_transit@datalake", f"{D}.payment_in_transit@staging"
    assert comes_from(g, lake, "key_hash") == {(staging, "payment_id"): "system"}
    assert comes_from(g, lake, "record_effective_date") == {(staging, "header__timestamp"): "system"}
    assert comes_from(g, staging, "op_type") == {(staging, "header__operation"): "system"}
    hashed = {c for _, c in comes_from(g, staging, "record_hash")}
    assert "amount" in hashed and not any(c.startswith("header__") for c in hashed)


def test_the_seeded_models_are_followed_in_full(settings):
    """A2: a SQL model, a mapping and a model in steps."""
    g = lineage.graph(settings, D)
    models = [t for t in g.tables.values() if t["kind"] == "model"]
    assert len(models) == 3 and not [t["name"] for t in models if t["problem"]]
    assert not [(t["name"], c["name"]) for t in models for c in t["columns"] if c["unknown"]]
    card = f"{D}.card_transaction@base"
    assert comes_from(g, card, "signed_amount") == {(TXN, "transaction_type"): "transform", (TXN, "amount"): "transform"}
    assert comes_from(g, card, "pan_token") == {(PAN, "pan_token"): "copy"}
    entry = f"{D}.settlement_entry@base"
    assert comes_from(g, entry, "transaction_status") == {(TXN, "status"): "rename"}
    assert set(comes_from(g, entry, "gross_amount").values()) == {"transform"}
    activity = f"{D}.merchant_activity@master"
    assert comes_from(g, activity, "eur_amount") == {
        (TXN, "transaction_type"): "aggregate", (TXN, "amount"): "aggregate", (TXN, "currency_code"): "aggregate"}
    total = next(c for c in g.tables[activity]["columns"] if c["name"] == "total_signed_amount")
    assert [m["step"] for m in total["made_by"]] == ["txn_signed", "merchant_totals"]
    rules = {(r.source, r.kind) for r in g.decided_by[activity]}
    assert ((TXN, "updated_at"), "order") in rules and ((PAN, "pan_id"), "join_key") in rules
    assert ((TXN, "merchant_account"), "group_by") in rules


def test_a_model_on_a_model_leads_to_the_source(settings):
    """A3."""
    save(settings, "card_mart", layer="mart", **reads(
        "card_transaction", "SELECT merchant_account, SUM(signed_amount) AS total FROM src GROUP BY 1", "merchant_account",
        "model"))
    view = lineage.column_view(settings, D, f"{D}.card_mart@mart", "total")
    path = [t["layer"] for t in view["tables"]]
    assert path == ["source", "staging", "datalake", "base", "mart"]
    first = next(t for t in view["tables"] if t["layer"] == "source")
    assert {c["name"] for c in first["columns"]} == {"amount", "transaction_type"}


def test_an_input_filter_and_old_versions_are_followed(settings):
    # A draft: the sample rows of an object with no data have no version dates, so this one cannot be published here
    save(settings, "transit_steps", layer="base", publish=False, **reads(
        "payment_in_transit", "SELECT payment_id, record_effective_date AS valid_from FROM src", "payment_id",
        read="history", filter="transit_status <> 'returned'"))
    g = lineage.graph(settings, D)
    table, lake = f"{D}.transit_steps@base", f"{D}.payment_in_transit@datalake"
    assert comes_from(g, table, "valid_from") == {(lake, "record_effective_date"): "rename"}
    assert [(r.source, r.kind) for r in g.decided_by[table]] == [((lake, "transit_status"), "filter")]


def test_sql_that_cannot_be_followed_is_marked(settings):
    """A4."""
    sql = "SELECT * FROM (PIVOT src ON transit_status USING SUM(amount) GROUP BY payment_id)"
    save(settings, "odd_model", layer="base", publish=False, **reads("payment_in_transit", sql, "payment_id"))
    g = lineage.graph(settings, D)
    table = g.tables[f"{D}.odd_model@base"]
    assert table["problem"] and table["status"] == "draft"
    assert (f"{D}.payment_in_transit@datalake", table["id"]) in g.links
    assert all(c["unknown"] for c in table["columns"] if not c["system"])
    # A model that reads it still knows its own expressions, and is linked
    impact = edit(settings, "payment_in_transit", lambda d: d["columns"].pop())
    assert impact == [{"table": "payment_in_transit", "column": "expected_settlement_date", "change": "removed", "to": None,
                       "models": [], "unclear": ["odd_model"]}]


def test_a_model_whose_input_was_deleted_does_not_stop_the_page(settings):
    save(settings, "orphan", layer="base", **reads("card_transaction", "SELECT src.transaction_id FROM src",
                                                   "transaction_id", "model"))
    local_overrides.hide_model(settings, D, "card_transaction")
    column = lineage.table_view(settings, D, f"{D}.orphan@base")["columns"][0]
    assert column["name"] == "transaction_id" and "card_transaction" in column["unknown"]


def _drop(name):
    def change(data):
        data["columns"] = [c for c in data["columns"] if c["name"] != name]
    return change


def _set(column, **values):
    def change(data):
        next(c for c in data["columns"] if c["name"] == column).update(values)
    return change


def test_removing_a_column_names_the_models_that_use_it(settings):
    """A5 and A8."""
    (got,) = edit(settings, "onetimetransaction", _drop("amount"))
    assert (got["column"], got["change"]) == ("amount", "removed")
    assert [(m["model"], m["layer"], m["rows"]) for m in got["models"]] == [
        ("card_transaction", "base", []), ("merchant_activity", "master", [])]
    assert got["models"][0]["columns"] == ["signed_amount"]
    assert {"total_signed_amount", "eur_amount"} <= set(got["models"][1]["columns"])


def test_a_column_that_only_decides_rows_is_named_too(settings):
    (got,) = edit(settings, "onetimetransaction", _set("updated_at", staging_only=True))
    assert [(m["model"], m["columns"], m["rows"]) for m in got["models"]] == [("merchant_activity", [], ["order"])]


def test_a_window_with_a_name_does_not_hide_a_model(settings):
    save(settings, "newest_per_merchant", **reads("onetimetransaction", """
        SELECT transaction_id, merchant_account FROM (
            SELECT *, ROW_NUMBER() OVER w AS rn FROM src
            WINDOW w AS (PARTITION BY merchant_account ORDER BY created_at DESC)) WHERE rn = 1""", "transaction_id"))
    (got,) = edit(settings, "onetimetransaction", _drop("created_at"))
    assert [(m["model"], m["rows"]) for m in got["models"]] == [("newest_per_merchant", ["order"])]


def test_a_new_name_and_a_new_type_say_what_changed(settings):
    (named,) = edit(settings, "onetimetransaction", _set("amount", name="gross_amount"))
    assert (named["column"], named["change"], named["to"]) == ("amount", "renamed", "gross_amount")
    (typed,) = edit(settings, "onetimetransaction", _set("amount", type="decimal(38,4)"))
    assert (typed["change"], typed["to"]) == ("type", "decimal(38,4)")


@pytest.mark.parametrize("change", [
    _set("amount", description="Another text"),
    lambda d: d["columns"].append({"name": "extra", "source": "extra", "type": "string"}),
])
def test_other_changes_name_nobody(settings, change):
    assert edit(settings, "onetimetransaction", change) == []


def test_a_column_nobody_uses_can_go(settings):
    assert edit(settings, "eft_return", lambda d: d["columns"].pop()) == []


def test_the_map_leaves_out_source_and_staging(settings):
    seen = lineage.overview(settings, D)
    ids = {t["id"] for t in seen["tables"]}
    assert not {t["layer"] for t in seen["tables"]} & {"source", "staging"}
    assert {(x["source"], x["target"]) for x in seen["links"]} >= {(TXN, f"{D}.card_transaction@base")}
    assert all(x["source"] in ids and x["target"] in ids for x in seen["links"])


def test_the_lineage_follows_a_newly_published_version(settings):
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    data = spec.model_dump(mode="json")
    data["build"]["sql"] = data["build"]["sql"].replace("pan.issuer_country", "upper(pan.issuer_country) AS issuer_country")
    modelling.save_model(settings, D, data)
    table = f"{D}.card_transaction@base"
    assert comes_from(lineage.graph(settings, D), table, "issuer_country") == {(PAN, "issuer_country"): "copy"}
    modelling.publish_model(settings, D, "card_transaction")
    assert comes_from(lineage.graph(settings, D), table, "issuer_country") == {(PAN, "issuer_country"): "transform"}


def test_exports_from_the_api_and_the_command_line(settings, tmp_path, monkeypatch, capsys):
    """A9."""
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    text = client.get(f"/api/domains/{D}/lineage/export?format=csv").text
    lines = list(csv.DictReader(io.StringIO(text)))
    g = lineage.graph(settings, D)
    assert len(lines) == len(g.edges)
    signed = [r for r in lines if (r["target_table"], r["target_column"]) == ("card_transaction", "signed_amount")]
    assert {r["source_column"] for r in signed} == {"amount", "transaction_type"} and "CASE" in signed[0]["made_by"]
    data = json.loads(client.get(f"/api/domains/{D}/lineage/export?format=json").text)
    assert data["contract"] == "prism-lineage/v1" and len(data["rows"]) == len(g.rules)
    assert {"source": f"{TXN}.amount", "target": f"{D}.card_transaction@base.signed_amount", "kind": "transform"
            } in data["columns"]
    monkeypatch.setattr("prism.cli.load_settings", lambda *a, **k: settings)
    assert main(["lineage", D]) == 0
    assert capsys.readouterr().out == text


def test_the_api_answers_for_a_table_and_a_column_and_says_what_is_missing(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    base = f"/api/domains/{D}/lineage"
    table = client.get(f"{base}/table", params={"table": TXN}).json()
    amount = next(c for c in table["columns"] if c["name"] == "amount")
    assert {u["column"] for u in amount["used_by"]} >= {"signed_amount", "total_signed_amount"}
    assert {t["layer"] for t in table["map"]["tables"]} >= {"source", "staging", "datalake", "base", "master"}
    pan = next(c for c in client.get(f"{base}/table", params={"table": PAN}).json()["columns"] if c["name"] == "pan_id")
    assert {d["kind"] for d in pan["decides"]} == {"join_key"}
    column = client.get(f"{base}/column", params={"table": TXN, "column": "amount"}).json()
    assert not any(e["kind"] == "system" for e in column["edges"])
    assert client.get(f"{base}/table", params={"table": "nope"}).status_code == 404
    assert client.get(f"{base}/column", params={"table": TXN, "column": "nope"}).status_code == 404
    assert client.get("/api/domains/nope/lineage").status_code == 404
