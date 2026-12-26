"""The AI action log (D145): one line for every call PRISM makes to the AI model, and what became of its answer.

Each call records what it cost and how it went: the feature that asked (model draft, worked examples, assistant
and so on), the request and stage when it ran inside a request, provider and model, tokens in and out, tokens read
from and written to the prompt cache, an estimated cost, how long it took, and whether it worked. Later lines
record what happened to the answer:

- a **result** line from core: `used` (it passed PRISM's checks and was kept), `retried` (a check refused it and the
  agent was asked again, with the reason) or `dropped` (it was not used, with the reason);
- an **outcome** line from a person's action on a request stage: `accepted` or `sent back`. It applies to every
  call of that request and stage made before it and not yet settled.

No prompt or reply text is kept, so sample rows and request text never reach this file. Each call line also
says what the sensitive-data guard did (D154): the column names it masked or hid, and how many values its last
line replaced; never a value. A result's reason has
quoted text and long numbers taken out first (`without_values`), because check and engine messages can quote the
value that failed. Lines go to `<log dir>/ai-calls.jsonl` (the app log's folder, gitignored; past 4 MB it moves
to `ai-calls.1.jsonl`) and to a ring in memory for the screens.

Callers say which feature is asking with `scope(feature=..., request=..., stage=...)` around their calls; the
LLM module reads it, so no call signature changes. Costs are estimates from list prices per million tokens
(`PRICES`, or `llm.prices` in config.yaml, which wins); a model with no known price shows no cost.
"""

from __future__ import annotations

import json
import re
import threading
import time
import uuid
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Iterator

FILE_NAME = "ai-calls.jsonl"
RING_MAX = 5000
READ_MAX = 20000  # lines read back from the file for the screens
ROTATE_BYTES = 4_000_000  # past this the file moves to ai-calls.1.jsonl (one old file kept), so reads stay quick
RESULTS = ("used", "retried", "dropped")
OUTCOMES = ("accepted", "sent back")

# List prices in US dollars per million tokens: input, output, cache read. A cache write costs 1.25 times input
# (five-minute cache). Bedrock bills through AWS at its own prices; set llm.prices in config.yaml to match them.
PRICES: dict[str, dict[str, float]] = {
    "claude-fable-5-2": {"input": 8.0, "output": 40.0, "cache_read": 0.20},
    "claude-fable-5-1": {"input": 10.0, "output": 50.0, "cache_read": 0.25},
    "claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_read": 0.20},
    "claude-opus-5": {"input": 5.0, "output": 25.0, "cache_read": 0.50},
    "claude-opus-4-8": {"input": 5.0, "output": 25.0, "cache_read": 0.50},
    "claude-sonnet-5-5": {"input": 2.0, "output": 10.0, "cache_read": 0.10},
    "claude-sonnet-5": {"input": 2.0, "output": 10.0, "cache_read": 0.20},
    "claude-haiku-5-5": {"input": 0.10, "output": 0.50, "cache_read": 0.01},
}
CACHE_WRITE_FACTOR = 1.25

# Bedrock's output token burndown on the bedrock-runtime (invoke) endpoint (D163): one output token uses this many
# tokens of the tokens-per-minute and tokens-per-day limits. From each model's Bedrock model card, Quotas and
# Limits; llm.burndown in config.yaml wins. The mantle endpoint has separate input and output limits, so no
# burndown applies there. Billing is not affected: only real tokens are billed.
BURNDOWN: dict[str, float] = {"claude-opus-5-5": 10, "claude-sonnet-5-5": 10, "claude-haiku-5-5": 10,
                              "claude-fable-5-2": 10, "claude-sonnet-4": 5}


def burndown_of(model_id: str, rates: dict[str, Any] | None = None) -> float | None:
    """The output burndown rate for a model on Bedrock's invoke endpoint, or None when it is not known."""
    key = model_key(model_id)
    for table in (rates or {}, BURNDOWN):
        for name in (model_id, key):
            value = table.get(name) if isinstance(table, dict) else None
            try:
                if value is not None and float(value) > 0:
                    return float(value)
            except (TypeError, ValueError):
                continue
    return None


def quota_use(provider: str, endpoint: str | None, model: str, usage: dict[str, int], max_tokens: int | None,
              rates: dict[str, Any] | None = None) -> dict[str, Any]:
    """Bedrock limit use of one call (D163). On the invoke endpoint a call holds input + cache writes + max_tokens
    when it starts and, when it ends, uses input + cache writes + output x burndown; cache reads do not count."""
    if provider != "bedrock":
        return {"quota_tokens": None, "reserved_tokens": None, "burndown": None}
    held_in = int(usage.get("input_tokens", 0)) + int(usage.get("cache_write_tokens", 0))
    reserved = held_in + int(max_tokens) if max_tokens else None
    if endpoint != "invoke":  # mantle: separate input and output limits, no burndown
        return {"quota_tokens": None, "reserved_tokens": reserved, "burndown": None}
    rate = burndown_of(model, rates)
    used = held_in + int(usage.get("output_tokens", 0) * rate) if rate is not None else None
    return {"quota_tokens": used, "reserved_tokens": reserved, "burndown": rate}

_scope: ContextVar[dict[str, Any]] = ContextVar("prism_ai_scope", default={})
# The last call made in the current scope: {"id", "dir", "ok", "settled"}; a dict so result() can mark it settled.
_last_call: ContextVar[dict[str, Any] | None] = ContextVar("prism_ai_last_call", default=None)
_ring: deque[dict[str, Any]] = deque(maxlen=RING_MAX)
_lock = threading.Lock()


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="milliseconds")


@contextmanager
def scope(**fields: Any) -> Iterator[None]:
    """Tag every AI call inside the block: feature, request (domain/id), stage. Inner scopes add to outer ones.
    When the block ends with an error after a call that worked and nobody said what became of its answer (for
    example the reply was not the JSON asked for), that answer is recorded as dropped with the error."""
    token = _scope.set({**_scope.get(), **{k: v for k, v in fields.items() if v is not None}})
    last = _last_call.set(None)
    try:
        yield
    except Exception as exc:
        pending = _last_call.get()
        if pending and pending["ok"] and not pending["settled"]:
            result("dropped", str(exc) or type(exc).__name__)
        raise
    finally:
        _last_call.reset(last)
        _scope.reset(token)


def current_scope() -> dict[str, Any]:
    return dict(_scope.get())


def model_key(model_id: str) -> str:
    """The plain model name behind a provider id: anthropic.claude-opus-5-5, us.anthropic.claude-opus-5-5 and
    anthropic.claude-opus-5-5-20261001-v1:0 are all claude-opus-5-5."""
    key = (model_id or "").strip()
    if "anthropic." in key:
        key = key.split("anthropic.", 1)[1]
    key = key.split(":", 1)[0]
    key = re.sub(r"-v\d+$", "", key)  # Bedrock version suffix: -v1
    return re.sub(r"-\d{8}$", "", key)  # dated snapshot: -20261001


def price_of(model_id: str, prices: dict[str, Any] | None = None) -> dict[str, float] | None:
    key = model_key(model_id)
    for table in (prices or {}, PRICES):
        for name in (model_id, key):
            row = table.get(name) if isinstance(table, dict) else None
            if isinstance(row, dict) and "input" in row and "output" in row:
                out = {k: float(row[k]) for k in ("input", "output") if row.get(k) is not None}
                out["cache_read"] = float(row.get("cache_read", out["input"] * 0.1))
                out["cache_write"] = float(row.get("cache_write", out["input"] * CACHE_WRITE_FACTOR))
                return out
    return None


def estimate_cost(model_id: str, usage: dict[str, int], prices: dict[str, Any] | None = None) -> float | None:
    """Estimated cost in US dollars of one call, or None when the model's price is not known."""
    price = price_of(model_id, prices)
    if price is None:
        return None
    total = (usage.get("input_tokens", 0) * price["input"] + usage.get("output_tokens", 0) * price["output"]
             + usage.get("cache_read_tokens", 0) * price["cache_read"]
             + usage.get("cache_write_tokens", 0) * price["cache_write"]) / 1_000_000
    return round(total, 6)


def usage_of(response: Any) -> dict[str, int]:
    """Token counts from an SDK response (missing fields count as 0)."""
    usage = getattr(response, "usage", None)

    def get(name: str) -> int:
        value = getattr(usage, name, None) if usage is not None else None
        try:
            return int(value or 0)
        except (TypeError, ValueError):
            return 0

    return {"input_tokens": get("input_tokens"), "output_tokens": get("output_tokens"),
            "cache_read_tokens": get("cache_read_input_tokens"), "cache_write_tokens": get("cache_creation_input_tokens")}


def _write(log_dir: Path | None, entry: dict[str, Any]) -> None:
    with _lock:
        _ring.append(entry)
        if log_dir is None:
            return
        try:
            log_dir.mkdir(parents=True, exist_ok=True)
            path = log_dir / FILE_NAME
            if path.exists() and path.stat().st_size > ROTATE_BYTES:
                path.replace(log_dir / FILE_NAME.replace(".jsonl", ".1.jsonl"))
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, default=str) + "\n")
        except OSError:  # the log never breaks the call that is being logged
            pass


def record_call(log_dir: Path | None, *, provider: str, model: str, started: float, usage: dict[str, int] | None,
                status: str, error: str | None = None, stop_reason: str | None = None,
                prices: dict[str, Any] | None = None, guard: dict[str, Any] | None = None,
                endpoint: str | None = None, max_tokens: int | None = None,
                burndown: dict[str, Any] | None = None) -> str:
    """Write one call line and remember it as the last call of this scope. Returns its id. `guard` is what the
    sensitive-data guard did (D154): column names masked or hidden and how many values it replaced, no values."""
    usage = usage or {}
    guard = guard or {}
    entry = {"kind": "call", "id": uuid.uuid4().hex[:12], "time": _now(), **current_scope(),
             "provider": provider, "model": model, "status": status, "error": error, "stop_reason": stop_reason,
             "latency_ms": int((time.monotonic() - started) * 1000),
             "input_tokens": usage.get("input_tokens", 0), "output_tokens": usage.get("output_tokens", 0),
             "cache_read_tokens": usage.get("cache_read_tokens", 0),
             "cache_write_tokens": usage.get("cache_write_tokens", 0),
             "cost_usd": estimate_cost(model, usage, prices) if status == "ok" else None,
             "endpoint": endpoint, "max_tokens": max_tokens,
             **quota_use(provider, endpoint, model, usage if status == "ok" else {}, max_tokens, burndown),
             "masked_columns": list(guard.get("masked_columns") or []),
             "hidden_columns": list(guard.get("hidden_columns") or []),
             "replaced_values": int(guard.get("replaced_values") or 0)}
    _write(log_dir, entry)
    _last_call.set({"id": entry["id"], "dir": log_dir, "ok": status == "ok", "settled": False})
    return entry["id"]


def last_call_id() -> str | None:
    last = _last_call.get()
    return last["id"] if last else None


def result(what: str, reason: str | None = None) -> None:
    """What core did with the last call's answer in this scope: used, retried or dropped (with the reason).
    Does nothing when no call was made in this scope (for example the AI was off)."""
    if what not in RESULTS:
        raise ValueError(f"result must be one of {', '.join(RESULTS)}")
    last = _last_call.get()
    if not last:
        return
    last["settled"] = True
    _write(last["dir"], {"kind": "result", "call": last["id"], "time": _now(), "result": what,
                         "reason": without_values(reason or "")[:300] or None})


_QUOTED = re.compile(r"'(?:[^'\\]|\\.)*'|\"(?:[^\"\\]|\\.)*\"")
_LONG_NUMBER = re.compile(r"\d{4,}")


def without_values(text: str) -> str:
    """A reason with quoted text and long numbers taken out, so no sample or table value reaches the log.
    Reasons come from checks and engine errors, which can quote the value that failed."""
    return _LONG_NUMBER.sub("#", _QUOTED.sub("'…'", text))


def outcome(log_dir: Path | None, request: str, stage: str, what: str, by: str | None = None) -> None:
    """A person's action on a request stage settles that stage's earlier calls: accepted or sent back."""
    if what not in OUTCOMES:
        raise ValueError(f"outcome must be one of {', '.join(OUTCOMES)}")
    _write(log_dir, {"kind": "outcome", "time": _now(), "request": request, "stage": stage, "outcome": what,
                     "by": by})


def log_dir(settings: Any) -> Path:
    """The AI action log's folder: the app log's folder (logging.dir, PRISM_LOG_DIR)."""
    from prism.core import app_log

    return app_log.config(settings)["dir"]


# Reading back ----------------------------------------------------------------------------------------------

def _read(log_dir: Path | None) -> list[dict[str, Any]]:
    if log_dir is not None and (log_dir / FILE_NAME).exists():
        lines: deque[str] = deque(maxlen=READ_MAX)
        try:
            with (log_dir / FILE_NAME).open(encoding="utf-8") as fh:
                for line in fh:
                    lines.append(line)
        except OSError:
            lines.clear()
        out = []
        for line in lines:
            try:
                item = json.loads(line)
            except ValueError:
                continue
            if isinstance(item, dict):
                out.append(item)
        return out
    with _lock:
        return [dict(e) for e in _ring]


def calls(log_dir: Path | None, *, request: str | None = None, feature: str | None = None,
          eval_run: str | None = None) -> list[dict[str, Any]]:
    """Call lines, oldest first, each with `result` (what core did) and `outcome` (what a person did) filled in.
    Calls made by an eval run (D166) carry its id in `eval` and are left out, unless `eval_run` asks for that
    run's calls ("*" for every eval call): the AI use page shows how people use the AI, and eval runs show apart."""
    entries = _read(log_dir)
    results: dict[str, dict[str, Any]] = {}
    settled: dict[str, dict[str, Any]] = {}
    pending: dict[tuple[str, str], list[str]] = {}
    for e in entries:  # file order is time order, so an outcome settles the calls written before it
        kind = e.get("kind")
        if kind == "result" and e.get("call"):
            results[e["call"]] = e  # the last word counts
        elif kind == "call" and e.get("request") and e.get("stage"):
            pending.setdefault((e["request"], e["stage"]), []).append(e["id"])
        elif kind == "outcome":
            for cid in pending.pop((e.get("request"), e.get("stage")), []):
                settled[cid] = e
    out = []
    for e in entries:
        if e.get("kind") != "call":
            continue
        if request and e.get("request") != request:
            continue
        if feature and e.get("feature") != feature:
            continue
        if (e.get("eval") or None) != (eval_run or None) and not (eval_run == "*" and e.get("eval")):
            continue
        r, o = results.get(e["id"]) or {}, settled.get(e["id"]) or {}
        out.append({**e, "result": r.get("result"), "reason": r.get("reason"), "outcome": o.get("outcome"),
                    "outcome_by": o.get("by")})
    return out


def totals(items: list[dict[str, Any]]) -> dict[str, Any]:
    """Sums over call lines: calls, failed calls, tokens, cache share and estimated cost."""
    tin = sum(int(c.get("input_tokens") or 0) for c in items)
    tout = sum(int(c.get("output_tokens") or 0) for c in items)
    cread = sum(int(c.get("cache_read_tokens") or 0) for c in items)
    cwrite = sum(int(c.get("cache_write_tokens") or 0) for c in items)
    costs = [c["cost_usd"] for c in items if c.get("cost_usd") is not None]
    prompt = tin + cread + cwrite
    quota = [int(c["quota_tokens"]) for c in items if c.get("quota_tokens") is not None]
    reserved = [int(c["reserved_tokens"]) for c in items if c.get("reserved_tokens") is not None]
    return {"calls": len(items), "failed": sum(1 for c in items if c.get("status") != "ok"),
            "input_tokens": tin, "output_tokens": tout, "cache_read_tokens": cread, "cache_write_tokens": cwrite,
            "cache_share": round(cread / prompt, 3) if prompt else 0.0,
            "cost_usd": round(sum(costs), 4) if costs else None,
            "cost_complete": len(costs) == sum(1 for c in items if c.get("status") == "ok"),
            "latency_ms": sum(int(c.get("latency_ms") or 0) for c in items),
            "used": sum(1 for c in items if c.get("result") == "used"),
            "retried": sum(1 for c in items if c.get("result") == "retried"),
            "dropped": sum(1 for c in items if c.get("result") == "dropped"),
            "accepted": sum(1 for c in items if c.get("outcome") == "accepted"),
            "sent_back": sum(1 for c in items if c.get("outcome") == "sent back"),
            "guarded": sum(1 for c in items if c.get("masked_columns") or c.get("hidden_columns")
                           or c.get("replaced_values")),
            # Bedrock limits (D163): limit tokens used on the invoke endpoint, the largest hold at a call's start,
            # and answers cut at their output limit.
            "quota_tokens": sum(quota) if quota else None,
            "quota_calls": len(quota),
            # invoke-endpoint calls whose model has no known burndown rate, so their limit use is left out
            "quota_unknown": sum(1 for c in items if c.get("endpoint") == "invoke" and c.get("status") == "ok"
                                 and c.get("quota_tokens") is None),
            "bedrock_calls": sum(1 for c in items if c.get("provider") == "bedrock"),
            "reserved_max": max(reserved) if reserved else None,
            "cut_short": sum(1 for c in items if c.get("stop_reason") == "max_tokens")}


def summary(log_dir: Path | None, *, request: str | None = None, feature: str | None = None,
            limit: int = 200) -> dict[str, Any]:
    """Totals, totals by feature, and the latest calls (newest first) for the screens."""
    items = calls(log_dir, request=request, feature=feature)
    by_feature: dict[str, list[dict[str, Any]]] = {}
    for c in items:
        by_feature.setdefault(c.get("feature") or "other", []).append(c)
    return {"totals": totals(items),
            "features": sorted(({"feature": f, **totals(v)} for f, v in by_feature.items()),
                               key=lambda t: -(t["input_tokens"] + t["output_tokens"])),
            "calls": list(reversed(items))[: max(1, min(int(limit), 1000))],
            "file": str(log_dir / FILE_NAME) if log_dir is not None else None}


def clear_memory() -> None:
    """Tests only: forget the in-memory ring."""
    with _lock:
        _ring.clear()
