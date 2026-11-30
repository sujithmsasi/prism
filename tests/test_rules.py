from decimal import Decimal as D

import pytest
from pydantic import ValidationError

from prism.core import catalog, onboard
from prism.core.checks import rule_checks
from prism.core.rules import RuleError, compile_rule, failing_rows
from prism.core.spec import ObjectSpec
from tests.test_ai_draft import REPO_DEMO

D_ = "finance_accounting"
ROWS = [
    {"net": D("8548.12"), "gross": D("8704.81"), "fee": D("156.69"), "ccy": "EUR", "status": "Paid"},
    {"net": D("1"), "gross": D("3"), "fee": D("1"), "ccy": "XXX", "status": None},
]
COLS = set(ROWS[0])


@pytest.mark.parametrize("rule,bad", [
    ("net = gross - fee", [2]),
    ("ABS(net - (gross - fee)) < 0.01", [2]),
    ("ccy IN ('EUR', 'GBP') AND gross >= 0", [2]),
    ("ccy NOT IN ('XXX')", [2]),
    ("status IS NOT NULL", [2]),
    ("status IN ('Paid', 'Failed')", []),          # NULL is unknown, so it passes like a CHECK constraint
    ("gross BETWEEN 0 AND 5000", [1]),
    ("ccy LIKE 'E%'", [2]),
    ("NOT (fee > gross)", []),
    ("UPPER(ccy) = ccy AND LENGTH(ccy) = 3;", []),
    ("COALESCE(status, 'none') <> 'none'", [2]),
    ("fee / 0 > 1", []),                             # division by zero is NULL
])
def test_rules_evaluate_like_sql_conditions(rule, bad):
    assert failing_rows(compile_rule(rule, COLS), ROWS) == bad


@pytest.mark.parametrize("rule,msg", [
    ("per batch, entries balance", "unknown column"),
    ("nope = 1", "unknown column 'nope'"),
    ("net =", "ends too early"),
    ("1 = 1", "does not use any column"),
    ("net = gross; DROP TABLE x", "unexpected"),
    ("SUM(net) > 0", "unknown function"),
    ("", "empty"),
])
def test_bad_rules_are_rejected(rule, msg):
    with pytest.raises(RuleError, match=msg):
        compile_rule(rule, COLS)


@pytest.fixture
def payouts(settings):
    sample = onboard.save_sample(settings, REPO_DEMO.name, REPO_DEMO.read_bytes())
    profile = catalog.profile_sample(settings, sample["id"])
    data = onboard.draft_from_profile(profile, domain=D_, system="adyen", obj="adyen_payouts", owner="x")
    return sample, data


def test_spec_validation_rejects_rules_the_engine_cannot_run(payouts):
    _, data = payouts
    data["tests"]["business"] = [{"name": "nets", "rule": "net amount equals gross less fees"}]
    with pytest.raises(ValidationError, match="business test nets"):
        ObjectSpec.model_validate(data)
    data["tests"]["business"] = [{"name": "batch_balances_to_payout", "rule": "named tests keep their words"}]
    ObjectSpec.model_validate(data)


def test_published_rules_run_in_the_test_run(settings, payouts):
    sample, data = payouts
    data["tests"]["business"] = [
        {"name": "net_is_gross_less_fees", "rule": "net_amount = gross_amount - fees", "status": "to_confirm"},
        {"name": "small_payouts", "rule": "gross_amount < 5000", "status": "to_confirm"},
        {"name": "known_status", "rule": "status IN ('Paid', 'Failed', 'Pending')", "status": "active"},
    ]
    draft = catalog.lifecycle.create_draft(settings, D_, "adyen_payouts", data, None, source="onboard",
                                           extra={"sample_id": sample["id"]})
    assert draft["valid"], draft["errors"]
    catalog.approve_draft(settings, draft["id"])
    catalog.publish_draft(settings, draft["id"])
    spec = catalog.load_object(settings, D_, "adyen_payouts")
    result = catalog.run_object(settings, spec, sample=f"upload:{sample['id']}")[0]
    checks = {c["name"]: c for c in result["checks"]}
    assert checks["net_is_gross_less_fees"]["status"] == "pass"
    assert checks["known_status"]["status"] == "pass" and checks["known_status"]["layer"] == "staging"
    small = checks["small_payouts"]
    assert small["status"] == "warn" and small["samples"]  # to_confirm: reported, does not stop the load
    assert result["status"] == "succeeded"


def test_an_active_rule_that_fails_stops_the_load(payouts):
    _, data = payouts
    data["tests"]["business"] = [{"name": "small_payouts", "rule": "gross_amount < 5000", "status": "active"}]
    spec = ObjectSpec.model_validate(data)
    rows = [{"gross_amount": D("10")}, {"gross_amount": D("9000")}]
    [check] = rule_checks(spec, rows)
    assert not check.passed and check.blocking and check.status == "FAIL"
    assert check.samples == ["row 2: gross_amount=Decimal('9000')"]
