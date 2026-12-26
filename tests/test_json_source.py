"""JSON files loaded into the object's table and its child tables, part by part (D178)."""

from __future__ import annotations

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest
from pydantic import ValidationError

from data.synthetic.mdm_json import write_files, write_mdm
from prism.connectors.file_json.flatten import FlattenError, table_plans
from prism.core import catalog, json_source, run_log
from prism.core.config import Settings
from prism.core.ledger import Ledger
from prism.core.spec import ObjectSpec
from prism.core.spec_io import dump_object_spec, load_object_spec
from prism.engine.local_iceberg import LocalIcebergEngine
from tests.conftest import REPO

CUSTOMER = REPO / "specs" / "finance_accounting" / "customer_mdm" / "customer.yaml"
T0 = datetime(2026, 12, 20, 6, 0, tzinfo=timezone.utc)

ORDER = {
    "domain": "finance_accounting", "object": "purchase_order", "owner": "domain owner",
    "source": {"system": "buying", "connector": "file_json", "location": "landing/finance_accounting/buying/",
               "file_pattern": "*.json", "records_path": "$.orders",
               "deleted_when": {"path": "$.state", "equals": ["cancelled", "void"]}},
    "load_mode": "incremental_file",
    "columns": [{"name": "order_no", "source": "$.no", "type": "string", "required": True},
                {"name": "state", "source": "$.state", "type": "string"},
                {"name": "site_code", "source": "$.site.code", "type": "string"},
                {"name": "total", "source": "$.total", "type": "decimal(18,2)"}],
    "key": ["order_no"],
    "tests": {"generated": ["key_unique", "key_not_null", "required_not_null", "types_parse"]},
    "child_tables": [{"name": "line", "path": "$.lines", "key": ["line_no"],
                      "columns": [{"name": "line_no", "source": "@index", "type": "int", "required": True},
                                  {"name": "item", "source": "$.item", "type": "string"},
                                  {"name": "amount", "source": "$.amount", "type": "decimal(18,2)"}]}],
}


def order_spec(**over):
    data = copy.deepcopy(ORDER)
    source = over.pop("source", {})
    data.update(over)
    data["source"].update(source)
    return ObjectSpec.model_validate(data)


def order(no, *amounts, state="open", **over):
    return {"no": no, "state": state, "site": {"code": "S1"}, "total": sum(amounts),
            "lines": [{"item": f"i{a}", "amount": a} for a in amounts], **over}


@pytest.fixture
def engine(settings):
    e = LocalIcebergEngine(settings)
    yield e
    e.close()


@pytest.fixture
def load(settings, engine, tmp_path):
    """Write records as one file and load it; each call is a day later."""
    calls = []

    def go(spec, records, use=None, name=None, **kw):
        calls.append(1)
        file = tmp_path / (name or f"orders_{len(calls)}.json")
        file.write_text(records if isinstance(records, str) else json.dumps({"orders": records}))
        return json_source.run_json_file(use or settings, spec, engine, file, now=T0 + timedelta(days=len(calls)), **kw)

    return go


def current(engine, spec, *columns):
    rows = [r for r in engine.read_table(spec, "datalake") if r["latest_row_indicator"] == "Y"]
    return sorted(tuple(str(r[c]) for c in columns) for r in rows)


def lines(engine, spec):
    return current(engine, spec.child_spec("line"), "order_no", "line_no", "amount")


# The spec -----------------------------------------------------------------------------------------------------

def test_the_spec_reads_back_the_same_from_its_yaml(tmp_path):
    for spec in (load_object_spec(CUSTOMER), order_spec()):
        (tmp_path / "s.yaml").write_text(dump_object_spec(spec), encoding="utf-8")
        assert load_object_spec(tmp_path / "s.yaml") == spec


@pytest.mark.parametrize("over, says", [
    ({"source": {"records_path": "orders"}}, "path"),
    ({"columns": [{"name": "order_no", "source": "no", "type": "string", "required": True}], "child_tables": []}, "order_no"),
    ({"columns": [{"name": "order_no", "source": "@index", "type": "string", "required": True}], "child_tables": []}, "only for child"),
    ({"columns": [{"name": "order_no", "source": "$.no", "type": "string", "required": True, "pick": "winner"}]}, "source.values"),
    ({"child_tables": [{"name": "line", "path": "$", "key": ["a"],
                        "columns": [{"name": "a", "source": "$.a", "type": "int"}]}]}, "must name a list"),
    ({"child_tables": [{"name": "line", "path": "$.lines", "key": ["b"],
                        "columns": [{"name": "a", "source": "$.a", "type": "int"}]}]}, "key columns not in"),
    ({"child_tables": [{"name": "line", "path": "$.lines", "key": ["order_no"],
                        "columns": [{"name": "order_no", "source": "$.a", "type": "int"}]}]}, "another name"),
    ({"child_tables": ORDER["child_tables"] * 2}, "same name"),
])
def test_a_wrong_json_spec_is_refused(over, says):
    with pytest.raises(ValidationError, match=says):
        order_spec(**over)


def test_child_tables_and_pick_are_only_for_json(spec):
    data = spec.model_dump(mode="json")
    with pytest.raises(ValidationError, match="only for JSON files"):
        ObjectSpec.model_validate({**data, "child_tables": ORDER["child_tables"]})
    data["columns"][0]["pick"] = "first"
    with pytest.raises(ValidationError, match="only for columns read from JSON"):
        ObjectSpec.model_validate(data)


def test_a_child_table_carries_the_key_of_its_record():
    child = order_spec().child_spec("line")
    assert child.object == "purchase_order_line"
    assert [c.name for c in child.columns] == ["order_no", "parent_key_hash", "line_no", "item", "amount"]
    assert child.key == ["order_no", "line_no"]


# Opening a record ---------------------------------------------------------------------------------------------

def _values(columns, record, child_path=None):
    source = {"values": {"winner_flag": "ov", "value_field": "value"}, "records_path": "$"}
    columns = [{**columns[0], "required": True}, *columns[1:]]
    if child_path:
        s = order_spec(source=source, child_tables=[{"name": "c", "path": child_path, "columns": columns,
                                                     "key": [columns[0]["name"]]}])
        return [row[2:] for row in table_plans(s)[1].rows(record, "h")]
    s = order_spec(source=source, columns=columns, key=[columns[0]["name"]], child_tables=[])
    return next(table_plans(s)[0].rows(record, "h"))


def _column(name, source, type_="string", pick=None):
    return {"name": name, "source": source, "type": type_, **({"pick": pick} if pick else {})}


def test_picks_of_a_list_of_values():
    record = {"a": {"Name": [{"value": "Old", "ov": False}, {"value": "New", "ov": True}], "Tags": ["x", "y"],
                    "Home": [{"value": {"City": [{"value": "Pune", "ov": True}]}, "ov": True}]}, "at": 1765843200000}
    assert _values([_column("n", "$.a.Name"), _column("first", "$.a.Name", pick="first"),
                    _column("every", "$.a.Name", pick="all"), _column("how_many", "$.a.Name", "int", "count"),
                    _column("tags", "$.a.Tags"), _column("city", "$.a.Home.City"), _column("none", "$.a.Missing"),
                    _column("no_items", "$.a.Missing", "int", "count"), _column("at", "$.at", "timestamp")],
                   record) == ["New", "Old", '["Old","New"]', "2", '["x","y"]', "Pune", "", "0",
                               "2025-12-16T00:00:00.000000+0000"]


def test_a_child_table_of_values_keeps_every_item_not_only_the_winner():
    record = {"Phone": [{"value": {"Number": [{"value": "1", "ov": True}]}, "ov": True, "uri": "p1"},
                        {"value": {"Number": [{"value": "2", "ov": True}]}, "ov": False, "uri": "p2"}]}
    assert _values([_column("uri", "$.uri"), _column("pos", "@index", "int"), _column("number", "$.value.Number")],
                   record, "$.Phone") == [["p1", "1", "1"], ["p2", "2", "2"]]


NESTED = {"accounts": [{"id": "a1", "holders": [{"name": "Asha"}, {"name": "Ravi"}]}, {"id": "a2"},
                       {"id": "a3", "holders": [{"name": "Asha"}]}]}


def test_a_list_inside_a_list_item_is_a_table_that_knows_its_item():
    columns = [_column("n", "@index", "int"), _column("account_n", "@parent_index", "int"),
               _column("account_id", "@parent.id"), _column("name", "$.name")]
    assert _values(columns, NESTED, "$.accounts[].holders") == [
        ["1", "1", "a1", "Asha"], ["2", "1", "a1", "Ravi"], ["3", "3", "a3", "Asha"]]


def test_a_list_three_levels_down_and_one_inside_marked_values():
    record = {"a": [{"value": {"b": [{"value": {"c": [{"value": "x", "ov": True, "uri": "c1"}]}, "ov": True, "uri": "b1"}]},
                     "ov": True, "uri": "a1"}]}
    assert _values([_column("uri", "$.uri"), _column("b_uri", "@parent.uri"), _column("v", "$.value")],
                   record, "$.a[].value.b[].value.c") == [["c1", "b1", "x"]]


@pytest.mark.parametrize("path,source,says", [
    ("$.lines", "@parent.no", "only for a list inside a list"), ("$.lines", "@parent_index", "only for a list inside a list"),
    ("$.lines[]", "$.x", "must name a list"), ("$.lines[].a b", "$.x", "not a JSON path"),
    ("$.lines[].taxes", "@parent no", "not a JSON path")])
def test_a_wrong_path_of_a_list_inside_a_list_is_refused(path, source, says):
    with pytest.raises(ValidationError, match=says):
        order_spec(child_tables=[{"name": "tax", "path": path, "key": ["n"], "columns": [
            _column("n", "@index", "int"), _column("x", source)]}])


def test_lists_inside_list_items_load_close_and_flag_new_attributes(settings, engine, load):
    tax = {"name": "line_tax", "path": "$.lines[].taxes", "key": ["n"], "columns": [
        {**_column("n", "@index", "int"), "required": True}, _column("line_no", "@parent_index", "int"),
        _column("item", "@parent.item"), _column("rate", "$.rate", "int")]}
    spec = order_spec(child_tables=[*ORDER["child_tables"], tax])

    def taxed(*rates, **more):
        o = order("1", 5, 6)
        o["lines"][1]["taxes"] = [{"rate": r, **more} for r in rates]
        return o

    load(spec, [taxed(7, 8)])
    table = spec.child_spec("line_tax")
    assert current(engine, table, "n", "line_no", "item", "rate") == [("1", "2", "i6", "7"), ("2", "2", "i6", "8")]
    r = load(spec, [taxed(7, code="A")])
    assert current(engine, table, "n", "rate") == [("1", "7")] and "1 new attribute to review" in r["message"]
    (event,) = Ledger(settings.warehouse).schema_events()
    assert event["added"] == ["$.lines[].taxes[].code"]
    draft = catalog.draft_from_schema_event(settings, spec, event)
    assert draft["child_tables"][1]["columns"][-1]["source"] == "$.code"


def test_a_column_path_through_a_plain_list_says_to_use_a_child_table():
    with pytest.raises(FlattenError, match="child table"):
        _values([_column("item", "$.lines.item")], {"lines": [{"item": 1}, {"item": 2}]})


# Loading ------------------------------------------------------------------------------------------------------

def test_two_days_of_the_customer_export(settings, engine, tmp_path):
    spec = load_object_spec(CUSTOMER)
    with run_log.capture("two-days"):
        first, second = (json_source.run_json_file(settings, spec, engine, f, now=T0 + timedelta(days=i))
                         for i, f in enumerate(write_files(tmp_path).values()))
    assert first["status"] == second["status"] == "succeeded"
    assert first["json"]["changed"] == 294 and first["json"]["left_out"] == 6
    why = ("The spec loads only records where $.type is entityTypes/Individual. "
           "Left out: 6 with entityTypes/Organisation.")
    assert first["json"]["left_out_why"] == why
    log = [line["text"] for line in run_log.saved(settings.warehouse, first["batch_id"])]
    assert f"Split: 6 records are left out. {why}" in log
    day2 = {t["ref"]: t for t in second["json"]["tables"]}
    assert second["json"]["unchanged"] == 281
    assert (day2["customer"]["new"], day2["customer"]["changed"], day2["customer"]["closed"]) == (2, 9, 1)
    assert day2["customer_address"]["closed"] > 0 and day2["customer_phone"]["new"] > 0
    assert engine.count_current(spec) == 295
    # Every current child row belongs to a current customer.
    customers = {k for (k,) in current(engine, spec, "key_hash")}
    for child in spec.child_specs():
        assert {k for (k,) in current(engine, child, "parent_key_hash")} <= customers


def test_an_object_with_a_record_changed_only_in_its_lines(engine, load):
    spec = order_spec()
    load(spec, [order("A", 1, 2, 3), order("B", 5)])
    r = load(spec, [order("A", 1, 9), order("B", 5)])
    assert lines(engine, spec) == [("A", "1", "1.00"), ("A", "2", "9.00"), ("B", "1", "5.00")]
    assert r["json"]["unchanged"] == 1
    assert {t["ref"]: t["closed"] for t in r["json"]["tables"]} == {"purchase_order": 0, "purchase_order_line": 1}


def test_a_record_that_loses_all_its_lines(engine, load):
    spec = order_spec()
    load(spec, [order("A", 1, 2)])
    load(spec, [order("A", total=0)])
    assert lines(engine, spec) == [] and current(engine, spec, "order_no") == [("A",)]


def test_a_deleted_record_closes_its_lines_and_can_come_back(engine, load):
    spec = order_spec()
    load(spec, [order("A", 1, 2), order("B", 5)])
    load(spec, [order("A", 1, 2, state="void")])
    assert current(engine, spec, "order_no") == [("B",)] and lines(engine, spec) == [("B", "1", "5.00")]
    load(spec, [order("A", 1, 2)])
    assert len(lines(engine, spec)) == 3


def test_a_full_file_closes_records_it_no_longer_has(engine, load):
    spec = order_spec(load_mode="full_file")
    load(spec, [order("A", 1), order("B", 5), order("C", 7)])
    r = load(spec, [order("A", 1), order("C", 8)])
    assert current(engine, spec, "order_no") == [("A",), ("C",)]
    assert lines(engine, spec) == [("A", "1", "1.00"), ("C", "1", "8.00")]
    assert "1 no longer in the file" in r["message"]
    load(spec, [order("A", 1), order("B", 5), order("C", 8)])  # B is back with its old text
    assert current(engine, spec, "order_no") == [("A",), ("B",), ("C",)]


def test_an_incremental_file_leaves_other_records_open(engine, load):
    spec = order_spec()
    load(spec, [order("A", 1), order("B", 5)])
    load(spec, [order("A", 2)])
    assert current(engine, spec, "order_no") == [("A",), ("B",)]


def test_a_base_turned_on_later_gets_the_records_of_earlier_files(engine, load):
    """D215. The second file has only one new record."""
    load(order_spec(), [order("A", 1), order("B", 2)])
    spec = order_spec(base={"enabled": True, "history": "scd1"})
    run = load(spec, [order("C", 3)])
    assert sorted(r["order_no"] for r in engine.read_table(spec, "base")) == ["A", "B", "C"]
    assert run["rows"]["base_total"] == 3 and "2 rows that the datalake had already" in run["message"]


@pytest.mark.parametrize("history", ["scd1", "scd2"])
@pytest.mark.parametrize("base_was_on", [True, False])
def test_a_deleted_record_leaves_a_base_table_too(engine, load, history, base_was_on):
    """Its delete row is no version. The same when base was off at that time (D215)."""
    spec = order_spec(base={"enabled": True, "history": history})
    load(spec, [order("A", 1), order("B", 2)])
    load(spec if base_was_on else order_spec(), [order("A", 1, state="void")])
    load(spec, [order("C", 3)])
    rows = [(r["order_no"], r["state"]) for r in engine.read_table(spec, "base") if engine.is_current(r)]
    assert sorted(rows) == [("B", "open"), ("C", "open")]
    if history == "scd2":
        assert [r["state"] for r in engine.read_table(spec, "base") if r["order_no"] == "A"] == ["open"]


def test_a_record_twice_in_a_file_loads_the_last_one(engine, load):
    r = load(order_spec(), [order("A", 1), order("B", 5), order("A", 7)])
    assert r["status"] == "succeeded", r["message"]
    assert lines(engine, order_spec()) == [("A", "1", "7.00"), ("B", "1", "5.00")]


def _small_parts(settings: Settings, n=2, workers=0) -> Settings:
    """workers 0: one part after another, also on an empty table."""
    return settings.__class__(**{**settings.__dict__, "json_files": {"part_records": n, "workers": workers}})


def test_a_file_in_several_parts_gives_the_same_tables(settings, engine, load):
    spec = order_spec()
    r = load(spec, [order(str(i), i, i + 1) for i in range(1, 8)], use=_small_parts(settings))
    assert r["json"]["parts"] == 4 and r["status"] == "succeeded"
    assert len(lines(engine, spec)) == 14
    assert all(c["passed"] for c in r["checks"])
    r = load(spec, [order("1", 4)] + [order(str(i), i, i + 1) for i in range(2, 8)], use=_small_parts(settings))
    assert r["json"]["changed"] == 1 and len(lines(engine, spec)) == 13


def test_a_run_stopped_at_a_later_part_carries_on(settings, engine, load):
    spec = order_spec()
    bad = [order("1", 1), order("2", 2), order("3", 3), order("4", 4, total="not a number")]
    r = load(spec, bad, use=_small_parts(settings))
    assert r["status"] == "stopped_tests_failed" and "part 2 of 2" in r["message"]
    assert current(engine, spec, "order_no") == [("1",), ("2",)]
    r = load(spec, bad[:3] + [order("4", 4)], use=_small_parts(settings))
    assert r["status"] == "succeeded" and r["json"]["unchanged"] == 2
    assert len(lines(engine, spec)) == 4


def test_a_cut_off_file_loads_nothing(engine, load):
    spec = order_spec()
    load(spec, [order("A", 1)])
    whole = json.dumps({"orders": [order(str(i), 1) for i in range(50)]})
    r = load(spec, whole[: len(whole) // 2])
    assert r["status"] == "failed" and "Nothing was loaded" in r["message"]
    assert current(engine, spec, "order_no") == [("A",)]


def test_a_record_without_a_key_stops_the_file(load):
    r = load(order_spec(), [order("A", 1), order(None, 1)])
    assert r["status"] == "failed" and "record 2" in r["message"] and "order_no" in r["message"]


def test_the_same_file_again_is_skipped_unless_forced(settings, engine, tmp_path):
    spec = order_spec()
    file = tmp_path / "a.json"
    file.write_text(json.dumps({"orders": [order("A", 1)]}))
    runs = [json_source.run_json_file(settings, spec, engine, file, force=f) for f in (False, False, True)]
    assert [r["status"] for r in runs] == ["succeeded", "skipped_already_loaded", "succeeded"]
    assert runs[2]["rows"]["datalake_skipped"] == 1


def test_losing_the_index_changes_nothing_in_the_datalake(settings, engine, load):
    spec = order_spec()
    load(spec, [order("A", 1), order("B", 5)])
    json_source.forget(settings, spec.table_name)
    r = load(spec, [order("A", 1), order("B", 6)])
    assert r["json"]["changed"] == 2 and r["rows"]["datalake_skipped"] == 1
    assert engine.count(spec, "datalake") == 3 and len(lines(engine, spec)) == 2


def test_a_touched_record_without_a_real_change_adds_no_version(engine, load):
    columns = [*ORDER["columns"], {"name": "changed_at", "source": "$.changed_at", "type": "timestamp"}]
    spec = order_spec(columns=columns, source={"updated_column": "changed_at"})
    load(spec, [order("A", 1, changed_at="2026-12-01T00:00:00Z")])
    r = load(spec, [order("A", 1, changed_at="2026-12-02T00:00:00Z")])
    assert r["json"]["changed"] == 1 and r["rows"]["datalake_skipped"] == 1
    assert engine.count(spec, "datalake") == 1


def test_new_attributes_are_flagged_but_do_not_stop_the_load(settings, load):
    spec = order_spec()
    first = load(spec, [order("A", 1, colour="red")])
    assert "new attribute" not in first["message"]  # the first load only learns what there is
    r = load(spec, [order("A", 2, colour="red", priority=1)])
    assert r["status"] == "succeeded" and "1 new attribute to review" in r["message"]
    events = Ledger(settings.warehouse).schema_events()
    assert [e["added"] for e in events] == [["$.priority"]]
    assert "new attribute" not in load(spec, [order("A", 3, priority=1)])["message"]


def test_a_new_attribute_inside_a_list_item_is_flagged(settings, load):
    spec = order_spec()
    load(spec, [order("A", 1)])
    new = order("A", 2)
    new["lines"][0]["discount"] = 5
    r = load(spec, [new])
    assert "1 new attribute to review" in r["message"]
    (event,) = Ledger(settings.warehouse).schema_events()
    assert event["added"] == ["$.lines[].discount"]
    draft = catalog.draft_from_schema_event(settings, spec, event)
    assert [c["source"] for c in draft["child_tables"][0]["columns"]][-1] == "$.discount"
    assert len(draft["columns"]) == len(spec.columns)
    ObjectSpec.model_validate(draft)


def test_the_first_load_flags_what_the_sample_did_not_have(settings, load):
    """A sample of a wide export misses the rare attributes. What the sample had, and the spec left out, was a choice."""
    spec = order_spec()
    json_source.learn(settings, spec, ["$.colour", "$.lines", "$.lines[].item", "$.lines[].tax"])
    rare = order("A", 1, colour="red", gift="yes")
    rare["lines"][0].update(tax=1, note="x")
    r = load(spec, [rare])
    assert "2 new attributes to review" in r["message"]
    assert Ledger(settings.warehouse).schema_events()[0]["added"] == ["$.gift", "$.lines[].note"]


def test_each_table_has_its_own_run_record(settings, load):
    load(order_spec(), [order("A", 1, 2)])
    runs = Ledger(settings.warehouse).runs()
    assert {(r["object"], r["table"]) for r in runs} == {
        ("purchase_order", "fin_buying_purchase_order"), ("purchase_order", "fin_buying_purchase_order_line")}
    assert len({r["batch_id"] for r in runs}) == 1


def test_a_zipped_export(settings, engine, tmp_path):
    file = write_mdm(tmp_path / "customers_1.zip", 120, layout="array")
    r = json_source.run_json_file(settings, load_object_spec(CUSTOMER), engine, file)
    assert r["status"] == "succeeded" and r["json"]["layout"] == "array"


# A stop or a crash in the middle never leaves a wrong row current ------------------------------------------------

def test_a_record_that_goes_back_after_a_stopped_run_is_loaded_again(engine, load):
    spec = order_spec()
    load(spec, [order("A", 1), order("B", 5)])
    r = load(spec, [order("A", 2), dict(order("B", 5), lines=[{"item": "i", "amount": "x"}])])  # A is merged, then the lines table stops the run
    assert r["status"] == "stopped_tests_failed"
    r = load(spec, [order("A", 1), order("B", 5), order("C", 7)])
    assert r["status"] == "succeeded"
    assert lines(engine, spec) == [("A", "1", "1.00"), ("B", "1", "5.00"), ("C", "1", "7.00")]
    assert current(engine, spec, "total") == [("1.00",), ("5.00",), ("7.00",)]


def test_a_record_in_two_parts_goes_back_after_a_stopped_run(settings, engine, load):
    spec, small = order_spec(), _small_parts(settings, 1)
    load(spec, [order("A", 1)])
    r = load(spec, [order("A", 2), order("B", 1, total="x"), order("A", 1)], use=small)
    assert r["status"] == "stopped_tests_failed"
    load(spec, [order("A", 1), order("C", 7)])
    assert current(engine, spec, "total") == [("1.00",), ("7.00",)]


def test_a_full_file_with_no_record_of_the_kind_to_load_closes_nothing(engine, load):
    spec = order_spec(load_mode="full_file", source={"keep": {"path": "$.kind", "equals": "order"}})
    load(spec, [order("A", 1, kind="order")])
    r = load(spec, [order("Z", 1, kind="quote")])
    assert r["status"] == "stopped_empty_file" and "none of the 1 records" in r["message"]
    assert current(engine, spec, "order_no") == [("A",)]


@pytest.mark.parametrize("calls_before_crash", [0, 1])
def test_a_crash_while_closing_gone_records_is_put_right_by_the_next_run(engine, load, monkeypatch, calls_before_crash):
    spec = order_spec(load_mode="full_file")
    load(spec, [order("A", 1), order("B", 5)])
    real, calls = engine.close_rows, []

    def crash(*args):
        if len(calls) == calls_before_crash:
            raise OSError("disk full")
        calls.append(1)
        return real(*args)

    monkeypatch.setattr(engine, "close_rows", crash)
    assert load(spec, [order("B", 5)])["status"] == "failed"
    monkeypatch.setattr(engine, "close_rows", real)
    assert load(spec, [order("B", 5), order("C", 1)])["status"] == "succeeded"
    assert current(engine, spec, "order_no") == [("B",), ("C",)]
    assert lines(engine, spec) == [("B", "1", "5.00"), ("C", "1", "1.00")]
    load(spec, [order("A", 1), order("B", 5), order("C", 1)])  # A comes back with the same text
    assert current(engine, spec, "order_no") == [("A",), ("B",), ("C",)]


def test_an_emptied_table_is_filled_again_from_the_same_records(engine, load):
    spec = order_spec()
    load(spec, [order("A", 1)])
    for table in (spec, *spec.child_specs()):
        for layer in ("staging", "datalake"):
            engine.table(table, layer).delete()
    r = load(spec, [order("A", 1), order("B", 2)])
    assert r["json"]["changed"] == 2 and current(engine, spec, "order_no") == [("A",), ("B",)]


def test_child_rows_close_at_the_time_that_dates_their_record(settings, engine, load):
    columns = [*ORDER["columns"], {"name": "changed_at", "source": "$.changed_at", "type": "timestamp"}]
    spec = order_spec(columns=columns, datalake={"history": "scd2", "effective_date": "column",
                                                 "effective_date_column": "changed_at"})
    for day, amounts in ((1, (1, 2)), (2, (1,)), (3, (1, 2))):
        load(spec, [order("A", *amounts, changed_at=f"2026-12-0{day}T00:00:00Z")])
    child = spec.child_specs()[0]
    s = settings.scd2
    rows = sorted((r[s("effective_from")].day, r[s("effective_to")].day)
                  for r in engine.table(child, "datalake").scan().to_arrow().to_pylist() if r["line_no"] == 2)
    assert rows[0] == (1, 2) and rows[1][0] == 3


def test_a_deleted_record_without_its_kind_still_closes(engine, load):
    spec = order_spec(source={"keep": {"path": "$.kind", "equals": "order"}})
    load(spec, [order("A", 1, kind="order"), order("B", 1, kind="order")])
    r = load(spec, [{"no": "A", "state": "void"}, {"no": "Q", "kind": "quote", "state": "void"}])
    assert r["json"]["left_out"] == 1 and current(engine, spec, "order_no") == [("B",)]
    assert lines(engine, spec) == [("B", "1", "1.00")]


def test_why_records_are_left_out_names_the_most_common_kinds(engine, load):
    spec = order_spec(source={"keep": {"path": "$.kind", "equals": ["order", "return"]}})
    others = [order(f"X{i}", 1, kind=kind) for i, kind in enumerate(["quote", "quote", "draft", "test", "old" * 40])]
    r = load(spec, [order("A", 1, kind="order"), *others, order("Y", 1)])
    assert r["json"]["left_out"] == 6
    assert r["json"]["left_out_why"] == ("The spec loads only records where $.kind is order or return. "
                                         "Left out: 2 with quote, 1 with draft, 1 with test, 2 with other values.")
    r = load(spec, [order("A", 2, kind="order")])
    assert r["json"]["left_out"] == 0 and r["json"]["left_out_why"] == ""
    r = load(spec, [order("Y", 1), order("A", 3, kind="order")])
    assert r["json"]["left_out_why"].endswith("Left out: 1 with no value.")


def test_no_marked_winner_loads_a_blank_not_the_first_value():
    values = {"winner_flag": "ov", "value_field": "value"}
    spec = order_spec(source={"values": values})
    plan = table_plans(spec)[0]

    def total(*items):
        return next(plan.rows({"no": "A", "total": [dict(zip(("value", "ov"), i)) for i in items]}, "k"))[3]

    assert total((1, False), (2, True)) == "2"
    assert total((1, "false"), (2, "true")) == "2"  # the mark sent as text
    assert total((1, False), (2, False)) == ""


def test_a_time_in_milliseconds_is_utc_whatever_the_zone_of_the_other_times(engine, load):
    columns = [*ORDER["columns"], {"name": "zone", "source": "$.zone", "type": "string"},
               {"name": "sent_at", "source": "$.sent_at", "type": "timestamp", "time_zone_from": "zone"}]
    spec = order_spec(columns=columns)
    load(spec, [order("A", 1, zone="Asia/Kolkata", sent_at=1765843200000),
                order("B", 1, zone="Asia/Kolkata", sent_at="2025-12-16 05:30:00")])
    assert [t[:16] for (t,) in current(engine, spec, "sent_at")] == ["2025-12-16 00:00"] * 2


def test_a_rename_keeps_what_was_loaded_only_where_the_tables_follow(settings):
    folder = settings.warehouse / "_prism" / "json_index"
    folder.mkdir(parents=True)
    for name in ("old.db", "spark_old.db"):
        (folder / name).write_bytes(b"")
    json_source.rename(settings, "old", "new")
    assert [f.name for f in folder.iterdir()] == ["new.db"]  # local Spark tables start again under a new name


def test_changing_which_records_or_values_load_is_a_breaking_change():
    from prism.core.catalog import classify_change

    said = "which records or values are read from the file changed"
    for change in ({"records_path": "$.items"}, {"keep": {"path": "$.kind", "equals": "order"}}):
        assert said in classify_change(order_spec(), order_spec(source=change))["breaking"]
    assert classify_change(order_spec(), order_spec(source={"updated_column": "state"}))["kind"] == "compatible"


def test_a_field_name_may_hold_the_mark_of_a_list(settings, engine, load):
    spec = order_spec()
    json_source.learn(settings, spec, ["$.no"])
    r = load(spec, [order("1", 1, **{"tags[]": "x"})])
    assert r["status"] == "succeeded", r["message"]
    event = Ledger(settings.warehouse).schema_events()[-1]
    assert event["added"] == ["$['tags[]']"]
    assert catalog.draft_from_schema_event(settings, spec, event)["columns"][-1]["source"] == "$['tags[]']"
