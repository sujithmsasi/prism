"""What goes into the shared test cases (D229): for each case a spec, its input files and the order to load them.

Everything is synthetic and comes out the same on every run. `python -m prism cases write` loads these on the local
engine and writes the pack in `shared_cases/`."""

from __future__ import annotations

import csv
import io
import random
import tempfile
from datetime import datetime, timedelta
from pathlib import Path

from data.synthetic import dms_cdc, generate, qlik_cdc
from data.synthetic.change_stories import STORIES
from prism.core.shared_cases import CaseInput
from prism.core.spec import ObjectSpec
from prism.core.spec_io import load_object_spec

# The specs of the cases are kept here, apart from the seeded ones: a case, and its digest, must not change when a
# seeded spec gets another description or tag.
SPECS = Path(__file__).resolve().parent / "case_specs"
SETTLEMENT_ROWS = 12
RANDOM_KEYS = 40

def _spec(name: str) -> ObjectSpec:
    """One of the specs kept for the cases."""
    return load_object_spec(SPECS / f"{name}.yaml")


def _with(spec: ObjectSpec, datalake: dict | None = None, base: dict | None = None, **changes) -> ObjectSpec:
    """A copy of a spec with other settings for the datalake, base or the spec itself."""
    if datalake is not None:
        changes["datalake"] = spec.datalake.model_copy(update=datalake)
    if base is not None:
        changes["base"] = spec.base.model_copy(update=base)
    return spec.model_copy(update=changes)


def _csv(header: list[str], rows: list[dict[str, str]]) -> bytes:
    """Rows as CSV bytes with a header row and plain line ends."""
    text = io.StringIO()
    writer = csv.DictWriter(text, fieldnames=header, lineterminator="\n")
    writer.writeheader()
    writer.writerows(rows)
    return text.getvalue().encode("utf-8")


# Settlement files ----------------------------------------------------------------------------------------------------

def _settlement_files() -> dict[str, bytes]:
    """The four standard fixtures, and a corrected file: three rows have another value and two rows are gone."""
    with tempfile.TemporaryDirectory() as folder:
        files = {name: path.read_bytes() for name, path in generate.write_fixtures(folder, rows=SETTLEMENT_ROWS).items()}
    rows = generate.generate_batch(101, SETTLEMENT_ROWS, 7)[2:]
    for row in rows[:3]:
        row["Merchant Reference"] = "corrected " + row["Merchant Reference"]
    files["corrected"] = _csv(generate.HEADER, rows)
    return files


def _settlement_cases() -> list[CaseInput]:
    spec = _with(_spec("adyen_settlement_detail"), base={"enabled": False})
    files = _settlement_files()
    clean, corrected = generate.file_name(101), generate.file_name(101, "_corrected")
    resent, extra, bad = generate.file_name(101, "_resent"), generate.file_name(102), generate.file_name(103)

    def case(name: str, title: str, spec: ObjectSpec, *steps: tuple[str, str]) -> CaseInput:
        return CaseInput(name, title, spec, {file: files[key] for file, key in steps}, [file for file, _ in steps])

    return [
        case("file_changed_rows_keep_history", "A corrected file: a changed row gets a new version, and a row that is gone stays",
             spec, (clean, "clean"), (corrected, "corrected")),
        case("file_same_rows_in_another_order", "The same rows again in another order add no version",
             spec, (clean, "clean"), (resent, "resent")),
        case("file_same_file_again_is_skipped", "A file that was loaded before is skipped",
             spec, (clean, "clean"), (clean, "clean")),
        case("file_new_column_stops_the_load", "A file with a column that the spec does not have stops, and the tables stay",
             spec, (clean, "clean"), (extra, "extra_column")),
        case("file_bad_data_stops_the_load", "A file that fails its tests stops, and the tables stay",
             spec, (clean, "clean"), (bad, "bad_data")),
        case("file_every_row_kept", "A datalake that keeps every landed row", _with(spec, datalake={"history": "append"}),
             (clean, "clean"), (corrected, "corrected")),
        case("file_base_copy", "Base has the current rows of the datalake", _with(spec, base={"enabled": True}),
             (clean, "clean"), (corrected, "corrected")),
        case("file_base_history", "Base keeps history too", _with(spec, base={"enabled": True, "history": "scd2"}),
             (clean, "clean"), (corrected, "corrected")),
    ]


# Full files ----------------------------------------------------------------------------------------------------------

def _full_file_cases() -> list[CaseInput]:
    """Three full files of batch totals: B is missing from the second one, and C from the third."""
    spec = _spec("eft_batch_summary")
    header = ["Batch Reference", "Currency", "Total Amount", "Instruction Count"]

    def file(*refs: str) -> bytes:
        return _csv(header, [dict(zip(header, [ref, "USD", "5.00", "1"])) for ref in refs])

    files = {"batch_summary_1.csv": file("A", "B", "C"), "batch_summary_2.csv": file("A", "C"),
             "batch_summary_3.csv": file("A", "B")}
    kinds = [
        ("full_file_closes_missing_keys", "A key that a full file no longer has is closed in the datalake",
         _with(spec, base={"enabled": False})),
        ("full_file_base_copy", "A key that a full file no longer has leaves base", spec),
        ("full_file_base_history", "A key that a full file no longer has is closed in a base with history",
         _with(spec, base={"history": "scd2"})),
    ]
    return [CaseInput(name, title, kind, files, list(files)) for name, title, kind in kinds]


# Qlik change files ---------------------------------------------------------------------------------------------------

def _change_files(stories: list[str]) -> dict[str, bytes]:
    """Qlik change files for stories such as "I05a | U10b D11b". The number of a story is its payment id, a step is a
    file, and the letter is the transit status. Every file has the changes of all stories for that step."""
    template = qlik_cdc.feeds()["initial"][0]
    words = {"I": "INSERT", "U": "UPDATE", "D": "DELETE"}
    steps = [[step.split() for step in story.split("|")] for story in stories]
    files = {}
    for n in range(max(len(story) for story in steps)):
        at, rows = datetime(2026, 11, 30) + timedelta(hours=n), []
        for key, story in enumerate(steps):
            for change in (story[n] if n < len(story) else []):
                op, seq, status = change[0], change[1:3], change[3:]
                when = at if seq == "--" else at + timedelta(seconds=int(seq))
                rows.append({**template, "payment_id": str(key), "payment_reference": f"P{key}",
                             "header__change_seq": "" if seq == "--" else f"{int(seq):035d}",
                             "header__change_oper": op, "header__operation": words[op], "transit_status": status,
                             "header__timestamp": when.strftime("%Y-%m-%d %H:%M:%S.%f")})
        files[f"payment_in_transit__ct_20261130T{n:02d}0000.csv"] = _csv(list(template), rows)
    return files


def _random_stories(keys: int, seed: int = 11) -> list[str]:
    """Keys with three files of one to three changes each, in the order a source makes them: an insert first, a delete
    only of a row that is there, sequences that only go up. Then one of the first two files comes again, late."""
    rnd, out = random.Random(seed), []
    for _ in range(keys):
        sequences, files, value = iter(sorted(rnd.sample(range(1, 99), 9))), [], None
        for _ in range(3):
            changes = []
            for _ in range(rnd.randint(1, 3)):
                if value is None:
                    op, value = "I", rnd.choice("abc")
                    shown = value
                else:
                    op = rnd.choice("UUD")
                    shown = value if op == "D" else rnd.choice("abc".replace(value, ""))
                    value = None if op == "D" else shown
                changes.append(f"{op}{next(sequences):02d}{shown}")
            files.append(" ".join(changes))
        files.append(rnd.choice(files[:2]))
        out.append(" | ".join(files))
    return out


def _qlik_cases() -> list[CaseInput]:
    spec = _spec("payment_in_transit")
    no_base, history = _with(spec, base={"enabled": False}), _with(spec, base={"history": "scd2"})
    with tempfile.TemporaryDirectory() as folder:
        # The repository keeps text files with plain line ends, and a case is compared byte for byte
        days = {path.name: path.read_bytes().replace(b"\r\n", b"\n") for path in qlik_cdc.write_files(folder).values()}
    first, second = qlik_cdc.FILES["initial"], qlik_cdc.FILES["changes"]
    late = {**days, "payment_in_transit__ct_20261130T090000.csv": days[first].rstrip(b"\n")}  # the same rows, other bytes
    # A row of a new full load has no sequence, so in the stories the sequence column may be blank
    columns = [c.model_copy(update={"required": c.required and c.name != spec.source.sequence_column}) for c in spec.columns]
    told, told_no_base, told_history = (_with(kind, columns=columns) for kind in (spec, no_base, history))
    stories = _change_files([story for story, _ in STORIES.values()])
    one_file = _change_files(["I05a", "I05a | U10b D11b", "I05a"])
    random_files = _change_files(_random_stories(RANDOM_KEYS))
    arrival = _with(no_base, datalake={"effective_date": None, "effective_date_column": None})
    return [
        CaseInput("qlik_two_days", "Change files of two days: inserts, then updates, a delete and new rows",
                  spec, days, [first, second]),
        CaseInput("qlik_two_days_by_arrival", "The same two days, with versions dated by the time of the load",
                  arrival, days, [first, second]),
        CaseInput("qlik_older_file_comes_again", "The first day's changes come again after the second day and change nothing",
                  spec, late, list(late)),
        CaseInput("qlik_update_and_delete_in_one_file", "An update and its delete in one file leave no current row",
                  spec, one_file, list(one_file)),
        CaseInput("qlik_change_stories", f"{len(STORIES)} stories of late, repeated and mixed changes, with base",
                  told, stories, list(stories)),
        CaseInput("qlik_change_stories_datalake_only", f"The same {len(STORIES)} stories without base",
                  told_no_base, stories, list(stories)),
        CaseInput("qlik_change_stories_base_history", f"The same {len(STORIES)} stories with a base that keeps history",
                  told_history, stories, list(stories)),
        CaseInput("qlik_random_changes", f"{RANDOM_KEYS} keys with random changes, and an older file that comes again",
                  spec, random_files, list(random_files)),
    ]


# AWS DMS files -------------------------------------------------------------------------------------------------------

def _dms_cases() -> list[CaseInput]:
    with tempfile.TemporaryDirectory() as folder:
        files = {path.name: path.read_bytes() for path in dms_cdc.write_files(folder).values()}
    order = [f"{dms_cdc.FILES['full_load']}.csv", f"{dms_cdc.FILES['changes']}.csv"]
    return [CaseInput("dms_full_load_then_changes", "AWS DMS files without a header row: a full load, then changes",
                      _spec("bank_transfer"), files, order)]


# Time zones ----------------------------------------------------------------------------------------------------------

ZONES = ["CEST", "BST", "EDT", "PST", "PDT", "SGT", "AEST", "+02:00", "cet", "CET", "EST", "UTC", "Europe/Amsterdam", ""]


def _time_zone_cases() -> list[CaseInput]:
    """Shop events at 12:00 by the clock of each time zone, and one with a code that three countries use."""
    spec = ObjectSpec.model_validate({
        "domain": "finance_accounting", "object": "shop_event", "owner": "domain owner",
        "description": "Events with a local time and its time zone (synthetic).",
        "source": {"system": "shop", "connector": "file_csv", "location": "landing/finance_accounting/shop/shop_event/",
                   "file_pattern": "shop_event_*.csv"},
        "columns": [{"name": "event_id", "source": "Event Id", "type": "int", "required": True},
                    {"name": "event_time", "source": "Event Time", "type": "timestamp", "time_zone_from": "time_zone"},
                    {"name": "time_zone", "source": "TimeZone", "type": "string"}],
        "key": ["event_id"],
        "tests": {"generated": ["key_unique", "key_not_null", "required_not_null", "types_parse", "row_counts"]}})
    header = ["Event Id", "Event Time", "TimeZone"]

    def file(zones: list[str]) -> bytes:
        return _csv(header, [dict(zip(header, [str(n), "2026-07-01 12:00:00", zone])) for n, zone in enumerate(zones, start=1)])

    return [
        CaseInput("file_time_zone_codes", "A time is read with the time zone code or offset in its own row",
                  spec, {"shop_event_1.csv": file(ZONES)}, ["shop_event_1.csv"]),
        CaseInput("file_unclear_time_zone_stops", "IST can mean three time zones, so the load stops and the table stays",
                  spec, {"shop_event_1.csv": file(ZONES), "shop_event_2.csv": file(["UTC", "IST"])},
                  ["shop_event_1.csv", "shop_event_2.csv"]),
    ]


def cases() -> list[CaseInput]:
    """Every case of the pack, in the order of the index."""
    return _settlement_cases() + _full_file_cases() + _qlik_cases() + _dms_cases() + _time_zone_cases()
