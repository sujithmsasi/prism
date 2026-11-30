"""PRISM command line. Thin: parses arguments and calls core."""

from __future__ import annotations

import argparse
import sys
from datetime import date, datetime, timezone
from pathlib import Path

from prism.connectors.file_csv import land_file
from prism.core import system_renames
from prism.core.catalog import make_engine, reset_local_data
from prism.core.config import Settings, load_settings
from prism.core.pipeline import RunResult, run_file
from prism.core.spec_io import dump_object_spec, json_schema_text, load_object_spec

DEFAULT_SPEC = "specs/finance_accounting/adyen_settlement_detail.yaml"


def _engine(settings: Settings):
    return make_engine(settings)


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
    if spec.source.connector == "jdbc":  # extract the table to landing, then run it (D49)
        from prism.core import catalog
        from prism.core.jdbc_source import SourceError

        try:
            spec = catalog.load_object(settings, spec.domain, spec.object)
            results = catalog.run_object(settings, spec, sample="extract_full" if args.full else "extract",
                                         force=args.force)
        except SourceError as exc:
            print(exc)
            return 1
        for r in results:
            print(f"{r['status']:24} {r['file']}  {r['message']}")
        return 0 if all(r["status"] in ("succeeded", "skipped_already_loaded") for r in results) else 2
    if spec.source.connector != "file_csv":
        print(f"run is not available yet for {spec.source.connector} objects")
        return 1
    engine = _engine(settings)
    files = [Path(f) for f in args.files]
    if not files:
        location = Path(spec.source.location)
        if location.parts and location.parts[0] == "landing":
            location = Path(*location.parts[1:])
        files = sorted((settings.landing / location).rglob(spec.source.file_pattern))
    if not files:
        print("no landed files found")
        return 1
    results = [run_file(settings, spec, f, engine, force=args.force) for f in files]
    for r in results:
        print_result(r)
    return 0 if all(r.ok for r in results) else 2


def cmd_show(args, settings: Settings) -> int:
    spec = load_object_spec(_spec_path(settings, args.spec))
    rows = _engine(settings).read_table(spec, args.layer, limit=args.limit)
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
    engine = _engine(settings)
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


def cmd_serve(args, settings: Settings) -> int:
    import uvicorn

    from prism.api.app import create_app

    dist = settings.root / "web" / "dist" / "index.html"
    print(f"PRISM UI and API on http://{args.host}:{args.port}")
    if not dist.exists():
        print("web/dist not built: the API runs, the UI does not. Build it with: cd web; npm install; npm run build")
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
    s.set_defaults(func=cmd_run)

    s = with_spec(sub.add_parser("show", help="print rows from a layer"))
    s.add_argument("--layer", choices=["staging", "datalake", "base"], default="base")
    s.add_argument("--limit", type=int, default=10)
    s.add_argument("--columns")
    s.set_defaults(func=cmd_show)

    s = with_spec(sub.add_parser("demo", help="reset, generate fixtures and run all four end to end"))
    s.add_argument("--keep", action="store_true", help="do not reset landing and warehouse first")
    s.add_argument("--seed", type=int, default=7)
    s.add_argument("--rows", type=int, default=40)
    s.set_defaults(func=cmd_demo)

    s = sub.add_parser("serve", help="start the API and the built UI (local only)")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=8000)
    s.set_defaults(func=cmd_serve)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    settings = load_settings(config_file=args.config)
    system_renames.migrate(settings)  # once: local data of the renamed seeded systems (D57)
    root = str(settings.root)
    if root not in sys.path:
        sys.path.insert(0, root)
    return args.func(args, settings)
