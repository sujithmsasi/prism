"""Local times in a file become UTC with the file's own time zone column, and the suggested file name pattern fits the
next file (D220). All values are synthetic."""

import fnmatch
import re
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

import pytest

from prism.connectors.file_csv.connector import land_file
from prism.core import ai_draft, catalog, onboard
from prism.core.pipeline import run_file
from prism.core.spec import ObjectSpec
from prism.core.types import ZONE_CODES, ParseError, parse_value
from prism.engine.local_iceberg import LocalIcebergEngine

D = "finance_accounting"
FILE = "payments_accounting_report_2023_08_08.csv"
CSV = ("Psp Reference,Booking Date,TimeZone,Main Amount\n"
       "A1,2023-01-10 13:00:00,CET,10.00\n"
       "A2,2023-07-10 13:00:00,CEST,20.00\n")


def draft_of(settings, text=CSV, name=FILE):
    sample = onboard.save_sample(settings, name, text.encode())
    profile = onboard.profile_sample(settings, sample["id"])
    return profile, onboard.draft_from_profile(profile, domain=D, system="adyen", obj="adyen_payments_accounting", owner="Finance")


def zones(columns):
    return {c["name"]: c["time_zone_from"] for c in columns if c["time_zone_from"]}


def utc(*parts):
    return datetime(*parts, tzinfo=timezone.utc)


# Time zone codes --------------------------------------------------------------------------------

@pytest.mark.parametrize("code,hour", [
    ("CEST", 10), ("BST", 11), ("EDT", 16), ("CDT", 17), ("MDT", 18), ("PDT", 19), ("AEST", 2), ("JST", 3), ("SGT", 4),
    ("cest", 10), (" CEST ", 10), ("cet", 10), ("utc", 12), ("+02:00", 10), ("UTC+2", 10), ("GMT-0530", 17), ("CET", 10), ("Europe/Amsterdam", 10),
])
def test_a_zone_code_gives_the_utc_time(code, hour):
    value = parse_value("2026-07-01 12:00:00", "timestamp", code)
    assert value.replace(minute=0) == utc(2026, 7, 1, hour)


def test_every_zone_code_agrees_with_the_time_zone_database():
    """A code with one meaning there must have that offset here. SGT is not in the database under that name."""
    places = {"CEST": "Europe/Amsterdam", "EEST": "Europe/Helsinki", "WEST": "Europe/Lisbon", "BST": "Europe/London",
              "EST": "America/New_York", "EDT": "America/New_York", "CST": "America/Chicago", "CDT": "America/Chicago",
              "MST": "America/Denver", "MDT": "America/Denver", "PST": "America/Los_Angeles", "PDT": "America/Los_Angeles",
              "AKST": "America/Anchorage", "AKDT": "America/Anchorage", "AEST": "Australia/Sydney", "AEDT": "Australia/Sydney",
              "ACST": "Australia/Adelaide", "ACDT": "Australia/Adelaide", "AWST": "Australia/Perth",
              "NZST": "Pacific/Auckland", "NZDT": "Pacific/Auckland", "JST": "Asia/Tokyo", "KST": "Asia/Seoul",
              "HKT": "Asia/Hong_Kong", "SGT": "Asia/Singapore", "SAST": "Africa/Johannesburg"}
    assert set(places) == set(ZONE_CODES)
    for code, place in places.items():
        days = [datetime(2026, month, 1, 12, tzinfo=ZoneInfo(place)) for month in (1, 7)]
        named = {d.tzname(): d.utcoffset() for d in days} if code != "SGT" else {"SGT": days[0].utcoffset()}
        assert named[code] == ZONE_CODES[code], code


def test_a_code_with_more_than_one_meaning_is_not_guessed():
    with pytest.raises(ParseError, match="more than one"):
        parse_value("2026-07-01 12:00:00", "timestamp", "IST")
    with pytest.raises(ParseError, match="does not know the time zone"):
        parse_value("2026-07-01 12:00:00", "timestamp", "+25:00")


def test_a_time_that_no_calendar_has_in_utc_says_so():
    with pytest.raises(ParseError, match="9999-12-31"):
        parse_value("9999-12-31 23:59:59", "timestamp", "PST")


def test_a_time_with_its_own_offset_does_not_need_the_zone():
    assert parse_value("2026-07-01T12:00:00+00:00", "timestamp", "CEST") == utc(2026, 7, 1, 12)


# The draft ----------------------------------------------------------------------------------------

def test_the_draft_reads_the_times_with_the_time_zone_column_beside_them(settings):
    _, draft = draft_of(settings)
    assert zones(draft["columns"]) == {"booking_date": "time_zone"}


def test_each_time_zone_column_goes_to_its_own_time(settings):
    _, draft = draft_of(settings, "Id,Authorisation Date,Transaction Date,Transaction TimeZone,Authorisation TimeZone\n"
                                  "1,2026-01-01 10:00:00,2026-01-02 10:00:00,CET,PST\n")
    assert zones(draft["columns"]) == {"authorisation_date": "authorisation_time_zone",
                                       "transaction_date": "transaction_time_zone"}


def test_a_time_with_another_zone_in_its_name_is_not_linked(settings):
    text = ("Id,Booking Date (AMS),Booking Date,Booking Date TimeZone\n"
            "1,2026-01-01 19:00:00,2026-01-01 10:00:00,PST\n")
    assert zones(draft_of(settings, text)[1]["columns"]) == {"booking_date": "booking_date_time_zone"}
    for header, own in [("Created At UTC,TimeZone", None), ("Booking Date (AMS),Booking Date TimeZone", None),
                        ("Creation Date,Creation Date UTC,TimeZone", "creation_date"),
                        ("Transaction Date,Transaction Updated At UTC,Transaction TimeZone", "transaction_date")]:
        names = header.split(",")
        row = ["2026-01-01 10:00:00"] * (len(names) - 1) + ["PST"]
        linked = zones(draft_of(settings, f"{header}\n{','.join(row)}\n")[1]["columns"])
        assert list(linked) == ([own] if own else []), header
    text = "Id,Payout Start Date,Payout End Date,Amount,Payout TimeZone\n1,2026-01-01 10:00:00,2026-01-02 10:00:00,5,PST\n"
    assert zones(draft_of(settings, text)[1]["columns"]) == {}


def test_a_time_zone_of_something_else_is_left_alone(settings):
    text = "Id,Created At,Store Name,Store TimeZone,TimeZone\n1,2026-01-01 10:00:00,North,CET,CET\n"
    assert zones(draft_of(settings, text)[1]["columns"]) == {}


def test_a_new_object_stores_utc(settings):
    _, draft = draft_of(settings)
    spec = ObjectSpec.model_validate(draft)
    path = settings.root / FILE
    path.write_text(CSV, encoding="utf-8")
    engine = LocalIcebergEngine(settings)
    result = run_file(settings, spec, land_file(settings, spec, path), engine)
    assert result.ok, result.message
    rows = {r["psp_reference"]: r["booking_date"] for r in engine.read_table(spec, "datalake")}
    assert rows == {"A1": utc(2023, 1, 10, 12), "A2": utc(2023, 7, 10, 11)}


def test_the_ai_draft_keeps_the_time_zone_when_it_renames_columns(settings):
    profile, draft = draft_of(settings)
    names = {"booking_date": "booked_at", "time_zone": "booking_time_zone"}
    columns = [{**c, "name": names.get(c["name"], c["name"]), "time_zone_from": None} for c in draft["columns"]]
    merged = ai_draft.merge_proposal({"spec": {**draft, "columns": columns}}, draft, [c["header"] for c in profile["columns"]])
    assert zones(merged["columns"]) == {"booked_at": "booking_time_zone"}
    as_text = [{**c, "type": "string"} for c in columns]
    merged = ai_draft.merge_proposal({"spec": {**draft, "columns": as_text}}, draft, [c["header"] for c in profile["columns"]])
    assert zones(merged["columns"]) == {}


# A spec that is live ------------------------------------------------------------------------------

def test_a_change_of_the_time_zone_needs_a_confirmation(settings):
    _, draft = draft_of(settings)
    live = ObjectSpec.model_validate({**draft, "columns": [{**c, "time_zone_from": None} for c in draft["columns"]]})
    change = catalog.classify_change(live, ObjectSpec.model_validate(draft))
    assert change["kind"] == "breaking"
    assert any("booking_date" in line and "already loaded keep" in line for line in change["breaking"])


def test_a_time_in_the_key_is_warned_about_rows_loaded_twice(settings):
    _, draft = draft_of(settings)
    draft["key"] = ["psp_reference", "booking_date"]
    live = ObjectSpec.model_validate({**draft, "columns": [{**c, "time_zone_from": None} for c in draft["columns"]]})
    said = " ".join(catalog.classify_change(live, ObjectSpec.model_validate(draft))["breaking"])
    assert "a second time" in said and "keep the time" not in said


def test_a_time_that_becomes_text_says_only_that(settings):
    _, draft = draft_of(settings)
    text = [{**c, "time_zone_from": None, "type": "string" if c["name"] == "booking_date" else c["type"]} for c in draft["columns"]]
    change = catalog.classify_change(ObjectSpec.model_validate(draft), ObjectSpec.model_validate({**draft, "columns": text}))
    assert change["breaking"] == ["column booking_date type timestamp -> string"]


# File names ---------------------------------------------------------------------------------------

@pytest.mark.parametrize("first,following,obj", [
    ("payments_accounting_report_filtered_2023_08_08_2023_08_08_09b88550.csv",
     "payments_accounting_report_filtered_2024_01_09_2024_01_09_7c1d02aa.csv", "adyen_payments_accounting_report_filtered"),
    ("payments_accounting_report_2023_08_08.csv", "payments_accounting_report_2023_09_01.csv", "adyen_payments_accounting"),
    ("received_payments_report_2023-08-08.csv", "received_payments_report_2024-01-01.csv", "adyen_received_payments"),
    ("settlement_detail_report_2026-01-14_2026-01-20.csv", "settlement_detail_report_2026-01-21_2026-01-27.csv", "adyen_settlement_detail"),
    ("settlement_detail_report_batch_101.csv", "settlement_detail_report_batch_102.csv", "adyen_settlement_detail"),
    ("settlement_detail_report_batch_101_AB12CD34.csv", "settlement_detail_report_batch_102_ZX98YW76.csv", "adyen_settlement_detail"),
    ("20260114_sales.csv", "20260115_sales.csv", "adyen_sales"),
    ("sales_2026-01-14_EUR.csv", "sales_2026-01-15_EUR.csv", "adyen_sales_eur"),
    ("statement_2023_12.csv", "statement_2024_01.csv", "adyen_statement"),
    ("sales_2026-12-08_09-00-00.csv", "sales_2026-12-09_10-30-00.csv", "adyen_sales"),
    ("sales_2026-12-08_part1.csv", "sales_2026-12-08_part2.csv", "adyen_sales"),
    ("sales_20261208_090000_2.csv", "sales_20261209_090000_1.csv", "adyen_sales"),
    ("settlement_batch_101_2026-01-14.csv", "settlement_batch_102_2026-01-15.csv", "adyen_settlement"),
    ("sales_20261208_090000.csv", "sales_20270101_100000.csv", "adyen_sales"),
    ("sales_20261208090000.csv", "sales_20270101100000.csv", "adyen_sales"),
])
def test_the_pattern_fits_the_next_file(first, following, obj):
    pattern = onboard.suggest_file_pattern(first)
    assert fnmatch.fnmatch(first, pattern) and fnmatch.fnmatch(following, pattern), pattern
    assert re.search(r"\d", pattern) is None
    assert onboard.suggest_object_name("adyen", first) == obj


def test_the_pattern_keeps_what_does_not_change():
    assert onboard.suggest_file_pattern("payments_accounting_report_filtered_2023_08_08_2023_08_08_09b88550.csv") == \
        "payments_accounting_report_filtered_*.csv"
    assert onboard.suggest_file_pattern("sales_2026-01-14_EUR.csv") == "sales_*_EUR.csv"
    assert onboard.suggest_file_pattern("sales_2026-01-14_complete.csv") == "sales_*_complete.csv"  # a word, not an id
    assert onboard.suggest_file_pattern("sales_2026-01-14_region01.csv") == "sales_*_region*.csv"
    assert onboard.suggest_file_pattern("settlement_detail_report_batch_101_AB12CD34.csv") == "settlement_detail_report_batch_*.csv"
