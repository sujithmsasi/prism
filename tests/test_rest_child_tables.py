"""Lists in a REST API answer that become tables of their own (D179): onboarding, loading, deletes and new fields.
Everything runs against the demo API on the local engine."""

import copy
import json
from datetime import datetime, timedelta, timezone

import pytest
from rest_helpers import D, OBJ, SYS, SOURCE, add_system

from prism.connectors.rest_api.client import forget_tokens
from prism.connectors.rest_api.mock_api import demo_api, reset_demo_api
from prism.connectors.rest_api.reader import new_fields
from prism.core import ai_draft, catalog, lifecycle, llm, query, rest_pull, rest_source
from prism.core.ledger import Ledger
from prism.core.spec import ObjectSpec
from prism.engine.local_iceberg import LocalIcebergEngine

SLOTS = f"{OBJ}_slot"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setattr(rest_pull, "_sleep", lambda s: None)
    forget_tokens()
    reset_demo_api()
    yield
    forget_tokens()
    reset_demo_api()


@pytest.fixture
def api(settings):
    add_system(settings)
    return settings


def draft(settings, lists=None, **changes):
    source = {k: v for k, v in {**SOURCE, **changes}.items() if v is not None}
    tried = rest_source.try_it(settings, D, SYS, source)
    d = rest_source.draft_object(settings, D, SYS, OBJ, {**tried["source"], **source}, tried["sample_id"], lists=lists)
    return catalog.get_draft(settings, d["id"])


def onboard(settings, lists=None, **changes):
    d = draft(settings, lists, **changes)
    assert d["valid"], d["errors"]
    catalog.approve_draft(settings, d["id"], checked=[i["id"] for i in d["review"] or []])
    catalog.publish_draft(settings, d["id"])
    return catalog.load_object(settings, D, OBJ)


def full(settings, **changes):
    return onboard(settings, extract="full", window=None, initial_from=None, deletes="full_compare", deleted_when=None,
                   **changes)


def current(settings, spec):
    flag, name = settings.scd2_flags["current"], settings.scd2("is_current")
    return [r for r in LocalIcebergEngine(settings).read_table(spec, "datalake") if r[name] == flag]


def slots(records):
    return sorted((r["id"], n, s["table"], s["minutes"]) for r in records if r["status"] != "deleted"
                  for n, s in enumerate(r["slots"], start=1))


def loaded(settings, spec):
    return sorted((r["id"], r["item_number"], r["table"], r["minutes"]) for r in current(settings, spec.child_spec("slot")))


def run(settings, spec, sample="pull"):
    return catalog.run_object(settings, spec, sample=sample)


# Onboarding ---------------------------------------------------------------------------------------------------

def test_a_list_of_things_gets_its_own_table_in_the_draft(api):
    spec = draft(api)["spec"]
    assert "$.slots" not in [c["source"] for c in spec["columns"]]
    [t] = spec["child_tables"]
    assert (t["name"], t["path"], t["key"]) == ("slot", "$.slots", ["item_number"])
    assert [(c["name"], c["source"], c["type"]) for c in t["columns"]] == [
        ("item_number", "@index", "int"), ("table", "$.table", "string"), ("minutes", "$.minutes", "int")]


@pytest.mark.parametrize("choice, column", [("text", True), ("leave_out", False)])
def test_the_person_can_keep_a_list_as_text_or_leave_it_out(api, choice, column):
    spec = draft(api, {"$.slots": choice})["spec"]
    assert spec["child_tables"] == []
    assert ("$.slots" in [c["source"] for c in spec["columns"]]) is column


def test_the_answer_says_what_each_list_becomes_and_a_new_choice_makes_no_call(api):
    tried = rest_source.try_it(api, D, SYS, SOURCE)
    assert [(one["path"], one["choice"], one["most_items"]) for one in tried["lists"]] == [("$.slots", "table", 2)]
    assert [t["name"] for t in tried["child_tables"]] == ["slot"]
    calls = len(demo_api().calls)
    again = rest_source.choose_lists(api, D, SYS, tried["sample_id"], {"$.slots": "text"})
    assert (again["lists"][0]["choice"], again["child_tables"]) == ("text", [])
    assert len(demo_api().calls) == calls


def test_a_list_that_sometimes_comes_as_one_item_is_one_list(api):
    text = '{"data": [{"id": 1, "tags": [{"t": "a"}, {"t": "b"}]}, {"id": 2, "tags": {"t": "c"}}, {"id": 3}]}'
    found = rest_source.from_sample(api, D, SYS, [text], SOURCE)
    assert [c["header"] for c in found["profile"]["columns"]] == ["$.id", "$.tags"]
    assert found["child_tables"][0]["items"] == 3


def test_times_inside_a_list_without_a_zone_are_times(api):
    text = '{"data": [{"id": 1, "legs": [{"at": "2026-05-01T10:00:00", "n": 1}]}]}'
    found = rest_source.from_sample(api, D, SYS, [text], {**SOURCE, "time_zone": "Asia/Kolkata"})
    assert {c["name"]: c["type"] for c in found["child_tables"][0]["columns"]}["at"] == "timestamp"


def test_the_editor_finds_lists_in_the_sample_and_then_in_the_landed_pages(api):
    d = draft(api, {"$.slots": "text"})
    found = catalog.json_lists(api, d["id"])
    assert [(one["path"], one["table"]["name"]) for one in found["lists"]] == [("$.slots", "slot")]
    catalog.approve_draft(api, d["id"], checked=[i["id"] for i in d["review"] or []])
    catalog.publish_draft(api, d["id"])
    demo_api().records[0]["extras"] = [{"kind": "chair"}]
    run(api, catalog.load_object(api, D, OBJ), "pull_full")
    edit = catalog.start_draft(api, D, OBJ)
    assert {one["path"] for one in catalog.json_lists(api, edit["id"])["lists"]} == {"$.slots", "$.extras"}


# Loading ------------------------------------------------------------------------------------------------------

def test_a_pull_loads_the_record_and_its_lists_and_the_next_pull_only_the_changes(api):
    spec = onboard(api)
    out = run(api, spec)
    assert {r["status"] for r in out} <= {"succeeded", "skipped_already_loaded"}
    live = [r for r in demo_api().records if r["status"] != "deleted"]
    assert len(current(api, spec)) == len(live) and loaded(api, spec) == slots(demo_api().records)
    assert sum(t["new"] for r in out for t in r["rest_api"].get("tables", []) if t["ref"] == SLOTS) == len(slots(live))

    changed = demo_api().records[0]
    changed.update(slots=[{"table": "T99", "minutes": 45}])
    before = LocalIcebergEngine(api).count(spec.child_spec("slot"), "datalake")
    out = run(api, spec, "pull_full")
    assert loaded(api, spec) == slots(demo_api().records)
    assert LocalIcebergEngine(api).count(spec.child_spec("slot"), "datalake") == before + 1


def test_an_item_that_is_gone_from_its_record_is_closed(api):
    spec = onboard(api)
    run(api, spec)
    two = next(r for r in demo_api().records if len(r["slots"]) == 2 and r["status"] != "deleted")
    two["slots"].pop()
    out = run(api, spec, "pull_full")
    assert sum(t["closed"] for r in out for t in r["rest_api"].get("tables", []) if t["ref"] == SLOTS) == 1
    assert loaded(api, spec) == slots(demo_api().records)


def test_a_deleted_record_closes_its_items(api):
    spec = onboard(api)
    run(api, spec)
    run(api, spec, "demo_changes")
    assert any(r["status"] == "deleted" for r in demo_api().records)
    assert loaded(api, spec) == slots(demo_api().records)


@pytest.mark.parametrize("history", ["scd1", "scd2"])
def test_a_base_turned_on_later_gets_the_records_of_earlier_pulls(api, history):
    """D215. The second pull brings only the changed records."""
    spec = onboard(api)
    off, on = (spec.model_copy(update={"base": spec.base.model_copy(update={"enabled": b, "history": history})}) for b in (False, True))
    run(api, off)
    out = run(api, on, "demo_changes")
    engine = LocalIcebergEngine(api)
    base = {r["id"]: r["record_hash"] for r in engine.read_table(on, "base") if engine.is_current(r)}
    assert base == {r["id"]: r["record_hash"] for r in current(api, on)} and len(base) > out[-1]["rows"]["file"]
    assert "rows that the datalake had already" in out[-1]["message"]


def test_a_full_compare_closes_the_items_of_records_the_api_no_longer_returns(api):
    spec = full(api)
    run(api, spec)
    gone = demo_api().records.pop(5)
    out = run(api, spec)
    assert out[-1]["rows"]["datalake_deleted"] == 1
    assert gone["id"] not in {r["id"] for r in current(api, spec)}
    assert loaded(api, spec) == slots(demo_api().records)


def test_a_mass_delete_closes_no_items_either(api):
    spec = full(api)
    run(api, spec)
    before = loaded(api, spec)
    demo_api().records = demo_api().records[:100]
    out = run(api, spec)
    assert out[-1]["status"] == "stopped_tests_failed" and "more than 5%" in out[-1]["message"]
    assert loaded(api, spec) == before


def test_many_parts_give_one_result_for_the_window(api, monkeypatch):
    monkeypatch.setattr(rest_pull, "PART_RECORDS", 100)
    spec = full(api)
    out = run(api, spec)
    assert len(out) == 1 and out[0]["rest_api"]["parts"] == 3 and out[0]["rows"]["file"] == 240
    assert loaded(api, spec) == slots(demo_api().records)
    runs = [r for r in Ledger(api.warehouse).runs() if r["batch_id"] == out[0]["batch_id"]]
    assert {r["table"] for r in runs} == {spec.table_name, spec.child_spec("slot").table_name}
    sql = query.starter(api, D, layer="datalake", object=OBJ, batch_id=out[0]["batch_id"])["sql"]
    assert "LIKE" in sql


def test_a_bad_item_stops_the_window_and_the_next_run_reads_it_again(api):
    spec = onboard(api)
    demo_api().records[-1]["slots"][0]["minutes"] = "soon"
    out = run(api, spec)
    assert out[-1]["status"] == "stopped_tests_failed" and "types_parse" in str(out[-1]["checks"])
    demo_api().records[-1]["slots"][0]["minutes"] = 60
    run(api, spec)
    assert loaded(api, spec) == slots(demo_api().records)


def test_a_record_without_its_key_is_named_in_the_message(api):
    spec = full(api)
    demo_api().records[3]["id"] = None
    out = run(api, spec)
    assert out[-1]["status"] == "failed" and "no value for the key id" in out[-1]["message"]
    assert current(api, spec) == [] if LocalIcebergEngine(api).count(spec, "datalake") else True


def test_lists_inside_lists_and_times_in_the_apis_own_zone(api):
    for r in demo_api().records:
        r["slots"] = [{**s, "from": "2026-10-05T10:00:00", "chairs": [{"no": 1}, {"no": 2}]} for s in r["slots"]]
    spec = full(api, time_zone="Asia/Kolkata")
    assert [t.path for t in spec.child_tables] == ["$.slots", "$.slots[].chairs"]
    run(api, spec)
    one = current(api, spec.child_spec("slot"))[0]
    assert one["from"].astimezone(timezone.utc) == datetime(2026, 10, 5, 4, 30, tzinfo=timezone.utc)
    assert len(current(api, spec.child_specs()[1])) == 2 * len(slots(demo_api().records))


# New fields ---------------------------------------------------------------------------------------------------

def test_a_new_field_inside_an_item_is_told_once_and_added_to_the_right_table(api):
    spec = onboard(api)
    run(api, spec)
    for r in demo_api().records[:3]:
        r["slots"][0]["zone"] = "patio"
    run(api, spec, "pull_full")
    run(api, spec, "pull_full")
    [event] = [e for e in Ledger(api.warehouse).schema_events() if e["object"] == OBJ]
    assert event["added"] == ["$.slots[].zone"] and event["counts"] == {"$.slots[].zone": 3}
    data = catalog.draft_from_schema_event(api, spec, event)
    assert data["child_tables"][0]["columns"][-1]["source"] == "$.zone"
    assert len(data["columns"]) == len(spec.columns)


def test_a_list_left_out_on_purpose_is_not_reported_as_new(api):
    spec = onboard(api, {"$.slots": "leave_out"})
    run(api, spec)
    assert [e for e in Ledger(api.warehouse).schema_events() if e["object"] == OBJ] == []


def test_new_fields_counts_records_not_items(api):
    spec = ObjectSpec.model_validate(draft(api)["spec"])
    record = copy.deepcopy(demo_api().records[0])
    record["slots"] = [{"table": "T1", "minutes": 60, "x": 1}, {"table": "T2", "minutes": 60, "x": 2}]
    counts: dict[str, int] = {}
    new_fields(spec, [record], counts)
    assert counts == {"$.slots[].x": 1}


# The spec and the object --------------------------------------------------------------------------------------

def test_a_column_can_hold_how_many_items_a_list_has(api):
    spec = full(api)
    data = spec.model_dump(mode="json")
    data["columns"].append({"name": "slot_count", "source": "$.slots", "type": "int", "required": False, "pick": "count"})
    spec = ObjectSpec.model_validate(data)
    run(api, spec)
    assert {r["id"]: r["slot_count"] for r in current(api, spec)} == {r["id"]: len(r["slots"]) for r in demo_api().records}


def test_rename_and_delete_take_the_item_tables_along(api):
    spec = onboard(api)
    run(api, spec)
    catalog.rename_object(api, D, OBJ, "bookings_times")
    renamed = catalog.load_object(api, D, "bookings_times")
    assert loaded(api, renamed) == slots(demo_api().records)
    for r in demo_api().records[:1]:
        r["slots"][0]["minutes"] = 5
    run(api, renamed, "pull_full")
    assert loaded(api, renamed) == slots(demo_api().records)
    catalog.delete_object(api, D, "bookings_times")
    assert LocalIcebergEngine(api).count(renamed.child_spec("slot"), "datalake") == 0


# Found in review ----------------------------------------------------------------------------------------------

def test_two_columns_on_one_list_keep_their_own_values_without_any_child_table(api):
    data = full(api, lists={"$.slots": "text"}).model_dump(mode="json")
    data["columns"].append({"name": "slot_count", "source": "$.slots", "type": "int", "required": False, "pick": "count"})
    spec = ObjectSpec.model_validate(data)
    run(api, spec)
    found = {r["id"]: (len(json.loads(r["slots"])), r["slot_count"]) for r in current(api, spec)}
    assert found == {r["id"]: (len(r["slots"]), len(r["slots"])) for r in demo_api().records}


def test_two_records_with_the_same_key_stop_the_load(api, monkeypatch):
    spec = full(api)
    demo_api().records[7]["id"] = demo_api().records[6]["id"] + " "
    for size in (50_000, 100):
        monkeypatch.setattr(rest_pull, "PART_RECORDS", size)
        out = run(api, spec)
        assert out[-1]["status"] == "failed" and "the same key" in out[-1]["message"]


def test_a_list_kept_as_text_inside_a_table_gets_the_strictest_label_in_it(api):
    for r in demo_api().records:
        r["slots"] = [{**s, "party": [{"email": f"guest{i}@example.com"} for i in range(4)]} for s in r["slots"]]
    spec = draft(api, {"$.slots[].party": "text"})["spec"]
    labels = {c["name"]: c.get("classification") for c in spec["child_tables"][0]["columns"]}
    email = next(c["classification"] for c in spec["columns"] if c["source"] == "$.guest.email")
    assert email and labels["party"] == email and labels["minutes"] is None


def test_one_record_of_another_shape_loads_with_that_field_blank(api):
    spec = full(api)
    demo_api().records[3]["guest"] = [{"name": "Guest 1"}, {"name": "Guest 2"}]
    out = run(api, spec)
    assert out[-1]["status"] == "succeeded", out[-1]["message"]
    odd = next(r for r in current(api, spec) if r["id"] == demo_api().records[3]["id"])
    assert odd["guest_name"] is None and loaded(api, spec) == slots(demo_api().records)


def test_a_wrong_sample_zone_or_records_path_is_a_message_not_a_crash(api):
    tried = rest_source.try_it(api, D, SYS, SOURCE)
    with pytest.raises((catalog.NotFound, rest_source.RestSourceError)):
        rest_source.choose_lists(api, D, SYS, "gone", {}, ["id"])
    with pytest.raises(rest_source.RestSourceError, match="time zone"):
        rest_source.choose_lists(api, D, SYS, tried["sample_id"], {}, ["id"], "India")
    run(api, onboard(api))
    d = catalog.start_draft(api, D, OBJ)
    d["spec"]["source"]["response"]["records_path"] = "$.nowhere"
    catalog.save_draft(api, d["id"], d["spec"])
    with pytest.raises(lifecycle.LifecycleError, match="Where the records are|no sample"):
        catalog.json_lists(api, d["id"])


def test_a_list_is_never_the_suggested_key(api):
    text = '{"data": [{"site": "A", "tags": [{"t": "a"}]}, {"site": "A", "tags": [{"t": "b"}]}]}'
    found = rest_source.from_sample(api, D, SYS, [text], SOURCE)
    assert "$.tags" not in found["profile"]["candidate_key"]


def test_a_key_the_ai_renames_does_not_clash_with_a_column_of_an_item(api, monkeypatch):
    for r in demo_api().records:
        r["slots"] = [{**s, "booking_id": r["id"]} for s in r["slots"]]

    def answer(cfg, profile, rows, base, **more):
        spec = copy.deepcopy(base)
        spec["columns"][0]["name"], spec["key"] = "booking_id", ["booking_id"]
        return {"spec": spec, "drafter": "ai"}

    monkeypatch.setattr(ai_draft, "draft_with_ai", answer)
    monkeypatch.setattr(llm, "load_llm_settings", lambda s: None)
    r = rest_source.try_it(api, D, SYS, SOURCE)
    d = rest_source.draft_object(api, D, SYS, OBJ, {**r["source"], **SOURCE}, r["sample_id"], use_ai=True)
    assert catalog.get_draft(api, d["id"])["valid"]
    assert "slot_booking_id" in [c["name"] for c in d["spec"]["child_tables"][0]["columns"]]


def test_a_list_that_is_gone_from_every_record_is_said_in_the_message(api):
    spec = full(api)
    run(api, spec)
    for r in demo_api().records:
        del r["slots"]
    out = run(api, spec)
    assert out[-1]["status"] == "succeeded" and "No record has items in $.slots" in out[-1]["message"]


def test_records_that_are_only_deleted_say_nothing_of_their_lists(api):
    spec = onboard(api)
    run(api, spec)
    at = (datetime.now(timezone.utc) - timedelta(minutes=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
    for r in demo_api().records[:2]:
        r.update(status="deleted", updated_at=at)
    out = run(api, spec)
    assert out[-1]["rest_api"]["tables"][1]["closed"] and "No record" not in out[-1]["message"]


def test_the_time_zone_note_says_where_the_time_is(api):
    text = '{"data": [{"id": 1, "legs": [{"at": "2026-05-01T10:00:00", "n": 1}]}]}'
    asked = [s for s in rest_source.from_sample(api, D, SYS, [text], SOURCE)["settings"] if "$.legs[].at" in str(s)]
    assert asked
