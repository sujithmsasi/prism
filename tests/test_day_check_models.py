"""The end of day check of models (D209): the numbers of a base, master or mart table against its inputs."""

from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal

import pytest
import yaml
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.cli import main
from prism.core import catalog, day_check, day_check_models, job_bundle, modelling, register
from prism.core.model_spec import ModelSpec
from prism.core.run_control import RunControl
from tests.test_day_check import sample, sql  # noqa: F401 (sample is a fixture)
from tests.test_spark_engine import spark_ok  # noqa: F401 (a fixture)

D = "finance_accounting"
TXN, CARD = "onetimetransaction", "paninfo"
DAY = date(2026, 12, 23)
SIGNED = "SUM(CASE WHEN txn.transaction_type = 'refund' THEN -txn.amount ELSE txn.amount END)"
LINE = {"name": "signed_amount", "input": "txn", "input_value": SIGNED, "table_value": "SUM(total_signed_amount)"}


def load_inputs(settings, day=DAY, engine=None):
    for name in (TXN, CARD):
        run = catalog.run_object(settings, catalog.load_object(settings, D, name), business_date=day, engine=engine)
        assert run[0]["status"] in ("succeeded", "skipped_already_loaded")


@pytest.fixture
def ready(settings, sample):  # noqa: F811
    load_inputs(settings)
    return settings


def model(settings, name="merchant_activity", *lines, **over) -> dict:
    data = modelling.load_model(settings, D, name)[0].model_dump(mode="json")
    return {**data, **({"day_check": {"lines": list(lines)}} if lines else {}), **over}


def wrong(settings, *lines, **over) -> dict:
    """merchant_activity with a value that the source does not write: a refund then adds instead of subtracts."""
    text = json.dumps(model(settings, "merchant_activity", **over)).replace("'refund'", "'R'")
    return {**json.loads(text), **({"day_check": {"lines": list(lines)}} if lines else {})}


def run(settings, data, engine=None):
    modelling.save_model(settings, D, data)
    done = modelling.run_model(settings, D, data["model"], engine=engine)
    assert done["status"] == "passed", done["message"]
    return done


def checked(settings, name="merchant_activity", day=DAY, **kw):
    return day_check_models.check_model(settings, modelling.load_model(settings, D, name)[0], day, **kw)


def lines(result):
    return {(ln["line"], ln["group"]): ln for ln in result["lines"]}


def small(name="daily", sql_text="SELECT txn.transaction_id, txn.amount FROM txn", key=("transaction_id",), **over) -> dict:
    return {"domain": D, "model": name, "layer": "base", "key": list(key), "inputs": [{"ref": TXN, "alias": "txn"}],
            "build": {"mode": "sql", "sql": sql_text}, **over}


ROWS = {"name": "rows", "input": "txn", "input_value": "COUNT(*)", "table_value": "COUNT(*)"}
AMOUNT = {"name": "amount", "input": "txn", "input_value": "SUM(amount)", "table_value": "SUM(amount)"}


# The setting ------------------------------------------------------------------------------------------------------

def test_a_model_without_the_setting_stays_as_it_is(settings):
    for name in modelling.model_names(settings, D):
        spec, _ = modelling.load_model(settings, D, name)
        assert spec.day_check is None and "day_check" not in modelling.dump_model(spec)


def test_the_setting_is_written_short_and_read_back(settings):
    spec = ModelSpec.model_validate(model(settings, "merchant_activity", LINE))
    block = yaml.safe_load(modelling.dump_model(spec))["day_check"]
    assert block == {"lines": [LINE]}  # what is not set is left out
    modelling.save_model(settings, D, spec.model_dump(mode="json"))
    assert modelling.load_model(settings, D, "merchant_activity")[0].day_check == spec.day_check
    assert ModelSpec.model_validate(model(settings, day_check={"lines": []})).day_check is None


@pytest.mark.parametrize("over, message", [
    ({"input": "nope"}, "not an input"),
    ({"name": "Not Good"}, "snake_case"),
    ({"input_value": "amount"}, "one number for all rows"),
    ({"input_value": "SUM(amount"}, "cannot read"),
    ({"input_value": "SUM((SELECT 1))"}, "one number for all rows"),
    ({"table_value": "SUM(amount) FROM x; DROP TABLE y"}, "cannot read"),
    ({"input_where": "SUM(amount) > 1"}, "a condition on one row"),
    ({"tolerance": -1}, "greater than or equal to 0"),
    ({"by": {"input": "currency_code"}}, "Field required"),
])
def test_a_wrong_line_is_refused(settings, over, message):
    with pytest.raises(ValidationError, match=message):
        ModelSpec.model_validate(model(settings, "merchant_activity", {**LINE, **over}))


def test_two_lines_need_two_names(settings):
    with pytest.raises(ValidationError, match="two lines"):
        ModelSpec.model_validate(model(settings, "merchant_activity", LINE, LINE))


def test_publish_says_that_the_setting_is_new(settings):
    spec = ModelSpec.model_validate(model(settings, "merchant_activity", LINE))
    assert "`day_check`" in job_bundle.speed_notes(spec, job_bundle.MODEL_FIELDS)[0]


# The check ---------------------------------------------------------------------------------------------------------

def test_a_mistake_in_a_model_is_found_with_the_proposed_total(ready):
    """A10: 40 refunds and sales, where the model adds the refunds."""
    data = wrong(ready)
    proposal = day_check_models.propose(ready, data)
    line = next(p["line"] for p in proposal["lines"] if p["line"]["name"] == "total_signed_amount")
    run(ready, {**data, "day_check": {"lines": [line]}})
    result = checked(ready)
    assert result["word"] == "different", result
    found = lines(result)["total_signed_amount", None]
    assert (found["source"], found["target"], found["difference"]) == ("290911.84", "418204.02", "127292.18")
    assert found["input"] == TXN and "refund" in found["source_sql"] and "total_signed_amount" in found["target_sql"]


def test_the_corrected_model_is_the_same_as_its_input(ready):
    run(ready, model(ready, "merchant_activity", LINE))
    result = checked(ready)
    assert result["word"] == "same" and lines(result)["signed_amount", None]["target"] == "290911.84"
    assert (result["kind"], result["layer"], result["name"], result["engine"]) == ("model", "master", "merchant_activity", "local")


def test_an_input_with_newer_data_is_behind(ready, sample):  # noqa: F811
    """A12: the word names the input, and the difference it makes."""
    run(ready, small(day_check={"lines": [ROWS, AMOUNT]}))
    assert checked(ready, "daily")["word"] == "same"
    sql(sample, "UPDATE onetimetransaction SET amount = amount + 5 WHERE transaction_id = (SELECT MIN(transaction_id) FROM onetimetransaction)")
    load_inputs(ready)
    result = checked(ready, "daily")
    assert result["word"] == "behind" and TXN in result["reason"], result
    assert lines(result)["amount", None]["difference"] == "-5.00" and lines(result)["rows", None]["word"] == "same"
    run(ready, small(day_check={"lines": [ROWS, AMOUNT]}))
    assert checked(ready, "daily")["word"] == "same"


def test_a_load_without_new_rows_does_not_make_a_model_behind(ready):
    run(ready, small(day_check={"lines": [ROWS]}))
    again = catalog.run_object(ready, catalog.load_object(ready, D, TXN), business_date=DAY, force=True)
    assert again[-1]["status"] == "succeeded"
    assert checked(ready, "daily")["word"] == "same"


def test_behind_does_not_hide_a_mistake(ready, sample):  # noqa: F811
    """The numbers of the last run already differed, so a new run does not help."""
    run(ready, wrong(ready, LINE))
    sql(sample, "UPDATE onetimetransaction SET amount = amount + 5 WHERE transaction_id = (SELECT MIN(transaction_id) FROM onetimetransaction)")
    load_inputs(ready)
    result = checked(ready)
    assert result["word"] == "different" and "newer data" in result["reason"], result
    assert lines(result)["signed_amount", None]["difference"] == "127292.18"


def test_a_model_that_reads_a_model(ready):
    run(ready, model(ready, "card_transaction"))
    top = small("card_day", "SELECT c.currency_code, SUM(c.signed_amount) AS total FROM c GROUP BY 1", ["currency_code"],
                layer="mart", inputs=[{"ref": "card_transaction", "alias": "c", "kind": "model"}],
                day_check={"lines": [{"name": "total", "input": "c", "input_value": "SUM(c.signed_amount)",
                                      "table_value": "SUM(total)", "by": {"input": "currency_code", "table": "currency_code"}}]})
    run(ready, top)
    result = checked(ready, "card_day")
    assert result["word"] == "same" and {g for _, g in lines(result)} == {"EUR", "USD", "GBP", "SEK"}
    run(ready, model(ready, "card_transaction"))
    behind = checked(ready, "card_day")
    assert behind["word"] == "behind" and "card_transaction" in behind["reason"]


def test_rows_that_a_model_leaves_out_on_purpose(ready):
    data = small(sql_text="SELECT txn.transaction_id, txn.amount FROM txn WHERE txn.transaction_type = 'sale'")
    run(ready, {**data, "day_check": {"lines": [ROWS]}})
    assert lines(checked(ready, "daily"))["rows", None]["difference"] == "-10"
    run(ready, {**data, "day_check": {"lines": [{**ROWS, "input_where": "transaction_type = 'sale'"}]}})
    assert checked(ready, "daily")["word"] == "same"


def test_the_filter_and_the_parameters_of_the_model_are_used(ready):
    data = small(sql_text="SELECT txn.transaction_id, txn.amount FROM txn",
                 inputs=[{"ref": TXN, "alias": "txn", "filter": "transaction_type = :kind"}],
                 params=[{"name": "kind", "type": "string", "default": "sale"}])
    run(ready, {**data, "day_check": {"lines": [ROWS]}})
    result = checked(ready, "daily")
    assert result["word"] == "same" and lines(result)["rows", None]["source"] == "30"


def test_a_tolerance_allows_a_small_difference(ready):
    data = small(sql_text="SELECT txn.transaction_id, txn.amount + 0.01 AS amount FROM txn")
    run(ready, {**data, "day_check": {"lines": [{**AMOUNT, "tolerance": 0.4}]}})
    found = checked(ready, "daily")
    assert found["word"] == "same" and lines(found)["amount", None]["difference"] == "0.40"
    run(ready, {**data, "day_check": {"lines": [{**AMOUNT, "tolerance": 0.39}]}})
    assert checked(ready, "daily")["word"] == "different"


def test_too_many_groups_give_one_total(ready, monkeypatch):
    monkeypatch.setattr(day_check, "MAX_GROUPS", 2)
    line = {**AMOUNT, "by": {"input": "transaction_id", "table": "transaction_id"}}
    run(ready, small(day_check={"lines": [line]}))
    result = checked(ready, "daily")
    assert result["word"] == "same" and list(lines(result)) == [("amount", None)] and "one total" in result["reason"]


def test_a_model_that_appends_is_compared_by_the_rows_of_its_last_run(ready):
    data = small(load={"pattern": "append"}, day_check={"lines": [ROWS]}, tests={"generated": ["key_not_null"]})
    run(ready, data)
    run(ready, data)
    result = checked(ready, "daily")
    assert result["word"] == "same" and lines(result)["rows", None]["target"] == "40"
    assert "last run" in result["reason"]


def test_not_checked_always_says_why(settings, sample):  # noqa: F811
    modelling.save_model(settings, D, small(day_check={"lines": [ROWS]}))
    assert "not run yet" in checked(settings, "daily")["reason"]
    run(settings, small(day_check={"lines": [ROWS]}))  # no load yet: built from sample rows
    result = checked(settings, "daily")
    assert result["word"] == "not_checked" and "no load yet" in result["reason"]
    load_inputs(settings)
    assert checked(settings, "daily")["word"] == "behind"
    run(settings, small())
    nothing = checked(settings, "daily")
    assert nothing["word"] == "not_checked" and "names no numbers" in nothing["reason"]
    run(settings, small(day_check={"lines": [ROWS]}))
    early = checked(settings, "daily", DAY - timedelta(days=1))
    assert early["word"] == "not_checked" and str(DAY) in early["reason"]
    late = checked(settings, "daily", DAY + timedelta(days=1))
    assert late["word"] == "not_checked" and str(DAY) in late["reason"]


def test_a_wrong_column_or_a_sum_of_text_says_what_to_correct(ready):
    run(ready, small(day_check={"lines": [{**AMOUNT, "input_value": "SUM(nope)"}]}))
    result = checked(ready, "daily")
    assert result["word"] == "not_checked" and "nope" in result["reason"] and "amount" in result["reason"]
    run(ready, small(day_check={"lines": [{**AMOUNT, "input_value": "MAX(currency_code)"}]}))
    result = checked(ready, "daily")
    assert result["word"] == "not_checked" and "number" in result["reason"]


@pytest.mark.parametrize("over", [{"table_value": "SUM(nope)"}, {"by": {"input": "currency_code", "table": "nope"}}])
def test_a_wrong_column_of_the_table_is_never_same(ready, monkeypatch, over):
    """With a hidden column in the input, a name that the model does not have must not pass as a hidden one."""
    label(monkeypatch, "currency_code", "hide")
    run(ready, small(day_check={"lines": [ROWS, {**AMOUNT, **over}]}))
    result = checked(ready, "daily")
    assert result["word"] == "not_checked" and "has no column nope" in result["reason"]


@pytest.mark.parametrize("over", [{"input_value": "SUM(nope)"}, {"input_value": "SUM(amount) -- all"},
                                  {"input_where": "transaction_type = :nope"}])
def test_one_line_that_cannot_run_does_not_hide_the_others(ready, over):
    run(ready, wrong(ready, {**LINE, "name": "broken", **over}, LINE))
    result = checked(ready)
    assert result["word"] == "different" and "broken" in result["reason"]


def test_a_failed_run_is_named(ready):
    data = small(sql_text="SELECT txn.transaction_id, CAST(:extra AS INT) AS extra FROM txn",
                 params=[{"name": "extra", "type": "string", "default": "1"}], day_check={"lines": [ROWS]})
    run(ready, data)
    assert modelling.run_model(ready, D, "daily", params={"extra": "x"})["status"] == "failed"
    result = checked(ready, "daily")
    assert result["word"] == "same" and "last run failed" in result["reason"]


def test_a_sensitive_amount_is_not_shown(ready, monkeypatch):
    from prism.core import sensitive_data

    monkeypatch.setattr(sensitive_data.Scheme, "label_from_name", lambda self, name: "restricted" if name == "amount" else None)
    monkeypatch.setattr(sensitive_data.Scheme, "action", lambda self, label: "hide")
    run(ready, small(day_check={"lines": [ROWS, AMOUNT]}))
    result = checked(ready, "daily")
    assert [ln["line"] for ln in result["lines"]] == ["rows"] and "sensitive" in result["reason"]


# What an input is, and when a run can be compared ------------------------------------------------------------------------

def label(monkeypatch, name, action):
    from prism.core import sensitive_data

    monkeypatch.setattr(sensitive_data.Scheme, "label_from_name", lambda self, n: "restricted" if n == name else None)
    monkeypatch.setattr(sensitive_data.Scheme, "action", lambda self, label: action)


def test_rows_with_a_blank_flag_are_read_as_a_run_reads_them(ready):
    """A table that was SCD2 and is append-only now has rows with no flag. A run takes the latest row of each key."""
    spec = catalog.load_object(ready, D, TXN)
    own = {ready.scd2(n) for n in ("is_current", "effective_from", "effective_to")}
    with catalog.engine_session(ready, "local") as engine:
        rows = engine.load_arrow("datalake", spec.table_name).to_pylist()[:5]
        again = [{**{k: v for k, v in r.items() if k not in own}, ready.col("load_timestamp"): datetime.now(timezone.utc)}
                 for r in rows]
        engine.append_datalake(spec.model_copy(update={"datalake": spec.datalake.model_copy(update={"history": "append"})}), again)
    run(ready, small(day_check={"lines": [ROWS, AMOUNT]}))
    result = checked(ready, "daily")
    assert result["word"] == "same" and lines(result)["rows", None]["source"] == "40", result


def by_kind(**over):
    return small(inputs=[{"ref": TXN, "alias": "txn", "filter": "transaction_type = :kind"}],
                 params=[{"name": "kind", "type": "string", "default": "sale"}], day_check={"lines": [ROWS, AMOUNT]}, **over)


def test_a_merge_that_keeps_the_rows_of_earlier_runs_is_not_compared_with_one_run(ready):
    modelling.save_model(ready, D, by_kind(load={"pattern": "merge"}))
    for kind in ("sale", "refund"):
        assert modelling.run_model(ready, D, "daily", params={"kind": kind})["status"] == "passed"
    result = checked(ready, "daily")
    assert result["word"] == "not_checked" and "earlier runs" in result["reason"], result
    notes = [n for p in proposed(ready, by_kind(load={"pattern": "merge"}))[0].values() for n in p["notes"]]
    assert notes and all("earlier runs" in n for n in notes)
    run(ready, by_kind(load={"pattern": "merge", "delete_missing": True}))
    assert checked(ready, "daily")["word"] == "same"


def test_a_model_that_was_changed_after_its_run_is_not_different(ready):
    run(ready, small(day_check={"lines": [ROWS]}))
    changed = small(inputs=[{"ref": TXN, "alias": "txn", "filter": "transaction_type = 'sale'"}], day_check={"lines": [ROWS]})
    modelling.save_model(ready, D, changed)
    result = checked(ready, "daily")
    assert result["word"] == "not_checked" and "changed after the run" in result["reason"], result
    modelling.save_model(ready, D, small(day_check={"lines": [ROWS, AMOUNT]}))  # only the lines changed
    assert checked(ready, "daily")["word"] == "same"


def test_a_draft_does_not_stop_the_check_of_the_published_model(ready):
    run(ready, model(ready, "card_transaction"))
    sent = model(ready, "card_transaction", {**ROWS, "input": "txn"})
    modelling.save_model(ready, D, sent)
    modelling.publish_model(ready, D, "card_transaction")
    modelling.save_model(ready, D, {**sent, "build": {"mode": "sql", "sql": sent["build"]["sql"] + " WHERE txn.amount > 5"}})
    assert checked(ready, "card_transaction")["word"] == "same"


def test_a_run_that_wrote_nothing_is_not_the_last_run(ready, sample):  # noqa: F811
    modelling.save_model(ready, D, by_kind(load={"pattern": "full"}))
    assert modelling.run_model(ready, D, "daily")["status"] == "passed"
    assert modelling.run_model(ready, D, "daily", params={"kind": "other"})["status"] == "skipped"
    result = checked(ready, "daily")
    assert result["word"] == "same" and "wrote nothing" in result["reason"], result
    sql(sample, "UPDATE onetimetransaction SET amount = amount + 5 WHERE transaction_id = (SELECT MIN(transaction_id) FROM onetimetransaction)")
    load_inputs(ready)
    assert modelling.run_model(ready, D, "daily", params={"kind": "other"})["status"] == "skipped"
    assert checked(ready, "daily")["word"] == "behind"


def test_a_table_that_a_run_is_writing_waits(ready):
    run(ready, small(day_check={"lines": [ROWS]}))
    path = modelling._paths(ready, D, "daily")["runs"]
    record = json.loads(path.read_text())
    record["finished"] = record["started"]  # the table is then newer than the run that PRISM knows
    path.write_text(json.dumps(record) + "\n")
    result = checked(ready, "daily")
    assert result["word"] == "not_checked" and "still writing" in result["reason"]


def test_sample_rows_in_a_run_are_named(settings, sample):  # noqa: F811
    catalog.run_object(settings, catalog.load_object(settings, D, TXN), business_date=DAY)
    run(settings, model(settings, "card_transaction", ROWS))
    result = checked(settings, "card_transaction")
    assert result["word"] == "same" and CARD in result["reason"] and "sample rows" in result["reason"]


def test_a_division_is_the_same_with_a_small_difference(ready):
    data = small(sql_text="SELECT txn.transaction_id, txn.amount / 3 AS part FROM txn")
    found = proposed(ready, data)[0]["part"]
    assert found["line"]["tolerance"] == 0.01 and any("rounds" in n for n in found["notes"])
    run(ready, {**data, "day_check": {"lines": [found["line"]]}})
    assert checked(ready, "daily")["word"] == "same"
    near = [(Decimal("17000000000.0026"), True), (Decimal("17000000000.0000"), False)]
    assert day_check_models._same(*near, 0) and not day_check_models._same((near[0][0], False), near[1], 0)


def test_numbers_that_are_written_differently_are_one_group(ready):
    text = "SELECT txn.transaction_id, txn.amount, CAST(txn.transaction_id AS DECIMAL(20,2)) AS tid FROM txn"
    line = {**AMOUNT, "by": {"input": "transaction_id", "table": "tid"}}
    run(ready, small(sql_text=text, day_check={"lines": [line]}))
    result = checked(ready, "daily")
    assert result["word"] == "same" and len(result["lines"]) == 40 and "." not in result["lines"][0]["group"]


def test_a_total_of_only_blank_values_is_said(ready):
    text = "SELECT txn.transaction_id, CAST(NULL AS DECIMAL(18,2)) AS amount FROM txn"
    run(ready, small(sql_text=text, day_check={"lines": [{**AMOUNT, "input_value": "SUM(amount * 0)"}]}))
    assert "only blank values" in checked(ready, "daily")["reason"]


@pytest.mark.parametrize("over", [{"input_value": "MAX(amount)", "table_value": "MAX(amount)"},
                                  {"input_where": "transaction_id = 9000000001"}])
def test_one_masked_value_is_never_shown(ready, monkeypatch, over):
    label(monkeypatch, "amount", "mask")
    run(ready, small(day_check={"lines": [ROWS, {**AMOUNT, **over}]}))
    result = checked(ready, "daily")
    assert [ln["line"] for ln in result["lines"]] == ["rows"] and "sensitive" in result["reason"]


def test_a_label_reaches_a_model_over_a_model(ready, monkeypatch):
    """The column has another name in the first model, so only the lineage knows where it comes from."""
    label(monkeypatch, "currency_code", "hide")
    run(ready, small("coins", "SELECT txn.transaction_id, txn.currency_code AS coin, txn.amount FROM txn"))
    split = {**AMOUNT, "input": "c", "by": {"input": "coin", "table": "coin"}}
    text = "SELECT c.transaction_id, c.coin, CASE WHEN c.coin = 'X' THEN 0 ELSE c.amount END AS amount FROM c"
    top = small("tops", text, inputs=[{"ref": "coins", "alias": "c", "kind": "model"}], layer="master")
    found = proposed(ready, top)[0]["amount"]
    assert found["codes"] == [] and "EUR" not in json.dumps(found)
    run(ready, {**top, "day_check": {"lines": [split]}})
    result = checked(ready, "tops")
    assert "EUR" not in json.dumps(result) and "sensitive" in result["reason"]


PLAIN_TOPS = "SELECT c.transaction_id, c.coin, c.amount FROM c"


@pytest.mark.parametrize("value", ["SUM(amount) FILTER (WHERE transaction_id = {0})",
                                   "SUM(CASE WHEN transaction_id = {0} THEN amount END)", "SUM(amount * (transaction_id = {0})::INT)"])
def test_a_condition_inside_a_masked_total_is_refused(ready, monkeypatch, value):
    label(monkeypatch, "amount", "mask")
    text = value.format("9000000001")
    run(ready, small(day_check={"lines": [ROWS, {**AMOUNT, "input_value": text, "table_value": text}]}))
    result = checked(ready, "daily")
    assert [ln["line"] for ln in result["lines"]] == ["rows"] and "sensitive" in result["reason"]


def test_the_rows_that_stay_do_not_show_a_hidden_value(ready, monkeypatch):
    label(monkeypatch, "currency_code", "hide")
    line = {**ROWS, "input_where": "currency_code = 'EUR'", "by": {"input": "transaction_id", "table": "transaction_id"}}
    run(ready, small(day_check={"lines": [line]}))
    result = checked(ready, "daily")
    assert not result["lines"] and "sensitive" in result["reason"]


@pytest.mark.parametrize("middle, text", [
    (TXN, PLAIN_TOPS),  # a model with the name of an object
    ("coins2", "WITH RECURSIVE n AS (SELECT 1 AS i) " + PLAIN_TOPS + " CROSS JOIN n"),  # SQL that PRISM cannot follow
])
def test_a_label_is_not_lost_on_the_way(ready, monkeypatch, middle, text):
    label(monkeypatch, "currency_code", "hide")
    run(ready, small("coins", "SELECT txn.transaction_id, txn.currency_code AS coin, txn.amount FROM txn"))
    run(ready, small(middle, text, inputs=[{"ref": "coins", "alias": "c", "kind": "model"}], layer="master"))
    line = {**ROWS, "input": "c", "by": {"input": "coin", "table": "coin"}}
    run(ready, small("tops", PLAIN_TOPS, inputs=[{"ref": middle, "alias": "c", "kind": "model"}], layer="mart",
                     day_check={"lines": [line]}))
    result = checked(ready, "tops")
    assert "EUR" not in json.dumps(result) and "sensitive" in result["reason"]


KIND = [{"name": "kind", "type": "string", "default": "sale"}]
MERGE = {"load": {"pattern": "merge"}, "params": KIND, "day_check": {"lines": [{**ROWS, "input_where": "transaction_type = :kind"}]}}


@pytest.mark.parametrize("text", [
    "WITH p AS (SELECT CAST(:kind AS VARCHAR) AS k) SELECT txn.transaction_id, txn.amount FROM txn JOIN p ON txn.transaction_type = p.k",
    "WITH p AS (SELECT :kind AS k) SELECT txn.transaction_id, txn.amount FROM txn WHERE txn.transaction_type = (SELECT k FROM p)",
    "WITH RECURSIVE n AS (SELECT 1 AS i) SELECT txn.transaction_id, txn.amount FROM txn, n WHERE txn.transaction_type = :kind",
])
def test_a_parameter_that_reaches_a_condition_through_a_column(ready, text):
    modelling.save_model(ready, D, small(sql_text=text, **MERGE))
    for kind in ("sale", "refund"):
        assert modelling.run_model(ready, D, "daily", params={"kind": kind})["status"] == "passed"
    result = checked(ready, "daily")
    assert result["word"] == "not_checked" and "earlier runs" in result["reason"], result


@pytest.mark.parametrize("text", [
    "SELECT txn.transaction_id, txn.amount, :kind AS kind FROM txn",  # it only fills a column
    "WITH RECURSIVE n AS (SELECT 1 AS i) SELECT txn.transaction_id, txn.amount FROM txn, n",
])
def test_a_merge_with_no_parameter_in_a_condition_is_compared(ready, text):
    over = {} if "RECURSIVE" in text else {"params": KIND}
    run(ready, small(sql_text=text, load={"pattern": "merge"}, day_check={"lines": [ROWS]}, **over))
    assert checked(ready, "daily")["word"] == "same"


RANKED = """WITH r AS (SELECT c.transaction_id, c.currency_code, c.amount, ROW_NUMBER() OVER (PARTITION BY {0} ORDER BY c.amount) AS rn
            FROM c) SELECT transaction_id, currency_code, amount FROM r WHERE rn = {1}"""


@pytest.mark.parametrize("by, n, loses", [
    ("c.currency_code", 1, True), ("c.transaction_id, c.currency_code", 1, False),
    ("c.transaction_id, c.currency_code, c.amount", 1, False), ("c.transaction_id, c.currency_code", 2, True),
])
def test_the_latest_row_of_each_key_loses_nothing(ready, by, n, loses):
    key = ["transaction_id", "currency_code"]
    run(ready, small("coins", "SELECT txn.transaction_id, txn.currency_code, txn.amount FROM txn", key=key))
    top = small("tops", RANKED.format(by, n), key=key, layer="master", inputs=[{"ref": "coins", "alias": "c", "kind": "model"}])
    assert any("does not use all rows" in note for note in proposed(ready, top)[0]["amount"]["notes"]) == loses


def test_a_union_that_drops_repeated_rows_is_named(ready):
    half = "SELECT txn.transaction_id, txn.amount FROM txn"
    assert any("UNION" in n for n in proposed(ready, small(sql_text=f"{half} UNION {half}"))[0]["rows"]["notes"])


def test_a_new_description_needs_no_new_run(ready):
    def data(said):
        step = {"name": "one", "type": "sql", "sql": "SELECT txn.transaction_id, txn.amount FROM txn", "description": said}
        return {**small(day_check={"lines": [ROWS]}), "build": {"mode": "steps", "steps": [step], "output": "one"}}

    run(ready, data("first"))
    modelling.save_model(ready, D, data("better words"))
    assert checked(ready, "daily")["word"] == "same"


def test_lines_do_not_build_the_input_again(ready, monkeypatch):
    assert modelling.run_model(ready, D, "merchant_activity")["status"] == "passed"  # as seeded: no columns in its spec
    key = model(ready, "merchant_activity")["key"]
    picks = ", ".join(f"c.{k}" for k in key)
    line = {"input": "c", "input_value": "COUNT(*)", "table_value": "COUNT(*)", "by": {"input": key[0], "table": key[0]}}
    run(ready, small("tops", f"SELECT {picks} FROM c", key=key, layer="mart",
                     inputs=[{"ref": "merchant_activity", "alias": "c", "kind": "model"}],
                     day_check={"lines": [{**line, "name": f"rows{i}"} for i in range(5)]}))
    built, real = [], modelling._build
    monkeypatch.setattr(modelling, "_build", lambda *a, **k: built.append(1) or real(*a, **k))
    assert checked(ready, "tops")["word"] == "same" and len(built) <= 2


# The page, the export and the register -------------------------------------------------------------------------------

def test_models_come_after_objects_and_are_kept(ready):
    run(ready, wrong(ready, LINE))
    view = day_check.check(ready, D, DAY)
    order = [(t["layer"], t["name"]) for t in view["tables"]]
    assert order.index(("datalake", TXN)) < order.index(("base", "card_transaction")) < order.index(("master", "merchant_activity"))
    mine = next(t for t in view["tables"] if t["name"] == "merchant_activity")
    assert mine["word"] == "different" and mine["history"][-1]["word"] == "different" and mine["system"] is None
    assert day_check.has_difference(view, ["merchant_activity"]) and not day_check.has_difference(view, [TXN])
    word = next(t for t in register.register(ready, D)["tables"] if t["name"] == "merchant_activity")["day_check"]
    assert word == {"word": "different", "date": "2026-12-23"}


def test_a_draft_that_never_ran_is_not_on_the_page(settings):
    modelling.save_model(settings, D, small())
    names = [t["name"] for t in day_check.view(settings, D, DAY)["tables"]]
    assert "daily" not in names and "card_transaction" in names


def test_one_model_can_be_checked_with_its_layer(ready):
    run(ready, model(ready, "merchant_activity", LINE))
    view = day_check.check(ready, D, DAY, ["master.merchant_activity"])
    assert [t["name"] for t in view["tables"] if t["word"]] == ["merchant_activity"]


def test_the_results_go_with_a_deleted_model(ready):
    run(ready, small(day_check={"lines": [ROWS]}))
    day_check.check(ready, D, DAY, ["daily"])
    assert [r["name"] for r in RunControl(ready.warehouse).day_checks(D)] == ["daily"]
    modelling.delete_model(ready, D, "daily")
    assert RunControl(ready.warehouse).day_checks(D) == []


def test_the_check_changes_no_table(ready):
    run(ready, model(ready, "merchant_activity", LINE))

    def files():
        return {str(p): p.stat().st_mtime_ns for p in ready.warehouse.rglob("*") if p.suffix in (".parquet", ".avro") or "metadata" in p.parts}

    before = files()
    day_check.check(ready, D, DAY)
    assert before and files() == before


def test_export_and_cli(ready, monkeypatch, capsys):
    run(ready, wrong(ready, LINE))
    monkeypatch.setattr("prism.cli.load_settings", lambda *a, **k: ready)
    assert main(["day-check", D, "--date", "2026-12-23", "--table", "merchant_activity"]) == 1
    out = capsys.readouterr().out
    assert "Different" in out and "merchant_activity" in out and "127292.18" in out and "None" not in out
    row = next(r for r in json.loads(day_check.export(ready, D, "json", DAY))["lines"] if r["name"] == "merchant_activity")
    assert (row["layer"], row["line"], row["input"], row["source"]) == ("master", "signed_amount", TXN, "290911.84")
    text = day_check.export(ready, D, "csv", DAY)
    assert text.splitlines()[0].endswith(",input") and "SUM(" not in text


# The proposal --------------------------------------------------------------------------------------------------------

def proposed(settings, data):
    found = day_check_models.propose(settings, data)
    return {p["line"]["name"]: p for p in found["lines"]}, found


def test_the_proposal_says_that_a_value_is_not_in_the_data(ready):
    """A11: copying 'R' would hide the mistake."""
    found, _ = proposed(ready, wrong(ready))
    line = found["total_signed_amount"]
    assert line["codes"] == [{"column": "transaction_type", "value": "R", "found": ["refund", "sale"], "used": "refund"}]
    assert "'refund'" in line["line"]["input_value"] and "'R'" not in line["line"]["input_value"]
    assert line["line"]["table_value"] == "SUM(total_signed_amount)" and line["line"]["input"] == "txn"
    assert {"total_signed_amount", "eur_amount", "usd_amount", "gbp_amount"} == set(found)


def test_the_proposal_copies_a_value_that_is_there(ready):
    found, _ = proposed(ready, model(ready, "card_transaction"))
    assert found["rows"]["line"]["input_value"] == "COUNT(*)" and found["rows"]["line"]["input"] == "txn"
    assert found["signed_amount"]["line"]["input_value"] == SIGNED and found["signed_amount"]["codes"] == []


@pytest.mark.parametrize("name", ["card_transaction", "merchant_activity", "settlement_entry"])
def test_every_proposed_line_runs_and_is_the_same_on_the_seeded_models(ready, name):
    data = model(ready, name)
    if name == "settlement_entry":  # its first input has no landed file in this test
        data["inputs"] = [{"ref": TXN, "alias": "sd"}, {"ref": TXN, "alias": "txn"}]
        data = small("copy", "SELECT txn.transaction_id, -txn.amount AS paid, COALESCE(txn.amount, 0) * 2 AS twice FROM txn")
    lines_ = [p["line"] for p in proposed(ready, data)[0].values()]
    assert lines_
    run(ready, {**data, "day_check": {"lines": lines_}})
    result = checked(ready, data["model"])
    assert result["word"] == "same" and len(result["lines"]) == len(lines_), result


FLAG = """WITH s AS (SELECT transaction_id, amount, currency_code AS c, transaction_type = 'refund' OR currency_code = 'EUR' AS flag
          FROM txn) SELECT transaction_id, CASE WHEN {0} THEN amount ELSE 0 END AS part FROM s"""


@pytest.mark.parametrize("text", [FLAG.format("flag AND c = 'USD'"), FLAG.format("NOT flag")])
def test_a_condition_of_an_earlier_step_keeps_its_brackets(ready, text):
    data = small(sql_text=text)
    run(ready, {**data, "day_check": {"lines": [proposed(ready, data)[0]["part"]["line"]]}})
    assert checked(ready, "daily")["word"] == "same"


@pytest.mark.parametrize("value, proposes", [
    ("SUM(DISTINCT txn.amount)", False), ("CAST(SUM(txn.amount) AS DECIMAL(18,0))", False),
    ("CAST(SUM(txn.amount) AS DECIMAL(18,4))", True), ("SUM(txn.amount)", True), ("SUM(txn.amount) / 2", False),
])
def test_only_a_total_that_can_be_added_up_is_proposed(ready, value, proposes):
    data = small(sql_text=f"SELECT txn.currency_code, {value} AS total FROM txn GROUP BY 1", key=["currency_code"])
    found, whole = proposed(ready, data)
    assert ("total" in found) == proposes and len(whole["left_out"]) == (not proposes)


def test_one_input_read_twice_gives_no_formula(ready):
    text = """WITH j AS (SELECT a.transaction_id, a.amount AS now, b.amount AS old FROM txn a LEFT JOIN txn b
              ON b.transaction_id = a.transaction_id AND b.transaction_type = 'refund')
              SELECT transaction_id, now - COALESCE(old, 0) AS delta, now FROM j"""
    found, whole = proposed(ready, small(sql_text=text))
    assert "delta" not in found and "now" in found and [x["column"] for x in whole["left_out"]] == ["delta"]


def test_every_condition_is_named_and_none_is_given_to_one_amount(ready):
    text = """WITH r AS (SELECT currency_code, SUM(amount) t FROM txn WHERE transaction_type = 'refund' GROUP BY 1),
              s AS (SELECT currency_code, SUM(amount) t FROM txn WHERE transaction_type = 'sale' GROUP BY 1)
              SELECT s.currency_code, s.t AS sales, r.t AS refunds FROM s LEFT JOIN r ON r.currency_code = s.currency_code"""
    found, _ = proposed(ready, small(sql_text=text, key=["currency_code"]))
    for name in ("sales", "refunds"):
        note = " ".join(found[name]["notes"])
        assert "'refund'" in note and "'sale'" in note and "Check which" in note
    assert any("more than once" in n for n in found["refunds"]["notes"])
    assert not any("more than once" in n for n in found["sales"]["notes"])


@pytest.mark.parametrize("text, said", [
    ("SELECT DISTINCT txn.transaction_id, txn.amount FROM txn", "DISTINCT"),
    ("SELECT txn.transaction_id, txn.amount FROM txn LIMIT 5", "LIMIT 5"),
    ("SELECT txn.transaction_id, SUM(txn.amount) AS amount FROM txn GROUP BY ROLLUP (1)", "ROLLUP"),
])
def test_other_ways_to_change_the_rows_are_named(ready, text, said):
    assert any(said in n for n in proposed(ready, small(sql_text=text))[0]["amount"]["notes"])


def test_a_longer_value_in_the_sql_is_not_a_mistake_for_a_shorter_one(ready):
    text = "SELECT txn.transaction_id, CASE WHEN txn.transaction_type = 'refund_reversal' THEN 0 ELSE txn.amount END AS amount FROM txn"
    code = proposed(ready, small(sql_text=text))[0]["amount"]["codes"][0]
    assert code["value"] == "refund_reversal" and code["used"] is None


def test_no_guess_when_two_values_can_be_meant(ready):
    text = "SELECT txn.transaction_id, CASE WHEN txn.currency_code = 'X' THEN 0 ELSE txn.amount END AS amount FROM txn"
    code = proposed(ready, small(sql_text=text))[0]["amount"]
    assert code["codes"][0]["used"] is None and "'X'" in code["line"]["input_value"]
    assert code["codes"][0]["found"] == ["EUR", "GBP", "SEK", "USD"]


def test_what_cannot_be_proposed_is_named(ready):
    text = """SELECT txn.currency_code, AVG(txn.amount) AS average, SUM(txn.amount) AS total, SUM(txn.amount * pan.pan_id) AS mixed
              FROM txn JOIN pan ON pan.pan_id = txn.pan_id WHERE txn.status <> 'void' GROUP BY 1"""
    data = small(sql_text=text, key=["currency_code"], inputs=[{"ref": TXN, "alias": "txn"}, {"ref": CARD, "alias": "pan"}])
    found, whole = proposed(ready, data)
    assert set(found) == {"total"}
    assert {x["column"] for x in whole["left_out"]} == {"average", "mixed"}
    assert any("txn.status <> 'void'" in n for n in found["total"]["notes"])
    assert any("join" in n.lower() for n in found["total"]["notes"])


def test_a_proposal_works_before_the_first_load(settings):
    found, _ = proposed(settings, wrong(settings))
    assert found["total_signed_amount"]["codes"] == [] and "'R'" in found["total_signed_amount"]["line"]["input_value"]
    assert any("no load yet" in n for n in found["total_signed_amount"]["notes"])


def test_the_values_of_a_sensitive_column_are_not_listed(ready, monkeypatch):
    from prism.core import sensitive_data

    monkeypatch.setattr(sensitive_data.Scheme, "label_from_name",
                        lambda self, name: "restricted" if name == "transaction_type" else None)
    monkeypatch.setattr(sensitive_data.Scheme, "action", lambda self, label: "mask")
    line = proposed(ready, wrong(ready))[0]["total_signed_amount"]
    assert line["codes"] == [] and "refund" not in json.dumps(line)
    assert any("sensitive" in n for n in line["notes"])


def test_the_proposal_over_the_api(ready):
    client = TestClient(create_app(ready))
    path = f"/api/domains/{D}/models/day-check-lines"
    done = client.post(path, json={"spec": wrong(ready)})
    assert done.status_code == 200, done.text
    assert any(p["codes"] for p in done.json()["lines"])
    assert client.post(path, json={"spec": {}}).status_code in (400, 409, 422)


# Spark ---------------------------------------------------------------------------------------------------------------

def test_both_engines_give_the_same_answer(spark_ok, ready):  # noqa: F811
    load_inputs(ready, engine="spark")
    found = []
    for engine in ("local", "spark"):
        run(ready, wrong(ready, LINE), engine)
        found.append(checked(ready))
        assert found[-1]["engine"] == engine
    assert found[0]["lines"] == found[1]["lines"] and found[0]["word"] == found[1]["word"] == "different"
    assert Decimal(found[1]["lines"][0]["difference"]) == Decimal("127292.18")
