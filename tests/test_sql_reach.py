"""Reading a model's SQL for the rows that one change touches (D192, prism/core/sql_reach.py).

PRISM proposes `touches` for each input, or says why it cannot. `changed_check.compare` then tries random changes and
builds the model both ways, so a wrong proposal fails here."""

from __future__ import annotations

import shutil
from dataclasses import replace

import pytest

from prism.core import changed_check, changed_rows, modelling
from prism.core.model_spec import ModelSpec
from tests.conftest import REPO

D = "finance_accounting"
TXN = {"ref": "onetimetransaction", "alias": "txn"}
PAN = {"ref": "paninfo", "alias": "pan"}
SD = {"ref": "adyen_settlement_detail", "alias": "sd"}
HISTORY = {**TXN, "read": "history"}
LAST = ("SELECT txn.*, COUNT(*) OVER (PARTITION BY txn.transaction_id) AS versions, ROW_NUMBER() OVER (PARTITION BY "
        "txn.transaction_id ORDER BY txn.updated_at DESC, txn.amount, txn.status, txn.pan_id, txn.merchant_account) AS rn FROM txn")

# name -> (inputs, key, SQL, the inputs PRISM has a proposal for)
SHAPES = {
    "a total of another input": ([TXN, SD], ["transaction_id"], """
        SELECT t.transaction_id, COALESCE(SUM(s.commission), 0) AS fees, COUNT(s.psp_reference) AS n
        FROM txn t LEFT JOIN sd s ON s.psp_reference = t.psp_reference GROUP BY t.transaction_id""", "txn sd"),
    "a total worked out first": ([TXN, SD], ["transaction_id"], """
        WITH f AS (SELECT psp_reference, SUM(commission) AS c FROM sd GROUP BY 1)
        SELECT t.transaction_id, t.status, f.c FROM txn t LEFT JOIN f ON f.psp_reference = t.psp_reference""", "txn sd"),
    "one input in two places": ([TXN], ["transaction_id"], """
        SELECT t.transaction_id, t.status, COUNT(r.transaction_id) AS others, SUM(r.amount) AS a
        FROM txn t LEFT JOIN txn r ON r.pan_id = t.transaction_id GROUP BY 1, 2""", "txn"),
    # The rows of `t` that a change in `r` reaches are in the same input, and a `touches` sees only its changed rows
    "one input in two places, joined on other columns": ([TXN], ["transaction_id"], """
        SELECT t.transaction_id, COUNT(r.transaction_id) AS n FROM txn t LEFT JOIN txn r ON r.pan_id = t.pan_id GROUP BY 1""",
                                                         ""),
    "the last version from the history": ([HISTORY, PAN], ["transaction_id"], f"""
        SELECT transaction_id, status, amount, versions, card_scheme FROM ({LAST}) x
        LEFT JOIN pan ON pan.pan_id = x.pan_id WHERE rn = 1""", "txn pan"),
    "a total over the history": ([HISTORY, PAN], ["merchant_account"], f"""
        SELECT merchant_account, SUM(amount) AS a, COUNT(card_scheme) AS c FROM ({LAST}) x
        LEFT JOIN pan ON pan.pan_id = x.pan_id WHERE rn = 1 GROUP BY 1""", "txn pan"),
    "a chain of joins": ([SD, TXN, PAN], ["merchant_account", "batch_number", "journal_type", "psp_reference", "modification_reference"], """
        SELECT sd.merchant_account, sd.batch_number, sd.journal_type, sd.psp_reference, sd.modification_reference,
               MAX(p.card_scheme) AS scheme, MAX(t.status) AS st
        FROM sd LEFT JOIN txn t ON t.psp_reference = sd.psp_reference LEFT JOIN pan p ON p.pan_id = t.pan_id GROUP BY ALL""",
                         "sd txn pan"),
    # A settlement row without a match falls in the blank key, so a transaction that comes or goes moves rows there
    "a key that turns blank without a match": ([SD, TXN], ["transaction_id"], """
        SELECT t.transaction_id, SUM(sd.commission) AS c FROM sd LEFT JOIN txn t ON t.psp_reference = sd.psp_reference
        GROUP BY 1""", "sd"),
    "two tables under each other": ([TXN, SD], ["kind", "psp_reference"], """
        SELECT 'txn' AS kind, psp_reference, SUM(amount) AS amt FROM txn GROUP BY 1, 2
        UNION ALL SELECT 'sd', psp_reference, SUM(commission) FROM sd GROUP BY 1, 2""", "txn sd"),
    "rows left out by a condition": ([TXN, PAN], ["transaction_id"], """
        SELECT txn.transaction_id, pan.card_scheme FROM txn JOIN pan ON pan.pan_id = txn.pan_id AND pan.is_active
        WHERE txn.status <> 'open'""", "txn pan"),
    "a key from two inputs": ([TXN, PAN], ["card_scheme", "currency_code"], """
        SELECT pan.card_scheme, txn.currency_code, COUNT(*) AS n, SUM(txn.amount) AS a
        FROM txn JOIN pan ON pan.pan_id = txn.pan_id GROUP BY 1, 2""", "txn pan"),
    # The old key needs the old row of both inputs, so only one of them can say which rows a change touches
    "one key column worked out from two inputs": ([TXN, PAN], ["k"], """
        SELECT pan.card_scheme || '-' || txn.currency_code AS k, SUM(txn.amount) AS a, COUNT(*) AS n
        FROM txn JOIN pan ON pan.pan_id = txn.pan_id GROUP BY 1""", "txn"),
    "one key column worked out from three inputs": ([TXN, PAN, SD], ["k"], """
        SELECT pan.card_scheme || sd.gross_currency || txn.currency_code AS k, COUNT(*) AS n
        FROM txn JOIN pan ON pan.pan_id = txn.pan_id JOIN sd ON sd.psp_reference = txn.psp_reference GROUP BY 1""", "txn"),
    "two key columns, each worked out from one input": ([TXN, PAN], ["scheme", "cur"], """
        SELECT UPPER(pan.card_scheme) AS scheme, UPPER(txn.currency_code) AS cur, COUNT(*) AS n
        FROM txn JOIN pan ON pan.pan_id = txn.pan_id GROUP BY 1, 2""", "txn pan"),
    "the history columns": ([HISTORY], ["transaction_id"], """
        SELECT transaction_id, COUNT(*) AS n, MAX(record_effective_date) AS since FROM txn GROUP BY 1""", "txn"),
    "a right join": ([TXN, PAN], ["pan_id"], """
        SELECT pan.pan_id, COUNT(txn.transaction_id) AS n FROM txn RIGHT JOIN pan ON pan.pan_id = txn.pan_id GROUP BY 1""",
                     "txn pan"),
    "a rank inside the key": ([TXN], ["merchant_account", "transaction_id"], """
        SELECT transaction_id, merchant_account, RANK() OVER (PARTITION BY merchant_account ORDER BY amount, transaction_id) AS r
        FROM txn""", "txn"),
    "the first row of each key": ([TXN, PAN], ["merchant_account"], """
        SELECT DISTINCT ON (txn.merchant_account) txn.merchant_account, txn.amount, pan.card_scheme
        FROM txn LEFT JOIN pan USING (pan_id) ORDER BY txn.merchant_account, txn.amount DESC, txn.transaction_id""", "txn pan"),
    "a condition on a total": ([TXN], ["m", "currency_code"], """
        SELECT merchant_account AS m, currency_code, SUM(amount) AS a FROM txn GROUP BY 1, 2 HAVING COUNT(*) > 1""", "txn"),
    "a key in another type": ([TXN, PAN], ["tid"], """
        SELECT CAST(txn.transaction_id AS VARCHAR) AS tid, pan.card_scheme FROM txn LEFT JOIN pan ON pan.pan_id = txn.pan_id""",
                              "txn pan"),
    "an input with a filter": ([{**TXN, "filter": "status <> 'open'"}, PAN], ["transaction_id"], """
        SELECT txn.transaction_id, pan.card_scheme FROM txn LEFT JOIN pan ON pan.pan_id = txn.pan_id""", "txn pan"),
}

# SQL that only a build of all rows gets right -> why
REFUSED = {
    "a rank over all rows": ([TXN], "SELECT transaction_id, RANK() OVER (ORDER BY amount) AS r FROM txn", "it has no PARTITION BY"),
    "a total joined back": ([TXN], """
        SELECT t.transaction_id, m.s FROM txn t JOIN (SELECT merchant_account, SUM(amount) AS s FROM txn GROUP BY 1) m
        ON m.merchant_account = t.merchant_account""", "GROUP BY has no key column"),
    "the clock": ([TXN], "SELECT transaction_id, CURRENT_DATE AS today FROM txn", "Use :business_date in its place"),
    "the clock inside another function": ([TXN], "SELECT transaction_id, age(created_at) AS old FROM txn",
                                          "Use :business_date in its place"),
    "a random value": ([TXN], "SELECT transaction_id, random() AS r FROM txn", "gives another value in each run"),
}


@pytest.fixture
def specs(settings, tmp_path):
    return replace(settings, specs=shutil.copytree(REPO / "specs", tmp_path / "specs"))


def model(settings, inputs, sql: str, key: list[str], delete: bool = True) -> tuple[ModelSpec, str | None]:
    """The model with PRISM's own proposals, as the model form fills them in."""
    data = {"domain": D, "model": "shape", "layer": "master", "inputs": inputs, "key": key,
            "load": {"pattern": "merge", "delete_missing": delete}, "build": {"mode": "sql", "sql": sql}}
    data, why = modelling.with_changed_rows(settings, D, data)
    return ModelSpec.model_validate(data), why


def same_both_ways(settings, spec: ModelSpec, rounds: int, seed: int = 7) -> None:
    found = changed_check.compare(settings, spec, rounds, seed)
    assert found["passed"], [i for i in found["inputs"] if i["status"] == "failed"] or found["error"]


# A10 ------------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("name", SHAPES)
def test_a_proposal_gives_the_same_rows_as_a_full_build(specs, name):
    inputs, key, sql, proposed = SHAPES[name]
    spec, why = model(specs, inputs, sql, key)
    assert why is None
    assert {i.alias for i in spec.inputs if i.touches} == set(proposed.split())
    same_both_ways(specs, spec, rounds=15)


@pytest.mark.parametrize("name", REFUSED)
def test_sql_that_needs_all_rows_is_refused_in_words(specs, name):
    inputs, sql, said = REFUSED[name]
    spec, why = model(specs, inputs, sql, ["transaction_id"])
    assert why and said in why
    assert spec.load.rebuild != "changed"


def test_sql_that_cannot_be_followed_gets_no_proposal(specs):
    spec, why = model(specs, [TXN], "SELECT (SELECT MAX(x.transaction_id) FROM txn x) AS transaction_id", ["transaction_id"])
    assert why or not any(i.touches for i in spec.inputs)


def test_the_age_between_two_times_is_not_the_clock(specs):
    assert model(specs, [TXN], "SELECT transaction_id, age(updated_at, created_at) AS took FROM txn", ["transaction_id"])[1] is None


def test_inputs_that_need_each_other_for_their_keys_are_refused(specs):
    """Written by a person. When both change in one run, neither query finds the key made from both old rows."""
    inputs, key, sql, _ = SHAPES["one key column worked out from two inputs"]
    spec, _ = model(specs, inputs, sql, key)
    both = "SELECT pan.card_scheme || '-' || txn.currency_code AS k FROM txn JOIN pan ON pan.pan_id = txn.pan_id"
    for i in spec.inputs:
        i.touches = both
    with pytest.raises(changed_rows.CannotRebuild, match="txn and pan each read the other"):
        modelling.changed_rows_plan(specs, spec)
    spec.inputs[0].touches = None  # a change there builds all rows
    modelling.changed_rows_plan(specs, spec)


def test_a_model_without_a_load_removes_rows_that_are_gone(specs):
    data = {"domain": D, "model": "shape", "layer": "master", "inputs": [TXN], "key": ["transaction_id"],
            "build": {"mode": "sql", "sql": "SELECT transaction_id, status FROM txn"}}
    assert modelling.with_changed_rows(specs, D, data)[0]["load"]["delete_missing"] is True
    kept = modelling.with_changed_rows(specs, D, {**data, "load": {"pattern": "merge", "delete_missing": False}})[0]
    assert kept["load"]["delete_missing"] is False


def test_an_input_is_filtered_only_where_the_key_is_always_equal(specs):
    """The card's rows are read in full: its key is another one. The transactions are filtered on their key."""
    options = modelling.changed_rows_options(specs, D, modelling.load_model(specs, D, "card_transaction")[0].model_dump())
    txn, pan = options["inputs"]
    assert options["possible"] and txn["touches"] == {"transaction_id": "transaction_id"} and txn["read_in_full"] is None
    assert "pan.pan_id" in pan["touches"] and "transaction_id" in pan["touches"]
    assert pan["read_in_full"] == "None of its columns is always equal to a key column"
    assert (txn["change_list"], pan["change_list"]) == (False, False)


# A11: 200 random changes for each model, both ways ------------------------------------------------------------------

@pytest.mark.parametrize("delete", [True, False])
@pytest.mark.parametrize("name", ["card_transaction", "settlement_entry", "merchant_activity"])
def test_the_seeded_models_after_200_changes(specs, name, delete):
    data = modelling.load_model(specs, D, name)[0].model_dump(mode="json")
    data["load"] = {"pattern": "merge", "delete_missing": delete}
    data, why = modelling.with_changed_rows(specs, D, data)
    assert why is None
    spec = ModelSpec.model_validate(data)
    ways = sum(i.touches is not None for i in spec.inputs)
    same_both_ways(specs, spec, rounds=100 // (ways + (ways > 1)) + 1, seed=1 + delete)  # each input, then all together


@pytest.mark.parametrize("name", ["the last version from the history", "one input in two places"])
def test_history_and_one_input_twice_after_200_changes(specs, name):
    inputs, key, sql, proposed = SHAPES[name]
    spec, _ = model(specs, inputs, sql, key, delete=False)
    ways = len(proposed.split())
    same_both_ways(specs, spec, rounds=200 // (ways + (ways > 1)) + 1)
