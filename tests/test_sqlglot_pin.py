"""sqlglot is pinned (D161): it turns the DuckDB SQL people write into the Spark SQL that LUMEN runs, so a new
sqlglot release must not change that SQL without anyone noticing. These tests keep the compiled Spark SQL of every
seeded model, and of a set of DuckDB constructs models use, in files under tests/golden/sqlglot/.

To move to a new sqlglot release: change the pin in pyproject.toml, install it, run
`PRISM_UPDATE_GOLDEN=1 python -m pytest tests/test_sqlglot_pin.py`, read the diff of tests/golden/sqlglot/, and
explain every change in the decision that moves the pin."""

from __future__ import annotations

import json
import os
import re
from importlib.metadata import version
from pathlib import Path

import pytest

from prism.core import domain_publish, model_spec, modelling
from test_domain_publish import REPO, link

ROOT = Path(__file__).resolve().parents[1]
GOLDEN = Path(__file__).parent / "golden" / "sqlglot"
UPDATE = os.environ.get("PRISM_UPDATE_GOLDEN") == "1"

# DuckDB SQL that model steps, filters and rules use, each turned into Spark SQL (modelling.spark_sql).
CASES: dict[str, str] = {
    "left_join_coalesce": "SELECT p.psp_reference, COALESCE(b.bank_country, 'unknown') AS bank_country "
                          "FROM payouts p LEFT JOIN banks b ON p.bank_id = b.bank_id",
    "full_join_nullable_key": "SELECT COALESCE(a.id, b.id) AS id, a.amount AS a_amount, b.amount AS b_amount "
                              "FROM a FULL OUTER JOIN b ON a.id = b.id",
    "latest_row_with_qualify": "SELECT * FROM txn QUALIFY ROW_NUMBER() OVER "
                               "(PARTITION BY psp_reference ORDER BY record_effective_date DESC) = 1",
    "current_scd2_rows": "SELECT * FROM merchant WHERE latest_row_indicator = 'Y'",
    "casts_and_decimals": "SELECT CAST(amount AS DECIMAL(18, 2)) AS amount, created_at::DATE AS created_date, "
                          "TRY_CAST(fee AS DECIMAL(18, 2)) AS fee FROM txn",
    "date_functions": "SELECT DATE_TRUNC('month', booking_date) AS month_start, "
                      "booking_date + INTERVAL 1 DAY AS next_day, "
                      "DATE_DIFF('day', created_at, settled_at) AS days_to_settle FROM txn",
    "string_functions": "SELECT merchant_account || '-' || store AS merchant_store, "
                        "UPPER(TRIM(currency)) AS currency, STRPOS(description, 'refund') > 0 AS is_refund "
                        "FROM txn",
    "conditional_aggregates": "SELECT merchant_account, COUNT(*) AS transactions, "
                              "COUNT(*) FILTER (WHERE status = 'open') AS open_transactions, "
                              "SUM(CASE WHEN type = 'refund' THEN -amount ELSE amount END) AS signed_amount "
                              "FROM txn GROUP BY merchant_account HAVING COUNT(*) > 0",
    "anti_join": "SELECT p.* FROM payouts p ANTI JOIN settled s ON p.batch_id = s.batch_id",
    "named_parameter": "SELECT * FROM txn WHERE etl_business_date = $business_date AND status = $open_status",
}


def _check(name: str, got: object) -> None:
    path = GOLDEN / f"{name}.json"
    text = json.dumps(got, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    if UPDATE:
        path.write_text(text, encoding="utf-8", newline="\n")
        return
    assert path.exists(), f"{path.name} is missing: run with PRISM_UPDATE_GOLDEN=1 and review the new file"
    want = path.read_text(encoding="utf-8")
    assert text == want, (f"The SQL of {name} changed (sqlglot {version('sqlglot')} is installed, or the model or "
                          "the compiler changed). If that is on purpose, run with PRISM_UPDATE_GOLDEN=1, review the "
                          "diff and explain it in a decision (D161).")


def _seeded_models() -> list[tuple[str, str]]:
    return sorted((p.parents[1].name, p.stem) for p in (ROOT / "specs").glob("*/models/*.yaml"))


def test_sqlglot_is_pinned_to_one_minor_release():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    pins = re.findall(r'"sqlglot([^"]*)"', text)
    assert len(pins) == 1 and re.fullmatch(r"~=\d+\.\d+\.\d+", pins[0]), (
        f"sqlglot must be pinned as ~=X.Y.Z (D161), found {pins}")
    major, minor, _ = pins[0][2:].split(".")
    assert version("sqlglot").split(".")[:2] == [major, minor], (
        f"sqlglot {version('sqlglot')} is installed but pyproject.toml pins {pins[0]}: run pip install -e .")


def test_there_are_seeded_models_to_check():
    assert len(_seeded_models()) >= 3


@pytest.mark.parametrize("domain,model", _seeded_models())
def test_compiled_spark_sql_of_seeded_models_is_unchanged(settings, domain, model):
    link(settings, REPO)
    compiled = domain_publish._model_bundle(settings, domain, model, None)[2].job["compiled"]
    _check(f"model__{domain}__{model}", compiled)


@pytest.mark.parametrize("domain,model", _seeded_models())
def test_readable_sql_of_seeded_models_is_unchanged(settings, domain, model):
    spec, _ = modelling.load_model(settings, domain, model, prefer_draft=False)
    _check(f"format__{domain}__{model}", model_spec.format_sql(modelling.planned_sql(settings, spec)))


def test_duckdb_constructs_become_the_same_spark_sql():
    _check("duckdb_to_spark_cases", {name: modelling.spark_sql(sql) for name, sql in CASES.items()})
