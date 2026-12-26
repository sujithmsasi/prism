"""A join of a visual mapping with a fixed value or a range (D225)."""

import pytest
import yaml
from pydantic import ValidationError

from prism.core import modelling
from prism.core.model_spec import ModelSpec, compile_mapping

D = "finance_accounting"


def spec_with(on, how="left", columns=None, inputs=None):
    return {
        "domain": D, "model": "m1", "layer": "base",
        "inputs": inputs or [{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "paninfo", "alias": "pan"}],
        "build": {"mode": "mapping", "mapping": {
            "primary": "txn", "joins": [{"input": "pan", "how": how, "on": on}], "filters": [],
            "columns": columns or [{"name": "transaction_id", "expr": "txn.transaction_id"}, {"name": "pan_token", "expr": "pan.pan_token"},
                                   {"name": "is_active", "expr": "pan.is_active"}]}},
        "key": ["transaction_id"],
    }


PAIR = {"left": "txn.pan_id", "right": "pan_id"}


def test_a_join_can_compare_with_a_fixed_value_and_with_another_sign():
    on = [PAIR, {"value": "TRUE", "right": "is_active"}, {"left": "txn.created_at", "op": ">=", "right": "created_at"},
          {"value": "'visa'", "op": "<>", "right": "card_scheme"}, {"value": ":business_date", "op": ">", "right": "created_at"}]
    sql = compile_mapping(ModelSpec.model_validate(spec_with(on)).build.mapping)
    assert ("LEFT JOIN pan ON txn.pan_id = pan.pan_id AND TRUE = pan.is_active AND txn.created_at >= pan.created_at "
            "AND 'visa' <> pan.card_scheme AND :business_date > pan.created_at") in sql


@pytest.mark.parametrize("pair, message", [
    ({"right": "pan_id"}, "a column or a fixed value"),
    ({"left": "txn.pan_id", "value": "1", "right": "pan_id"}, "a column or a fixed value"),
    ({"value": "1; DROP TABLE txn", "right": "pan_id"}, "fixed value"),
    ({"value": "txn.pan_id + 1", "right": "pan_id"}, "fixed value"),
    ({"value": "null", "right": "pan_id"}, "fixed value"),
    ({"value": "fal\u017fe", "right": "pan_id"}, "fixed value"),
    ({"left": "txn.pan_id", "op": "like", "right": "pan_id"}, "op"),
    ({"left": "later.pan_id", "right": "pan_id"}, "must name an input joined before"),
])
def test_a_pair_that_is_not_a_comparison_is_refused(pair, message):
    with pytest.raises(ValidationError, match=message):
        ModelSpec.model_validate(spec_with([pair]))


@pytest.mark.parametrize("value", ["1", "-2.50", "'a text'", "'it''s'", "DATE '2026-01-31'", "date'2026-01-31'", "timestamp '2026-01-31 10:00:00'", "true", ":run_id"])
def test_what_a_fixed_value_can_be(value):
    ModelSpec.model_validate(spec_with([PAIR, {"value": value, "right": "pan_token"}]))


def test_an_older_spec_file_stays_as_it_is(settings):
    spec, _ = modelling.load_model(settings, D, "settlement_entry")
    text = modelling.dump_model(spec)
    assert "op:" not in text and "value:" not in text
    new = ModelSpec.model_validate(spec_with([PAIR, {"value": "TRUE", "right": "is_active"}, {"left": "txn.created_at", "op": ">=", "right": "created_at"}]))
    text = modelling.dump_model(new)
    assert "value: 'TRUE'" in text and "op: '>='" in text and text.count("op:") == 1 and "left: null" not in text
    assert ModelSpec.model_validate(yaml.safe_load(text)).build.mapping == new.build.mapping


def test_a_fixed_value_in_a_join_keeps_the_rows_and_leaves_their_columns_empty(settings):
    plain = modelling.preview(settings, D, spec_with([PAIR]))
    assert plain["ok"], plain
    off = [r["transaction_id"] for r in plain["rows"] if r["is_active"] is not True]
    assert 0 < len(off) < len(plain["rows"]), "the sample cards must have both kinds for this test"
    result = modelling.preview(settings, D, spec_with([PAIR, {"value": "TRUE", "right": "is_active"}]))
    assert result["ok"] and result["row_count"] == plain["row_count"], result
    assert sorted(r["transaction_id"] for r in result["rows"] if r["pan_token"] is None) == sorted(off)
    assert [w["message"] for w in result["warnings"] if w["kind"] == "unmatched"] == [
        f"{len(off)} of {plain['row_count']} rows find no match in pan (kept with empty columns)."]
    inner = modelling.preview(settings, D, spec_with([PAIR, {"value": "TRUE", "right": "is_active"}], how="inner"))
    assert inner["row_count"] == plain["row_count"] - len(off)


def test_a_range_joins_every_row_inside_it(settings):
    inputs = [{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "onetimetransaction", "alias": "pan"}]
    columns = [{"name": "transaction_id", "expr": "txn.transaction_id"}, {"name": "later_id", "expr": "pan.transaction_id"}]
    spec = spec_with([{"left": "txn.transaction_id", "op": "<", "right": "transaction_id"},
                      {"left": "txn.transaction_id", "op": ">=", "right": "transaction_id"}], how="inner", columns=columns, inputs=inputs)
    assert modelling.preview(settings, D, spec | {"key": ["transaction_id", "later_id"]})["row_count"] == 0
    spec["build"]["mapping"]["joins"][0]["on"][1] = {"value": "3", "op": ">=", "right": "transaction_id"}
    result = modelling.preview(settings, D, spec | {"key": ["transaction_id", "later_id"]})
    assert result["ok"], result
    assert sorted((r["transaction_id"], r["later_id"]) for r in result["rows"]) == [(1, 2), (1, 3), (2, 3)]
    assert any(w["kind"] == "fan_out" for w in result["warnings"])


def test_the_spark_sql_has_the_same_conditions(settings):
    spec = ModelSpec.model_validate(spec_with([PAIR, {"value": "'visa'", "op": "<>", "right": "card_scheme"}]))
    assert "'visa' <> pan.card_scheme" in modelling.spark_compiled(settings, spec)["sql"]
