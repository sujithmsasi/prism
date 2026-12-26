"""Generated tests, business tests and row-count reconciliation."""

from __future__ import annotations

import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any, Callable

from prism.core.rules import NAMED_TESTS, RuleError, compile_rule, failing_rows
from prism.core.spec import ObjectSpec
from prism.connectors.file_csv.connector import OP_BEFORE_IMAGE
from prism.core.staging import ParseIssue, key_hash

SAMPLE = 5


@dataclass
class CheckResult:
    name: str
    layer: str
    passed: bool
    detail: str = ""
    samples: list[str] = field(default_factory=list)
    blocking: bool = True

    @property
    def status(self) -> str:
        if self.passed:
            return "pass"
        return "FAIL" if self.blocking else "warn"


def staging_checks(spec: ObjectSpec, rows: list[dict[str, Any]], issues: list[ParseIssue],
                   record_hash_col: str = "record_hash", op_type_col: str = "op_type") -> list[CheckResult]:
    """Generated tests on a batch's typed rows. Landing column names come from config (pass settings.col(...))."""
    wanted = set(spec.tests.generated)
    results: list[CheckResult] = []
    if "types_parse" in wanted:
        results.append(CheckResult(
            "types_parse", "staging", not issues,
            f"{len(issues)} values failed to parse",
            [f"row {p.row} {p.column}={p.value!r}: {p.message}" for p in issues[:SAMPLE]],
        ))
    if "required_not_null" in wanted:
        required = [c.name for c in spec.columns if c.required]
        bad = [(i, c) for i, r in enumerate(rows, 1) for c in required if r.get(c) is None]
        results.append(CheckResult(
            "required_not_null", "staging", not bad, f"{len(bad)} required values missing",
            [f"row {i} {c} is blank" for i, c in bad[:SAMPLE]],
        ))
    if "patterns" in wanted:
        bad = []
        for col in (c for c in spec.columns if c.pattern):
            rx = re.compile(col.pattern)
            bad += [(i, col.name, r[col.name]) for i, r in enumerate(rows, 1)
                    if r.get(col.name) is not None and not rx.fullmatch(str(r[col.name]))]
        results.append(CheckResult(
            "patterns", "staging", not bad, f"{len(bad)} values do not match their pattern",
            [f"row {i} {c}={v!r}" for i, c, v in bad[:SAMPLE]],
        ))
    if "key_not_null" in wanted:
        results.append(_key_not_null(spec, rows, "staging"))
    if "key_unique" in wanted:
        if spec.source.connector == "cdc":
            results.append(_change_key_unique(spec, rows, record_hash_col, op_type_col))
        else:
            results.append(_key_unique(spec, rows, "staging", ignore_exact_duplicates=True,
                                       record_hash_col=record_hash_col))
    return results


def _key_not_null(spec: ObjectSpec, rows: list[dict[str, Any]], layer: str) -> CheckResult:
    # The key is null-safe as a whole (D18): required key parts must be present; optional parts may be blank.
    required_key = [k for k in spec.key if spec.column(k).required]
    bad = [(i, k) for i, r in enumerate(rows, 1) for k in required_key if r.get(k) is None]
    return CheckResult(
        "key_not_null", layer, not bad,
        f"{len(bad)} required key values missing (checked: {', '.join(required_key)})",
        [f"row {i} {k} is blank" for i, k in bad[:SAMPLE]],
    )


def _key_unique(spec: ObjectSpec, rows: list[dict[str, Any]], layer: str,
                ignore_exact_duplicates: bool, record_hash_col: str = "record_hash") -> CheckResult:
    seen: dict[str, set] = defaultdict(set)
    for r in rows:
        seen[r.get("key_hash") or key_hash(spec, r)].add(r.get(record_hash_col) if ignore_exact_duplicates else id(r))
    dupes = [k for k, v in seen.items() if len(v) > 1]
    return CheckResult("key_unique", layer, not dupes, f"{len(dupes)} keys with more than one distinct row",
                       [k[:12] for k in dupes[:SAMPLE]])


def change_order(spec: ObjectSpec, row: dict[str, Any]) -> Any:
    """A CDC row's place in the change order: the sequence column, or the change time where the sequence is blank
    (an AWS DMS full load has no transact_seq)."""
    src = spec.source
    value = row.get(src.sequence_column)
    if value in (None, "") and src.timestamp_column:
        value = row.get(src.timestamp_column)
    return value


def _change_key_unique(spec: ObjectSpec, rows: list[dict[str, Any]], record_hash_col: str,
                       op_type_col: str) -> CheckResult:
    """key_unique on a CDC object (D109). One batch may hold several changes to a key (an insert, then updates),
    so a change is identified by the key plus its place in the change order. Before-images carry their update's
    sequence and are left out; an exact repeat of a change is not a duplicate (the apply skips it)."""
    seen: dict[tuple, set] = defaultdict(set)
    for r in rows:
        if r.get(op_type_col) == OP_BEFORE_IMAGE:
            continue
        k = (r.get("key_hash") or key_hash(spec, r), change_order(spec, r))
        seen[k].add((r.get(record_hash_col), r.get(op_type_col)))
    dupes = [k for k, v in seen.items() if len(v) > 1]
    seq = spec.source.sequence_column
    detail = (f"every change has its own key and {seq} (several changes to one key are expected)" if not dupes
              else f"{len(dupes)} changes share a key and {seq} but differ (several changes to one key are "
                   f"expected; each needs its own {seq})")
    return CheckResult("key_unique", "staging", not dupes, detail,
                       [f"{k[:12]} at {seq}={o}" for k, o in dupes[:SAMPLE]])


def current_key_unique(duplicate_keys: list[str], layer: str, current_flag: str,
                       limit: int | None = None) -> CheckResult:
    """key_unique on a CDC object's SCD2 datalake after the changes apply (D109): one current row per key.
    `limit`: the most keys the engine returns, so a list that long reads as "N+"."""
    count = f"{len(duplicate_keys)}+" if limit and len(duplicate_keys) >= limit else str(len(duplicate_keys))
    return CheckResult("key_unique", layer, not duplicate_keys,
                       f"every key has at most one current row ({current_flag})" if not duplicate_keys
                       else f"{count} keys with more than one current row ({current_flag})",
                       [k[:12] for k in duplicate_keys[:SAMPLE]])


def base_checks(spec: ObjectSpec, base_rows: list[dict[str, Any]]) -> list[CheckResult]:
    wanted = set(spec.tests.generated)
    results = []
    if "key_unique" in wanted:
        counts = Counter(r["key_hash"] for r in base_rows)
        dupes = [k for k, n in counts.items() if n > 1]
        results.append(CheckResult("key_unique", "base", not dupes,
                                   f"{len(dupes)} duplicate keys in {len(base_rows)} rows",
                                   [k[:12] for k in dupes[:SAMPLE]]))
    if "key_not_null" in wanted:
        results.append(_key_not_null(spec, base_rows, "base"))
    return results


# Business tests -------------------------------------------------------------------------------

def _batch_balances_to_payout(spec: ObjectSpec, rows: list[dict[str, Any]]) -> tuple[bool, str, list[str]]:
    zero = Decimal("0")
    totals: dict[tuple, Decimal] = defaultdict(lambda: zero)
    payouts: dict[tuple, Decimal] = defaultdict(lambda: zero)
    for r in rows:
        batch = (r.get("merchant_account"), r.get("batch_number"))
        net = (r.get("net_credit") or zero) - (r.get("net_debit") or zero)
        if r.get("journal_type") == "MerchantPayout":
            payouts[batch] += -net  # payout net debit
        else:
            totals[batch] += net
    batches = set(totals) | set(payouts)
    bad = [b for b in batches if totals[b] != payouts[b]]
    detail = f"{len(batches) - len(bad)} of {len(batches)} batches balance to their payout"
    return not bad, detail, [f"batch {b[1]} ({b[0]}): entries {totals[b]} vs payout {payouts[b]}" for b in bad[:SAMPLE]]


BUSINESS_TESTS: dict[str, Callable[[ObjectSpec, list[dict[str, Any]]], tuple[bool, str, list[str]]]] = {
    "batch_balances_to_payout": _batch_balances_to_payout,
}
assert set(BUSINESS_TESTS) == set(NAMED_TESTS)


def rule_checks(spec: ObjectSpec, rows: list[dict[str, Any]], layer: str = "staging") -> list[CheckResult]:
    """Business tests written as row conditions (D30), run on this batch's typed rows.

    An active rule blocks the load when a row breaks it; a rule marked to_confirm only warns.
    A rule the engine cannot parse is reported as a warning instead of being skipped silently.
    """
    columns = {c.name for c in spec.columns}
    results = []
    for test in spec.tests.business:
        if test.name in BUSINESS_TESTS:
            continue  # named tests with their own code run on base
        blocking = test.status == "active"
        try:
            rule = compile_rule(test.rule, columns)
        except RuleError as exc:
            results.append(CheckResult(test.name, layer, False,
                                       f"rule is not a condition the engine can run ({exc}); fix it in the spec",
                                       blocking=False))
            continue
        bad = failing_rows(rule, rows)
        samples = [f"row {i}: " + ", ".join(f"{c}={rows[i - 1].get(c)!r}" for c in sorted(rule.columns))
                   for i in bad[:SAMPLE]]
        results.append(CheckResult(test.name, layer, not bad,
                                   f"{len(rows) - len(bad)} of {len(rows)} rows meet: {test.rule}", samples,
                                   blocking=blocking))
    return results


def business_checks(spec: ObjectSpec, rows: list[dict[str, Any]]) -> list[CheckResult]:
    """Named business tests implemented in code (for example batch_balances_to_payout), run on base."""
    results = []
    for test in spec.tests.business:
        fn = BUSINESS_TESTS.get(test.name)
        if fn is None:
            continue  # row conditions run in staging (rule_checks)
        passed, detail, samples = fn(spec, rows)
        results.append(CheckResult(test.name, "base", passed, detail, samples, blocking=test.status == "active"))
    return results


# Reconciliation -------------------------------------------------------------------------------

@dataclass
class Reconciliation:
    file_rows: int
    staging_rows: int
    datalake_rows: int
    base_inserted: int
    base_updated: int
    base_skipped: int
    # SCD2 datalake: how the batch's rows split into new keys, changed rows and rows equal to the current version.
    datalake_split: tuple[int, int, int] | None = None
    base: bool = True  # False when the object keeps no 1:1 base table (D71): no datalake-to-base check

    def checks(self) -> list[CheckResult]:
        base_total = self.base_inserted + self.base_updated + self.base_skipped
        if self.datalake_split:
            new, changed, same = self.datalake_split
            to_datalake = f"staging {self.staging_rows} = datalake new {new} + changed {changed} + unchanged {same}"
        else:
            to_datalake = f"staging {self.staging_rows} = datalake {self.datalake_rows} for this batch"
        out = [
            CheckResult("file_to_staging", "recon", self.file_rows == self.staging_rows,
                        f"file {self.file_rows} = staging {self.staging_rows}"),
            CheckResult("staging_to_datalake", "recon", self.staging_rows == self.datalake_rows, to_datalake),
        ]
        if not self.base:
            return out
        return out + [
            CheckResult("datalake_to_base", "recon", self.datalake_rows == base_total,
                        f"datalake {self.datalake_rows} = base inserted {self.base_inserted} + updated "
                        f"{self.base_updated} + skipped duplicates {self.base_skipped}"),
        ]
