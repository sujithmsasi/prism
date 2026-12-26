"""The SQL of a model as parts for the Visual tab and its flow diagram, and one edit written back (D197)."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import modelling, sql_view
from prism.core.sql_view import ViewError, change, read

D = "finance_accounting"

EVENTS = """
WITH txn_c AS (
  SELECT txn.*, COALESCE(TRIM(txn.transaction_id), '') AS k_txn,
    ROW_NUMBER() OVER (PARTITION BY txn.transaction_id ORDER BY txn.currency_code) AS k_seq
  FROM txn
), keys AS (
  SELECT DISTINCT k_txn FROM (
    SELECT k_txn FROM txn_c
    UNION ALL
    SELECT pan_id FROM pan
  ) AS all_keys
)
SELECT k.k_txn AS transaction_id, CAST(t.currency_code AS VARCHAR) AS currency_code, UPPER(p.pan_token) AS pan_token
FROM keys AS k
LEFT JOIN txn_c AS t ON t.k_txn = k.k_txn AND t.k_seq = 1
JOIN pan AS p ON p.pan_id = t.pan_id
WHERE k.k_txn <> '' AND (t.currency_code = 'EUR' OR t.currency_code = 'INR')
"""


def blocks(sql, *inputs):
    return {b["id"]: b for b in read(sql, inputs or ("txn", "pan"))}


def test_with_queries_and_inner_queries_become_blocks_in_reading_order():
    found = read(EVENTS, ["txn", "pan"])
    assert [b["id"] for b in found] == ["txn_c", "keys/all_keys", "keys", "result"]
    by = {b["id"]: b for b in found}
    assert by["txn_c"]["reads"] == [{"id": "input:txn", "role": "from"}]
    assert by["keys/all_keys"]["reads"] == [{"id": "txn_c", "role": "stack"}, {"id": "input:pan", "role": "stack"}]
    assert by["keys/all_keys"]["stacked_by"] == ["UNION ALL"]
    assert by["keys"]["parts"][0]["rest"] == [{"what": "distinct", "text": ""}]
    assert by["result"]["reads"] == [{"id": "keys", "role": "from"}, {"id": "txn_c", "role": "join"},
                                     {"id": "input:pan", "role": "join"}]


def test_joins_filters_and_expressions_are_read():
    part = blocks(EVENTS)["result"]["parts"][0]
    assert [(j["alias"], j["how"], [c["text"] for c in j["on"]]) for j in part["joins"]] == [
        ("t", "left", ["t.k_txn = k.k_txn", "t.k_seq = 1"]), ("p", "inner", ["p.pan_id = t.pan_id"])]
    assert part["joins"][0]["on"][0]["left"] == "t.k_txn"
    assert [f["text"] for f in part["filters"]] == ["k.k_txn <> ''", "(t.currency_code = 'EUR' OR t.currency_code = 'INR')"]
    assert [(c["name"], c["expr"], c["kind"]) for c in part["columns"]] == [
        ("transaction_id", "k.k_txn", "copy"), ("currency_code", "CAST(t.currency_code AS VARCHAR)", "cast"),
        ("pan_token", "UPPER(p.pan_token)", "transform")]
    assert blocks(EVENTS)["txn_c"]["parts"][0]["columns"][0] == {"name": None, "expr": "txn.*", "kind": "all"}


def test_group_by_windows_and_other_clauses_are_listed():
    part = blocks("SELECT a, SUM(b) AS total, SUM(b) OVER () AS every FROM txn GROUP BY a HAVING SUM(b) > 0 "
                  "ORDER BY a LIMIT 5")["result"]["parts"][0]
    assert [c["kind"] for c in part["columns"]] == ["copy", "aggregate", "transform"]
    assert part["rest"] == [{"what": "group_by", "text": "a"}, {"what": "having", "text": "SUM(b) > 0"},
                            {"what": "order", "text": "a"}, {"what": "limit", "text": "5"}]


def test_a_query_inside_a_condition_is_a_line_in_the_flow():
    got = blocks("SELECT txn.a FROM txn WHERE EXISTS (SELECT 1 FROM pan WHERE pan.a = txn.a)")["result"]
    assert got["reads"] == [{"id": "input:txn", "role": "from"}, {"id": "input:pan", "role": "check"}]


def test_a_with_query_named_like_an_input_reads_the_input():
    got = blocks("WITH txn AS (SELECT a FROM txn) SELECT a FROM txn")
    assert got["txn"]["reads"][0]["id"] == "input:txn"
    assert got["result"]["reads"][0]["id"] == "txn"


def test_a_recursive_query_does_not_read_itself_in_the_flow():
    got = blocks("WITH RECURSIVE n AS (SELECT 1 AS a UNION ALL SELECT a + 1 FROM n WHERE a < 3) SELECT a FROM n")
    assert got["n"]["reads"] == []


@pytest.mark.parametrize("sql", ["", "SELEC a FROM", "DROP TABLE txn", "SELECT 1; SELECT 2", "SELECT FROM WHERE"])
def test_sql_that_cannot_be_read_says_so(sql):
    with pytest.raises(ViewError, match="cannot read this SQL"):
        read(sql, ["txn"])


# Edits -------------------------------------------------------------------------------------------

def edited(op, part="result@0", sql=EVENTS, **more):
    return change(sql, ["txn", "pan"], {"op": op, "part": part, **more})


# Written by hand: small letters, short casts, functions with two names, comments, and one odd line break.
HAND = """-- events, 1:n with cards; don't change
with c as (select nvl(txn.a, 0) as a,string_agg(txn.b, ',') b from txn group by 1)
select
  c.a::varchar as id, -- the key
  c.b,   -- why b
  count(*) over (partition by c.a) as n /* how
  many */
from c
  left outer join pan p on p.id = c.a -- one card
    and p.kind between 1 and 2
where c.a > 1 -- why one
  and c.b = :business_date -- why two
order by c.b
"""


def lines(op, sql=HAND, **more):
    """The lines an edit takes away and the lines it adds."""
    old, new = sql.splitlines(), edited(op, sql=sql, **more).splitlines()
    return [x for x in old if x not in new], [x for x in new if x not in old]


def test_the_text_a_person_wrote_is_shown():
    part = blocks(HAND)["result"]["parts"][0]
    assert [c["expr"] for c in part["columns"]] == ["c.a::varchar", "c.b", "count(*) over (partition by c.a)"]
    assert [c["text"] for c in part["joins"][0]["on"]] == ["p.id = c.a", "p.kind between 1 and 2"]
    assert [f["text"] for f in part["filters"]] == ["c.a > 1", "c.b = :business_date"]


@pytest.mark.parametrize("op, more, gone, new", [
    ("set_column", {"index": 0, "was": ["c.a::varchar"], "expr": "trim(c.a)"},
     ["  c.a::varchar as id, -- the key"], ["  trim(c.a) as id, -- the key"]),
    ("set_column", {"index": 0, "was": ["id"], "name": "event_id"},
     ["  c.a::varchar as id, -- the key"], ["  c.a::varchar as event_id, -- the key"]),
    ("set_column", {"index": 1, "was": ["c.b"], "expr": "upper(c.b)"}, ["  c.b,   -- why b"], ["  upper(c.b) AS b,   -- why b"]),
    ("set_column", {"index": 1, "was": ["b"], "name": "z"}, ["  c.b,   -- why b"], ["  c.b AS z,   -- why b"]),
    ("remove_column", {"index": 1, "was": ["b", "c.b"]}, ["  c.b,   -- why b"], []),
    ("set_condition", {"index": 0, "was": ["c.a > 1"], "text": "c.a > 5"}, ["where c.a > 1 -- why one"], ["where c.a > 5 -- why one"]),
    ("set_condition", {"index": 1, "was": ["c.b = :business_date"], "text": "c.b = 1 or c.b = 2"},
     ["  and c.b = :business_date -- why two"], ["  and (c.b = 1 or c.b = 2) -- why two"]),
    ("add_condition", {"text": "c.b <> 'x'"}, [], ["  and c.b <> 'x'"]),
    ("remove_condition", {"index": 1, "was": ["c.b = :business_date"]}, ["  and c.b = :business_date -- why two"], []),
    ("set_condition", {"join": 0, "index": 0, "side": "right", "was": ["c.a"], "text": "c.a + 1"},
     ["  left outer join pan p on p.id = c.a -- one card"], ["  left outer join pan p on p.id = c.a + 1 -- one card"]),
    ("remove_condition", {"join": 0, "index": 1, "was": ["p.kind between 1 and 2"]}, ["    and p.kind between 1 and 2"], []),
    ("set_join", {"index": 0, "was": ["p", "left"], "how": "inner"},
     ["  left outer join pan p on p.id = c.a -- one card"], ["  INNER JOIN pan p on p.id = c.a -- one card"]),
])
def test_an_edit_changes_only_its_own_line(op, more, gone, new):
    got = lines(op, **more)
    assert (got[0], [x.lower() for x in got[1]]) == (gone, [x.lower() for x in new])


def test_an_edit_on_one_line_stays_on_that_line():
    sql = "SELECT a, b AS c, sum(d) FROM txn"
    assert edited("add_column", sql=sql, name="n", expr="1") == "SELECT a, b AS c, sum(d), 1 AS n FROM txn"
    assert edited("remove_column", sql=sql, index=0, was=["a", "a"]) == "SELECT b AS c, sum(d) FROM txn"
    assert edited("remove_column", sql=sql, index=2, was=[None, "sum(d)"]) == "SELECT a, b AS c FROM txn"
    assert edited("add_condition", sql=sql, text="a = 1") == "SELECT a, b AS c, sum(d) FROM txn WHERE a = 1"
    where = sql + " WHERE a = 1 OR b = 2"
    assert edited("add_condition", sql=where, text="c = 3").endswith("WHERE (a = 1 OR b = 2) AND c = 3")
    assert edited("remove_condition", sql=where, index=0, was=["a = 1 OR b = 2"]).rstrip() == sql
    lead = "SELECT a\n     , b -- why\nFROM txn"
    assert edited("add_column", sql=lead, name="n", expr="1") == "SELECT a\n     , b -- why\n     , 1 AS n\nFROM txn"
    assert edited("remove_column", sql=lead, index=1, was=["b", "b"]) == "SELECT a\nFROM txn"


def test_a_comment_inside_a_changed_expression_is_kept():
    out = edited("set_column", sql="SELECT a -- it's 1:n\n + b AS x FROM txn", index=0, was=["a + b"], expr="a - b")
    assert out == "SELECT a - b /* it's 1:n */ AS x FROM txn"
    assert blocks(out)["result"]["parts"][0]["columns"][0]["expr"] == "a - b"


def test_each_edit_shows_when_the_sql_is_read_again():
    part = blocks(edited("add_column", name="source_system", expr="'aps'"))["result"]["parts"][0]
    assert part["columns"][-1] == {"name": "source_system", "expr": "'aps'", "kind": "transform"}
    inner = blocks(edited("add_condition", part="keys/all_keys@1", text="pan_id IS NOT NULL"))
    assert inner["keys/all_keys"]["parts"][1]["filters"] == [{"text": "pan_id IS NOT NULL"}]
    assert inner["keys/all_keys"]["parts"][0]["filters"] == []


@pytest.mark.parametrize("op, more, says", [
    ("set_column", {"index": 0, "was": ["k.k_txn"], "expr": "a, b"}, "cannot read this expression"),
    ("set_column", {"index": 0, "was": ["k.k_txn"], "expr": "a FROM pan"}, "cannot read this expression"),
    ("set_column", {"index": 0, "was": ["k.k_txn"], "expr": "a AS b"}, "one expression only"),
    ("set_column", {"index": 0, "was": ["k.k_txn"], "expr": "TRIM(a"}, "cannot read this expression"),
    ("set_column", {"index": 0, "was": ["k.k_txn"], "expr": "a -- c + b"}, "comments in the SQL tab"),
    ("set_column", {"index": 0, "was": ["k.k_txn"], "expr": " "}, "Write how"),
    ("set_column", {"index": 0, "was": ["transaction_id"], "name": "Bad Name"}, "small letters"),
    ("set_column", {"index": 0, "was": ["transaction_id"], "name": "pan_token"}, "already a column"),
    ("set_condition", {"index": 0, "was": ["k.k_txn <> ''"], "text": "a = 1 ORDER BY 2"}, "cannot read this condition"),
    ("add_condition", {"text": "a ="}, "cannot read this condition"),
    ("set_condition", {"join": 0, "index": 0, "side": "left", "was": ["t.k_txn"], "text": "a = b OR 1"}, "without touching other SQL"),
    ("remove_condition", {"join": 1, "index": 0, "was": ["p.pan_id = t.pan_id"]}, "at least one condition"),
    ("set_join", {"index": 9, "how": "left"}, "has changed"),
    ("nothing", {}, "has changed"),
])
def test_an_edit_that_does_not_fit_is_refused(op, more, says):
    with pytest.raises(ViewError, match=says):
        edited(op, **more)


@pytest.mark.parametrize("op, more", [
    ("remove_column", {"index": 0, "was": ["currency_code", "CAST(t.currency_code AS VARCHAR)"]}),
    ("set_column", {"index": 0, "was": ["k.k_seq"], "expr": "1"}),
    ("remove_condition", {"index": 0, "was": ["k.k_txn = ''"]}),
    ("set_join", {"index": 0, "was": ["p", "inner"], "how": "left"}),
    ("remove_column", {"index": 0}),
])
def test_an_edit_made_on_an_older_view_is_refused(op, more):
    with pytest.raises(ViewError, match="has changed since"):
        edited(op, **more)


@pytest.mark.parametrize("sql, part", [
    ("SELECT a, SUM(b) AS t FROM txn GROUP BY 1", "result@0"),
    ("SELECT a, b FROM txn GROUP BY ROLLUP(1, 2)", "result@0"),
    ("SELECT DISTINCT ON (1) a, b FROM txn", "result@0"),
    ("SELECT a, b FROM txn UNION ALL SELECT a, b FROM pan ORDER BY 2", "result@1"),
])
def test_a_column_that_others_count_by_place_is_not_removed(sql, part):
    with pytest.raises(ViewError, match="GROUP BY 1"):
        edited("remove_column", part=part, sql=sql, index=0, was=["a", "a"])


def test_a_column_without_a_name_asks_for_one():
    sql = "SELECT count(*) FROM txn"
    assert blocks(sql)["result"]["parts"][0]["columns"] == [{"name": None, "expr": "count(*)", "kind": "aggregate"}]
    with pytest.raises(ViewError, match="a name first"):
        edited("set_column", sql=sql, index=0, was=["count(*)"], expr="count(a)")
    assert edited("set_column", sql=sql, index=0, was=[None], name="n") == "SELECT count(*) AS n FROM txn"


@pytest.mark.parametrize("sql, says", [
    ("SELECT txn.a FROM txn LEFT JOIN pan JOIN fx ON pan.a = fx.a ON txn.a = pan.a", "JOIN fx"),
    ("SELECT a FROM txn TABLESAMPLE 5%", "5"),
    ("SELECT a FROM txn USING SAMPLE 5", "5"),
    ("SELECT a FROM txn PIVOT (SUM(x) FOR y IN (1, 2))", "PIVOT"),
    ("SELECT SUM(a) OVER w AS s FROM txn WINDOW w AS (ORDER BY a)", "ORDER BY a"),
])
def test_what_has_no_field_of_its_own_is_listed(sql, says):
    got = read(sql, ["txn", "pan", "fx"])[-1]
    assert any(r["what"] == "other" and says in r["text"] for r in got["parts"][0]["rest"])
    if "fx" in sql:
        assert [r["id"] for r in got["reads"]] == ["input:txn", "input:fx", "input:pan"]


def test_other_ways_to_write_sql_are_read_too():
    by = blocks("WITH t(x, y) AS (SELECT a, b FROM txn) SELECT x FROM t; -- done")
    assert by["t"]["rest"] == [{"what": "names", "text": "x, y"}]
    assert blocks("(SELECT a FROM txn) LIMIT 5")["result"]["rest"] == [{"what": "limit", "text": "5"}]
    got = read("SELECT txn.a FROM txn LEFT JOIN (pan JOIN fx ON pan.a = fx.a) ON txn.a = pan.a", ["txn", "pan", "fx"])[0]
    assert {r["id"] for r in got["reads"]} == {"input:txn", "input:pan", "input:fx"}


# The model ---------------------------------------------------------------------------------------

def model(**build):
    return {"domain": D, "model": "m1", "layer": "base", "key": ["transaction_id"], "build": build,
            "inputs": [{"ref": "onetimetransaction", "alias": "txn"}, {"ref": "paninfo", "alias": "pan"}]}


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


def test_every_kind_of_model_has_a_flow(settings):
    mapping = {"primary": "txn", "joins": [{"input": "pan", "how": "left", "on": [{"left": "txn.pan_id", "right": "pan_id"}]}],
               "filters": [], "columns": [{"name": "transaction_id", "expr": "txn.transaction_id"}]}
    got = modelling.sql_parts(settings, D, model(mode="mapping", mapping=mapping))
    assert [r["id"] for r in got["blocks"][0]["reads"]] == ["input:txn", "input:pan"] and got["build_error"] is None
    steps = [{"name": "one", "type": "derive", "from": "txn", "columns": [{"name": "x", "expr": "1"}]},
             {"name": "two", "type": "join", "primary": "one", "joins": [
                 {"input": "pan", "how": "left", "on": [{"left": "one.pan_id", "right": "pan_id"}]}]}]
    got = modelling.sql_parts(settings, D, model(mode="steps", steps=steps, output="two"))
    assert [b["id"] for b in got["blocks"]] == ["one", "result"]


def test_an_unfinished_model_does_not_fail(settings):
    empty = {"mode": "mapping", "mapping": {"primary": "", "joins": [], "filters": [], "columns": []}}
    assert modelling.sql_parts(settings, D, {"inputs": [], "key": [], "build": empty})["blocks"] == []
    got = modelling.sql_parts(settings, D, {**model(mode="sql", sql="SELECT txn.nope FROM txn"), "key": []})
    assert got["blocks"] and "nope" in got["build_error"]
    got = modelling.sql_parts(settings, D, model(mode="sql", sql="SELEC"))
    assert got["problem"] == sql_view.CANNOT_READ and got["sql"] == "SELEC"


def test_an_edit_through_the_api(client):
    body = model(mode="sql", sql="SELECT txn.transaction_id FROM txn")
    url = f"/api/domains/{D}/models/sql-parts"
    got = client.post(url, json={"spec": body, "edit": {"part": "result@0", "op": "add_column", "name": "one", "expr": "1"}})
    assert got.status_code == 200 and "1 AS one" in got.json()["sql"] and got.json()["build_error"] is None
    got = client.post(url, json={"spec": body, "edit": {"part": "result@0", "op": "add_column", "name": "one", "expr": "1 +"}})
    assert got.status_code == 409 and "cannot read" in got.json()["detail"]


def test_the_replaced_build_is_kept_with_the_draft(client):
    old = model(mode="sql", sql="SELECT txn.transaction_id, 'mine' AS note FROM txn")
    new = model(mode="sql", sql="SELECT txn.transaction_id FROM txn")
    url = f"/api/domains/{D}/models/m1"
    assert client.put(url, json={"spec": old}).json()["earlier"] is None
    assert "mine" in client.put(url, json={"spec": new, "earlier": old}).json()["earlier"]["build"]["sql"]
    assert "mine" in client.put(url, json={"spec": new}).json()["earlier"]["build"]["sql"]  # a later save keeps it
    assert "mine" in client.get(url).json()["earlier"]["build"]["sql"]
    assert client.put(url, json={"spec": new, "earlier": {"build": {}}}).status_code == 200  # half typed: not kept
    assert "mine" in client.get(url).json()["earlier"]["build"]["sql"]


def test_sql_replaced_before_it_had_a_key_is_kept_until_the_draft_is_discarded(client):
    url = f"/api/domains/{D}/models/m1"
    old = {**model(mode="sql", sql="SELECT 'mine' AS note FROM txn"), "key": []}
    new = model(mode="sql", sql="SELECT txn.transaction_id FROM txn")
    assert "mine" in client.put(url, json={"spec": new, "earlier": old}).json()["earlier"]["build"]["sql"]
    client.delete(f"{url}/draft")
    assert client.put(url, json={"spec": new}).json()["earlier"] is None


def test_an_edit_on_a_model_that_is_not_complete_is_refused_and_not_answered_with_empty_sql(settings):
    edit = {"part": "result@0", "op": "add_column", "name": "one", "expr": "1"}
    for wrong in ({"params": [{"name": "Not A Name"}]}, {"inputs": []}):
        with pytest.raises(modelling.ModelError):
            modelling.sql_parts(settings, D, {**model(mode="sql", sql="SELECT txn.a FROM txn"), **wrong}, edit)
