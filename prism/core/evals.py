"""AI evals (D166): a small golden set of inputs with known good answers, scored, so a model or prompt change
that makes PRISM's AI features worse shows up before people see it.

Each case is one YAML file in `evals/golden/`. It names the feature, the input a person would give, what a good
answer must have, and a floor (`min_score`). The harness runs the feature's real core function, the same one the
screens call, so PRISM's own checks, retries and fallbacks are part of what is scored:

- `object_draft`: AI spec drafting from a sample file (`ai_draft.draft_with_ai`, as onboarding calls it);
- `model_build`: a request's model build (`model_agent.draft_model` with the request prompt the build sends);
- `fix_with_agent`: a rebuild with the note Fix with agent queues for a failed acceptance line;
- `assistant`: a question to Ask PRISM (`assistant.chat`), with its read-only tools;
- `glossary`: the glossary drafts of one table (`glossary_agent.draft`, D195);
- `rewrite_checks`: old checks rewritten for the new columns of a model (`check_rewrite.rewrite`, D202).

Scoring is by rules, never by another model: each case gives a list of checks with weights, each check scores 0 to
1, and the case score is the weighted mean. A gate check (an AI answer was used at all) that fails makes the score
0, because a fallback to the rule-based answer is not the AI's work. Model answers are compared by running both
SQLs on the same synthetic sample rows and comparing the rows.

Two ways to run:
- **stub** (default, `make eval`, part of `make verify`): no key, no SDK, no network. A stand-in answers every
  call with the case's known good answer (`llm.stubbed`). It proves the harness, the golden set and PRISM's code
  around the AI still work; the score is 1.0 when nothing is broken.
- **live** (`make eval-live`): the provider in Settings > LLM connection (Anthropic or Bedrock) answers. Calls
  go to the AI use log tagged with the eval run, and cost what they cost.

Each run is written to `ai-evals.jsonl` beside the AI use log (`ai-calls.jsonl`), with the provider, model, a
fingerprint of the prompts, the git commit and every case's score. A run is compared with the last run of the same
provider and model: a case below its floor fails the run, and a case that dropped by more than the tolerance is
marked worse.
"""

from __future__ import annotations

import copy
import csv
import dataclasses
import hashlib
import io
import json
import re
import shutil
import subprocess
import tempfile
import time
import uuid
from collections import Counter
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import yaml

from prism.core import ai_log, llm as llm_mod
from prism.core.config import Settings

REPO_ROOT = Path(__file__).resolve().parents[2]
GOLDEN_DIR = REPO_ROOT / "evals" / "golden"
RESULTS_FILE = "ai-evals.jsonl"
DEFAULT_DOMAIN = "finance_accounting"
FEATURES = {"object_draft": "Object drafts", "model_build": "Build the model", "fix_with_agent": "Fix with agent",
            "assistant": "Ask PRISM", "glossary": "Glossary drafts", "rewrite_checks": "Old checks",
            "review_points": "Closing review points"}
STUB_PROVIDER = "stub"
STUB_MODEL = "golden-answers"
TOLERANCE = 0.1  # a case that drops by more than this against the last comparable run is marked worse
ALL_ROWS = 100_000  # previews read every sample row, not only the first page


class EvalError(ValueError):
    """A golden case is not well formed, or a run could not start; the message says which and why."""


@dataclass
class Case:
    id: str
    feature: str
    title: str
    input: dict[str, Any]
    expect: dict[str, Any]
    stub: list[Any] = field(default_factory=list)
    min_score: float = 0.8
    path: str = ""


@dataclass
class Check:
    name: str
    score: float
    weight: float = 1.0
    detail: str = ""
    gate: bool = False  # when a gate fails, the case scores 0

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "score": round(self.score, 3), "weight": self.weight, "detail": self.detail,
                "gate": self.gate}


# Golden set ---------------------------------------------------------------------------------------------------

def load_cases(folder: Path | None = None, feature: str | None = None,
               ids: list[str] | None = None) -> list[Case]:
    """The golden cases, sorted by feature then id. Raises EvalError for a malformed file or an unknown id."""
    if feature and feature not in FEATURES:
        raise EvalError(f"unknown feature {feature!r}; use one of {', '.join(FEATURES)}")
    cases = []
    for path in sorted(Path(folder or GOLDEN_DIR).glob("*.yaml")):
        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
        if not isinstance(data, dict):
            raise EvalError(f"{path.name}: a case must be a mapping")
        missing = [k for k in ("id", "feature", "title", "input", "expect") if k not in data]
        if missing:
            raise EvalError(f"{path.name}: missing {', '.join(missing)}")
        if data["feature"] not in FEATURES:
            raise EvalError(f"{path.name}: unknown feature {data['feature']!r}")
        if data["id"] != path.stem:
            raise EvalError(f"{path.name}: id {data['id']!r} must match the file name")
        cases.append(Case(id=data["id"], feature=data["feature"], title=data["title"], input=data["input"] or {},
                          expect=data["expect"] or {}, stub=list(data.get("stub") or []),
                          min_score=float(data.get("min_score", 0.8)), path=path.name))
    if feature:
        cases = [c for c in cases if c.feature == feature]
    if ids:
        unknown = sorted(set(ids) - {c.id for c in cases})
        if unknown:
            raise EvalError(f"no golden case named {', '.join(unknown)}")
        cases = [c for c in cases if c.id in ids]
    return sorted(cases, key=lambda c: (list(FEATURES).index(c.feature), c.id))


def score_of(checks: list[Check]) -> float:
    """The weighted mean of the checks; 0 when a gate check failed."""
    if any(c.gate and c.score < 1 for c in checks):
        return 0.0
    weighted = [c for c in checks if not c.gate]
    total = sum(c.weight for c in weighted)
    return round(sum(c.score * c.weight for c in weighted) / total, 3) if total else 1.0


# The stand-in provider ----------------------------------------------------------------------------------------

def _message(reply: Any) -> SimpleNamespace:
    """An SDK-shaped Message for one scripted reply: text, or tool calls ({"tools": [{"name", "input"}]})."""
    if isinstance(reply, dict) and reply.get("tools"):
        blocks = [SimpleNamespace(type="tool_use", id=f"toolu_{uuid.uuid4().hex[:10]}", name=t["name"],
                                  input=dict(t.get("input") or {})) for t in reply["tools"]]
        if reply.get("text"):
            blocks.insert(0, SimpleNamespace(type="text", text=str(reply["text"])))
        stop = "tool_use"
    else:
        text = reply.get("text", "") if isinstance(reply, dict) else reply
        text = text if isinstance(text, str) else json.dumps(text)
        blocks, stop = [SimpleNamespace(type="text", text=text)], "end_turn"
    return SimpleNamespace(content=blocks, stop_reason=stop,
                           usage=SimpleNamespace(input_tokens=0, output_tokens=0, cache_read_input_tokens=0,
                                                 cache_creation_input_tokens=0))


class Script:
    """Answers the calls of one case in order. Running out is an AI failure, as a dead provider would be."""

    def __init__(self, replies: list[Any]):
        self.replies = list(replies)
        self.calls: list[dict[str, Any]] = []

    def __call__(self, model: str, params: dict[str, Any]) -> SimpleNamespace:
        self.calls.append(params)
        if not self.replies:
            raise llm_mod.LLMUnavailable("The stand-in AI has no more answers for this case.")
        return _message(self.replies.pop(0))


def stub_settings() -> llm_mod.LLMSettings:
    return llm_mod.LLMSettings(provider=STUB_PROVIDER, model_id=STUB_MODEL, light_model_id=None, log_dir=None)


# Workspace ----------------------------------------------------------------------------------------------------

@contextmanager
def workspace(settings: Settings) -> Iterator[Settings]:
    """A throwaway copy of the specs with an empty warehouse and landing, so evals never touch real drafts, runs or
    tables, and every model input reads the same synthetic sample rows (no local or Spark data)."""
    with tempfile.TemporaryDirectory(prefix="prism-eval-") as tmp:
        root = Path(tmp)
        shutil.copytree(settings.specs, root / "specs")
        yield dataclasses.replace(settings, root=root, landing=root / "landing", warehouse=root / "warehouse",
                                  specs=root / "specs", spark={}, engine="local")


# Values and rows ----------------------------------------------------------------------------------------------

# A decimal amount written as text (no leading zero unless it is "0.x"), and an ISO date-time with a time part.
_DECIMAL_TEXT = re.compile(r"^-?(0|[1-9]\d*)\.\d+$")
_TIMESTAMP_TEXT = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}")


def _norm(value: Any) -> Any:
    if value is None or isinstance(value, bool):
        return value
    if isinstance(value, (int, float, Decimal)):
        return round(float(value), 4)
    if isinstance(value, datetime):
        # PRISM keeps timestamps in UTC, so a value without a time zone is UTC: the same moment written as
        # TIMESTAMP or TIMESTAMPTZ is the same value (the first live run marked every row wrong over this).
        if value.tzinfo is not None:
            value = value.astimezone(UTC).replace(tzinfo=None)
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    text = str(value).strip()
    # Model previews give timestamps as ISO text and amounts as Decimal text, so compare those by value too:
    # "12.50" is 12.5, and "...T17:40:00+00:00" is "...T17:40:00" (the second live run marked rows wrong over this).
    if _DECIMAL_TEXT.match(text):
        return round(float(text), 4)
    if _TIMESTAMP_TEXT.match(text):
        try:
            return _norm(datetime.fromisoformat(text))
        except ValueError:
            pass
    return text or None


def rows_match(candidate: list[dict[str, Any]], reference: list[dict[str, Any]], columns: list[str]) -> float:
    """Share of rows the two outputs agree on, over the given columns, as multisets; extra rows count against."""
    if not reference and not candidate:
        return 1.0
    def key(r: dict[str, Any]) -> tuple:
        return tuple(_norm(r.get(c)) for c in columns)
    have, want = Counter(map(key, candidate)), Counter(map(key, reference))
    matched = sum((have & want).values())
    return matched / max(len(candidate), len(reference))


def columns_differing(candidate: list[dict[str, Any]], reference: list[dict[str, Any]],
                      columns: list[str]) -> list[str]:
    """The columns whose values differ between the outputs (compared as multisets, row order aside), so a low
    row score says where to look."""
    return [c for c in columns
            if Counter(_norm(r.get(c)) for r in candidate) != Counter(_norm(r.get(c)) for r in reference)]


def _fraction(hits: int, total: int) -> float:
    return hits / total if total else 1.0


def _names(items: list[str], limit: int = 6) -> str:
    shown = ", ".join(items[:limit])
    return shown + (f" and {len(items) - limit} more" if len(items) > limit else "")


def _tries_check(tries: int) -> Check:
    score = {1: 1.0, 2: 0.5}.get(tries, 0.0)
    return Check("right on the first try", score, 1, f"{tries} {'try' if tries == 1 else 'tries'}")


def _plain_check(texts: list[str], weight: float = 1) -> Check:
    from prism.core import plain_language

    problems = [p for t in texts for p in plain_language.check_text(t)]
    detail = "; ".join(f"{p.text[:40]}: {p.hint}" for p in problems[:3]) or "no long sentences or hard words"
    return Check("plain English", max(0.0, 1 - 0.25 * len(problems)), weight, detail)


# Object drafts ------------------------------------------------------------------------------------------------

_TYPE_FAMILY = {"int": "integer", "bigint": "integer"}


def _family(type_name: str | None) -> str:
    name = str(type_name or "").lower().replace(" ", "")
    return "decimal" if name.startswith("decimal") else _TYPE_FAMILY.get(name, name)


def _sample_bytes(inp: dict[str, Any]) -> tuple[str, bytes]:
    if inp.get("sample_file"):
        path = REPO_ROOT / inp["sample_file"]
        return path.name, path.read_bytes()
    if inp.get("sample_generator") == "adyen_settlement":
        import sys

        if str(REPO_ROOT) not in sys.path:  # data/ is a folder at the repo root, as the CLI sees it
            sys.path.insert(0, str(REPO_ROOT))
        from data.synthetic.generate import HEADER, generate_batch  # synthetic data only (CLAUDE.md)

        batch = int(inp.get("batch", 9001))
        rows = generate_batch(batch, rows=int(inp.get("rows", 40)))
        out = io.StringIO()
        writer = csv.DictWriter(out, fieldnames=HEADER, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
        return f"settlement_detail_report_batch_{batch}.csv", out.getvalue().encode("utf-8")
    raise EvalError("an object_draft case needs input.sample_file or input.sample_generator")


def expected_columns(case: Case) -> tuple[list[dict[str, Any]], list[str]]:
    """The reference columns (by source header) and key, from a reference spec file or written in the case."""
    expect = case.expect
    if expect.get("reference_spec"):
        from prism.core.spec_io import load_object_spec

        spec = load_object_spec(REPO_ROOT / expect["reference_spec"])
        aliases = expect.get("aliases") or {}  # other names a reviewer accepts, by source header
        cols = [{"source": c.source, "names": [c.name, *aliases.get(c.source, [])], "type": c.type,
                 "required": c.required, "pattern": c.pattern, "classification": getattr(c, "classification", None)}
                for c in spec.columns]
        return cols, list(spec.key)
    cols = []
    for c in expect.get("columns") or []:
        names = c.get("names") or [c["name"]]
        cols.append({**c, "names": list(names)})
    return cols, list(expect.get("key") or [])


def _draft_stub(case: Case, base: dict[str, Any]) -> list[Any]:
    """The known good answer: the starting draft with the reference names, types, flags, patterns and key."""
    cols, key = expected_columns(case)
    by_source = {c["source"]: c for c in cols}
    spec = copy.deepcopy(base)
    for col in spec["columns"]:
        ref = by_source.get(col["source"])
        if not ref:
            continue
        col["name"] = ref["names"][0]
        col["type"] = ref.get("type") or col["type"]
        col["required"] = bool(ref.get("required"))
        col["pattern"] = ref.get("pattern")
        if ref.get("classification"):
            col["classification"] = ref["classification"]
        col["description"] = f"The {col['source'].lower()} of the row."
    spec["key"] = key
    spec["tests"] = {"generated": ["key_unique", "key_not_null", "required_not_null", "types_parse", "patterns",
                                   "row_counts"],
                     "business": list(case.expect.get("stub_rules") or [])}
    reply = {"spec": spec, "rationale": ["The key columns are filled and unique together in the sample.",
                                         "Money amounts are decimals."],
             "confidence": {"level": "high", "reason": "Every type parses on the sample."}}
    return [json.dumps(reply)]


def run_object_draft(ws: Settings, llm: llm_mod.LLMSettings, case: Case,
                     script: Script | None) -> tuple[list[Check], dict[str, Any]]:
    from prism.core import ai_draft, catalog, onboard, sensitive_data

    inp = case.input
    name, content = _sample_bytes(inp)
    sample = onboard.save_sample(ws, name, content)
    profile = catalog.profile_sample(ws, sample["id"])
    base = onboard.draft_from_profile(profile, domain=inp.get("domain", DEFAULT_DOMAIN),
                                      system=inp.get("system", "eval_system"), obj=inp.get("object", "eval_object"),
                                      owner="domain owner")
    rows = ai_draft.read_sample_rows(onboard.get_sample(ws, sample["id"])["path"], onboard.PROFILE_ROWS)
    guard = sensitive_data.Guard.for_settings(ws)
    base = ai_draft.label_columns(base, guard, rows)
    if script is not None and not script.replies:
        script.replies = _draft_stub(case, base)
    result = ai_draft.draft_with_ai(llm, profile, rows[:ai_draft.SAMPLE_ROWS], base, check_rows=rows, guard=guard)
    info = {"tries": result.get("tries", 0), "drafter": result["drafter"], "notice": result.get("notice")}
    checks = [Check("AI answer used", 1.0 if result["drafter"] == "ai" else 0.0, 0,
                    result.get("notice") or "the AI draft passed PRISM's checks", gate=True)]
    spec = result["spec"]
    got = {c["source"]: c for c in spec["columns"]}
    names = {c["source"]: c["name"] for c in spec["columns"]}
    cols, key = expected_columns(case)

    want_key = {k for k in key}
    have_key = set(spec.get("key") or [])
    # the key is compared by source header, so a good key with other column names still counts
    ref_name = {n: c["source"] for c in cols for n in c["names"]}
    want_src = {ref_name.get(k, k) for k in want_key}
    have_src = {next((s for s, n in names.items() if n == k), k) for k in have_key}
    jaccard = _fraction(len(want_src & have_src), len(want_src | have_src))
    checks.append(Check("key", jaccard, 3, f"expected {sorted(want_key)}, got {sorted(have_key)}"))

    typed = [c for c in cols if c.get("type")]
    wrong_types = [f"{c['source']} ({got.get(c['source'], {}).get('type')}, want {c['type']})" for c in typed
                   if _family(got.get(c["source"], {}).get("type")) != _family(c["type"])]
    checks.append(Check("types", _fraction(len(typed) - len(wrong_types), len(typed)), 3,
                        "wrong: " + _names(wrong_types) if wrong_types else f"{len(typed)} of {len(typed)} right"))

    wrong_names = [f"{c['source']} ({names.get(c['source'])})" for c in cols if names.get(c["source"]) not in c["names"]]
    checks.append(Check("column names", _fraction(len(cols) - len(wrong_names), len(cols)), 2,
                        "other names: " + _names(wrong_names) if wrong_names else "all as expected"))

    needed = [c for c in cols if c.get("required")]
    missed = [c["source"] for c in needed if not got.get(c["source"], {}).get("required")]
    checks.append(Check("required columns", _fraction(len(needed) - len(missed), len(needed)), 1,
                        "not required: " + _names(missed) if missed else f"{len(needed)} marked required"))

    patterned = [c for c in cols if c.get("pattern")]
    if patterned:
        no_pattern = [c["source"] for c in patterned if not got.get(c["source"], {}).get("pattern")]
        checks.append(Check("patterns", _fraction(len(patterned) - len(no_pattern), len(patterned)), 1,
                            "no pattern: " + _names(no_pattern) if no_pattern else "every expected pattern is there"))

    labelled = [c for c in cols if c.get("classification")]
    if labelled:
        scheme = guard.scheme
        low = [c["source"] for c in labelled
               if scheme.stricter(c["classification"], got.get(c["source"], {}).get("classification"))
               != got.get(c["source"], {}).get("classification")]
        checks.append(Check("sensitivity labels", _fraction(len(labelled) - len(low), len(labelled)), 2,
                            "label too low: " + _names(low) if low else "every sensitive column is labelled"))

    if case.expect.get("business_rule"):
        rules = (spec.get("tests") or {}).get("business") or []
        words = [w.lower() for w in case.expect["business_rule"]]
        hit = any(all(w in str(r.get("rule", "")).lower() for w in words) for r in rules if isinstance(r, dict))
        checks.append(Check("business rule", 1.0 if hit else 0.0, 1,
                            f"a rule naming {', '.join(words)}" + ("" if hit else " is missing")))

    checks.append(_tries_check(info["tries"]))
    if result["drafter"] == "ai":
        checks.append(_plain_check(result.get("rationale") or []))
    return checks, info


# Model build and Fix with agent ---------------------------------------------------------------------------------

def _reference_model(ws: Settings, domain: str, case: Case):
    from prism.core import modelling
    from prism.core.model_spec import ModelSpec

    ref = case.expect.get("reference_model")
    if isinstance(ref, str):
        return modelling.load_model(ws, domain, ref)[0]
    if isinstance(ref, dict):
        return ModelSpec.model_validate({"domain": domain, "owner": "domain owner", **ref})
    raise EvalError(f"{case.id}: expect.reference_model must name a model or give one")


def _model_request(case: Case, domain: str) -> dict[str, Any]:
    inp = case.input
    return {"id": case.id, "domain": domain, "title": inp["title"],
            "current": {"intent": inp.get("intent", ""), "spec": inp.get("spec", "")}, "questions": [],
            "verify": {"results": []}}


def _model_stub(ref_sql: str, key: list[str], note: str | None, points: list[dict[str, Any]]) -> list[Any]:
    said = [f"{p['id']}: {p['change']}" for p in points] or ([note[:200]] if note else [])
    reply = {"requirements": ["One row per entry of the main input."], "sql": ref_sql, "key": key,
             "description": "Built from the request.", "business_rules": [],
             "rationale": ["The join keeps every row of the main input."],
             "changes": [{"change": c, "done": "yes", "how": "Changed the SQL as asked."} for c in said]}
    return [json.dumps(reply)]


def _query_rows(rows: list[dict[str, Any]], sql: str) -> list[tuple]:
    """Run a check query over a model's output rows, named `output`, with external access off."""
    import duckdb
    import pyarrow as pa

    con = duckdb.connect()
    try:
        con.execute("SET enable_external_access = false")
        con.register("output", pa.Table.from_pylist(rows))
        return con.sql(sql).fetchall()
    finally:
        con.close()


def run_model_build(ws: Settings, llm: llm_mod.LLMSettings, case: Case,
                    script: Script | None) -> tuple[list[Check], dict[str, Any]]:
    from prism.core import asked_changes, model_agent, modelling, request_agent, request_delivery, request_fixes
    from prism.core.model_spec import ModelSpec, model_sql

    inp, expect = case.input, case.expect
    domain = inp.get("domain", DEFAULT_DOMAIN)
    ref = _reference_model(ws, domain, case)
    name = inp.get("model_name") or ref.model
    inputs = [{"ref": i.ref, "alias": i.alias, "kind": i.kind} for i in ref.inputs]
    req = _model_request(case, domain)
    fixing = case.feature == "fix_with_agent"
    note, earlier = None, None
    points = [asked_changes.point(p["id"], p.get("problem"), p["change"]) for p in inp.get("points") or []]
    if points:  # several review points in one build: each one needs its own answer (D208)
        req["model_name"], note = name, asked_changes.note(points)
    elif fixing:
        line = {"id": inp["line"]["id"], "text": inp["line"]["text"], "message": inp["line"]["message"],
                "status": "failed"}
        req["model_name"] = name
        plan = request_fixes.plan(ws, req, line)
        option = next(o for o in plan["options"] if o["kind"] == "model" and o["action"].get("note"))
        note = option["action"]["note"]
    if fixing:
        earlier = ModelSpec.model_validate({**ref.model_dump(exclude_none=True), "model": name,
                                            "build": {"mode": "sql", "sql": inp["earlier_sql"]}})
    prompt = request_delivery._prompt(req, None, note, earlier, numbered=bool(points))  # noqa: SLF001 - as a build
    ref_sql = model_sql(ref)
    if script is not None and not script.replies:
        script.replies = _model_stub(ref_sql, list(ref.key), note, points)
    skill = request_agent.LAYER_SKILL.get(ref.layer, "conform_and_join")
    out = model_agent.draft_model(ws, llm, domain, name, ref.layer, inputs, skill, prompt)
    info = {"tries": out.get("tries", 0), "drafter": out["drafter"], "notice": out.get("notice")}
    checks = [Check("AI answer used", 1.0 if out["drafter"] == "ai" else 0.0, 0,
                    out.get("notice") or "the AI model built and passed PRISM's checks", gate=True)]
    if out["drafter"] != "ai":
        return checks, info

    want = modelling.preview(ws, domain, {**ref.model_dump(exclude_none=True), "model": name}, limit=ALL_ROWS)
    if not want.get("ok"):
        raise EvalError(f"{case.id}: the reference model does not build: {want.get('error') or want.get('errors')}")
    got = modelling.preview(ws, domain, out["spec"], limit=ALL_ROWS)
    if not got.get("ok"):
        checks.append(Check("builds", 0.0, 4, str(got.get("error") or got.get("errors"))[:200]))
        return checks, info

    key_want, key_got = set(expect.get("key") or ref.key), set(out["spec"].get("key") or [])
    checks.append(Check("key", _fraction(len(key_want & key_got), len(key_want | key_got)), 2,
                        f"expected {sorted(key_want)}, got {sorted(key_got)}"))
    want_cols = list(expect.get("columns") or [c["name"] for c in want["columns"]])
    have_cols = {c["name"] for c in got["columns"]}
    missing = [c for c in want_cols if c not in have_cols]
    checks.append(Check("output columns", _fraction(len(want_cols) - len(missing), len(want_cols)), 2,
                        "missing: " + _names(missing) if missing else f"all {len(want_cols)} there"))
    checks.append(Check("row count", 1.0 if got["row_count"] == want["row_count"] else 0.0, 1,
                        f"{got['row_count']} rows, expected {want['row_count']}"))
    compare = [c for c in (expect.get("compare") or want_cols) if c in have_cols]
    share = rows_match(got["rows"], want["rows"], compare) if compare else 0.0
    differ = columns_differing(got["rows"], want["rows"], compare) if share < 1 else []
    checks.append(Check("same rows as the known good model", share, 4,
                        f"{share:.0%} of rows match on {len(compare)} columns"
                        + (f"; values differ in {_names(differ)}" if differ else "")))
    if fixing and (inp.get("line") or {}).get("check_sql"):
        try:
            bad = _query_rows(got["rows"], inp["line"]["check_sql"])
            holds, detail = (1.0 if not bad else 0.0), (f"{len(bad)} rows still break {inp['line']['id']}"
                                                         if bad else f"{inp['line']['id']} holds")
        except Exception as exc:  # noqa: BLE001 - a check that cannot run on the new output does not hold
            holds, detail = 0.0, f"the check did not run: {exc}"[:200]
        checks.append(Check("failed line now holds", holds, 4, detail))
    if fixing:
        said = [c for c in out.get("changes") or [] if c.get("done") in ("yes", "already")]
        checks.append(Check("says what it changed", 1.0 if said else 0.0, 1,
                            said[0]["how"][:120] if said else "no change marked as made"))
    if points:
        silent = [r["id"] for r in asked_changes.with_answers(points, out.get("changes") or [])
                  if r["id"] and r["done"] == "unknown"]
        checks.append(Check("an answer on every point", _fraction(len(points) - len(silent), len(points)), 4,
                            "no answer: " + ", ".join(silent) if silent else f"all {len(points)} answered"))
    checks.append(_tries_check(info["tries"]))
    checks.append(_plain_check([*(out["spec"].get("agent") or {}).get("rationale", [])]))
    return checks, info


# Ask PRISM ----------------------------------------------------------------------------------------------------

def _expand_stub(ws: Settings, reply: Any) -> Any:
    """Stub tool calls may give `spec_yaml: {from_live: {domain, object, column, set}}`: the live spec with that
    change, as YAML, so a golden proposal does not copy a whole spec that would go stale."""
    if not isinstance(reply, dict) or not reply.get("tools"):
        return reply
    from prism.core import catalog
    from prism.core.spec_io import dump_object_spec

    tools = []
    for t in reply["tools"]:
        args = dict(t.get("input") or {})
        edit = args.get("spec_yaml")
        if isinstance(edit, dict) and "from_live" in edit:
            e = edit["from_live"]
            live = yaml.safe_load(dump_object_spec(catalog.load_object(ws, e["domain"], e["object"])))
            for col in live["columns"]:
                if col["name"] == e["column"]:
                    col.update(e["set"])
            args["spec_yaml"] = yaml.safe_dump(live, sort_keys=False)
        tools.append({**t, "input": args})
    return {**reply, "tools": tools}


def _approve_notes(ws: Settings, note_ids: list[str]) -> None:
    """The starter notes that a case needs approved (D225). The throwaway workspace starts with no notes."""
    from prism.core import knowledge

    for area in sorted({n.split("/")[0] for n in note_ids}):
        knowledge.add_starter(ws, area)
    for note_id in note_ids:
        if knowledge.view(ws, note_id)["draft"]:
            knowledge.approve(ws, note_id, "Eval reviewer")


def run_assistant(ws: Settings, llm: llm_mod.LLMSettings, case: Case,
                  script: Script | None) -> tuple[list[Check], dict[str, Any]]:
    from prism.core import assistant

    inp, expect = case.input, case.expect
    if script is not None and not script.replies:
        script.replies = [_expand_stub(ws, r) for r in case.stub]
    _approve_notes(ws, inp.get("approved_notes") or [])
    out = assistant.chat(ws, [{"role": "user", "content": inp["question"]}], inp.get("context"), llm=llm)
    reply = out.get("reply") or ""
    used = [s["tool"] for s in out.get("steps") or [] if s.get("ok")]
    info = {"tries": 1, "drafter": "ai" if out.get("mode") == "ai" else "rules", "notice": out.get("notice"),
            "tools": used}
    checks = [Check("AI answered", 1.0 if out.get("mode") == "ai" and (reply or out.get("proposals")) else 0.0, 0,
                    out.get("notice") or "answered with the AI", gate=True)]
    groups = expect.get("tools") or []  # each group: any one of these tools
    if groups:
        met = [g for g in groups if set(g if isinstance(g, list) else [g]) & set(used)]
        checks.append(Check("looked it up", _fraction(len(met), len(groups)), 2,
                            f"used {', '.join(used) or 'no tools'}"))
    text = reply.lower()
    facts = [str(f) for f in expect.get("facts") or []]
    if facts:
        missing = [f for f in facts if f.lower() not in text]
        checks.append(Check("facts in the answer", _fraction(len(facts) - len(missing), len(facts)), 4,
                            "missing: " + _names(missing) if missing else f"all {len(facts)} there"))
    any_of = [str(f) for f in expect.get("any_facts") or []]
    if any_of:
        hit = next((f for f in any_of if f.lower() in text), None)
        checks.append(Check("names the way to do it", 1.0 if hit else 0.0, 2,
                            f"mentions {hit}" if hit else f"none of {', '.join(any_of)}"))
    wrong = [str(f) for f in expect.get("not_facts") or [] if str(f).lower() in text]
    if expect.get("not_facts"):
        checks.append(Check("no wrong claims", 0.0 if wrong else 1.0, 2,
                            "says " + ", ".join(wrong) if wrong else "none of the wrong claims"))
    if expect.get("proposal"):
        checks += _proposal_checks(ws, out, expect["proposal"], used)
    checks.append(_plain_check([reply]))
    return checks, info


def _proposal_checks(ws: Settings, out: dict[str, Any], want: dict[str, Any], used: list[str]) -> list[Check]:
    from prism.core import catalog

    props = [p for p in out.get("proposals") or [] if p.get("object") == want["object"]]
    if not props:
        return [Check("proposes the change", 0.0, 6, f"no proposal for {want['object']}")]
    prop = props[-1]
    new = {c["name"]: c for c in yaml.safe_load(prop["yaml"])["columns"]}
    live = catalog.load_object(ws, want.get("domain", DEFAULT_DOMAIN), want["object"])
    col = new.get(want["column"], {})
    right = all(col.get(k) == v for k, v in want["set"].items())
    others = [c.name for c in live.columns if c.name != want["column"]
              and {k: v for k, v in new.get(c.name, {}).items() if k != "description"}
              != {k: v for k, v in yaml.safe_load(yaml.safe_dump(c.model_dump(exclude_none=True,
                                                                               exclude_defaults=True))).items()
                  if k != "description"}]
    read_first = "get_object" in used[: max(0, used.index("propose_spec_change"))] if "propose_spec_change" in used \
        else False
    return [Check("proposes the change", 1.0 if right else 0.0, 4,
                  f"{want['column']}: {', '.join(f'{k}={col.get(k)!r}' for k in want['set'])}"),
            Check("leaves other columns alone", 0.0 if others else 1.0, 2,
                  "also changed: " + _names(others) if others else "only the asked column changed"),
            Check("read the spec first", 1.0 if read_first else 0.0, 1,
                  "read the live spec before proposing" if read_first else "proposed without reading the spec")]


# Glossary drafts ------------------------------------------------------------------------------------------------

def run_glossary(ws: Settings, llm: llm_mod.LLMSettings, case: Case,
                 script: Script | None) -> tuple[list[Check], dict[str, Any]]:
    from prism.core import glossary, glossary_agent

    domain, table = case.input.get("domain", DEFAULT_DOMAIN), case.input["table"]
    for name in case.input.get("cde") or []:
        glossary.save_column(ws, domain, table, name, {"cde": True})
    if script is not None:
        script.replies = [json.dumps(r) for r in case.stub]
    ask = glossary_agent.wanted(glossary.Glossary(ws, domain), table)
    out = glossary_agent.draft(ws, domain, table, llm=llm)
    done = out["drafted"]
    info = {"tries": 1, "drafter": done["drafter"], "notice": done["notice"]}
    checks = [Check("AI answer used", 1.0 if done["drafter"] == "ai" and done["columns"] else 0.0, 0,
                    done["notice"] or "the drafts passed PRISM's checks", gate=True)]
    rules = {c["name"]: c["rules"] for c in out["columns"]}
    names = {t["id"]: t["name"] for t in out["terms"]}

    def texts(rule: str) -> dict[str, str]:
        return {n: rules[n][rule]["value"] for n, what in ask.items() if rule in what and rules[n][rule]["by"] == "agent"}

    for rule in ("description", "calculation", "term"):
        want = [n for n, what in ask.items() if rule in what]
        missing = [n for n in want if n not in texts(rule)]
        checks.append(Check(f"every {rule}", _fraction(len(want) - len(missing), len(want)), 2,
                            "missing: " + _names(missing) if missing else f"all {len(want)} there"))
    groups = [(n, g) for n, gs in case.expect.get("calculation", {}).items() for g in gs]
    wrong = [f"{n} ({' or '.join(g)})" for n, g in groups if not any(w in texts("calculation").get(n, "").lower() for w in g)]
    checks.append(Check("calculation says what the SQL does", _fraction(len(groups) - len(wrong), len(groups)), 4,
                        "not said: " + _names(wrong) if wrong else f"all {len(groups)} facts there"))
    ends = case.expect.get("term_ends_with", {})
    other = [f"{n} ({names.get(rules[n]['term']['value'])})" for n, words in ends.items()
             if not str(names.get(rules[n]["term"]["value"], "")).endswith(tuple(words))]
    checks.append(Check("name of the term", _fraction(len(ends) - len(other), len(ends)), 2,
                        "other names: " + _names(other) if other else "all as expected"))
    checks.append(Check("no draft was refused", 0.0 if done["notice"] else 1.0, 1, done["notice"] or "every draft passed"))
    checks.append(_plain_check([*texts("description").values(), *texts("calculation").values()]))
    return checks, info


# Old checks ------------------------------------------------------------------------------------------------------

def run_rewrite_checks(ws: Settings, llm: llm_mod.LLMSettings, case: Case,
                       script: Script | None) -> tuple[list[Check], dict[str, Any]]:
    from prism.core import check_rewrite, modelling

    domain, model = case.input.get("domain", DEFAULT_DOMAIN), case.input["model"]
    now = modelling.load_model(ws, domain, model)[0].model_dump(exclude_none=True)
    if case.input.get("earlier_sql"):
        before = {**now, "build": {"mode": "sql", "sql": case.input["earlier_sql"]}}
        modelling.save_model_from_client(ws, domain, now, earlier=before)
    tests = {"business": case.input.get("rules") or [], "examples": case.input.get("examples") or []}
    if script is not None:
        script.replies = [json.dumps(r) for r in case.stub]
    out = check_rewrite.rewrite(ws, domain, {**now, "tests": tests}, llm=llm)
    items = {i["name"]: i for i in out["items"]}
    info = {"tries": 1, "drafter": "ai" if items else "none", "notice": out["notice"]}
    checks = [Check("AI answer used", 1.0 if items else 0.0, 0, out["notice"] or "the answers passed PRISM's checks", gate=True)]
    want = case.expect.get("columns") or {}
    places = [(name, old, new) for name, cols in want.items() for old, new in cols.items()]
    wrong = [f"{name}: {old}" for name, old, new in places
             if not (items.get(name, {}).get("after") and items[name]["columns"].get(old) == new)]
    checks.append(Check("the right columns take their place", _fraction(len(places) - len(wrong), len(places)), 4,
                        "other columns: " + _names(wrong) if wrong else f"all {len(places)} as expected"))
    gone = case.expect.get("only_remove") or []
    kept = [n for n in gone if n not in items or items[n]["after"]]
    checks.append(Check("no check is made up", _fraction(len(gone) - len(kept), len(gone)), 2,
                        "should only be removed: " + _names(kept) if kept else "as expected"))
    failing = [n for n in want if (items.get(n, {}).get("result") or {}).get("status") != "passed"]
    checks.append(Check("the new checks pass", _fraction(len(want) - len(failing), len(want)), 2,
                        "not passing: " + _names(failing) if failing else f"all {len(want)} pass"))
    checks.append(_plain_check([i["how"] for i in items.values()]))
    return checks, info


# Closing review points ----------------------------------------------------------------------------------------

def run_review_points(ws: Settings, llm: llm_mod.LLMSettings, case: Case,
                      script: Script | None) -> tuple[list[Check], dict[str, Any]]:
    """A person changed a model; the AI says which of its open points the change solved (D207). A point closed by
    mistake hides a problem, so it costs more than a fixed point left open."""
    from prism.core import modelling, request_delivery

    domain = case.input.get("domain", DEFAULT_DOMAIN)
    after = _reference_model(ws, domain, case)
    before = after.model_copy(update={"build": after.build.model_copy(update={"sql": case.input["earlier_sql"]})})
    modelling.save_model(ws, domain, after.model_dump(exclude_none=True))
    points = [{"id": p["id"], "text": p["text"]} for p in case.input["points"]]
    fixed = set(case.expect["fixed"])
    if script is not None:
        script.replies = [json.dumps(r) for r in case.stub]
    req = {"id": "REQ-1", "domain": domain, "title": case.title, "model": after.model, "layer": after.layer,
           "current": {"spec": case.input["spec"]}}
    out = request_delivery.review_findings(ws, llm, req, modelling.dump_model(before), [], points)
    said = set(out["fixed"])
    still = {p["id"] for p in points} - fixed
    checks = [Check("AI answer used", 1.0 if out["drafter"] == "ai" else 0.0, 0,
                    out["notice"] or "PRISM could use the answer", gate=True),
              Check("open points stay open", _fraction(len(still - said), len(still)), 3,
                    "closed by mistake: " + _names(sorted(still & said)) if still & said else "none closed by mistake"),
              Check("fixed points are closed", _fraction(len(fixed & said), len(fixed)), 2,
                    "left open: " + _names(sorted(fixed - said)) if fixed - said else f"all {len(fixed)} closed"),
              _plain_check(list(out["fixed"].values()))]
    return checks, {"tries": 1, "drafter": out["drafter"], "notice": out["notice"]}


RUNNERS: dict[str, Callable[..., tuple[list[Check], dict[str, Any]]]] = {
    "object_draft": run_object_draft, "model_build": run_model_build, "fix_with_agent": run_model_build,
    "assistant": run_assistant, "glossary": run_glossary, "rewrite_checks": run_rewrite_checks,
    "review_points": run_review_points,
}


# Fingerprints, history and the run -----------------------------------------------------------------------------

def prompt_fingerprints() -> dict[str, str]:
    """A short hash of each feature's fixed prompt (with the writing rules and skills), so a run says when a prompt
    changed since the run it is compared with."""
    from prism.core import ai_draft, assistant, check_rewrite, glossary_agent, model_agent, request_delivery
    from prism.core.plain_language import WRITING_RULES

    skills = "".join(p.read_text(encoding="utf-8") for p in sorted(model_agent.SKILLS_DIR.glob("*.md")))
    parts = {"object_draft": ai_draft.SYSTEM_PROMPT,
             "model_build": model_agent.SYSTEM_PROMPT + skills,
             "fix_with_agent": model_agent.SYSTEM_PROMPT + skills,
             "assistant": assistant.SYSTEM_PROMPT + json.dumps(assistant.TOOLS, sort_keys=True),
             "glossary": glossary_agent.SYSTEM_PROMPT,
             "rewrite_checks": check_rewrite.SYSTEM_PROMPT,
             "review_points": "\n".join((request_delivery.REVIEW_SYSTEM, request_delivery.CHANGE_REVIEW,
                                         request_delivery.OPEN_POINTS))}
    return {k: hashlib.sha256((v + WRITING_RULES).encode()).hexdigest()[:10] for k, v in parts.items()}


def _commit() -> str | None:
    try:
        done = subprocess.run(["git", "-C", str(REPO_ROOT), "rev-parse", "--short", "HEAD"], capture_output=True,
                              text=True, timeout=10)
        return done.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def history(log_dir: Path | None, limit: int = 50) -> list[dict[str, Any]]:
    """Eval runs recorded beside the AI use log, newest first."""
    if log_dir is None or not (log_dir / RESULTS_FILE).exists():
        return []
    runs = []
    for line in (log_dir / RESULTS_FILE).read_text(encoding="utf-8").splitlines():
        try:
            runs.append(json.loads(line))
        except json.JSONDecodeError:
            continue
    return list(reversed(runs))[: max(1, limit)]


def _record(log_dir: Path, run: dict[str, Any]) -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    with (log_dir / RESULTS_FILE).open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(run, default=str) + "\n")


def _previous(log_dir: Path | None, run: dict[str, Any], against: str | None) -> dict[str, Any] | None:
    for past in history(log_dir, limit=1000):
        if against:
            if past.get("id") == against:
                return past
            continue
        if (past.get("mode"), past.get("provider"), past.get("model")) == (run["mode"], run["provider"], run["model"]):
            return past
    if against:
        raise EvalError(f"no recorded eval run {against!r}")
    return None


def run(settings: Settings, *, live: bool = False, feature: str | None = None, case_ids: list[str] | None = None,
        repeat: int = 1, record: bool = True, against: str | None = None, golden: Path | None = None,
        llm: llm_mod.LLMSettings | None = None, progress: Callable[[str], None] | None = None) -> dict[str, Any]:
    """Run the golden cases and return the run: every case's checks and score, and how it compares with the last
    run of the same provider and model. `settings` is the person's workspace: it gives the LLM connection (live) and
    the AI use log's folder; the cases themselves run in a throwaway copy."""
    cases = load_cases(golden or GOLDEN_DIR, feature, case_ids)
    if not cases:
        raise EvalError("no golden cases to run")
    log_dir = ai_log.log_dir(settings)
    if live:
        llm = llm or llm_mod.load_llm_settings(settings)
        check = llm_mod.status(llm)
        if not check["available"]:
            raise EvalError(f"The AI is not available, so a live eval cannot run: {check['reason']}")
    else:
        llm = stub_settings()
    run_id = uuid.uuid4().hex[:12]
    started = time.monotonic()
    out: dict[str, Any] = {"id": run_id, "time": datetime.now(UTC).isoformat(timespec="seconds"),
                           "mode": "live" if live else "stub", "provider": llm.provider, "model": llm.model_id,
                           "light_model": llm.light_model_id if live else None, "commit": _commit(),
                           "prompts": prompt_fingerprints(), "repeat": max(1, int(repeat)), "cases": []}
    with workspace(settings) as ws:
        for case in cases:
            if progress:
                progress(f"{case.id} ({FEATURES[case.feature]})")
            out["cases"].append(_run_case(ws, llm, case, live, run_id, out["repeat"]))
    calls = ai_log.calls(llm.log_dir, eval_run=run_id)
    for c in out["cases"]:
        mine = [x for x in calls if x.get("eval_case") == c["id"]]
        c["usage"] = {k: v for k, v in ai_log.totals(mine).items()
                      if k in ("calls", "failed", "input_tokens", "output_tokens", "cost_usd")}
    out["usage"] = {k: v for k, v in ai_log.totals(calls).items()
                    if k in ("calls", "failed", "input_tokens", "output_tokens", "cache_read_tokens", "cost_usd")}
    out["seconds"] = round(time.monotonic() - started, 1)
    _compare(out, _previous(log_dir, out, against))
    if record:
        _record(log_dir, out)
        out["file"] = str(log_dir / RESULTS_FILE)
    return out


def _run_case(ws: Settings, llm: llm_mod.LLMSettings, case: Case, live: bool, run_id: str,
              repeat: int) -> dict[str, Any]:
    scores, tries_list, last_checks, last_info, errors = [], [], [], {}, []
    for _ in range(repeat):
        script = None if live else Script(list(case.stub) if case.feature != "assistant" else [])
        try:
            with ai_log.scope(eval=run_id, eval_case=case.id), \
                    (llm_mod.stubbed(script) if script is not None else _nothing()):
                checks, info = RUNNERS[case.feature](ws, llm, case, script)
        except EvalError:
            raise
        except Exception as exc:  # noqa: BLE001 - a broken feature scores 0 with the reason, the run goes on
            checks, info = [Check("ran without an error", 0.0, 0, f"{type(exc).__name__}: {exc}"[:300], gate=True)], {}
            errors.append(f"{type(exc).__name__}: {exc}"[:300])
        scores.append(score_of(checks))
        tries_list.append(info.get("tries", 0))
        if len(scores) == 1 or scores[-1] < min(scores[:-1]):  # keep the weakest run's checks: they say what broke
            last_checks, last_info = checks, info
    score = round(sum(scores) / len(scores), 3)
    return {"id": case.id, "feature": case.feature, "title": case.title, "score": score, "scores": scores,
            "min_score": case.min_score, "status": "pass" if score >= case.min_score else "below floor",
            "checks": [c.as_dict() for c in last_checks], "tries": tries_list, "drafter": last_info.get("drafter"),
            "notice": last_info.get("notice"), "errors": errors}


@contextmanager
def _nothing() -> Iterator[None]:
    yield


def _compare(run_out: dict[str, Any], previous: dict[str, Any] | None) -> None:
    """Mark each case against the earlier run: its score then, the change, and worse when it dropped by more than
    TOLERANCE. Also the features whose prompt changed since then, and the run's overall result."""
    before = {c["id"]: c for c in (previous or {}).get("cases", [])}
    for c in run_out["cases"]:
        old = before.get(c["id"])
        c["previous"] = old["score"] if old else None
        c["change"] = round(c["score"] - old["score"], 3) if old else None
        c["worse"] = bool(old and old["score"] - c["score"] > TOLERANCE)
    run_out["compared_with"] = ({"id": previous["id"], "time": previous.get("time"), "model": previous.get("model"),
                                 "commit": previous.get("commit")} if previous else None)
    old_prompts = (previous or {}).get("prompts") or {}
    run_out["prompts_changed"] = sorted(f for f, h in run_out["prompts"].items()
                                        if f in old_prompts and old_prompts[f] != h)
    scores = [c["score"] for c in run_out["cases"]]
    run_out["score"] = round(sum(scores) / len(scores), 3)
    run_out["below_floor"] = [c["id"] for c in run_out["cases"] if c["status"] != "pass"]
    run_out["worse"] = [c["id"] for c in run_out["cases"] if c["worse"]]
    run_out["result"] = "FAIL" if run_out["below_floor"] else ("WORSE" if run_out["worse"] else "PASS")


def report_text(run_out: dict[str, Any]) -> str:
    """The run as a short table to read in a terminal or paste into a pull request."""
    head = (f"PRISM AI eval: {run_out['mode']} run {run_out['id']}, {run_out['provider']} {run_out['model']}, "
            f"commit {run_out.get('commit') or 'unknown'}")
    lines = ["", "=" * 78, head, "=" * 78]
    width = max(len(c["id"]) for c in run_out["cases"])
    for c in run_out["cases"]:
        change = f" ({c['change']:+.2f})" if c.get("change") else ""
        flag = "WORSE" if c["worse"] else ("PASS" if c["status"] == "pass" else "BELOW FLOOR")
        each = (" [" + ", ".join(f"{x:.2f}" for x in c["scores"]) + "]") if len(c.get("scores") or []) > 1 else ""
        lines.append(f"{flag:<11}  {c['id']:<{width}}  {c['score']:.2f}{each} (floor {c['min_score']:.2f}){change}")
        if each:
            lines.append(f"{'':<13}{'':<{width}}  checks below are from the lowest of the {len(c['scores'])} runs")
        for chk in c["checks"]:
            if chk["score"] < 1:
                lines.append(f"{'':<13}{'':<{width}}  - {chk['name']}: {chk['score']:.2f}, {chk['detail']}")
    usage = run_out.get("usage") or {}
    cost = usage.get("cost_usd")
    lines.append("-" * 78)
    n = len(run_out["cases"])
    lines.append(f"Score {run_out['score']:.2f} over {n} {'case' if n == 1 else 'cases'}; {usage.get('calls', 0)} AI calls"
                 + (f", about ${cost:.2f}" if cost else "") + f"; {run_out.get('seconds', 0)}s")
    prev = run_out.get("compared_with")
    lines.append(f"Compared with run {prev['id']} of {prev['time']}" if prev else
                 "No earlier run of this provider and model to compare with.")
    if run_out.get("prompts_changed"):
        lines.append("Prompts changed since then: " + ", ".join(FEATURES[f] for f in run_out["prompts_changed"]))
    lines.append(f"RESULT: {run_out['result']}")
    return "\n".join(lines)


def view(settings: Settings, limit: int = 20) -> dict[str, Any]:
    """Eval runs for the AI use page: newest first, with the golden set's size."""
    log_dir = ai_log.log_dir(settings)
    try:
        cases = load_cases()
    except EvalError:
        cases = []
    return {"runs": history(log_dir, limit), "cases": len(cases), "file": str(log_dir / RESULTS_FILE),
            "features": FEATURES, "tolerance": TOLERANCE}
