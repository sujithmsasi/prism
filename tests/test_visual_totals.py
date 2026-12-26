"""Totals for each group in a visual mapping (D223)."""

from decimal import Decimal

import pytest
import yaml
from pydantic import ValidationError

from prism.core import modelling
from prism.core.model_spec import ModelSpec, compile_mapping, mapping_problem

D = "finance_accounting"


def spec_with(columns, key=("merchant_account",), filters=()):
    return {
        "domain": D, "model": "merchant_totals", "layer": "mart",
        "inputs": [{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "paninfo", "alias": "pan"}],
        "build": {"mode": "mapping", "mapping": {
            "primary": "txn",
            "joins": [{"input": "pan", "how": "left", "on": [{"left": "txn.pan_id", "right": "pan_id"}]}],
            "filters": list(filters), "columns": columns}},
        "key": list(key),
    }


TOTALS = [
    {"name": "merchant_account", "expr": "txn.merchant_account"},
    {"name": "currency_code", "expr": "txn.currency_code"},
    {"name": "payments", "expr": "*", "total": "count"},
    {"name": "cards", "expr": "pan.pan_id", "total": "count_distinct"},
    {"name": "amount", "expr": "txn.amount", "total": "sum"},
    {"name": "largest", "expr": "txn.amount", "total": "max"},
]


def test_a_total_groups_by_the_other_columns():
    sql = compile_mapping(ModelSpec.model_validate(spec_with(TOTALS, key=["merchant_account", "currency_code"])).build.mapping)
    assert sql == ("SELECT\n  txn.merchant_account AS merchant_account,\n  txn.currency_code AS currency_code,\n"
                   "  COUNT(*) AS payments,\n  COUNT(DISTINCT pan.pan_id) AS cards,\n  SUM(txn.amount) AS amount,\n"
                   "  MAX(txn.amount) AS largest\nFROM txn\nLEFT JOIN pan ON txn.pan_id = pan.pan_id\n"
                   "GROUP BY\n  txn.merchant_account,\n  txn.currency_code")


def test_a_mapping_without_a_total_compiles_as_before():
    plain = [{"name": "transaction_id", "expr": "txn.transaction_id"}, {"name": "amount", "expr": "txn.amount"}]
    sql = compile_mapping(ModelSpec.model_validate(spec_with(plain, key=["transaction_id"])).build.mapping)
    assert "GROUP BY" not in sql and sql.endswith("LEFT JOIN pan ON txn.pan_id = pan.pan_id")


def test_the_group_by_comes_after_the_filters_and_leaves_out_fixed_values_and_repeats():
    columns = [{"name": "merchant_account", "expr": "txn.merchant_account"}, {"name": "merchant", "expr": "txn.merchant_account"},
               {"name": "source", "expr": "'aps'"}, {"name": "version", "expr": " 2 "},
               {"name": "share", "expr": "SUM(txn.amount) / COUNT(*)", "total": "own"},
               {"name": "smallest", "expr": "txn.amount", "total": "min"}, {"name": "mean", "expr": "txn.amount", "total": "avg"}]
    sql = compile_mapping(ModelSpec.model_validate(spec_with(columns, filters=["txn.transaction_type = 'sale'"])).build.mapping)
    assert sql.endswith("WHERE (txn.transaction_type = 'sale')\nGROUP BY\n  txn.merchant_account")
    assert "SUM(txn.amount) / COUNT(*) AS share" in sql and "MIN(txn.amount) AS smallest" in sql and "AVG(txn.amount) AS mean" in sql


def test_only_totals_give_one_row_and_no_group_by():
    columns = [{"name": "source", "expr": "'aps'"}, {"name": "amount", "expr": "txn.amount", "total": "sum"}]
    sql = compile_mapping(ModelSpec.model_validate(spec_with(columns, key=["source"])).build.mapping)
    assert "GROUP BY" not in sql and "SUM(txn.amount) AS amount" in sql


def test_a_key_column_cannot_be_a_total():
    with pytest.raises(ValidationError, match="amount is a total"):
        ModelSpec.model_validate(spec_with(TOTALS, key=["merchant_account", "amount"]))


def test_an_older_spec_file_stays_as_it_is(settings):
    spec, _ = modelling.load_model(settings, D, "settlement_entry")
    assert "total:" not in modelling.dump_model(spec)
    grouped = ModelSpec.model_validate(spec_with(TOTALS, key=["merchant_account", "currency_code"]))
    text = modelling.dump_model(grouped)
    assert "total: sum" in text and "total: count_distinct" in text
    assert ModelSpec.model_validate(yaml.safe_load(text)).build.mapping == grouped.build.mapping


def test_verify_gives_one_row_for_each_group_and_the_totals_add_up(settings):
    plain = [{"name": "transaction_id", "expr": "txn.transaction_id"}, {"name": "merchant_account", "expr": "txn.merchant_account"},
             {"name": "currency_code", "expr": "txn.currency_code"}, {"name": "amount", "expr": "txn.amount"}]
    rows = modelling.preview(settings, D, spec_with(plain, key=["transaction_id"]))["rows"]
    result = modelling.preview(settings, D, spec_with(TOTALS[1:], key=["currency_code"]))
    assert result["ok"], result
    groups = {r["currency_code"] for r in rows}
    assert result["row_count"] == len(groups) < len(rows)
    assert sum(r["payments"] for r in result["rows"]) == len(rows)
    assert sum(Decimal(str(r["amount"])) for r in result["rows"]) == sum(Decimal(str(r["amount"])) for r in rows)
    assert next(t for t in result["tests"] if t["name"] == "key_unique")["status"] == "passed"


@pytest.mark.parametrize("expr", ["SUM(txn.amount)", "coalesce(sum(txn.amount), 0)", "COUNT(*)"])
def test_a_total_typed_into_a_plain_column_is_named_in_plain_words(settings, expr):
    columns = [{"name": "merchant_account", "expr": "txn.merchant_account"}, {"name": "amount", "expr": expr}]
    problem = mapping_problem(ModelSpec.model_validate(spec_with(columns)).build.mapping)
    assert problem and "amount" in problem and "Total" in problem
    result = modelling.preview(settings, D, spec_with(columns))
    assert not result["ok"] and problem in result["error"] and "GROUP BY" not in result["error"]


@pytest.mark.parametrize("columns", [
    [{"name": "merchant_account", "expr": "txn.merchant_account"}, {"name": "amount", "expr": "SUM(txn.amount)", "total": "own"}],
    [{"name": "merchant_account", "expr": "txn.merchant_account"},
     {"name": "running", "expr": "SUM(txn.amount) OVER (PARTITION BY txn.merchant_account ORDER BY txn.transaction_id)"}],
    [{"name": "merchant_account", "expr": "upper(txn.merchant_account)"}, {"name": "summary", "expr": "txn.status"}],
])
def test_a_total_that_is_marked_and_a_running_total_are_no_problem(columns):
    assert mapping_problem(ModelSpec.model_validate(spec_with(columns)).build.mapping) is None


def test_the_spark_sql_of_a_grouped_mapping_groups_too(settings):
    compiled = modelling.spark_compiled(settings, ModelSpec.model_validate(spec_with(TOTALS, key=["merchant_account", "currency_code"])))
    assert "GROUP BY" in compiled["sql"] and "COUNT(DISTINCT pan.pan_id)" in compiled["sql"]


def test_a_mapping_of_typed_totals_and_fixed_values_only_builds_as_it_always_did(settings):
    columns = [{"name": "source", "expr": "'aps'"}, {"name": "payments", "expr": "COUNT(*)"}, {"name": "amount", "expr": "SUM(txn.amount)"}]
    assert mapping_problem(ModelSpec.model_validate(spec_with(columns, key=["source"])).build.mapping) is None
    result = modelling.preview(settings, D, spec_with(columns, key=["source"]))
    assert result["ok"] and result["row_count"] == 1, result


def test_a_total_in_a_query_in_brackets_is_a_plain_value():
    columns = [{"name": "merchant_account", "expr": "txn.merchant_account"},
               {"name": "share", "expr": "txn.amount / (SELECT SUM(t.amount) FROM txn AS t)"}]
    assert mapping_problem(ModelSpec.model_validate(spec_with(columns)).build.mapping) is None


def test_a_parameter_is_a_fixed_value_and_stays_out_of_the_group_by():
    columns = [{"name": "merchant_account", "expr": "txn.merchant_account"}, {"name": "business_date", "expr": ":business_date"},
               {"name": "amount", "expr": "txn.amount", "total": "sum"}]
    assert compile_mapping(ModelSpec.model_validate(spec_with(columns)).build.mapping).endswith("GROUP BY\n  txn.merchant_account")


def test_the_plain_words_also_reach_a_model_with_a_surrogate_key(settings):
    columns = [{"name": "merchant_account", "expr": "txn.merchant_account"}, {"name": "amount", "expr": "SUM(txn.amount)"}]
    result = modelling.preview(settings, D, spec_with(columns) | {"surrogate_key": "merchant_sk"})
    assert not result["ok"] and "holds a total of many rows" in result["error"], result
