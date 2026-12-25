"""Onboarding without AI: upload a sample CSV, profile it, and draft a spec by rules (D14, D28)."""

from __future__ import annotations

import csv
import hashlib
import io
import json
import re
import uuid
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from itertools import combinations
from pathlib import Path
from typing import Any

from prism.core.config import Settings
from prism.core.types import MANY_MEANINGS, ZONE_CODES, ParseError, parse_value

MAX_SAMPLE_BYTES = 20 * 1024 * 1024
PROFILE_ROWS = 5000
SYNTHETIC_SAMPLES = {"payout_summary": "Synthetic payout summary (25 rows), a new object to onboard",
                     "customer_export": "Synthetic customer master export (300 JSON records with lists inside)"}
GENERATED_TESTS = ["key_unique", "key_not_null", "required_not_null", "types_parse", "patterns", "row_counts"]
CURRENCY = re.compile(r"^[A-Z]{3}$")


class SampleError(ValueError):
    pass


def _samples_dir(settings: Settings) -> Path:
    path = settings.warehouse / "_prism" / "samples"
    path.mkdir(parents=True, exist_ok=True)
    return path


def is_json_sample(name: str) -> bool:
    from prism.connectors.file_json.reader import is_json_name

    return is_json_name(name)


def save_sample(settings: Settings, filename: str, content: bytes, partial: bool = False) -> dict[str, Any]:
    """Keep an uploaded sample. `partial`: only the first part of a larger JSON file was sent, which is enough to
    find its columns, but not a file to load (D178)."""
    name = Path(filename or "").name
    parquet = name.lower().endswith(".parquet")
    is_json = is_json_sample(name)
    if not (name.lower().endswith(".csv") or parquet or is_json):
        raise SampleError("only CSV, Parquet and JSON files can be uploaded (.csv, .parquet, .json, .jsonl, .ndjson, "
                          "or JSON inside .gz or .zip)")
    if partial and (not is_json or name.lower().endswith(".zip")):
        raise SampleError("send the whole file: only a JSON file that is not zipped can be read from its first part")
    if not re.fullmatch(r"[A-Za-z0-9._ -]+", name):
        raise SampleError("use a file name with letters, digits, dots, dashes, spaces or underscores")
    if not content:
        raise SampleError("the file is empty")
    if len(content) > MAX_SAMPLE_BYTES:
        raise SampleError(f"the file is larger than {MAX_SAMPLE_BYTES // (1024 * 1024)} MB")
    if parquet:  # D98: AWS DMS can write Parquet
        if not (content.startswith(b"PAR1") and content.endswith(b"PAR1")):
            raise SampleError("the file is not a Parquet file")
    elif not is_json:  # the JSON reader checks its text record by record
        try:
            content.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise SampleError("the file is not UTF-8 text") from exc
    sample_id = uuid.uuid4().hex[:12]
    folder = _samples_dir(settings) / sample_id
    folder.mkdir()
    path = folder / name
    path.write_bytes(content)
    record = {
        "id": sample_id, "name": name, "size": len(content), "sha256": hashlib.sha256(content).hexdigest(),
        "uploaded": datetime.now(timezone.utc).isoformat(), **({"partial": True} if partial else {}),
    }
    (folder / "sample.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    return record


def synthetic_sample(settings: Settings, name: str) -> dict[str, Any]:
    if name not in SYNTHETIC_SAMPLES:
        raise LookupError(f"synthetic sample {name!r} not found")
    if name == "customer_export":
        from data.synthetic.mdm_json import write_files

        path = write_files(settings.root / "data" / "synthetic" / "out" / "mdm_json")["day1"]
        return save_sample(settings, path.name, path.read_bytes())
    from data.synthetic.payouts import write_payouts

    path = write_payouts(settings.root / "data" / "synthetic" / "out")
    return save_sample(settings, path.name, path.read_bytes())


def get_sample(settings: Settings, sample_id: str) -> dict[str, Any]:
    if not re.fullmatch(r"[0-9a-f]{12}", sample_id or ""):
        raise LookupError(f"sample {sample_id!r} not found")
    meta = _samples_dir(settings) / sample_id / "sample.json"
    if not meta.exists():
        raise LookupError(f"sample {sample_id!r} not found")
    record = json.loads(meta.read_text(encoding="utf-8"))
    record["path"] = str(meta.parent / record["name"])
    return record


def list_samples(settings: Settings) -> list[dict[str, Any]]:
    out = []
    for meta in _samples_dir(settings).glob("*/sample.json"):
        out.append(get_sample(settings, meta.parent.name))
    return sorted(out, key=lambda s: s["uploaded"], reverse=True)


# Profiling ---------------------------------------------------------------------------------------

def _parses(values: list[str], type_name: str) -> bool:
    try:
        for v in values:
            parse_value(v, type_name)
    except ParseError:
        return False
    return True


def infer_type(values: list[str]) -> str:
    """The narrowest spec type every non-blank value parses as, with the same parser staging uses."""
    vals = [v.strip() for v in values if v and v.strip()]
    if not vals:
        return "string"
    lows = {v.lower() for v in vals}
    if lows <= {"true", "false", "yes", "no"}:
        return "boolean"
    if all(re.fullmatch(r"[+-]?\d+", v) for v in vals):
        if any(len(v.lstrip("+-")) > 1 and v.lstrip("+-").startswith("0") for v in vals):
            return "string"  # leading zeros: a code, not a number
        return "int" if _parses(vals, "int") else "bigint"
    if all(re.fullmatch(r"[+-]?\d*\.\d+|[+-]?\d+", v) for v in vals):
        try:
            scale = max(-Decimal(v).as_tuple().exponent for v in vals)
        except InvalidOperation:
            scale = 2
        scale = max(scale, 2)
        return f"decimal(18,{min(scale, 8)})" if scale <= 8 else "string"
    if all(re.fullmatch(r"\d{4}-\d{2}-\d{2}", v) for v in vals) and _parses(vals, "date"):
        return "date"
    if _parses(vals, "timestamp"):
        return "timestamp"
    return "string"


def snake_case(header: str) -> str:
    name = re.sub(r"[^0-9a-zA-Z]+", "_", re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", header)).strip("_").lower()
    name = re.sub(r"_+", "_", name)
    if not name or not name[0].isalpha():
        name = f"col_{name}" if name else "col"
    return name


def candidate_key(headers: list[str], rows: list[list[str]], stats: dict[str, dict[str, Any]]) -> list[str]:
    """Smallest set of fully populated columns whose values are unique, preferring id-like names."""
    total = len(rows)
    full = [h for h in headers if stats[h]["nulls"] == 0]
    idlike = re.compile(r"(id|reference|ref|number|key|code)$", re.I)
    singles = [h for h in full if stats[h]["distinct"] == total]
    if singles:
        return [sorted(singles, key=lambda h: (not idlike.search(h), headers.index(h)))[0]]
    ranked = sorted(full, key=lambda h: -stats[h]["distinct"])[:8]
    index = {h: i for i, h in enumerate(headers)}
    for size in (2, 3, 4):
        for combo in combinations(ranked, size):
            if len({tuple(r[index[h]] for h in combo) for r in rows}) == total:
                return sorted(combo, key=headers.index)
    return [full[0]] if full else headers[:1]


def profile_sample(settings: Settings, sample_id: str, records_path: str | None = None,
                   kind: str | None = None, lists: dict[str, str] | None = None) -> dict[str, Any]:
    """What a sample holds. For a JSON file `records_path` says where the records are, `kind` which kind to load, and
    `lists` what becomes of each list: a table, one column with its text, or nothing."""
    sample = get_sample(settings, sample_id)
    path = Path(sample["path"])
    if is_json_sample(sample["name"]):
        from prism.core import json_onboard

        try:
            found = json_onboard.profile(path, records_path=records_path or None, kind=kind or None, lists=lists)
        except ValueError as exc:
            raise SampleError(str(exc)) from exc
        return {"sample": {k: v for k, v in sample.items() if k != "path"}, **found}
    if path.suffix.lower() == ".parquet":
        from prism.connectors.file_csv.connector import _read_parquet

        try:
            headers, parquet_rows = _read_parquet(path)
        except Exception as exc:  # noqa: BLE001 - say what is wrong with the upload instead of failing
            raise SampleError(f"the Parquet file cannot be read: {exc}") from exc
        reader = iter(parquet_rows)
    else:
        reader = csv.reader(io.StringIO(path.read_text(encoding="utf-8-sig")))
        try:
            headers = [h.strip() for h in next(reader)]
        except StopIteration as exc:
            raise SampleError("the file has no header row") from exc
    if len(set(headers)) != len(headers) or any(not h for h in headers):
        raise SampleError("every header must be present and unique")
    rows = [r + [""] * (len(headers) - len(r)) for r in reader if any(c.strip() for c in r)][:PROFILE_ROWS]
    if not rows:
        raise SampleError("the file has a header but no data rows")
    stats: dict[str, dict[str, Any]] = {}
    for i, h in enumerate(headers):
        values = [r[i].strip() for r in rows]
        present = [v for v in values if v]
        stats[h] = {
            "header": h,
            "name": snake_case(h),
            "type": infer_type(values),
            "nulls": len(values) - len(present),
            "null_rate": round((len(values) - len(present)) / len(values), 4),
            "distinct": len(set(present)),
            "examples": list(dict.fromkeys(present))[:3],
            "max_length": max((len(v) for v in present), default=0),
            "pattern": "^[A-Z]{3}$" if present and all(CURRENCY.fullmatch(v) for v in present)
            and "curr" in h.lower() else None,
        }
    key = candidate_key(headers, rows, stats)
    return {
        "sample": {k: v for k, v in sample.items() if k != "path"},
        "rows": len(rows),
        "columns": [stats[h] for h in headers],
        "candidate_key": key,
    }


# What changes from file to file, anywhere in the name (D130, D220): a date (20261208, 2026-12-08 or 2026_12_08), with or
# without a time after it, or a month (2026-12). A year after a date starts a second date, so it is not a time.
_STAMP = re.compile(r"(?<!\d)(?:(?:19|20)\d{2}([-_.]?)(?:0[1-9]|1[0-2])\1(?:0[1-9]|[12]\d|3[01])"
                    r"(?:[T_-]?\d{2}[-_.]\d{2}[-_.]\d{2}Z?|(?![_-](?:19|20)\d{2}[-_]\d)[T_-]?\d{4,12}Z?)?"
                    r"|(?:19|20)\d{2}[-_](?:0[1-9]|1[0-2]))(?!\d)", re.I)
_BATCH = re.compile(r"(batch[_-]?)\d+", re.I)
# After a date or a batch number: a number, or an id of eight letters and digits. A word with a number, region01, is no id.
_FILE_ID = re.compile(r"\*[_-](?:\d+|(?=\d|[a-z]+\d+[a-z])[0-9a-z]{8})$", re.I)
# Qlik change-table files are named after the table plus __ct (D61): adyen_receive__ct_20261208T090000.csv
_CDC_SUFFIX = re.compile(r"__ct$", re.I)


def _split_name(filename: str) -> tuple[str, str, str]:
    """The name without its ending, the dot, and the ending; .jsonl.gz is one ending."""
    ending = re.search(r"\.(?:json|jsonl|ndjson)\.gz$", filename, re.I)
    if ending:
        return filename[:ending.start()], ".", filename[ending.start() + 1:]
    return filename.rpartition(".")


def _starred(stem: str) -> str:
    """The name with a * in place of what changes: dates, a batch number, an id after these, and a number at the end."""
    starred = _BATCH.sub(r"\1*", _STAMP.sub("*", stem))
    starred = _FILE_ID.sub("*", re.sub(r"\*(?:[_.-]\*)+", "*", starred))
    starred = re.sub(r"\d+$", "*", starred)
    return starred if "*" in starred else starred + "*"  # nothing found: anything can follow the name


def suggest_file_pattern(filename: str) -> str:
    stem, dot, ext = _split_name(filename)
    return f"{_starred(stem)}{dot}{ext}"


def suggest_object_name(system: str, filename: str) -> str:
    stem = _split_name(Path(filename).name)[0] or Path(filename).stem
    stem = re.sub(r"(?:_(?:batch|part|v))?[_\-.]?\*", "", _starred(stem))
    stem = _CDC_SUFFIX.sub("", stem.rstrip("_"))
    stem = re.sub(r"_?report$", "", stem)
    name = snake_case(stem) or "new_object"
    return name if name.startswith(system + "_") else f"{system}_{name}"


_ZONE_NAME = re.compile(r"(?:(.+)_)?(?:time_?zone|tz)$")
# A time that says its own zone in its name, such as created_at_utc or booking_date_ams (Amsterdam)
_SAYS_ZONE = {"utc", "gmt", "ams", "cet", "eet", "wet", *(code.lower() for code in (*ZONE_CODES, *MANY_MEANINGS))}


def link_time_zones(columns: list[dict[str, Any]]) -> None:
    """Read a time with the time zone the file gives for it (D220). A plain TimeZone belongs to the time just before it,
    and Transaction TimeZone to Transaction Date. When it is not clear which time is meant, nothing is linked, and the
    form says that the time zone is not used."""
    open_ones = [c for c in columns if c["type"] != "timestamp" or not _SAYS_ZONE & set(c["name"].split("_"))]
    times = [c for c in open_ones if c["type"] == "timestamp"]
    for before, zone in zip([None, *open_ones], open_ones):
        named = _ZONE_NAME.match(zone["name"])
        if not named or zone["type"] != "string":
            continue
        own = [c for c in times if not named[1] or c["name"] == named[1] or c["name"].startswith(named[1] + "_")]
        exact = [c for c in own if c["name"] == named[1]] or [c for c in own if c is before]
        found = exact or (own if named[1] else [])
        if len(found) == 1:
            found[0]["time_zone_from"] = zone["name"]


def draft_from_profile(profile: dict[str, Any], *, domain: str, system: str, obj: str,
                       owner: str, landing: str | None = None, zones: bool = True) -> dict[str, Any]:
    """Rule-based drafter: names from headers, types from the profile, required from nulls, key from candidates.

    The object's files land in a folder under `landing`, the landing location of the system's File based method
    (D104); left out, landing/<domain>/<system>/. `zones` off: the source has a time zone setting of its own."""
    key_headers = profile["candidate_key"]
    columns = []
    used: set[str] = set()
    for c in profile["columns"]:
        name = c["name"]
        while name in used:
            name += "_2"
        used.add(name)
        columns.append({
            "name": name, "source": c["header"], "type": c["type"],
            "required": c["nulls"] == 0 and c["header"] in key_headers,
            "pattern": c["pattern"], "time_zone_from": None, "description": None,
        })
    if zones:
        link_time_zones(columns)
    by_header = {c["source"]: c["name"] for c in columns}
    filename = profile["sample"]["name"]
    return {
        "spec_version": 1,
        "domain": domain,
        "object": obj,
        "description": f"Onboarded from the sample {filename} ({profile['rows']} rows profiled).",
        "owner": owner,
        "source": {
            "system": system, "connector": "file_csv",
            "location": f"{(landing or f'landing/{domain}/{system}/').rstrip('/')}/{obj.removeprefix(system + '_')}/",
            "file_pattern": suggest_file_pattern(filename), "description": None,
        },
        "freshness_tier": "end_of_day",
        "load_mode": "incremental_file",
        "columns": columns,
        "key": [by_header[h] for h in key_headers],
        "key_description": "Suggested from the sample: the smallest set of filled columns with unique values.",
        "base": {"enabled": False, "history": "scd1", "dedupe": "exact_duplicates", "description": None},
        "schema_change": "stop_and_flag",
        "tests": {"generated": list(GENERATED_TESTS), "business": []},
    }
