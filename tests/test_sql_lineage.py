"""Which input columns each output column of a query comes from, and which ones decide its rows (D193)."""

import pytest

from prism.core.sql_lineage import CannotFollow, not_known, table, trace

INPUTS = {"t": table("t", ["id", "amount", "kind", "ts", "card"]), "p": table("p", ["card", "token", "country"])}


def values(sql, **more):
    return {c: {f"{a}.{x}": k for (a, x), k in t.sources.items()}
            for c, t in trace(sql, {**INPUTS, **more}).columns.items()}


def rows(sql):
    return {(f"{a}.{c}", kind) for ((a, c), kind) in trace(sql, INPUTS).rows}


@pytest.mark.parametrize("sql, want", [
    ("SELECT t.id FROM t", {"id": {"t.id": "copy"}}),
    ("SELECT id AS n, CAST(ts AS DATE) AS d FROM t", {"n": {"t.id": "copy"}, "d": {"t.ts": "cast"}}),
    ("SELECT CASE WHEN kind = 'refund' THEN -amount ELSE amount END AS signed FROM t",
     {"signed": {"t.kind": "transform", "t.amount": "transform"}}),
    ("SELECT SUM(amount) AS total, COUNT(*) AS n, 'x' AS fixed FROM t",
     {"total": {"t.amount": "aggregate"}, "n": {}, "fixed": {}}),
    ("SELECT id FROM t UNION ALL SELECT card FROM p", {"id": {"t.id": "copy", "p.card": "copy"}}),
    ("SELECT id FROM t EXCEPT SELECT card FROM p", {"id": {"t.id": "copy"}}),
    ("SELECT id, (SELECT MAX(country) FROM p WHERE p.card = t.card) AS c FROM t",
     {"id": {"t.id": "copy"}, "c": {"p.country": "aggregate", "p.card": "transform", "t.card": "transform"}}),
    ("SELECT u.v FROM t, UNNEST(string_split(kind, ',')) AS u(v)", {"v": {"t.kind": "transform"}}),
    ("SELECT x.m FROM t, LATERAL (SELECT MAX(token) AS m FROM p WHERE p.card = t.card) x", {"m": {"p.token": "aggregate"}}),
])
def test_values(sql, want):
    assert values(sql) == want


def test_a_chain_is_as_strong_as_its_strongest_part():
    """An average of a sum is still an aggregate, and every worked-out part keeps its SQL, first to last."""
    got = trace("WITH a AS (SELECT kind, SUM(amount) AS total FROM t GROUP BY 1) SELECT kind, total AS sum_now, "
                "CAST(total AS INT) AS whole FROM a", INPUTS).columns
    assert dict(got["sum_now"].sources) == {("t", "amount"): "aggregate"}
    assert got["sum_now"].made_by == (("a", "SUM(t.amount)"),)
    assert got["whole"].made_by == (("a", "SUM(t.amount)"), ("", "CAST(a.total AS INT)"))


def test_star_and_using_are_written_out():
    got = values("SELECT * FROM t LEFT JOIN p USING (card)")
    assert got["id"] == {"t.id": "copy"} and got["token"] == {"p.token": "copy"}
    assert set(got["card"]) <= {"t.card", "p.card"} and got["card"]


@pytest.mark.parametrize("sql, want", [
    ("SELECT t.id FROM t JOIN p ON p.card = t.card WHERE p.country = 'IN'",
     {("p.card", "join_key"), ("t.card", "join_key"), ("p.country", "filter")}),
    ("SELECT kind, SUM(amount) AS s FROM t GROUP BY ALL HAVING SUM(amount) > 5",
     {("t.kind", "group_by"), ("t.amount", "filter")}),
    ("SELECT id FROM t ORDER BY ts DESC LIMIT 5", {("t.ts", "order")}),
    ("SELECT id FROM t ORDER BY ts DESC", set()),
    ("SELECT id FROM t WHERE EXISTS (SELECT 1 FROM p WHERE p.card = t.card)",
     {("p.card", "filter"), ("t.card", "filter")}),
    ("SELECT id FROM t EXCEPT SELECT card FROM p", {("p.card", "filter")}),
    ("SELECT id FROM t QUALIFY ROW_NUMBER() OVER (PARTITION BY card ORDER BY ts) = 1",
     {("t.card", "order"), ("t.ts", "order")}),
    ("SELECT id FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY card ORDER BY ts) AS rn FROM t) WHERE rn = 1",
     {("t.card", "order"), ("t.ts", "order")}),
])
def test_rows(sql, want):
    assert rows(sql) == want


NAMED = "ROW_NUMBER() OVER (PARTITION BY t.card ORDER BY t.ts DESC)"


@pytest.mark.parametrize("sql", [
    "SELECT id FROM (SELECT *, ROW_NUMBER() OVER w AS rn FROM t WINDOW w AS (PARTITION BY card ORDER BY ts DESC)) WHERE rn = 1",
    "SELECT id FROM (SELECT *, ROW_NUMBER() OVER (w ORDER BY ts DESC) AS rn FROM t WINDOW w AS (PARTITION BY card)) WHERE rn = 1",
    "SELECT id FROM t WINDOW w AS (PARTITION BY card), v AS (w ORDER BY ts DESC) QUALIFY ROW_NUMBER() OVER v = 1",
])
def test_a_window_with_a_name_is_followed(sql):
    assert rows(sql) == {("t.card", "order"), ("t.ts", "order")}


def test_a_window_with_a_name_shows_its_full_text():
    got = trace("SELECT ROW_NUMBER() OVER w AS rn FROM t WINDOW w AS (PARTITION BY card ORDER BY ts DESC)", INPUTS)
    assert set(got.columns["rn"].sources) == {("t", "card"), ("t", "ts")} and got.columns["rn"].made_by == (("", NAMED),)


def test_a_name_used_twice_is_the_first_column_and_the_second_is_marked():
    """DuckDB keeps the first name and renames the second, so the second is never shown as the first."""
    more = {"a": table("a", ["k", "country"]), "b": table("b", ["k2", "country"])}
    got = values("WITH j AS (SELECT * FROM a JOIN b ON a.k = b.k2) SELECT country FROM j", **more)
    assert got == {"country": {"a.country": "copy"}}
    both = trace("SELECT a.country, b.country FROM a JOIN b ON a.k = b.k2", more).columns
    assert list(both) == ["country", "country_1"] and "country" in both["country_1"].unknown


def test_a_query_inside_a_value_belongs_to_the_value_and_not_to_the_rows():
    sql = "SELECT id, EXISTS (SELECT 1 FROM p WHERE p.card = t.card) AS has_card FROM t"
    assert values(sql)["has_card"] == {"p.card": "transform", "t.card": "transform"}
    assert rows(sql) == set()


def test_a_whole_row_uses_every_column():
    assert values("SELECT to_json(p) AS j FROM p") == {
        "j": {"p.card": "transform", "p.token": "transform", "p.country": "transform"}}


def test_keeping_the_latest_row_shows_the_rank_and_not_a_helper_column():
    rel = trace("SELECT id FROM (SELECT *, ROW_NUMBER() OVER (PARTITION BY card ORDER BY ts DESC) AS rn FROM t) x "
                "WHERE rn = 1", INPUTS)
    assert set(rel.rows.values()) == {"ROW_NUMBER() OVER (PARTITION BY t.card ORDER BY t.ts DESC)"}


def test_a_parameter_is_shown_as_it_was_written():
    got = trace("SELECT CAST(:business_date AS DATE) AS d FROM t", INPUTS).columns["d"]
    assert got.made_by == (("", "CAST(:business_date AS DATE)"),) and not got.sources


def test_a_traced_query_can_be_read_by_the_next_one():
    first = trace("SELECT id, amount * 2 AS twice FROM t WHERE kind = 'a'", INPUTS, "step_one")
    last = trace("SELECT SUM(twice) AS total FROM step_one", {"step_one": first}, "step_two")
    assert dict(last.columns["total"].sources) == {("t", "amount"): "aggregate"}
    assert [step for step, _ in last.columns["total"].made_by] == ["step_one", "step_two"]
    assert (("t", "kind"), "filter") in last.rows


def test_what_is_not_known_is_marked_and_not_guessed():
    got = trace("SELECT t.id, zz.x FROM t, zz", {**INPUTS, "zz": not_known("PRISM does not know zz")}).columns
    assert got["x"].unknown == "PRISM does not know zz" and not got["x"].sources
    assert got["id"].unknown is None
    assert "nope" in trace("SELECT nope FROM t, p", INPUTS).columns["nope"].unknown
    assert trace("SELECT t.nope FROM t", INPUTS).columns["nope"].unknown == "t has no column nope"


@pytest.mark.parametrize("sql", [
    "SELECT * FROM somewhere_else", "SELEC id FROM t", "DELETE FROM t",
    "WITH RECURSIVE r AS (SELECT id FROM t UNION ALL SELECT id + 1 FROM r) SELECT id FROM r",
    "SELECT id FROM t UNION ALL SELECT card, token FROM p", "SELECT COLUMNS('c.*') FROM p",
    "SELECT ROW_NUMBER() OVER nowhere AS rn FROM t",
])
def test_sql_that_cannot_be_followed_is_refused(sql):
    with pytest.raises(CannotFollow):
        trace(sql, INPUTS)
