from datetime import datetime, timezone
from decimal import Decimal

from data.synthetic.generate import write_fixtures
from prism.connectors.file_csv import read_file
from prism.core.checks import Reconciliation, business_checks, staging_checks
from prism.core.staging import key_hash, type_rows

NOW = datetime(2026, 11, 30, tzinfo=timezone.utc)


def _typed(settings, spec, tmp_path, name):
    read = read_file(settings, spec, write_fixtures(tmp_path)[name], "b", NOW)
    return type_rows(spec, read.rows)


def _by_name(results):
    return {r.name: r for r in results}


def test_clean_batch_passes(settings, spec, tmp_path):
    typed = _typed(settings, spec, tmp_path, "clean")
    assert all(r.passed for r in staging_checks(spec, typed.rows, typed.issues))
    assert all(r.passed for r in business_checks(spec, typed.rows))


def test_bad_batch_fails_the_right_tests(settings, spec, tmp_path):
    typed = _typed(settings, spec, tmp_path, "bad_data")
    results = _by_name(staging_checks(spec, typed.rows, typed.issues))
    assert not results["patterns"].passed
    assert not results["required_not_null"].passed
    assert not results["key_not_null"].passed
    assert results["types_parse"].passed


def test_types_parse_reports_bad_values(spec):
    raw = [{c.name: "" for c in spec.columns}]
    raw[0].update(merchant_account="M", journal_type="Fee", batch_number="1x", record_hash="h")
    typed = type_rows(spec, raw)
    result = _by_name(staging_checks(spec, typed.rows, typed.issues))["types_parse"]
    assert not result.passed and "batch_number" in result.samples[0]


def test_key_is_null_safe(spec):
    a = {"merchant_account": "M", "batch_number": 1, "journal_type": "Fee", "psp_reference": None,
         "modification_reference": "F1"}
    b = dict(a, psp_reference="")
    assert key_hash(spec, a) == key_hash(spec, b)
    assert key_hash(spec, a) != key_hash(spec, dict(a, modification_reference="F2"))


def test_unbalanced_batch_is_a_warning_while_rule_is_to_confirm(settings, spec, tmp_path):
    typed = _typed(settings, spec, tmp_path, "clean")
    typed.rows[0]["net_credit"] = (typed.rows[0]["net_credit"] or Decimal(0)) + Decimal("1.00")
    result = business_checks(spec, typed.rows)[0]
    assert not result.passed and not result.blocking and result.status == "warn"


def test_reconciliation():
    ok = Reconciliation(10, 10, 10, 6, 1, 3).checks()
    assert all(c.passed for c in ok)
    bad = Reconciliation(10, 9, 9, 9, 0, 0).checks()
    assert [c.passed for c in bad] == [False, True, True]
