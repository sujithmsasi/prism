"""Run now on a REST API object (D176, D177): pages into landing, the load, the window and its watermark, deletes, new
fields and a pull that comes back short. Everything runs against the demo API on the local engine."""

import gzip
import json
from datetime import date, datetime, timedelta, timezone

import pytest
from rest_helpers import D, OBJ, PATH, SYS, add_system, onboard

from prism.connectors.rest_api.client import forget_tokens
from prism.connectors.rest_api.mock_api import demo_api, reset_demo_api
from prism.core import catalog, job_bundle, rest_pull, run_groups, system_renames
from prism.core.ledger import Ledger
from prism.engine.local_iceberg import LocalIcebergEngine

NOW = datetime(2026, 12, 22, 6, 0, tzinfo=timezone.utc)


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


def rows(settings, spec):
    """(current rows, all versions) of the datalake."""
    found = LocalIcebergEngine(settings).read_table(spec, "datalake")
    flag, name = settings.scd2_flags["current"], settings.scd2("is_current")
    return [r for r in found if r[name] == flag], found


def run(settings, spec, sample="pull", **more):
    return catalog.run_object(settings, spec, sample=sample, **more)


def with_source(spec, **changes):
    data = spec.model_dump(mode="json", exclude_none=True)
    data["source"].update(changes)
    data["source"] = {k: v for k, v in data["source"].items() if v is not None}
    return type(spec).model_validate(data)


def manifests(settings):
    return [json.loads(p.read_text()) for p in sorted((settings.landing / D / SYS / OBJ).rglob("_manifest.json"))]


# A pull -----------------------------------------------------------------------------------------------------

def test_the_first_pull_loads_slice_by_slice_and_the_next_one_asks_only_for_changes(api):
    spec = onboard(api)
    out = run(api, spec)
    assert all(r["status"] in ("succeeded", "skipped_already_loaded") for r in out)
    current, _ = rows(api, spec)
    assert len(current) == len(demo_api().records)
    one = next(r for r in current if r["id"] == "BT-000001")
    source = demo_api().records[0]
    assert one["deposit_amount"] == source["deposit"]["amount"] and str(one["deposit_amount"]) == "25.00"
    assert one["site_name"] == source["site"]["name"] and json.loads(one["slots"]) == source["slots"]
    windows = [m["window"] for m in manifests(api)]
    assert windows[0].startswith("2026-10-01 00:00 UTC to 2026-10-31") and len(windows) >= 3

    state = rest_pull.watermarks(api).item(spec.table_name)
    end = datetime.fromisoformat(state["window_end"])
    assert timedelta(0) < datetime.now(timezone.utc) - end < timedelta(minutes=5)
    before = len(demo_api().calls)
    out = run(api, spec)
    assert [r["status"] for r in out] == ["skipped_already_loaded"] and out[0]["message"] == "no new records in the window"
    asked = demo_api().calls[before:]
    assert len(asked) == 1 and (end - rest_pull.OVERLAP).strftime("updated_from=%Y-%m-%dT%H%%3A%M") in asked[0][1]


def test_changes_make_new_versions_a_touch_makes_none_and_a_deleted_mark_closes_the_row(api):
    spec = onboard(api)
    run(api, spec)
    before, versions = rows(api, spec)
    out = run(api, spec, "demo_changes")
    assert out[-1]["status"] == "succeeded"
    current, every = rows(api, spec)
    assert len(current) == len(before) + 2 - 1  # two added, one deleted
    assert len(every) == len(versions) + 3 + 2 + 1  # changed, added, the delete; the touched one adds nothing
    gone = {r["id"] for r in before} - {r["id"] for r in current}
    assert {r["id"] for r in demo_api().records if r["status"] == "deleted"} == gone


def test_landing_keeps_the_raw_pages_as_the_api_sent_them(api):
    spec = onboard(api)
    run(api, spec)
    folder = next((api.landing / D / SYS / OBJ).glob("window=*/attempt=1"))
    page = json.loads(gzip.decompress((folder / "page-000001.json.gz").read_bytes()))
    assert set(page) == {"data", "meta", "links"}
    kept = json.loads((folder / "_manifest.json").read_text())
    assert kept["records"] == sum(f["records"] for f in kept["files"]) == kept["total_from_api"]
    assert "demo-client-secret" not in json.dumps(kept)


def test_a_new_field_is_told_once_and_does_not_stop_the_load(api):
    spec = onboard(api)
    run(api, spec)
    run(api, spec, "demo_changes")
    events = [e for e in Ledger(api.warehouse).schema_events() if e["object"] == OBJ]
    assert len(events) == 1 and events[0]["added"] == ["$.channel"] and events[0]["loaded"] is True
    assert events[0]["counts"] == {"$.channel": 5}
    run(api, spec, "demo_changes")
    assert len([e for e in Ledger(api.warehouse).schema_events() if e["object"] == OBJ]) == 1


def test_a_record_that_comes_twice_loads_once_the_newest_wins(api, monkeypatch):
    spec = with_source(onboard(api, initial_from=None), response={"records_path": "$.data"})
    first = demo_api().records[0]
    newer = {**first, "party_size": 99, "updated_at": "2026-12-01T00:00:00Z"}
    demo_api().records.append(newer)
    out = run(api, spec)
    assert out[-1]["rest_api"]["repeated"] == 1
    found = [r for r in rows(api, spec)[1] if r["id"] == first["id"]]
    assert [r["party_size"] for r in found] == [99]


def test_a_short_pull_is_tried_once_more_then_loads_nothing(api):
    spec = with_source(onboard(api, initial_from=None), request={"path": PATH, "params": {
        "demo_fault": "missing_records"}})
    with pytest.raises(rest_pull.PullError, match="says there are .* twice. Nothing was loaded"):
        run(api, spec)
    assert rest_pull.watermarks(api).item(spec.table_name) == {}
    assert len(list((api.landing / D / SYS / OBJ).glob("window=*/attempt=*"))) == 2


def test_a_failed_slice_stops_there_and_the_next_run_carries_on(api, monkeypatch):
    spec = onboard(api)
    real, seen = rest_pull.pull_window, []

    def broken(settings, spec_, session, window):
        seen.append(window)
        if len(seen) == 2:
            raise rest_pull.PullError("REST API: down. Nothing was loaded")
        return real(settings, spec_, session, window)

    monkeypatch.setattr(rest_pull, "pull_window", broken)
    with pytest.raises(rest_pull.PullError):
        run(api, spec)
    monkeypatch.setattr(rest_pull, "pull_window", real)
    assert rest_pull.watermarks(api).item(spec.table_name)["window_end"].startswith("2026-10-31")
    run(api, spec)
    assert len(rows(api, spec)[0]) == len(demo_api().records)


# Deletes ----------------------------------------------------------------------------------------------------

def full(settings):
    return onboard(settings, extract="full", window=None, initial_from=None, deletes="full_compare",
                   deleted_when=None)


def test_a_full_pull_closes_the_keys_the_api_no_longer_returns(api):
    spec = full(api)
    run(api, spec)
    gone = demo_api().records.pop(5)["id"]
    out = run(api, spec)
    assert out[-1]["rows"]["datalake_deleted"] == 1
    assert gone not in {r["id"] for r in rows(api, spec)[0]}


def test_too_many_missing_keys_or_an_empty_answer_close_nothing(api):
    spec = full(api)
    run(api, spec)
    kept = demo_api().records
    demo_api().records = kept[:len(kept) // 2]
    out = run(api, spec)
    assert out[-1]["status"] == "stopped_tests_failed" and "more than 5%" in out[-1]["message"]
    assert len(rows(api, spec)[0]) == len(kept)
    demo_api().records = []
    out = run(api, spec)
    assert out[-1]["message"] == "the API returned no records, so nothing was compared or closed"
    assert len(rows(api, spec)[0]) == len(kept)


def test_a_window_pull_never_closes_a_key_it_did_not_see(api):
    spec = onboard(api, deletes="full_compare", deleted_when=None)
    run(api, spec)
    total = len(rows(api, spec)[0])
    demo_api().records.pop(5)
    run(api, spec)
    assert len(rows(api, spec)[0]) == total
    run(api, spec, "pull_full")
    assert len(rows(api, spec)[0]) == total - 1


# Windows ----------------------------------------------------------------------------------------------------

def test_a_date_range_moves_with_today_and_reads_the_whole_last_day(api):
    spec = onboard(api, watermark_column=None, initial_from=None, window={
        "kind": "date_range", "from_param": "date_from", "to_param": "date_to", "format": "date", "days_back": 7,
        "days_ahead": 30, "date_column": "booking_time"})
    [w] = rest_pull.plan(api, spec, NOW, full=False)
    assert w.params(spec) == {"date_from": "2026-12-15", "date_to": "2027-01-21"}
    timed = with_source(spec, window={**spec.source.window.model_dump(), "format": "iso_utc"})
    assert w.params(timed)["date_to"] == "2027-01-22T00:00:00Z"


def test_the_recheck_widens_the_window_when_it_is_due(api):
    spec = onboard(api, recheck={"every": "weekly", "days": 30})
    store = rest_pull.watermarks(api)
    end = NOW - timedelta(hours=1)
    store.save(spec.table_name, end, first_pull_at=(NOW - timedelta(days=2)).isoformat())
    [w] = rest_pull.plan(api, spec, NOW, full=False)
    assert w.start == end - timedelta(minutes=10) and w.end == NOW - timedelta(minutes=2)
    store.save(spec.table_name, end, first_pull_at=(NOW - timedelta(days=8)).isoformat())
    [w] = rest_pull.plan(api, spec, NOW, full=False)
    assert w.start == NOW - timedelta(minutes=2, days=30)


def test_a_date_range_can_be_pulled_again_and_does_not_move_the_next_pull(api):
    spec = onboard(api)
    run(api, spec)
    before = rest_pull.watermarks(api).item(spec.table_name)
    out = run(api, spec, "pull_range:2026-10-05..2026-10-06")
    assert out[-1]["rest_api"]["window"] == "2026-10-05 00:00 UTC to 2026-10-07 00:00 UTC"
    assert rest_pull.watermarks(api).item(spec.table_name) == before
    with pytest.raises(rest_pull.PullError, match="end date is before"):
        run(api, spec, "pull_range:2026-10-06..2026-10-05")
    with pytest.raises(catalog.NotFound):
        run(api, spec, "pull_range")
    with pytest.raises(catalog.NotFound):
        run(api, spec, "extract")


def test_run_options_say_what_each_one_reads(api):
    spec = onboard(api)
    options = {o["value"]: o for o in catalog.run_options(api, spec)}
    assert list(options) == ["pull", "pull_full", "pull_range", "demo_changes"]
    assert options["pull"]["hint"] == "The first pull reads from 2026-10-01"
    run(api, spec)
    options = {o["value"]: o for o in catalog.run_options(api, spec)}
    assert options["pull"]["hint"].startswith("Records changed after ")
    assert catalog.runs_locally(spec)


def test_a_missing_connection_is_said_before_anything_is_landed(api, monkeypatch):
    from prism.core import rest_source

    spec = onboard(api)
    rest_source.save_connection(api, D, SYS, None)
    with pytest.raises(rest_pull.PullError, match="no REST API connection yet"):
        run(api, spec)
    assert not (api.landing / D / SYS).exists()


def test_the_business_date_and_delete_object(api):
    spec = onboard(api, initial_from=None)
    out = run(api, spec, business_date=date(2026, 12, 1))
    assert out[-1]["etl_business_date"] == "2026-12-01"
    catalog.delete_object(api, D, OBJ)
    assert rest_pull.watermarks(api).item(spec.table_name) == {}


# Publish ----------------------------------------------------------------------------------------------------

def test_only_the_rest_pull_runner_can_read_an_api_and_it_cannot_be_published_yet(api):
    spec = onboard(api)
    assert job_bundle.route(api, spec)[0] == "rest_pull"
    assert "its own job" in run_groups.ineligible_reason({"connector": "rest_api"}, {"class": "small"})


def test_a_record_pushed_out_by_a_repeated_one_is_a_short_pull(api, monkeypatch):
    """240 records came and the total is 240, but one came twice: another one was skipped. Nothing may be closed."""
    spec = onboard(api, extract="full", window=None, deletes="full_compare", deleted_when=None)
    run(api, spec)
    before = len(rows(api, spec)[0])
    real = rest_pull.fetch_pages

    def moved(*args, **kwargs):
        for page in real(*args, **kwargs):
            if page.number == 2:
                page.records[0] = demo_api().records[0]  # seen on page 1 already
            yield page

    monkeypatch.setattr(rest_pull, "fetch_pages", moved)
    with pytest.raises(rest_pull.PullError, match=r"different ones \(1 came twice\), twice. Nothing was loaded"):
        run(api, spec)
    assert len(rows(api, spec)[0]) == before


def test_a_date_range_after_days_without_a_run_leaves_no_date_out(api):
    spec = onboard(api, window={"kind": "date_range", "from_param": "from", "to_param": "to", "format": "date",
                                "days_back": 7, "date_column": "booking_time"})
    rest_pull.watermarks(api).save(spec.table_name, NOW - timedelta(days=30))
    window = rest_pull.plan(api, spec, NOW, full=False)[0]
    assert (window.start, window.end) == (date(2026, 11, 15), date(2026, 12, 22))


def test_the_saved_place_follows_a_rename(api):
    spec = onboard(api)
    run(api, spec)
    end = rest_pull.watermarks(api).item(spec.table_name)["window_end"]
    catalog.rename_object(api, D, OBJ, "bookings_times")
    renamed = catalog.load_object(api, D, "bookings_times")
    assert rest_pull.watermarks(api).item(renamed.table_name)["window_end"] == end
    assert rest_pull.watermarks(api).item(spec.table_name) == {}
    system_renames.rename_system(api, D, SYS, "reservations")
    moved = catalog.load_object(api, D, "bookings_times")
    assert moved.source.system == "reservations"
    assert rest_pull.watermarks(api).item(moved.table_name)["window_end"] == end


# Spark ------------------------------------------------------------------------------------------------------

@pytest.mark.spark
def test_spark_loads_the_same_rows_as_the_local_engine(api):
    from prism.core.config import load_settings
    from prism.engine.spark_iceberg import get_session, spark_status

    status = spark_status()
    if not status["available"]:
        pytest.skip(f"Spark engine not available: {status['reason']}")
    try:
        get_session(load_settings())
    except Exception as exc:  # noqa: BLE001 - no Iceberg runtime jar reachable, for example
        pytest.skip(f"Spark session could not start: {exc}")
    spec = onboard(api, initial_from=None)
    for sample in ("pull", "demo_changes"):
        out = run(api, spec, sample, engine="spark")
        assert out[-1]["status"] == "succeeded", out[-1]
    found = catalog.make_engine(api, "spark").read_table(spec, "datalake")
    current = [r for r in found if r[api.scd2("is_current")] == api.scd2_flags["current"]]
    live = {r["id"] for r in demo_api().records if r["status"] != "deleted"}
    assert {r["id"] for r in current} == live and len(current) == len(live)
