"""PRISM's own columns are one fixed list (D182): the same names in the same places for every source type and both
engines, with names that can change on the Standards page, and source columns that can stay in staging only."""

from datetime import datetime, timedelta, timezone

import pyarrow as pa
import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import catalog, job_bundle, lifecycle, modelling, standard_columns
from prism.core.config import load_settings
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec
from prism.engine.local_iceberg import LocalIcebergEngine, LocalTableCounts
from tests.conftest import payment_term_spec
from tests.test_datalake_scd2 import rows

D = "finance_accounting"
T0 = datetime(2026, 11, 1, tzinfo=timezone.utc)
LOAD = ["batch_id", "load_timestamp", "record_hash", "op_type", "schema_version", "source_file", "etl_business_date"]
HISTORY = ["record_effective_date", "record_expiration_date", "latest_row_indicator"]


def names(engine, spec, layer="datalake"):
    return [f.name for f in engine.table(spec, layer).schema().fields]


@pytest.fixture
def engine(settings):
    e = LocalIcebergEngine(settings)
    yield e
    e.close()


# One list ---------------------------------------------------------------------------------------------------------

def test_every_seeded_object_and_child_table_has_the_same_standard_columns_in_the_same_places(settings, engine):
    seen = set()
    for domain in catalog.list_domains(settings):
        for spec in catalog.live_tables(settings, domain["domain"]):
            seen.add(spec.source.connector)
            own = [c.name for c in spec.columns if c.name != "parent_key_hash"]
            link = ["parent_key_hash"] if len(own) < len(spec.columns) else []
            assert engine.schema(spec, "staging").names == [*link, *own, *LOAD], spec.object
            history = HISTORY if spec.datalake.history == "scd2" else []
            assert engine.schema(spec, "datalake").names == ["key_hash", *link, *own, *LOAD, "load_date", *history]
    assert {"file_csv", "file_json", "jdbc", "cdc"} <= seen


def test_an_append_only_datalake_has_the_key_hash_too(settings, engine):
    spec = payment_term_spec(datalake={"history": "append"})
    engine.merge_datalake(spec, rows(spec, settings, {1: "A"}), T0)
    assert names(engine, spec) == ["key_hash", "payment_term_id", "term_code", "days_due", "updated_at", *LOAD, "load_date"]
    assert engine.read_table(spec, "datalake")[0]["key_hash"]


def test_moves_give_the_wanted_order_with_few_steps():
    assert standard_columns.moves(["a", "b", "x", "n"], ["a", "b", "n", "x"]) == [("n", "b")]
    assert standard_columns.moves(["a", "k"], ["k", "a"]) == [("k", None)]
    assert standard_columns.moves(["a", "b"], ["a", "b"]) == []


def older_table(engine, spec, layer, order):
    """A table as an earlier PRISM made it: the same columns in another order."""
    schema = engine.schema(spec, layer)
    return engine.catalog.create_table(f"{layer}.{spec.table_name}", schema=pa.schema([schema.field(n) for n in order]))


def test_an_older_table_gets_the_standard_order_and_keeps_its_rows(settings, engine):
    spec = payment_term_spec(load_mode="incremental_file")
    own = ["payment_term_id", "term_code", "days_due", "updated_at"]
    order = ["payment_term_id", "key_hash", *own[1:3], *LOAD, "load_date", *HISTORY, "updated_at"]
    tbl = older_table(engine, spec, "datalake", order)
    row = {**rows(spec, settings, {1: "A"})[0], "load_date": T0.date(), "key_hash": "k", **engine._version(T0, None, True)}
    tbl.append(pa.Table.from_pylist([row], schema=tbl.schema().as_arrow()))
    shown = engine.load_arrow("datalake", spec.table_name)  # read before the next load: already in order
    assert shown.column_names == ["key_hash", "payment_term_id", "term_code", "days_due", "updated_at", *LOAD, "load_date", *HISTORY]
    assert names(engine, spec) == shown.column_names
    assert engine.read_table(spec, "datalake")[0] == {**{n: None for n in shown.column_names}, **row}


def test_a_new_source_column_goes_after_the_source_columns(settings, engine):
    old = payment_term_spec(load_mode="incremental_file")
    engine.merge_datalake(old, rows(old, settings, {1: "A"}), T0)
    data = old.model_dump(mode="json")
    data["columns"].insert(1, {"name": "region", "source": "region", "type": "string"})
    new = ObjectSpec.model_validate(data)
    got = names(engine, new)
    assert got[:7] == ["key_hash", "payment_term_id", "term_code", "days_due", "updated_at", "region", "batch_id"]
    assert engine.read_table(new, "datalake")[0]["term_code"] == "A"


# Names ------------------------------------------------------------------------------------------------------------

def client(settings):
    return TestClient(create_app(settings))


def test_the_standards_page_lists_every_column(settings):
    got = client(settings).get("/api/settings/standards").json()
    assert got["editable"] is True
    by_id = {c["id"]: c for c in got["columns"]}
    assert by_id["effective_from"]["name"] == "record_effective_date"
    assert by_id["effective_from"]["only"] == "history" and by_id["effective_from"]["can_rename"]
    assert by_id["key_hash"]["can_rename"] is False and by_id["key_hash"]["layers"] == ["datalake", "base"]
    assert all(c["meaning"].endswith(".") for c in got["columns"])


def test_a_new_name_reaches_old_tables_reads_and_the_next_start(settings, engine):
    spec = payment_term_spec(load_mode="incremental_file")
    engine.write_staging(spec, rows(spec, settings, {1: "A", 2: "B"}))
    engine.merge_datalake(spec, rows(spec, settings, {1: "A", 2: "B"}), T0)
    api = client(settings)
    saved = api.put("/api/settings/standards", json={"values": {"batch_id": "load_batch", "is_current": "is_latest"}})
    assert saved.status_code == 200, saved.text
    by_id = {c["id"]: c for c in saved.json()["columns"]}
    assert (by_id["batch_id"]["name"], by_id["batch_id"]["earlier"]) == ("load_batch", ["batch_id"])

    counts = LocalTableCounts(settings)  # pages count before any load
    assert (counts.count(spec, "datalake"), counts.count_current(spec)) == (2, 2)
    counts.close()
    before = engine.load_arrow("datalake", spec.table_name)
    assert "load_batch" in before.column_names and "batch_id" not in before.column_names

    t1 = T0 + timedelta(days=1)
    changed = engine.merge_datalake(spec, rows(spec, settings, {1: "A2", 2: "B"}, t1), t1)
    assert (changed.inserted, changed.updated, changed.skipped) == (0, 1, 1)
    data = engine.read_table(spec, "datalake")
    assert len(data) == 3 and "batch_id" not in data[0]
    assert sorted((r["term_code"], r["is_latest"], r["load_batch"]) for r in data) == [
        ("A", "N", "b01"), ("A2", "Y", "b02"), ("B", "Y", "b01")]
    assert "load_batch" in names(engine, spec, "staging")

    again = load_settings(settings.root)  # settings.local.yaml, read when PRISM starts
    assert again.col("batch_id") == "load_batch" and again.scd2("is_current") == "is_latest"
    assert again.earlier_columns == {"batch_id": ["batch_id"], "is_current": ["latest_row_indicator"]}


def test_a_name_can_change_twice_and_go_back(settings, engine):
    spec = payment_term_spec(load_mode="incremental_file")
    engine.merge_datalake(spec, rows(spec, settings, {1: "A"}), T0)
    for new in ("load_batch", "batch_ref"):
        standard_columns.apply_names(settings, {"batch_id": new})
    assert "batch_ref" in names(engine, spec)
    standard_columns.apply_names(settings, {"batch_id": "batch_id"})
    assert names(engine, spec)[5] == "batch_id" and engine.read_table(spec, "datalake")[0]["batch_id"] == "b01"


def test_the_latest_row_mark_can_be_named_is_current_and_changed_again(settings, engine):
    spec = payment_term_spec(load_mode="incremental_file")
    t1, t2 = T0 + timedelta(days=1), T0 + timedelta(days=2)
    engine.merge_datalake(spec, rows(spec, settings, {1: "A"}), T0)
    standard_columns.apply_names(settings, {"is_current": "is_current"})
    engine.merge_datalake(spec, rows(spec, settings, {1: "B"}, t1), t1)
    standard_columns.apply_names(settings, {"is_current": "is_latest"})
    assert engine.merge_datalake(spec, rows(spec, settings, {1: "B"}, t2), t2).skipped == 1
    assert sorted((r["term_code"], r["is_latest"]) for r in engine.read_table(spec, "datalake")) == [
        ("A", "N"), ("B", "Y")]


def test_a_source_column_can_take_a_name_a_load_column_had_before(settings, engine):
    """The table has the load column under its old name. It is renamed before the source column is added, so old rows
    keep the file they came from and are blank in the new column."""
    spec = payment_term_spec(load_mode="incremental_file")
    t1 = T0 + timedelta(days=1)
    engine.merge_datalake(spec, rows(spec, settings, {1: "A"}), T0)
    standard_columns.apply_names(settings, {"source_file": "landing_file"})
    data = spec.model_dump(mode="json")
    data["columns"].append({"name": "source_file", "source": "source_file", "type": "string"})
    assert catalog.preview_spec(data, None, settings)["valid"]
    wider = ObjectSpec.model_validate(data)
    batch = [{**r, "source_file": "from the source"} for r in rows(wider, settings, {1: "B"}, t1)]
    for r in batch:
        r["landing_file"] = "f2.csv"
    engine.merge_datalake(wider, batch, t1)
    assert sorted((r["term_code"], r["source_file"], r["landing_file"]) for r in engine.read_table(wider, "datalake")) == [
        ("A", None, "f.csv"), ("B", "from the source", "f2.csv")]


def test_a_source_column_cannot_take_a_name_a_history_column_had_before(settings):
    standard_columns.apply_names(settings, {"is_current": "is_latest"})
    data = payment_term_spec().model_dump(mode="json")
    data["columns"].append({"name": "latest_row_indicator", "source": "latest", "type": "string"})
    got = catalog.preview_spec(data, None, settings)
    assert not got["valid"] and "latest_row_indicator" in got["errors"][0]["msg"]


@pytest.mark.parametrize("values", [
    {"effective_from": "record_expiration_date", "effective_to": "record_effective_date"},  # swapped
    {"batch_id": "load_id", "record_hash": "batch_id"},                                      # taken over
])
def test_a_standard_column_cannot_take_the_name_of_another_one(settings, values):
    got = client(settings).put("/api/settings/standards", json={"values": values})
    assert got.status_code == 422 and "another standard column" in got.json()["detail"]


def test_a_standard_column_cannot_take_a_name_another_one_had_before(settings):
    api = client(settings)
    assert api.put("/api/settings/standards", json={"values": {"batch_id": "load_ref"}}).status_code == 200
    assert api.put("/api/settings/standards", json={"values": {"batch_id": "load_id"}}).status_code == 200
    got = api.put("/api/settings/standards", json={"values": {"source_file": "load_ref"}})
    assert got.status_code == 422 and "another standard column" in got.json()["detail"]
    assert api.put("/api/settings/standards", json={"values": {"batch_id": "load_ref"}}).status_code == 200


def test_a_standard_column_cannot_take_the_name_of_a_column_a_spec_had_before(settings):
    """The column is gone from the spec, but its values are still in the table."""
    first = catalog.load_object(settings, D, "paninfo")
    data = first.model_dump(mode="json")
    wider = {**data, "columns": [*data["columns"], {"name": "old_note", "source": "old_note", "type": "string"}]}
    lifecycle.publish_local(settings, wider, first, {"note": "test"})
    lifecycle.publish_local(settings, data, catalog.load_object(settings, D, "paninfo"), {"note": "test"})
    gone = "old_note"
    assert gone not in [c.name for c in catalog.load_object(settings, D, "paninfo").columns]
    got = client(settings).put("/api/settings/standards", json={"values": {"batch_id": gone}})
    assert got.status_code == 422 and f"The object paninfo had a source column named {gone}" in got.json()["detail"]


@pytest.mark.parametrize("values, message", [
    ({"batch_id": "Batch Id"}, "is not a column name PRISM can use"),
    ({"batch_id": ""}, "is not a column name PRISM can use"),
    ({"batch_id": "record_hash"}, "cannot have the same name"),
    ({"batch_id": "updated_ts"}, "cannot have the same name"),
    ({"batch_id": "merchant_account"}, "already has a source column named merchant_account"),
    ({"key_hash": "hash_key"}, "cannot be changed"),
])
def test_a_name_that_cannot_work_is_refused(settings, values, message):
    got = client(settings).put("/api/settings/standards", json={"values": values})
    assert got.status_code == 422 and message in got.json()["detail"]
    assert settings.col("batch_id") == "batch_id"


def test_names_are_read_only_when_settings_are_locked(settings):
    (settings.root / "config.yaml").write_text("settings: {ui_editable: false}\n", encoding="utf-8")
    api = client(settings)
    assert api.get("/api/settings/standards").json()["editable"] is False
    assert api.put("/api/settings/standards", json={"values": {"batch_id": "load_batch"}}).status_code == 403


def test_a_source_column_with_a_standard_name_is_refused_in_plain_words(settings):
    data = payment_term_spec().model_dump(mode="json")
    data["columns"].append({"name": "load_date", "source": "load_date", "type": "date"})
    got = catalog.preview_spec(data, None, settings)
    assert not got["valid"]
    assert got["errors"][0]["msg"] == ("PRISM adds a column named load_date to every table. Give the source column "
                                       "another name.")
    data["columns"][-1]["name"] = "created_ts"  # only the base table has one, and base is off
    assert catalog.preview_spec(data, None, settings)["valid"]
    data["base"]["enabled"] = True
    assert not catalog.preview_spec(data, None, settings)["valid"]


# Columns that stay in staging ---------------------------------------------------------------------------------------

def leaving_out(spec, *left_out):
    data = spec.model_dump(mode="json")
    for table in (data, *data["child_tables"]):
        for c in table["columns"]:
            c["staging_only"] = c["name"] in left_out
    return ObjectSpec.model_validate(data)


def test_a_left_out_column_is_in_staging_and_not_in_the_datalake_or_base(settings, engine):
    spec = leaving_out(payment_term_spec(load_mode="incremental_file", base={"enabled": True}), "days_due")
    batch = rows(spec, settings, {1: "A"})
    engine.write_staging(spec, batch)
    engine.merge_datalake(spec, batch, T0)
    engine.merge_base(spec, batch, T0)
    assert engine.read_table(spec, "staging")[0]["days_due"] == 30
    assert "days_due" not in names(engine, spec) and "days_due" not in names(engine, spec, "base")


def test_leaving_out_a_column_later_keeps_its_old_values_and_blanks_new_ones(settings, engine):
    spec = payment_term_spec(load_mode="incremental_file")
    engine.merge_datalake(spec, rows(spec, settings, {1: "A", 2: "B"}), T0)
    later, t1 = leaving_out(spec, "days_due"), T0 + timedelta(days=1)
    engine.merge_datalake(later, rows(later, settings, {1: "A2"}, t1), t1)
    got = {(r["term_code"], r["latest_row_indicator"]): r["days_due"] for r in engine.read_table(later, "datalake")}
    assert got == {("A", "N"): 30, ("B", "Y"): 30, ("A2", "Y"): None}


def test_a_change_only_in_a_left_out_column_adds_no_version(settings, tmp_path):
    from prism.connectors.file_csv import land_file
    from prism.core.pipeline import run_file

    data = payment_term_spec().model_dump(mode="json", exclude={"source"})
    data["source"] = {"system": "aps", "connector": "file_csv", "location": "aps/terms", "file_pattern": "terms_*.csv"}
    spec = leaving_out(ObjectSpec.model_validate(data), "days_due")
    engine = LocalIcebergEngine(settings)
    try:
        results = []
        for i, days in enumerate((30, 45)):
            f = tmp_path / f"terms_{i}.csv"
            f.write_text(f"payment_term_id,term_code,days_due,updated_at\n1,A,{days},2026-11-01 00:00:00\n")
            results.append(run_file(settings, spec, land_file(settings, spec, f), engine, now=T0 + timedelta(days=i)))
        assert [r.status for r in results] == ["succeeded", "succeeded"]
        assert results[1].rows["datalake_skipped"] == 1 and engine.count(spec, "datalake") == 1
        assert engine.read_table(spec, "staging")[0]["days_due"] == 45  # staging has the new value
    finally:
        engine.close()


def test_child_tables_leave_columns_out_too(settings, engine):
    spec = catalog.load_object(settings, D, "customer")
    child = spec.child_tables[0]
    name = next(c.name for c in child.columns if c.name not in child.key)
    table = leaving_out(spec, name).child_spec(child.name)
    assert name in engine.schema(table, "staging").names
    assert name not in engine.schema(table, "datalake").names


@pytest.mark.parametrize("over, left_out, message", [
    ({}, "payment_term_id", "it is part of the key"),
    ({"datalake": {"effective_date": "column", "effective_date_column": "updated_at"}}, "updated_at",
     "it dates each version of a row"),
])
def test_columns_the_datalake_needs_cannot_be_left_out(over, left_out, message):
    with pytest.raises(ValidationError, match=message):
        leaving_out(payment_term_spec(**over), left_out)


def test_cdc_order_and_the_payout_test_columns_cannot_be_left_out(settings, spec):
    cdc = catalog.load_object(settings, D, "payment_in_transit")
    with pytest.raises(ValidationError, match="it puts the changes in order"):
        leaving_out(cdc, cdc.source.sequence_column)
    data = spec.model_dump(mode="json")
    data["base"]["enabled"] = True
    with pytest.raises(ValidationError, match="the test batch_balances_to_payout reads it from the base table"):
        leaving_out(ObjectSpec.model_validate(data), "net_debit")


def test_the_flag_is_written_only_when_it_is_on(spec):
    assert "staging_only" not in dump_object_spec(spec)
    on = leaving_out(payment_term_spec(), "days_due")
    text = dump_object_spec(on)
    assert text.count("staging_only: true") == 1
    assert ObjectSpec.model_validate(yaml.safe_load(text)) == on


def test_the_change_is_breaking_one_way_and_compatible_back():
    spec = payment_term_spec()
    out = leaving_out(spec, "days_due", "term_code")
    change = catalog.classify_change(spec, out)
    effect = "rows already in the datalake keep their values, and the next load adds a new version of each row it brings"
    assert change["breaking"] == ["2 columns (term_code, days_due) no longer go to the datalake", effect]
    assert catalog.classify_change(out, spec) == {
        "kind": "compatible", "breaking": [], "compatible": [
            "2 columns (term_code, days_due) now go to the datalake", effect]}


def test_models_do_not_see_a_left_out_column(settings, monkeypatch):
    spec = leaving_out(payment_term_spec(), "days_due")
    monkeypatch.setattr(catalog, "load_table_spec", lambda *a: spec)
    monkeypatch.setattr(catalog, "live_tables", lambda *a: [spec])
    assert [c["name"] for c in modelling.input_catalog(settings, D)["objects"][0]["columns"]] == [
        "payment_term_id", "term_code", "updated_at"]
    inp = modelling.ModelInput(ref="payment_term", alias="p", kind="object")
    assert "days_due" not in [c["name"] for c in modelling._columns_of(settings, D, inp)[0]]
    assert "days_due" not in modelling._input_schema(settings, D, inp).names
    assert "days_due" not in modelling.sample_input(settings, spec.in_datalake()).column_names


@pytest.mark.parametrize("read", ["current", "history"])
def test_a_model_does_not_get_old_values_of_a_left_out_column(settings, engine, read):
    whole = payment_term_spec(load_mode="incremental_file")
    engine.merge_datalake(whole, rows(whole, settings, {1: "A"}), T0)
    spec, con = leaving_out(whole, "days_due"), modelling._connect()
    table, missing = modelling._object_rows(con, spec, engine.load_arrow("datalake", spec.table_name), read, settings)
    con.close()
    assert "days_due" not in table.column_names and missing == []


def test_publish_waits_for_the_lumen_release_that_can_do_it(settings, spec):
    held = leaving_out(payment_term_spec(), "days_due")
    said = job_bundle.staging_only_reason(settings, [spec, held], "0.3.0")
    assert "payment_term stay in staging only" in said and "from release 0.4.0" in said
    assert job_bundle.staging_only_reason(settings, [held], "0.4.0") is None
    assert job_bundle.staging_only_reason(settings, [spec], "0.1.0") is None
    repo = job_bundle.DomainRepo(repo="example/finance", lumen_version="0.3.0")
    bundle = job_bundle.render(settings, held, repo)
    assert not bundle.publishable and said in bundle.warnings
    assert job_bundle.render(settings, held, repo, lumen_version="0.4.0").publishable
