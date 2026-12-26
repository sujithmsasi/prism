"""PRISM command line. Thin: parses arguments and calls core."""

from __future__ import annotations

import logging
import argparse
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from prism.connectors.file_csv import land_file
from prism.core import system_renames, waiting
from prism.core.catalog import make_engine, reset_local_data
from prism.core.config import Settings, load_settings
from prism.core.pipeline import RunResult, run_file
from prism.core.spec_io import dump_object_spec, json_schema_text, load_object_spec

DEFAULT_SPEC = "specs/finance_accounting/adyen_settlement_detail.yaml"


def _engine(settings: Settings, name: str | None = None):
    from prism.core.catalog import EngineUnavailable

    try:
        return make_engine(settings, name)
    except EngineUnavailable as exc:
        raise SystemExit(f"{exc}\nRun `python -m prism engines` to check the set-up, or use --engine local.") from exc


def _spec_path(settings: Settings, value: str) -> Path:
    path = Path(value)
    return path if path.is_absolute() or path.exists() else settings.root / path


def print_result(r: RunResult, out=sys.stdout) -> None:
    print(f"\n== {r.file}  ->  {r.status.upper()}", file=out)
    print(f"   {r.message}", file=out)
    if r.rows:
        print("   rows: " + ", ".join(f"{k}={v}" for k, v in r.rows.items()), file=out)
    if r.schema_change:
        print(f"   schema change: added={r.schema_change['added']} missing={r.schema_change['missing']}", file=out)
    for c in r.checks:
        print(f"   [{c.status:4}] {c.layer:8} {c.name:26} {c.detail}", file=out)
        if not c.passed:
            for s in c.samples:
                print(f"            - {s}", file=out)


def cmd_validate(args, settings: Settings) -> int:
    spec = load_object_spec(_spec_path(settings, args.spec))
    print(f"OK: {spec.domain}.{spec.object} ({len(spec.columns)} columns, key {spec.key})")
    return 0


def cmd_fmt(args, settings: Settings) -> int:
    path = _spec_path(settings, args.spec)
    canonical = dump_object_spec(load_object_spec(path))
    current = path.read_text(encoding="utf-8")
    if args.check:
        if current != canonical:
            print(f"{path} is not in canonical form; run: python -m prism fmt {args.spec}")
            return 1
        print(f"{path} is canonical")
        return 0
    path.write_text(canonical, encoding="utf-8", newline="\n")
    print(f"wrote {path}")
    return 0


def cmd_schema(args, settings: Settings) -> int:
    text = json_schema_text()
    if args.out:
        Path(args.out).write_text(text + "\n", encoding="utf-8")
        print(f"wrote {args.out}")
    else:
        print(text)
    return 0


def cmd_generate(args, settings: Settings) -> int:
    from data.synthetic.generate import write_fixtures

    for name, path in write_fixtures(args.out, args.seed, args.rows).items():
        print(f"{name:13} {path}")
    return 0


def cmd_land(args, settings: Settings) -> int:
    spec = load_object_spec(_spec_path(settings, args.spec))
    for f in args.files:
        print(f"landed {land_file(settings, spec, f)}")
    return 0


def cmd_run(args, settings: Settings) -> int:
    spec = load_object_spec(_spec_path(settings, args.spec))
    staging_only = args.to == "staging"
    if staging_only and args.waiting:
        print("Choose one: --to staging leaves rows in staging, and --waiting loads them")
        return 1
    if staging_only:
        try:
            waiting.check(spec, force=args.force, sample="extract_full" if args.full else None)
        except waiting.CannotWait as exc:
            print(exc)
            return 1
    if args.waiting:
        return _load_waiting(args, settings, spec)
    if spec.source.connector == "jdbc":  # extract the table to landing, then run it (D49)
        from prism.core import catalog
        from prism.core.jdbc_source import SourceError

        try:
            spec = catalog.load_object(settings, spec.domain, spec.object)
            results = catalog.run_object(settings, spec, sample="extract_full" if args.full else "extract",
                                         force=args.force, engine=args.engine, to=args.to)
        except catalog.EngineUnavailable as exc:
            print(exc)
            return 1
        except SourceError as exc:
            print(exc)
            return 1
        for r in results:
            print(f"{r['status']:24} {r['file']}  {r['message']}")
        _print_live_marts(results[-1].get("live_marts") if results else None)
        return 0 if all(r["status"] in catalog.OK_STATUSES for r in results) else 2
    if spec.source.connector not in ("file_csv", "file_json", "cdc"):
        print(f"run is not available yet for {spec.source.connector} objects")
        return 1
    engine = _engine(settings, args.engine)
    print(f"engine: {engine.name}")
    files = [Path(f) for f in args.files]
    if not files:
        from prism.core.catalog import landed_files

        files = landed_files(settings, spec)
    if not files:
        print("no landed files found")
        return 1
    business_date = date.fromisoformat(args.business_date) if args.business_date else None
    if spec.is_json:
        from prism.core import json_source

        runs = json_source.run(settings, spec, engine, files, force=args.force, business_date=business_date)
        for r in runs:
            print_json_run(r)
        _run_live_marts(settings, spec, runs, args.engine)
        return 0 if all(r["status"] in ("succeeded", "skipped_already_loaded") for r in runs) else 2
    results = [run_file(settings, spec, f, engine, force=args.force, business_date=business_date, staging_only=staging_only) for f in files]
    for r in results:
        print_result(r)
    _run_live_marts(settings, spec, [r.to_dict() for r in results], args.engine)
    return 0 if all(r.ok for r in results) else 2


def _load_waiting(args, settings: Settings, spec) -> int:
    from prism.core import catalog

    try:
        results = catalog.load_waiting(settings, spec, engine=args.engine)
    except catalog.EngineUnavailable as exc:
        print(exc)
        return 1
    if not results:
        print(f"no rows of {spec.object} wait in staging")
    for r in results:
        print(f"{r['status']:24} {r['file']}  {r['message']}")
    _print_live_marts(results[-1].get("live_marts") if results else None)
    return 0 if all(r["status"] in catalog.OK_STATUSES for r in results) else 2


def _run_live_marts(settings: Settings, spec, results: list[dict], engine: str | None) -> None:
    from prism.core import live_model

    _print_live_marts(live_model.after_loads(settings, spec.domain, {spec.object: results}, engine))


def _print_live_marts(runs: list[dict] | None) -> None:
    for ran in runs or []:
        print(f"\nlive mart {ran['model']}: {ran['status']}. {ran['message']}")


def print_json_run(run: dict) -> None:
    j = run["json"]
    print(f"\n== {run['file']}  ->  {run['status'].upper()}\n   {run['message']}")
    if j["records"]:
        print(f"   split: {j['records']:,} records, {j['megabytes']:,} MB in {j['split_seconds']} s, {j['parts']} parts "
              f"({j['changed']:,} new or changed, {j['unchanged']:,} unchanged, {j['left_out']:,} left out)")
    for t in j["tables"] if run["status"] == "succeeded" else ():
        print(f"   {t['ref']:30} new {t['new']:,}, changed {t['changed']:,}, unchanged {t['unchanged']:,}, "
              f"closed {t['closed']:,}")
    for c in run["checks"]:
        if c["status"] != "PASS":
            print(f"   [{c['status']:4}] {c['layer']:8} {c['name']:26} {c['detail']}")


def cmd_json_split(args, settings: Settings) -> int:
    """Split a JSON file into parts, without a spec: to see how a real, very large file behaves (D178)."""
    from prism.core.json_onboard import JsonSampleError
    from prism.core.json_source import JsonSplitError, split_only

    told = 0

    def progress(s) -> None:
        nonlocal told
        if s.bytes_read - told > 1_000_000_000:
            told = s.bytes_read
            print(f"  {s.bytes_read / 1e9:,.0f} GB read, {s.records:,} records, {len(s.parts)} parts", flush=True)

    try:
        result, found = split_only(args.file, args.out, key=args.key, records_path=args.records_path, index=args.index,
                                   part_records=args.part_records, part_mb=args.part_mb, progress=progress)
    except (JsonSplitError, JsonSampleError, OSError) as exc:
        print(f"{exc}")
        return 1
    print(f"records at   {found['records_path']} ({result.layout})")
    print(f"key          {found['key']}")
    print(f"records      {result.records:,}: {result.changed:,} new or changed, {result.unchanged:,} unchanged")
    print(f"parts        {len(result.parts)} in {args.out}")
    print(f"time         {result.seconds:,.1f} s for {result.bytes_read / 1e6:,.0f} MB of JSON "
          f"({result.mb_per_second:,.0f} MB a second)")
    for t in found["child_tables"]:
        print(f"list inside  {t['path']}: up to {t['most_items']} items in a record")
    return 0


def cmd_json_sample(args, settings: Settings) -> int:
    from data.synthetic.mdm_json import write_mdm

    path = write_mdm(args.out, 10**9, day=args.day, extra=60, layout=args.layout, max_bytes=int(args.mb * 1_000_000),
                     wide=args.wide)
    print(f"wrote {path} ({path.stat().st_size / 1e6:,.0f} MB)")
    return 0


def cmd_show(args, settings: Settings) -> int:
    spec = load_object_spec(_spec_path(settings, args.spec))
    rows = _engine(settings, args.engine).read_table(spec, args.layer, limit=args.limit)
    if not rows:
        print("(no rows)")
        return 0
    cols = args.columns.split(",") if args.columns else list(rows[0])[:8]
    print(" | ".join(cols))
    for r in rows:
        print(" | ".join("" if r.get(c) is None else str(r.get(c)) for c in cols))
    return 0


def _safe_reset(settings: Settings) -> None:
    try:
        reset_local_data(settings)
    except PermissionError as exc:
        raise SystemExit(str(exc)) from exc


DEMO_STEPS = [
    ("clean", "1. Clean batch: load landing -> staging -> datalake -> base", "succeeded"),
    ("resent", "2. Same batch re-sent (rows shuffled): base skips every duplicate", "succeeded"),
    ("extra_column", "3. Batch with an extra column: stopped and flagged before the lake", "stopped_schema_change"),
    ("bad_data", "4. Batch with a bad currency and a missing batch number: stopped at staging", "stopped_tests_failed"),
]


def cmd_demo(args, settings: Settings) -> int:
    from data.synthetic.generate import write_fixtures

    if not args.keep:
        _safe_reset(settings)
    spec = load_object_spec(_spec_path(settings, args.spec))
    fixtures = write_fixtures(settings.root / "data" / "synthetic" / "out", seed=args.seed, rows=args.rows)
    engine = _engine(settings, args.engine)
    print(f"PRISM demo: {spec.domain}.{spec.object} on the {engine.name} engine")
    print(f"warehouse: {settings.warehouse}")
    ok = True
    today = datetime.now(timezone.utc).date()
    for name, title, expected in DEMO_STEPS:
        print(f"\n{title}")
        landed = land_file(settings, spec, fixtures[name], today)
        result = run_file(settings, spec, landed, engine)
        print_result(result)
        if result.status != expected:
            ok = False
            print(f"   !! expected {expected}")
    base = engine.count(spec, "base")
    datalake = engine.count(spec, "datalake")
    print(f"\nTables: datalake.{spec.table_name} = {datalake} rows, base.{spec.table_name} = {base} rows")
    print("DEMO PASSED: landing to base reconciles" if ok else "DEMO FAILED: see the steps above")
    return 0 if ok else 1


def cmd_engines(args, settings: Settings) -> int:
    """Which engines can run here, and what is missing for Spark (no JVM is started)."""
    import os

    from prism.core.catalog import engine_options

    for e in engine_options(settings):
        mark = "ok " if e["available"] else "-- "
        extra = e.get("detail") or e["reason"]
        print(f"{mark} {e['value']:6} {e['label']}{'  (default)' if e['default'] else ''}")
        if extra:
            print(f"       {extra}")
    import importlib.util
    import shutil
    import sys

    for var in ("JAVA_HOME", "HADOOP_HOME", "PRISM_SPARK_JARS", "SPARK_HOME"):
        print(f"   {var} = {os.environ.get(var) or '(not set)'}")
    print(f"   java on PATH = {shutil.which('java') or '(none)'}")
    print(f"   Python {sys.version_info[0]}.{sys.version_info[1]} ({sys.executable}); Spark workers use it too")
    if importlib.util.find_spec("pyspark") is not None:
        from prism.engine.spark_iceberg import iceberg_runtime_artifact, pinned_pyspark, spark_runtime

        rt = spark_runtime()
        print(f"   Spark {rt['version']} (Scala {rt['scala']}, from {rt['source']}); PySpark package "
              f"{rt['pyspark']}, pinned {pinned_pyspark()}; matching jar {iceberg_runtime_artifact(rt)}")
    if args.start:
        from prism.engine.spark_iceberg import get_session

        spark = get_session(settings)
        print(f"Spark {spark.version} started; Iceberg catalog ready")
    return 0


def cmd_eval(args, settings: Settings) -> int:
    """AI evals (D166): run the golden cases with the stand-in AI (default) or the real one (--live), print the
    scores and record the run beside the AI use log. Exit 1 when a case is below its floor (or worse, with
    --fail-on-worse), 2 when the run could not start."""
    import json

    from prism.core import evals

    try:
        out = evals.run(settings, live=args.live, feature=args.feature, case_ids=args.case or None,
                        repeat=args.repeat, record=not args.no_record, against=args.against,
                        progress=None if args.json else (lambda m: print(f"  running {m}", flush=True)))
    except evals.EvalError as exc:
        print(f"eval did not run: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(out, indent=1, default=str) if args.json else evals.report_text(out))
    if out.get("file") and not args.json:
        print(f"Recorded in {out['file']}")
    if out["result"] == "FAIL" or (args.fail_on_worse and out["result"] == "WORSE"):
        return 1
    return 0


def cmd_runs(args, settings: Settings) -> int:
    """The run control: runs with their business date, type, engine and status, and each layer's counts."""
    from prism.core.run_control import RunControl

    rc = RunControl(settings.warehouse)
    audits: dict[str, list[dict]] = {}
    for a in rc.table("table_audit"):
        audits.setdefault(a["run_id"], []).append(a)
    controls: dict[str, list[dict]] = {}
    for c in rc.table("control_result"):
        controls.setdefault(c["run_id"], []).append(c)
    runs = [r for r in rc.runs() if not args.object or args.object in r["object_key"]][-args.limit:]
    if not runs:
        print("(no runs recorded yet)")
        return 0
    for r in runs:
        print(f"{r['started_at'][:19]}  {r['object_key']:45} {r['etl_business_date']}  {r['run_type']:9} "
              f"#{r['attempt']}  {r['engine']:14} {r['status']}")
        for a in audits.get(r["run_id"], []):
            print(f"      {a['layer']:8} in={a['rows_in']} inserted={a['inserted']} updated={a['updated'] or 0} "
                  f"deleted={a['deleted'] or 0} unchanged={a['unchanged'] or 0} total={a['total_rows']} "
                  f"current={a['current_rows']} snapshot={a['snapshot_id']}")
        bad = [c for c in controls.get(r["run_id"], []) if c["status"] != "pass"]
        for c in bad:
            print(f"      {c['severity']:4} {c['layer']:8} {c['name']}: {c['detail']}")
    return 0


def serve_address(args, settings: Settings) -> tuple[str, int]:
    """Host and port for serve: the flag, else PRISM_HOST / PRISM_PORT from the environment or .env, else
    127.0.0.1:8000. Another app on port 8000 is common, so the port is easy to change (D73)."""
    import os

    from prism.core.local_systems import env_file_value

    def pick(flag, name: str, default: str) -> str:
        if flag not in (None, ""):
            return str(flag)
        return os.environ.get(name) or env_file_value(settings, name) or default

    host = pick(args.host, "PRISM_HOST", "127.0.0.1")
    raw = pick(args.port, "PRISM_PORT", "8000").split("#")[0].strip()
    try:
        port = int(raw)
    except ValueError:
        raise SystemExit(f"PRISM_PORT must be a number, got {raw!r}") from None
    if not 0 < port < 65536:
        raise SystemExit(f"port must be between 1 and 65535, got {port}")
    return host, port


def cmd_register(args, settings: Settings) -> int:
    from prism.core import register

    return _export(args, settings, register.export)


def cmd_day_check(args, settings: Settings) -> int:
    """The end of day check (D204). Ends with 1 when a table is Different, so a scheduler can see it, and with 2 when
    the check could not start."""
    from prism.core import catalog, day_check

    try:
        found = day_check.check(settings, args.domain, args.date, args.table, args.engine)
        text = day_check.export(settings, args.domain, args.format, date.fromisoformat(found["business_date"])) \
            if args.format != "text" else day_check.report_text(found, args.table)
    except (catalog.NotFound, ValueError) as exc:
        print(exc, file=sys.stderr)
        return 2
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Wrote {args.out}")
    else:
        sys.stdout.write(text)
    return 1 if day_check.has_difference(found, args.table) else 0


def cmd_cases(args, settings: Settings) -> int:
    """The shared test cases (D221): write the pack again, or run it on an engine. check ends with 1 when a case fails."""
    import tempfile

    from prism.core import shared_cases

    folder = Path(args.folder) if args.folder else shared_cases.PACK
    with tempfile.TemporaryDirectory() as work:
        if args.action == "write":
            from data.synthetic import shared_cases as inputs

            pack = shared_cases.write_pack(folder, inputs.cases(), Path(work))
            print(f"Wrote {len(pack.cases)} cases to {folder}. Look at the changes with git diff before you commit them.")
            return 0
        try:
            pack = shared_cases.read_pack(folder)
        except shared_cases.PackError as exc:
            print(exc, file=sys.stderr)
            return 2
        failed = 0
        for case in pack.cases:
            if args.case and case.name not in args.case:
                continue
            found = shared_cases.check_case(pack, case, args.engine, Path(work), settings.spark)
            failed += bool(found)
            print(f"{'FAIL' if found else 'PASS'}  {case.name}")
            for line in found:
                print(f"      {line}")
    return 1 if failed else 0


def cmd_glossary(args, settings: Settings) -> int:
    from prism.core import catalog, glossary, glossary_sheet

    try:
        data = glossary_sheet.export(settings, args.domain, args.table)
    except (catalog.NotFound, glossary.GlossaryError) as exc:
        print(exc, file=sys.stderr)
        return 1
    Path(args.out).write_bytes(data)
    print(f"Wrote {args.out}")
    return 0


def cmd_lineage(args, settings: Settings) -> int:
    from prism.core import lineage

    return _export(args, settings, lineage.export)


def _export(args, settings: Settings, export) -> int:
    from prism.core import catalog

    try:
        text = export(settings, args.domain, args.format)
    except catalog.NotFound as exc:
        print(exc, file=sys.stderr)
        return 1
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"Wrote {args.out}")
    else:
        sys.stdout.write(text)
    return 0


def cmd_serve(args, settings: Settings) -> int:
    import uvicorn

    from prism.api.app import create_app

    from prism.core import app_log, web_bundle

    args.host, args.port = serve_address(args, settings)
    log_cfg = app_log.setup(settings, console=True)
    print(f"PRISM UI and API on http://{args.host}:{args.port}")
    print(f"App log: {log_cfg['dir'] / 'prism.log'} at {log_cfg['level']} ({log_cfg['source']}); "
          f"live in the UI under App logs")
    bundle_note = web_bundle.warning(web_bundle.bundle_status(settings.root))
    if bundle_note:  # the app log writes to the console too
        logging.getLogger("prism.serve").warning(bundle_note)
    uvicorn.run(create_app(settings), host=args.host, port=args.port, log_level="warning")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="prism", description="PRISM declarative data platform prototype")
    p.add_argument("--config", help="config file (default: config.yaml, else config.example.yaml)")
    sub = p.add_subparsers(dest="command", required=True)

    def with_spec(sp):
        sp.add_argument("--spec", default=DEFAULT_SPEC)
        return sp

    s = sub.add_parser("validate", help="validate a spec")
    s.add_argument("spec", nargs="?", default=DEFAULT_SPEC)
    s.set_defaults(func=cmd_validate)

    s = sub.add_parser("fmt", help="rewrite a spec in canonical form")
    s.add_argument("spec", nargs="?", default=DEFAULT_SPEC)
    s.add_argument("--check", action="store_true")
    s.set_defaults(func=cmd_fmt)

    s = sub.add_parser("schema", help="print the JSON Schema of the spec models")
    s.add_argument("--out")
    s.set_defaults(func=cmd_schema)

    s = sub.add_parser("generate", help="write the synthetic fixture files")
    s.add_argument("--out", default="data/synthetic/out")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--rows", type=int, default=40)
    s.set_defaults(func=cmd_generate)

    s = with_spec(sub.add_parser("land", help="copy files into landing"))
    s.add_argument("files", nargs="+")
    s.set_defaults(func=cmd_land)

    s = with_spec(sub.add_parser("run", help="run landed files to base"))
    s.add_argument("files", nargs="*")
    s.add_argument("--force", action="store_true", help="reload files already loaded")
    s.add_argument("--full", action="store_true", help="jdbc: re-extract the whole table, ignoring the watermark")
    s.add_argument("--engine", choices=["local", "spark"], help="default: engine in config.yaml (local)")
    s.add_argument("--business-date", help="etl_business_date of the run, YYYY-MM-DD (default today, UTC)")
    s.add_argument("--to", choices=["staging", "datalake"], default="datalake",
                   help="staging: stop after the staging tests. The rows wait there for the next load")
    s.add_argument("--waiting", action="store_true", help="load only the rows that wait in staging to the datalake")
    s.set_defaults(func=cmd_run)

    s = sub.add_parser("json-split", help="split a large JSON file into parts, to try a real file without a spec")
    s.add_argument("file", help=".json, .jsonl or .ndjson, also inside .gz or .zip")
    s.add_argument("--out", required=True, help="folder for the part files")
    s.add_argument("--records-path", help="where the list of records is, such as $.entities (default: found)")
    s.add_argument("--key", help="path of the value that names a record, such as $.uri (default: found)")
    s.add_argument("--index", help="file that remembers what was split; the next file then gives only its changes")
    s.add_argument("--part-records", type=int, default=20_000)
    s.add_argument("--part-mb", type=int, default=128)
    s.set_defaults(func=cmd_json_split)

    s = sub.add_parser("json-sample", help="write a synthetic customer master export of any size")
    s.add_argument("--out", required=True, help="file to write; .gz or .zip at the end compresses it")
    s.add_argument("--mb", type=float, default=1000, help="size of the JSON text (default 1000)")
    s.add_argument("--day", type=int, choices=[1, 2], default=1, help="day 2 is the same export with a few changes")
    s.add_argument("--layout", choices=["lines", "array", "wrapped"], default="array")
    s.add_argument("--wide", action="store_true", help="about 1000 attributes in each record, with products and preferences")
    s.set_defaults(func=cmd_json_sample)

    s = with_spec(sub.add_parser("show", help="print rows from a layer"))
    s.add_argument("--layer", choices=["staging", "datalake", "base"], default="base")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--columns")
    s.add_argument("--engine", choices=["local", "spark"], help="whose tables to read (default: local)")
    s.set_defaults(func=cmd_show)

    s = with_spec(sub.add_parser("demo", help="reset, generate fixtures and run all four end to end"))
    s.add_argument("--keep", action="store_true", help="do not reset landing and warehouse first")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--rows", type=int, default=40)
    s.add_argument("--engine", choices=["local", "spark"], help="default: engine in config.yaml (local)")
    s.set_defaults(func=cmd_demo)

    s = sub.add_parser("engines", help="check which engines can run here (Spark: PySpark, Java, winutils)")
    s.add_argument("--start", action="store_true", help="also start Spark once (downloads the Iceberg jar)")
    s.set_defaults(func=cmd_engines)

    s = sub.add_parser("runs", help="print the run control: runs, layer counts and failed controls")
    s.add_argument("--object", help="part of domain.system.object to filter on")
    s.add_argument("--limit", type=int, default=20)
    s.set_defaults(func=cmd_runs)

    s = sub.add_parser("register", help="print every table of a domain with its owner, latency, refresh and users")
    s.add_argument("domain")
    s.add_argument("--format", choices=["csv", "json"], default="csv")
    s.add_argument("--out", help="write to this file instead of the screen")
    s.set_defaults(func=cmd_register)

    s = sub.add_parser("day-check", help="check that the numbers are the same from the source to the mart; ends with 1 "
                                         "when a table is different")
    s.add_argument("domain")
    s.add_argument("--date", type=date.fromisoformat, help="the business date, such as 2026-12-23 (default: today, UTC)")
    s.add_argument("--table", action="append", help="only this object or model (repeat for more)")
    s.add_argument("--engine", choices=["local", "spark"], help="default: the engine of each table's last load or run")
    s.add_argument("--format", choices=["text", "csv", "json"], default="text")
    s.add_argument("--out", help="write to this file instead of the screen")
    s.set_defaults(func=cmd_day_check)

    s = sub.add_parser("cases", help="the shared test cases: write them again, or check that an engine gives their rows")
    s.add_argument("action", choices=["write", "check"])
    s.add_argument("--engine", choices=["local", "spark"], default="local", help="check: the engine to load the files on")
    s.add_argument("--case", action="append", help="check: only this case (repeat for more)")
    s.add_argument("--folder", help="the folder of the pack (default: shared_cases in this repository)")
    s.set_defaults(func=cmd_cases)

    s = sub.add_parser("lineage", help="print where every column of a domain comes from")
    s.add_argument("domain")
    s.add_argument("--format", choices=["csv", "json"], default="csv")
    s.add_argument("--out", help="write to this file instead of the screen")
    s.set_defaults(func=cmd_lineage)

    s = sub.add_parser("glossary", help="write the Excel sheet of masters and marts for the data catalogue")
    s.add_argument("domain")
    s.add_argument("--table", action="append", help="only this table, such as finance_accounting.merchant_activity@master "
                                                    "(repeat for more)")
    s.add_argument("--out", required=True, help="the .xlsx file to write")
    s.set_defaults(func=cmd_glossary)

    s = sub.add_parser("eval", help="score the AI features on the golden set (stand-in AI unless --live)")
    s.add_argument("--live", action="store_true", help="use the AI provider in Settings > LLM connection (costs money)")
    s.add_argument("--feature", help="only one feature: object_draft, model_build, fix_with_agent, assistant, glossary, rewrite_checks or review_points")
    s.add_argument("--case", action="append", help="only this case id (repeat for more)")
    s.add_argument("--repeat", type=int, default=1, help="run each case this many times and average (live runs vary)")
    s.add_argument("--against", help="compare with this recorded run id (default: the last run of the same model)")
    s.add_argument("--no-record", action="store_true", help="do not write the run to ai-evals.jsonl")
    s.add_argument("--fail-on-worse", action="store_true", help="also exit 1 when a case dropped since the last run")
    s.add_argument("--json", action="store_true", help="print the whole run as JSON")
    s.set_defaults(func=cmd_eval)

    s = sub.add_parser("serve", help="start the API and the built UI (local only)")
    s.add_argument("--host", default=None, help="default: PRISM_HOST, else 127.0.0.1")
    s.add_argument("--port", type=int, default=None, help="default: PRISM_PORT, else 8000")
    s.set_defaults(func=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings(config_file=args.config)
    if args.func is not cmd_serve:  # serve sets up its own app log, with the console (D89)
        from prism.core import app_log

        app_log.setup(settings, console=False, file_name="prism-cli.log")
    system_renames.migrate(settings)  # once: local data of the renamed seeded systems (D57)
    root = str(settings.root)
    if root not in sys.path:
        sys.path.insert(0, root)
    return args.func(args, settings)
