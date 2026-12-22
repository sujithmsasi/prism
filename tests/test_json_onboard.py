"""Onboarding a JSON object from a sample, and using its child tables across PRISM (D178)."""

from __future__ import annotations

import gzip
import json
import re

import pytest
from fastapi.testclient import TestClient

from data.synthetic.mdm_json import write_mdm
from prism.api.app import create_app
from prism.core import catalog, job_bundle, json_onboard, lifecycle, modelling, navigation, onboard, query, system_renames
from prism.core import json_source
from prism.core.ledger import Ledger
from prism.core.repo_link import DomainRepo
from prism.core.spec import ObjectSpec
from prism.engine.local_iceberg import LocalIcebergEngine

D = "finance_accounting"


def profile(tmp_path, data, name="a.json", **kw):
    path = tmp_path / name
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return json_onboard.profile(path, **kw)


def orders(n=30):
    return [{"no": f"P{i}", "site": {"code": "S1"}, "state": "deleted" if i == 3 else "open",
             "last_updated": 1765843200000 + i, "lines": [{"item": "x", "amount": 1.5}, {"item": "x", "amount": 2}],
             "tags": ["a"]} for i in range(n)]


def test_records_inside_one_big_object_are_found(tmp_path):
    p = profile(tmp_path, {"exported": "2026", "meta": {"a": [1, 2]}, "data": {"orders": orders()}})
    assert (p["records_path"], p["layout"], p["rows"]) == ("$.data.orders", "wrapped", 30)
    columns = {c["header"]: (c["name"], c["type"]) for c in p["columns"]}
    assert columns == {"$.no": ("no", "string"), "$.site.code": ("code", "string"), "$.state": ("state", "string"),
                       "$.last_updated": ("last_updated", "timestamp"), "$.tags": ("tags", "string")}
    assert p["candidate_key"] == ["$.no"] and p["updated_column"] == "last_updated"
    assert p["deleted_when"] == {"path": "$.state", "equals": "deleted"}
    (lines,) = p["child_tables"]
    assert (lines["name"], lines["path"], lines["key"], lines["most_items"]) == ("line", "$.lines", ["item_number"], 2)
    assert p["values"] is None and p["keep"] is None


def test_a_person_can_say_where_the_records_are(tmp_path):
    data = {"sites": [{"code": "S1"}], "orders": orders()}
    assert profile(tmp_path, data)["places"] == ["$", "$.sites", "$.orders"]
    chosen = profile(tmp_path, data, records_path="$.orders")
    assert chosen["rows"] == 30 and chosen["places"] == ["$", "$.sites", "$.orders"]  # the other place can still be picked


def test_the_winner_flag_kinds_and_tables_of_a_customer_export(tmp_path):
    path = write_mdm(tmp_path / "customers_1.jsonl", 200, day=2)
    p = json_onboard.profile(path)
    assert (p["records_path"], p["places"]) == ("$", [])  # a list inside a record is not a place for records
    assert next(c for c in p["columns"] if c["header"] == "$.attributes.Email")["examples"][0].endswith(".c00000001@example.com")
    assert p["values"] == {"winner_flag": "ov", "value_field": "value"}
    assert p["keep"] == {"path": "$.type", "equals": "entityTypes/Individual"}
    assert {t["name"]: t["key"] for t in p["child_tables"]} == {
        "phone": ["phone_uri"], "address": ["address_uri"], "crosswalk": ["crosswalk_uri"]}
    companies = json_onboard.profile(path, kind="entityTypes/Organisation")
    assert companies["rows"] == 4 and [c["header"] for c in companies["columns"]][-1] == "$.attributes.Name"


def test_a_record_with_a_thousand_attributes_is_drafted_whole(tmp_path):
    p = json_onboard.profile(write_mdm(tmp_path / "customers_1.json.gz", 300, layout="array", wide=True))
    tables = {t["name"]: len(t["columns"]) for t in p["child_tables"]}
    assert 40 <= len(tables) <= 58 and {"address", "email", "phone", "preference", "product_price"} <= set(tables)
    assert len(p["columns"]) + sum(tables.values()) > 980 and p["more_columns"] == 0
    draft = json_onboard.draft({**p, "sample": {"name": "customers_1.json.gz"}}, domain=D, system="customer_mdm",
                               obj="customer_wide", owner="team")
    spec = ObjectSpec.model_validate(draft)
    assert len(spec.columns) == len(p["columns"]) > 200


def test_a_group_inside_a_list_item_gives_columns(tmp_path):
    """The geo location of an address is a list too, with one winner. Its values belong to the address."""
    p = json_onboard.profile(write_mdm(tmp_path / "customers_1.json", 60, wide=True))
    address = next(t for t in p["child_tables"] if t["name"] == "address")
    found = {c["header"]: (c["name"], c["type"]) for c in address["columns"]}
    assert found["$.value.GeoLocation.Latitude"] == ("latitude", "decimal(18,6)")
    assert found["$.value.GeoLocation.Longitude"][0] == "longitude"


def test_a_list_inside_a_list_item_becomes_its_own_table(tmp_path):
    data = orders()
    for n, o in enumerate(data):
        o["lines"][0]["taxes"] = [{"rate": 5}, {"rate": 10, "parts": [{"id": f"{n}a"}, {"id": f"{n}b"}]}]
    p = profile(tmp_path, data)
    tables = {t["name"]: t for t in p["child_tables"]}
    assert list(tables) == ["line", "line_tax", "line_tax_part"]
    assert tables["line_tax"]["path"] == "$.lines[].taxes" and tables["line_tax"]["key"] == ["item_number"]
    assert [(c["name"], c["header"]) for c in tables["line_tax"]["columns"]] == [
        ("item_number", "@index"), ("line_item_number", "@parent_index"), ("rate", "$.rate")]
    assert tables["line_tax_part"]["path"] == "$.lines[].taxes[].parts" and tables["line_tax_part"]["most_items"] == 2
    ObjectSpec.model_validate(json_onboard.draft({**p, "sample": {"name": "a.json"}}, domain=D, system="s", obj="o", owner="x"))


def test_a_nested_table_points_to_its_item_by_the_id_of_the_item(tmp_path):
    p = json_onboard.profile(write_mdm(tmp_path / "customers_1.json", 60, wide=True))
    price = next(t for t in p["child_tables"] if t["name"] == "product_price")
    assert price["path"] == "$.attributes.Products[].value.Prices" and price["key"] == ["product_price_uri"]
    assert ("product_uri", "@parent.uri") in {(c["name"], c["header"]) for c in price["columns"]}


def test_columns_over_the_limit_are_counted_not_hidden(tmp_path, monkeypatch):
    monkeypatch.setattr(json_onboard, "MAX_COLUMNS", 3)
    p = profile(tmp_path, [{f"field_{i}": f"{n}" for i in range(5)} | {"rows": [{f"x{i}": i for i in range(4)}]} for n in range(3)])
    assert (len(p["columns"]), p["more_columns"]) == (3, 2)
    (rows,) = p["child_tables"]
    assert (len(rows["columns"]), rows["more_columns"]) == (3, 2)  # the place in the list is a column too


def test_the_first_part_of_a_bigger_file_is_enough(tmp_path):
    whole = write_mdm(tmp_path / "a.json", 200, layout="array").read_bytes()
    (tmp_path / "cut.json").write_bytes(whole[: len(whole) // 2])
    p = json_onboard.profile(tmp_path / "cut.json")
    assert p["cut_off"] and p["rows"] > 50
    (tmp_path / "cut.jsonl.gz").write_bytes(gzip.compress(whole)[:40_000])
    assert json_onboard.profile(tmp_path / "cut.jsonl.gz")["cut_off"]


@pytest.mark.parametrize("text", ["", "a,b\n1,2\n", "[]", '{"a": }'])
def test_a_sample_that_is_not_json_records_says_so(tmp_path, text):
    with pytest.raises(json_onboard.JsonSampleError):
        profile(tmp_path, text)


# Through the API ----------------------------------------------------------------------------------------------

@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


def _call(client, method, url, **kw):
    r = client.request(method, url, **kw)
    assert r.status_code == 200, r.text
    return r.json()


def _onboard(client, obj="party"):
    sample = _call(client, "POST", "/api/samples/synthetic/customer_export")
    draft = _call(client, "POST", "/api/onboard", json={"domain": D, "system": "customer_mdm", "object": obj,
                                                         "sample_id": sample["id"]})
    for step in ("approve", "publish"):
        _call(client, "POST", f"/api/drafts/{draft['id']}/{step}", json={})
    return sample, draft


def test_onboard_approve_publish_and_run(client, settings):
    sample, draft = _onboard(client)
    labels = {c["name"]: c.get("classification") for c in draft["spec"]["columns"]}
    assert labels["email"] and labels["first_name"]
    runs = _call(client, "POST", f"/api/objects/{D}/party/runs", json={"sample": f"upload:{sample['id']}"})
    run = (runs["results"] if isinstance(runs, dict) else runs)[0]
    assert run["status"] == "succeeded", run["message"]
    detail = _call(client, "GET", f"/api/objects/{D}/party")
    assert {t["object"]: t["datalake_rows"] for t in detail["summary"]["child_tables"]} == {
        "party_phone": 430, "party_address": 605, "party_crosswalk": 580}
    rows = _call(client, "GET", f"/api/objects/{D}/party_phone/data?layer=datalake")
    assert rows["total"] == 430 and "phone_number" in rows["columns"]


def test_the_table_list_counts_the_rows_of_the_tables_on_screen(client, settings, loaded):
    """The same numbers as the table below the list: the chosen layer and engine, closed versions too."""
    for layer in ("staging", "datalake"):
        counts = _call(client, "GET", f"/api/objects/{D}/customer/row-counts?layer={layer}")["rows"]
        assert set(counts) == {"customer", *(c.object for c in loaded.child_specs())}
        for table, rows in counts.items():
            shown = _call(client, "GET", f"/api/objects/{D}/{table}/data?layer={layer}")
            assert rows == shown["total"] > 0, (layer, table)
    # Nothing ran on Spark, so its tables have no rows, whatever the local tables hold.
    spark = _call(client, "GET", f"/api/objects/{D}/customer/row-counts?layer=datalake&engine=spark")["rows"]
    assert set(spark.values()) == {0}
    assert client.get(f"/api/objects/{D}/customer/row-counts?layer=gold").status_code == 404
    assert client.get(f"/api/objects/{D}/nope/row-counts").status_code == 404


def test_a_table_not_made_yet_has_no_rows_and_a_broken_one_has_no_number(settings, monkeypatch):
    from prism.engine import local_iceberg, spark_iceberg

    spec = catalog.load_object(settings, D, "customer")
    for engine in ("local", "spark"):
        assert set(catalog.row_counts(settings, spec, "datalake", engine).values()) == {0}

    def broken(self_or_settings, spec_or_layer, layer_or_name):
        name = getattr(spec_or_layer, "table_name", layer_or_name)
        if name.endswith("_phone"):
            raise FileNotFoundError(name)
        return 7

    monkeypatch.setattr(local_iceberg.LocalTableCounts, "count", broken)
    monkeypatch.setattr(spark_iceberg, "count_spark_layer", broken)
    for engine in ("local", "spark"):
        counts = catalog.row_counts(settings, spec, "datalake", engine)
        assert "customer_phone" not in counts and counts["customer"] == counts["customer_address"] == 7


def test_the_first_part_of_a_large_file_is_a_sample_but_not_a_run_option(client, settings):
    body = b'[{"id": 1, "a": "x"}, {"id": 2, "a": "y"}, {"id": 3, "a'
    sample = _call(client, "POST", "/api/samples/upload?filename=customers_9.json&partial=true", content=body)
    assert _call(client, "GET", f"/api/samples/{sample['id']}/profile")["rows"] == 2
    options = catalog.run_options(settings, catalog.load_object(settings, D, "customer"))
    assert [o["value"] for o in options] == ["landed", "mdm_day1", "mdm_day2", "mdm_large"]
    r = client.post("/api/samples/upload?filename=a.zip&partial=true", content=body)
    assert r.status_code == 422


# Across PRISM -------------------------------------------------------------------------------------------------

@pytest.fixture
def loaded(settings):
    spec = catalog.load_object(settings, D, "customer")
    for sample in ("mdm_day1", "mdm_day2"):
        (run,) = catalog.run_object(settings, spec, sample=sample)
        assert run["status"] == "succeeded", run["message"]
    return spec


def test_child_tables_can_be_queried_and_used_in_a_model(settings, loaded):
    names = {t["name"] for t in query.list_tables(settings, D)["tables"]}
    assert "datalake.fin_customer_mdm_customer_address" in names
    out = query.run_query(settings, D, query.starter(settings, D, object="customer_address")["sql"])
    assert out["rows"]
    picks = {o["ref"]: o for o in modelling.input_catalog(settings, D)["objects"]}
    assert picks["customer_phone"]["key"] == ["customer_uri", "phone_uri"]
    assert picks["customer_phone"]["data"] == "datalake"


def test_the_batch_query_finds_the_rows_of_every_part(settings, loaded):
    batch = catalog.runs_for(settings, loaded)[-1]["batch_id"]
    assert f"LIKE '{batch}%'" in query.starter(settings, D, object="customer", batch_id=batch)["sql"]


def test_pages_show_the_object_once_and_find_child_columns(settings, loaded):
    page = navigation.source_system_page(settings, D, "customer_mdm")
    assert [o["object"] for o in page["objects"]] == ["customer"] and len(page["runs"]) == 2
    assert any(h.get("column") == "postal_code" for h in navigation.search(settings, "postal_code"))


def test_a_new_attribute_becomes_a_column_when_reviewed(settings, loaded):
    (event,) = catalog.schema_events_for(settings, loaded)
    assert event["added"] == ["$.attributes.LoyaltyTier"] and event["actions"]["review"]
    draft = catalog.start_draft(settings, D, "customer", source_event=event["batch_id"])
    assert draft["spec"]["columns"][-1]["name"] == "loyalty_tier"
    ObjectSpec.model_validate(draft["spec"])


def test_renaming_the_system_keeps_child_tables_and_what_was_loaded(settings, loaded):
    system_renames.rename_system(settings, D, "customer_mdm", "party_hub")
    spec = catalog.load_object(settings, D, "customer")
    with catalog.engine_session(settings) as e:
        assert e.count_current(spec.child_spec("address")) > 0
    run = catalog.run_object(settings, spec, force=True)[-1]
    assert run["json"]["unchanged"] == 0 and run["rows"]["datalake_inserted"] == 0  # forced: read again, no new rows


def test_delete_removes_child_tables_runs_and_the_index(settings, loaded):
    catalog.delete_object(settings, D, "customer")
    assert not [r for r in Ledger(settings.warehouse).runs() if r["object"] == "customer"]
    with catalog.engine_session(settings) as e:
        assert not [t for t in e.catalog.list_tables("datalake") if "customer_mdm" in t[-1]]
    assert not list((settings.warehouse / "_prism" / "json_index").glob("*"))


def test_an_object_cannot_take_the_name_of_a_child_table(settings):
    sample = onboard.synthetic_sample(settings, "customer_export")
    with pytest.raises(lifecycle.LifecycleError, match="already the address table"):
        catalog.onboard_draft(settings, D, "customer_mdm", "customer_address", sample["id"])


def test_change_labels_name_the_child_table():
    from tests.test_json_source import ORDER, order_spec

    old = order_spec()
    columns = ORDER["child_tables"][0]["columns"]
    new = order_spec(child_tables=[{**ORDER["child_tables"][0], "columns": columns[:2]},
                                   {**ORDER["child_tables"][0], "name": "fee", "path": "$.fees"}])
    change = catalog.classify_change(old, new)
    assert change["breaking"] == ["child table line: column amount removed or renamed"]
    assert change["compatible"] == ["new child table fee"]


def test_publish_says_no_release_can_load_json_yet(settings, loaded):
    bundle = job_bundle.render(settings, loaded, DomainRepo(repo="a/b", lumen_version="0.3.1"))
    assert bundle.adapter == "json_split" and not bundle.publishable
    assert "cannot be published" in bundle.warnings[0]
    other = job_bundle.render(settings, loaded, DomainRepo(repo="a/b"), adapter="glue_spark")
    assert not other.publishable and "cannot open JSON files" in other.warnings[0]


# Command line -------------------------------------------------------------------------------------------------

def test_split_a_file_from_the_command_line_without_a_spec(tmp_path, capsys):
    from prism.cli import main

    for day in ("1", "2"):
        file = str(tmp_path / f"d{day}.json.gz")
        assert main(["json-sample", "--out", file, "--mb", "3", "--day", day, "--layout", "wrapped"]) == 0
        assert main(["json-split", file, "--out", str(tmp_path / f"parts{day}"), "--part-records", "50",
                     "--index", str(tmp_path / "seen.db")]) == 0
    out = capsys.readouterr().out
    assert "$.entities (wrapped)" in out and "key          $.uri" in out
    assert "0 unchanged" in out and len(list((tmp_path / "parts1").iterdir())) > 2
    counts = [re.search(r"([\d,]+): ([\d,]+) new or changed, ([\d,]+) unchanged", o).groups()
              for o in out.split("wrote")[1:]]
    assert counts[0][2] == "0" and int(counts[1][2]) > int(counts[1][1]) > 0
    (tmp_path / "bad.json").write_text("nope")
    assert main(["json-split", str(tmp_path / "bad.json"), "--out", str(tmp_path / "p")]) == 1


def test_a_group_in_one_item_and_a_list_in_another_stay_a_list(tmp_path):
    file = tmp_path / "mixed.json"
    file.write_text(json.dumps([
        {"no": "1", "nm": [{"value": "a", "ov": True}],
         "addr": [{"id": 1, "a": {"geo": [{"value": {"lat": 1}, "ov": True}]}}, {"id": 2, "a": [{"x": 1}]}]},
        {"no": "2", "addr": []}]))
    found = json_onboard.profile(file)
    assert [t["path"] for t in found["child_tables"]][0] == "$.addr"


# A choice for each list ---------------------------------------------------------------------------------------

LISTS = [{"no": f"P{i}", "tags": ["a", "b"], "grid": [[1, 2], [3]], "mix": [{"a": 1}, 5], "none": [],
          "lines": [{"item": "x", "taxes": [{"rate": 1}, {"rate": 2}]}, {"item": "y"}]} for i in range(6)]


def _spec(found, **over):
    return ObjectSpec.model_validate({**json_onboard.draft({**found, "sample": {"name": "a.json"}}, domain=D,
                                                           system="buying", obj="po", owner="x"), **over})


def _load(settings, spec, file):
    engine = LocalIcebergEngine(settings)
    run = json_source.run_json_file(settings, spec, engine, file)
    assert run["status"] == "succeeded", run["message"]
    rows = {t.object: engine.read_table(t, "datalake") for t in (spec, *spec.child_specs())}
    engine.close()
    return rows


def test_a_list_of_objects_becomes_a_table_and_any_other_list_one_column(tmp_path):
    p = profile(tmp_path, LISTS)
    assert {x["path"]: (x["choice"], x["objects"], x["most_items"]) for x in p["lists"]} == {
        "$.tags": ("text", False, 2), "$.grid": ("text", False, 2), "$.mix": ("text", False, 2),
        "$.lines": ("table", True, 2), "$.lines[].taxes": ("table", True, 2)}
    assert [t["path"] for t in p["child_tables"]] == ["$.lines", "$.lines[].taxes"]
    assert "$.none" not in p["attributes"]  # so its first items are flagged


def test_every_list_can_be_a_table(settings, tmp_path):
    p = profile(tmp_path, LISTS, lists={"*": "table"})
    rows = _load(settings, _spec(p), tmp_path / "a.json")
    assert {k: len(v) for k, v in rows.items()} == {"po": 6, "po_tag": 12, "po_grid": 12, "po_mix": 12, "po_line": 12,
                                                    "po_line_tax": 12}
    first = [r for r in rows["po_grid"] if r["no"] == "P0"]
    assert sorted((r["item_number"], r["value"]) for r in first) == [(1, "[1,2]"), (2, "[3]")]
    assert sorted(r["value"] for r in rows["po_mix"] if r["no"] == "P0") == ["5", '{"a":1}']


def test_a_list_can_stay_as_text_or_be_left_out(settings, tmp_path):
    p = profile(tmp_path, LISTS, lists={"$.lines": "text", "$.tags": "leave_out"})
    assert p["child_tables"] == [] and "$.tags" in p["attributes"]
    (row, *_) = _load(settings, _spec(p), tmp_path / "a.json")["po"]
    assert json.loads(row["lines"]) == LISTS[0]["lines"] and "tags" not in row
    inner = profile(tmp_path, LISTS, lists={"$.lines[].taxes": "text"})
    rows = _load(settings, _spec(inner, object="po2"), tmp_path / "a.json")["po2_line"]
    assert {r["taxes"] for r in rows} == {'[{"rate":1},{"rate":2}]', None}


def test_text_of_a_list_with_a_winner_keeps_all_of_it(settings, tmp_path):
    path = write_mdm(tmp_path / "customers_1.jsonl", 30)
    p = json_onboard.profile(path, lists={"*": "text"})
    assert p["child_tables"] == []
    rows = _load(settings, _spec(p), path)["po"]
    address = next(json.loads(r["address"]) for r in rows if r["address"])
    assert {"uri", "ov", "value"} <= set(address[0])


def test_one_item_without_a_list_is_a_list_of_one(settings, tmp_path):
    data = [{"no": f"P{i}", "phone": {"no": "1", "use": "home"} if i % 2 else [{"no": "1"}, {"no": "2"}],
             "tag": "a" if i % 2 else ["a", "b"]} for i in range(6)]
    p = profile(tmp_path, data)
    assert [c["header"] for c in p["columns"]] == ["$.no", "$.tag"]
    rows = _load(settings, _spec(p), tmp_path / "a.json")
    assert len(rows["po_phone"]) == 9 and {r["use"] for r in rows["po_phone"]} == {"home", None}
    assert {r["tag"] for r in rows["po"]} == {"a", '["a","b"]'}


def test_a_file_that_is_one_record(settings, tmp_path):
    data = {"no": "P1", "lines": [{"item": "x"}, {"item": "y"}]}
    p = profile(tmp_path, data)
    assert p["records_path"] == "$.lines" and p["places"] == ["$", "$.lines"]
    p = profile(tmp_path, data, records_path="$")
    rows = _load(settings, _spec(p), tmp_path / "a.json")
    assert (len(rows["po"]), len(rows["po_line"])) == (1, 2)


def test_choices_reach_the_draft_and_the_editor_finds_the_other_lists(client):
    sample = _call(client, "POST", "/api/samples/upload?filename=pos_1.json", content=json.dumps(LISTS).encode())
    choice = {"lists": {"$.lines": "text"}}
    assert _call(client, "POST", f"/api/samples/{sample['id']}/json-profile", json=choice)["child_tables"] == []
    draft = _call(client, "POST", "/api/onboard", json={"domain": D, "system": "customer_mdm", "object": "po",
                                                         "sample_id": sample["id"], **choice})
    assert draft["spec"]["child_tables"] == []
    found = _call(client, "GET", f"/api/drafts/{draft['id']}/json-lists")
    assert found["file"] == "pos_1.json"
    assert [x["path"] for x in found["lists"]] == ["$.tags", "$.grid", "$.mix", "$.lines", "$.lines[].taxes"]
    spec = {**draft["spec"], "child_tables": [x["table"] for x in found["lists"]]}
    assert len(ObjectSpec.model_validate(spec).child_specs()) == 5
    bad = client.post(f"/api/samples/{sample['id']}/json-profile", json={"lists": {"$.lines": "x"}})
    assert bad.status_code == 422


def test_a_table_added_later_fills_from_the_next_file(settings, tmp_path):
    text = _spec(profile(tmp_path, LISTS, lists={"*": "text"}))
    assert len(_load(settings, text, tmp_path / "a.json")["po"]) == 6
    split = _spec(profile(tmp_path, [*LISTS[1:], {**LISTS[0], "no": "P9"}], name="b.json"), spec_version=2)
    rows = _load(settings, split, tmp_path / "b.json")
    assert {r["no"] for r in rows["po_line"]} == {"P1", "P2", "P3", "P4", "P5", "P9"}
    assert len({r["no"] for r in rows["po"] if r["latest_row_indicator"] == "Y"}) == 7
