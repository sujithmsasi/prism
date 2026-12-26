"""Small fixes of the Visual tab (D228): short names, the "no match" note, and a new short name in SQL and steps."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import modelling
from prism.core.model_spec import Build

D = "finance_accounting"
PAIR = {"left": "txn.pan_id", "right": "pan_id"}
ACTIVE = {"value": "TRUE", "right": "is_active"}


# A name of one word is its own short name ------------------------------------------------------------------

@pytest.mark.parametrize("ref, taken, alias", [
    ("onetimetransaction", set(), "onetimetransaction"),  # one word: never cut
    ("currency", set(), "currency"),
    ("currency", {"currency"}, "currency2"),
    ("order", set(), "order2"),                           # a word of SQL cannot be a short name
    ("gl_journal_line", set(), "gjl"),                    # more words: the first letters, as before
    ("2fa", set(), "t2fa"),
])
def test_the_short_name_of_an_input(ref, taken, alias):
    assert modelling.default_alias(ref, taken) == alias


# The "no match" note counts the rows that pass the filters ---------------------------------------------------

def mapping(filters, how="left", on=(PAIR, ACTIVE)):
    return {
        "domain": D, "model": "m1", "layer": "base",
        "inputs": [{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "paninfo", "alias": "pan"}],
        "build": {"mode": "mapping", "mapping": {
            "primary": "txn", "joins": [{"input": "pan", "how": how, "on": list(on)}], "filters": filters,
            "columns": [{"name": "transaction_id", "expr": "txn.transaction_id"}, {"name": "transaction_type", "expr": "txn.transaction_type"},
                        {"name": "pan_token", "expr": "pan.pan_token"}]}},
        "key": ["transaction_id"],
    }


def unmatched(result):
    return [w["message"] for w in result["warnings"] if w["kind"] == "unmatched"]


def test_the_no_match_note_counts_only_rows_that_pass_a_filter_on_the_primary_input(settings):
    plain = modelling.preview(settings, D, mapping([]))
    assert plain["ok"], plain
    assert unmatched(plain) == [f"{sum(r['pan_token'] is None for r in plain['rows'])} of {plain['row_count']} rows find no match in pan (kept with empty columns)."]
    kinds = {r["transaction_type"] for r in plain["rows"]}
    mixed = [k for k in sorted(kinds) if len({r["pan_token"] is None for r in plain["rows"] if r["transaction_type"] == k}) == 2]
    assert len(kinds) > 1 and mixed, "the sample must have a kind of transaction with and without a match for this test"
    some = [r for r in plain["rows"] if r["transaction_type"] == mixed[0]]
    off = [r for r in some if r["pan_token"] is None]
    result = modelling.preview(settings, D, mapping([f"txn.transaction_type = '{mixed[0]}'"]))
    assert result["ok"] and result["row_count"] == len(some), result
    assert unmatched(result) == [f"{len(off)} of {len(some)} rows find no match in pan (kept with empty columns)."]


def test_a_filter_that_takes_out_the_rows_without_a_match_leaves_no_note(settings):
    """A11. The filter reads the joined input, so a row with no match never reaches the output."""
    result = modelling.preview(settings, D, mapping(["pan.is_active = TRUE"]))
    assert result["ok"], result
    assert all(r["pan_token"] is not None for r in result["rows"])
    assert unmatched(result) == []


def test_a_filter_the_note_cannot_place_is_left_out_of_the_count(settings):
    plain = modelling.preview(settings, D, mapping([]))
    # no input name before the column, and a filter with its own query: the count stays the one of all rows
    for odd in ["transaction_type IS NOT NULL", "txn.transaction_id IN (SELECT transaction_id FROM txn)"]:
        result = modelling.preview(settings, D, mapping([odd]))
        assert result["ok"], result
        assert unmatched(result) == unmatched(plain)


# A new short name is carried into SQL and steps -------------------------------------------------------------------

SQL = """WITH paid AS (
  SELECT txn.transaction_id, txn.amount  -- txn.amount is the paid amount
  FROM txn
  WHERE txn.transaction_type = 'txn.sale' AND txn.created_at >= :business_date
)
SELECT paid.*, c.card_scheme, "txn".pan_id
FROM paid
JOIN txn ON txn.transaction_id = paid.transaction_id
LEFT JOIN pan AS c ON c.pan_id = txn.pan_id"""


def test_a_new_short_name_goes_into_the_sql_of_a_model():
    """A12. Only the name of the input changes: the comment, the text in quotes and the layout stay."""
    build, notes = modelling.rename_input(Build.model_validate({"mode": "sql", "sql": SQL}), "txn", "pay")
    assert notes == []
    assert build.sql == """WITH paid AS (
  SELECT pay.transaction_id, pay.amount  -- txn.amount is the paid amount
  FROM pay
  WHERE pay.transaction_type = 'txn.sale' AND pay.created_at >= :business_date
)
SELECT paid.*, c.card_scheme, pay.pan_id
FROM paid
JOIN pay ON pay.transaction_id = paid.transaction_id
LEFT JOIN pan AS c ON c.pan_id = pay.pan_id"""
    assert "-- txn.amount is the paid amount" in build.sql and "'txn.sale'" in build.sql
    assert build.sql.count("txn") == 2
    again, _ = modelling.rename_input(build, "pan", "card")  # an input read under another name in the SQL
    assert "LEFT JOIN card AS c ON c.pan_id = pay.pan_id" in again.sql


def test_a_name_the_sql_uses_for_something_else_is_left_alone():
    shadow = "WITH txn AS (SELECT * FROM pan) SELECT txn.pan_id FROM txn"
    build, notes = modelling.rename_input(Build.model_validate({"mode": "sql", "sql": shadow}), "txn", "pay")
    assert build.sql == shadow
    assert notes == ["The SQL gives the name txn to a part of its own, so it was not changed. Check the SQL."]
    taken = "WITH pay AS (SELECT * FROM pan) SELECT txn.pan_id FROM txn JOIN pay ON pay.pan_id = txn.pan_id"
    build, notes = modelling.rename_input(Build.model_validate({"mode": "sql", "sql": taken}), "txn", "pay")
    assert build.sql == taken
    assert notes == ["The SQL uses the name pay for a part of its own, so it was not changed. Choose another short name, or check the SQL."]
    broken = "SELECT FROM WHERE txn."
    build, notes = modelling.rename_input(Build.model_validate({"mode": "sql", "sql": broken}), "txn", "pay")
    assert build.sql == broken and notes == ["PRISM could not read the SQL, so it was not changed. Put the new short name in the SQL."]


STEPS = [
    {"name": "latest", "type": "latest_per_key", "from": "txn", "partition_by": ["txn.transaction_id"], "order_by": ["txn.created_at DESC"],
     "filter": "txn.amount > 0"},
    {"name": "joined", "type": "join", "primary": "latest", "description": "txn. with its card",
     "joins": [{"input": "pan", "how": "left", "on": [{"left": "latest.pan_id", "right": "pan_id"}]},
               {"input": "txn", "how": "left", "on": [{"left": "latest.transaction_id", "right": "txn.transaction_id"}],
                "within": {"column": "created_at", "from": "txn.created_at", "to": "latest.created_at"}}],
     "columns": [{"name": "transaction_id", "expr": "latest.transaction_id"}, {"name": "first_amount", "expr": "txn.amount"}]},
    {"name": "both", "type": "union", "inputs": ["txn", "latest"]},
    {"name": "result", "type": "sql", "sql": "SELECT j.* FROM joined AS j JOIN txn ON txn.transaction_id = j.transaction_id"},
]


def test_a_new_short_name_goes_into_the_steps_of_a_model():
    """A12. The steps that read the input by name, and every expression that names it."""
    build, notes = modelling.rename_input(Build.model_validate({"mode": "steps", "steps": STEPS, "output": "result"}), "txn", "pay")
    assert notes == []
    latest, joined, both, result = (s.model_dump(by_alias=True, exclude_none=True) for s in build.steps)
    assert (latest["from"], latest["partition_by"], latest["order_by"], latest["filter"]) == ("pay", ["pay.transaction_id"], ["pay.created_at DESC"], "pay.amount > 0")
    assert joined["primary"] == "latest" and joined["description"] == "txn. with its card"
    assert [j["input"] for j in joined["joins"]] == ["pan", "pay"]
    assert joined["joins"][1]["on"] == [{"left": "latest.transaction_id", "right": "pay.transaction_id"}]
    assert joined["joins"][1]["within"] == {"column": "created_at", "from": "pay.created_at", "to": "latest.created_at"}
    assert joined["columns"][1]["expr"] == "pay.amount"
    assert both["inputs"] == ["pay", "latest"]
    assert result["sql"] == "SELECT j.* FROM joined AS j JOIN pay ON pay.transaction_id = j.transaction_id"
    assert build.output == "result" and [s.name for s in build.steps] == ["latest", "joined", "both", "result"]


@pytest.mark.parametrize("name", ["date", "first", "index", "comment", "format", "row", "text"])
def test_a_short_name_that_is_also_a_word_of_sql_is_found_before_a_column(name):
    """A table can be named date or index. The tokenizer reads such a name as a word of SQL, not as a name."""
    build, notes = modelling.rename_input(Build.model_validate({"mode": "sql", "sql": f"SELECT {name}.id, {name.upper()}.x FROM {name}"}), name, "d2")
    assert (build.sql, notes) == ("SELECT d2.id, d2.x FROM d2", [])
    steps = [{"name": "one", "type": "latest_per_key", "from": name, "partition_by": [f"{name}.id"], "order_by": [f"{name}.id"]}]
    build, _ = modelling.rename_input(Build.model_validate({"mode": "steps", "steps": steps, "output": "one"}), name, "d2")
    assert build.steps[0].partition_by == ["d2.id"] and build.steps[0].source == "d2"


def test_a_new_short_name_goes_into_the_hints_of_a_join_step():
    steps = [{"name": "joined", "type": "join", "primary": "txn", "hints": {"broadcast": ["pan"], "repartition": {"by": ["pan_id"], "partitions": 4}},
              "joins": [{"input": "pan", "how": "left", "on": [{"left": "txn.pan_id", "right": "pan_id"}]}]}]
    build, notes = modelling.rename_input(Build.model_validate({"mode": "steps", "steps": steps, "output": "joined"}), "pan", "card")
    assert notes == []
    assert build.steps[0].hints.broadcast == ["card"] and build.steps[0].hints.repartition.by == ["pan_id"]
    assert build.steps[0].joins[0].input == "card"


def test_a_short_name_that_a_step_has_is_refused():
    """The two would be one name, and the next change of it would also change what reads the step."""
    before = Build.model_validate({"mode": "steps", "steps": STEPS, "output": "result"})
    build, notes = modelling.rename_input(before, "txn", "latest")
    assert build == before
    assert notes == ["A step of the model is named latest, so nothing was changed. Choose another short name."]


def test_the_build_of_the_page_keeps_its_shape_and_an_unfinished_step_does_not_stop_the_change():
    page = {"mode": "steps", "mapping": None, "sql": None, "output": "one", "steps": [
        {"name": "one", "type": "latest_per_key", "from": "txn", "partition_by": ["txn.transaction_id"], "order_by": []},  # no order yet
        {"name": "two", "type": "derive", "from": "one", "columns": [{"name": "", "expr": "txn.amount"}]}]}
    got = modelling.rename_input_from_client(page, "txn", "pay")
    assert got["changed"] is True and got["notes"] == []
    assert got["build"] == {**page, "steps": [
        {"name": "one", "type": "latest_per_key", "from": "pay", "partition_by": ["pay.transaction_id"], "order_by": []},
        {"name": "two", "type": "derive", "from": "one", "columns": [{"name": "", "expr": "pay.amount"}]}]}
    same = modelling.rename_input_from_client(page, "card", "c2")  # the model does not read card
    assert same == {"build": page, "notes": [], "changed": False}
    sql = {"mode": "sql", "sql": "SELECT 1 AS one", "mapping": None}
    assert modelling.rename_input_from_client(sql, "txn", "pay") == {"build": sql, "notes": [], "changed": False}


def test_a_mapping_and_an_unknown_name_stay_as_they_are():
    sql = Build.model_validate({"mode": "sql", "sql": "SELECT txn.pan_id FROM txn"})
    assert modelling.rename_input(sql, "card", "c2") == (sql, [])
    assert modelling.rename_input(sql, "txn", "txn") == (sql, [])


def test_the_page_asks_core_to_carry_a_new_short_name(settings):
    client = TestClient(create_app(settings))
    url = f"/api/domains/{D}/models/rename-input"
    got = client.post(url, json={"build": {"mode": "sql", "sql": "SELECT txn.pan_id FROM txn"}, "old": "txn", "new": "pay"})
    assert got.status_code == 200, got.text
    assert got.json() == {"build": {"mode": "sql", "sql": "SELECT pay.pan_id FROM pay"}, "notes": [], "changed": True}
    bad = client.post(url, json={"build": {"mode": "sql", "sql": "SELECT 1"}, "old": "txn", "new": "select"})
    assert bad.status_code == 409 and "short name" in bad.json()["detail"]
