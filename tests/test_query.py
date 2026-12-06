"""Query panel (D102): read-only SELECT over a domain's local tables, saved queries, and the assistant's tools."""

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import assistant, catalog, llm, modelling, query

D, O = "finance_accounting", "adyen_settlement_detail"
TABLE = "fin_adyen_settlement_detail"


@pytest.fixture
def loaded(settings):
    """The Adyen object run once locally: 40 rows in staging, datalake and its 1:1 base table."""
    spec = catalog.load_object(settings, D, O)
    catalog.run_object(settings, spec, sample="clean")
    return settings


def snapshots(settings):
    with catalog.engine_session(settings) as engine:
        return {layer: engine.catalog.load_table(f"{layer}.{TABLE}").current_snapshot().snapshot_id
                for layer in ("staging", "datalake")}


# Tables ------------------------------------------------------------------------------------------------------

def test_table_browser_lists_written_and_unwritten_tables(settings):
    before = {t["name"]: t for t in query.list_tables(settings, D)["tables"]}
    assert before[f"datalake.{TABLE}"]["exists"] is False and before[f"datalake.{TABLE}"]["columns"] == []
    assert f"base.{TABLE}" not in before  # an object's base table is listed only once written (D74)
    assert before["base.settlement_entry"]["kind"] == "model"

    spec = catalog.load_object(settings, D, O)
    catalog.run_object(settings, spec, sample="clean")
    found = query.list_tables(settings, D)
    after = {t["name"]: t for t in found["tables"]}
    dl = after[f"datalake.{TABLE}"]
    assert dl["exists"] and dl["rows"] == 40 and dl["ref"] == O and dl["kind"] == "object"
    assert {"psp_reference", "batch_id", "latest_row_indicator"} <= {c["name"] for c in dl["columns"]}
    assert dl["snapshot_id"] and dl["updated"]
    assert found["engine"] == "local" and found["max_limit"] == query.MAX_LIMIT


def test_unknown_domain_is_not_found(settings):
    with pytest.raises(catalog.NotFound):
        query.list_tables(settings, "nope")


# Running -----------------------------------------------------------------------------------------------------

def test_starter_query_from_an_object_and_a_run(loaded):
    start = query.starter(loaded, D, object=O)
    assert start["table"] == f"datalake.{TABLE}" and "latest_row_indicator = 'Y'" in start["sql"]
    assert start["scope"] == {"kind": "object", "ref": O}
    result = query.run_query(loaded, D, start["sql"], limit=5)  # ends in a line comment: still wraps
    assert result["row_count"] == 5 and result["truncated"] and result["total"] == 40
    assert result["tables"][0]["name"] == f"datalake.{TABLE}" and result["tables"][0]["snapshot_id"]
    batch = query.run_query(loaded, D, f"SELECT DISTINCT batch_id FROM datalake.{TABLE}")["rows"][0]["batch_id"]
    by_run = query.starter(loaded, D, object=O, batch_id=batch, layer="staging")
    assert by_run["sql"].startswith(f"SELECT *\nFROM staging.{TABLE}\nWHERE batch_id = '{batch}'")
    assert query.run_query(loaded, D, by_run["sql"])["total"] == 40


def test_starter_for_a_model_and_the_domain(settings):
    start = query.starter(settings, D, model="settlement_entry")
    assert start["sql"].startswith("SELECT *\nFROM base.settlement_entry") and start["scope"]["kind"] == "model"
    assert query.starter(settings, D) == {"sql": "", "table": None, "scope": {"kind": "domain", "ref": D}}


def test_values_types_names_and_aliases(loaded):
    out = query.run_query(loaded, D, f"""
        WITH s AS (SELECT psp_reference, gross_credit FROM staging.{TABLE})
        SELECT d.psp_reference, s.gross_credit, d.creation_ts
        FROM datalake.{O} d JOIN s USING (psp_reference)
        ORDER BY d.psp_reference LIMIT 3;  -- the object's name works in place of its table name
    """)
    assert [c["name"] for c in out["columns"]] == ["psp_reference", "gross_credit", "creation_ts"]
    assert out["columns"][1]["type"].startswith("decimal")
    row = out["rows"][0]
    assert row["gross_credit"] is None or isinstance(row["gross_credit"], str)  # amounts stay exact (text)
    assert row["creation_ts"].endswith("+00:00")  # UTC
    assert out["truncated"] is False and out["total"] == 3
    # a bare name works when one layer has it, and says which layers when several do
    with pytest.raises(query.QueryError, match=rf"more than one layer .* such as datalake.{TABLE}"):
        query.run_query(loaded, D, f"SELECT count(*) FROM {O}")


@pytest.mark.parametrize("sql, message", [
    (f"SELECT * FROM datalake.nope", "no table datalake.nope in this domain"),
    ("SELECT * FROM base.settlement_entry", "has no data yet"),
    ("SELECT * FROM datalake.no_such_column_table x WHERE", "does not parse"),
    ("", "write a SELECT"),
])
def test_unknown_tables_and_bad_sql(loaded, sql, message):
    with pytest.raises(query.QueryError, match=message):
        query.run_query(loaded, D, sql)


@pytest.mark.parametrize("sql, word", [
    (f"DELETE FROM datalake.{TABLE}", "DELETE"),
    (f"UPDATE datalake.{TABLE} SET op_type = 'D'", "UPDATE"),
    (f"INSERT INTO datalake.{TABLE} SELECT * FROM datalake.{TABLE}", "INSERT"),
    (f"DROP TABLE datalake.{TABLE}", "DROP"),
    ("CREATE TABLE t AS SELECT 1", "CREATE"),
    ("COPY (SELECT 1) TO 'out.csv'", "COPY"),
    ("ATTACH 'other.db' AS other", "ATTACH"),
    ("PRAGMA version", "PRAGMA"),
    ("SET enable_external_access = true", "SET"),
    ("EXPLAIN SELECT 1", "EXPLAIN"),
    ("CALL pragma_version()", "CALL"),
])
def test_writes_and_other_statements_are_refused_before_running(loaded, sql, word):
    before = snapshots(loaded)
    with pytest.raises(query.QueryError, match=f"read-only: only SELECT queries run here \\({word}"):
        query.run_query(loaded, D, sql)
    assert snapshots(loaded) == before


def test_one_statement_at_a_time_and_no_files(loaded, tmp_path):
    with pytest.raises(query.QueryError, match="one statement at a time"):
        query.run_query(loaded, D, f"SELECT 1; DELETE FROM datalake.{TABLE}")
    secret = tmp_path / "secret.csv"
    secret.write_text("a\n1\n")
    with pytest.raises(query.QueryError, match="disabled by configuration"):
        query.run_query(loaded, D, f"SELECT * FROM read_csv('{secret.as_posix()}')")


def test_a_long_query_is_stopped(loaded, monkeypatch):
    monkeypatch.setattr(query, "TIMEOUT_S", 0.2)
    with pytest.raises(query.QueryError, match="stopped after"):
        query.run_query(loaded, D, "SELECT count(*) FROM range(100000000) a, range(100000000) b")


def test_limit_is_capped(loaded):
    out = query.run_query(loaded, D, f"SELECT * FROM datalake.{TABLE}", limit=10**9)
    assert out["limit"] == query.MAX_LIMIT and out["row_count"] == 40


def test_model_tables_can_be_queried(settings):
    modelling.save_model(settings, D, {
        "domain": D, "model": "m1", "layer": "base",
        "inputs": [{"ref": "onetimetransaction", "alias": "txn"}],
        "build": {"mode": "sql", "sql": "SELECT transaction_id, currency_code FROM txn"},
        "key": ["transaction_id", "currency_code"]})
    assert modelling.run_model(settings, D, "m1")["status"] == "passed"
    out = query.run_query(settings, D, "SELECT count(*) AS n, count(DISTINCT key_hash) AS keys FROM base.m1")
    assert out["rows"] == [{"n": 20, "keys": 20}]


# Requirement checks ------------------------------------------------------------------------------------------

def test_check_requirement_expectations(loaded):
    neg = f"SELECT * FROM datalake.{TABLE} WHERE gross_credit < 0"
    ok = query.check_requirement(loaded, D, neg, "no_rows", requirement="No negative credits")
    assert ok["status"] == "passed" and ok["rows"] == 0 and ok["requirement"] == "No negative credits"
    some = f"SELECT * FROM datalake.{TABLE} WHERE payment_method = 'visa'"
    bad = query.check_requirement(loaded, D, some, "no_rows")
    assert bad["status"] == "failed" and bad["rows"] > 0 and bad["sample"] and "break it" in bad["detail"]
    assert query.check_requirement(loaded, D, some, "some_rows")["status"] == "passed"
    total = f"SELECT * FROM datalake.{TABLE}"
    assert query.check_requirement(loaded, D, total, "row_count", count=40)["status"] == "passed"
    assert query.check_requirement(loaded, D, total, "row_count", count=39)["detail"] == "40 rows, expected 39"
    with pytest.raises(query.QueryError, match="needs the expected count"):
        query.check_requirement(loaded, D, total, "row_count")
    with pytest.raises(query.QueryError, match="expect must be"):
        query.check_requirement(loaded, D, total, "maybe")


# Saved queries -----------------------------------------------------------------------------------------------

def test_saved_queries_per_object_model_and_domain(settings):
    a = query.save_query(settings, D, name="Visa rows", sql="SELECT 1;", kind="object", ref=O, user="dev")
    assert a["sql"] == "SELECT 1" and a["scope"] == {"kind": "object", "ref": O} and a["created_by"] == "dev"
    b = query.save_query(settings, D, name="Entries", sql="SELECT 2", kind="model", ref="settlement_entry")
    c = query.save_query(settings, D, name="  Domain   wide ", sql="SELECT 3")
    assert c["name"] == "Domain wide" and c["scope"] == {"kind": "domain", "ref": D}
    assert [q["id"] for q in query.list_saved(settings, D, "object", O)] == [a["id"]]
    assert [q["id"] for q in query.list_saved(settings, D, "model")] == [b["id"]]
    assert len(query.list_saved(settings, D)) == 3

    updated = query.save_query(settings, D, name="Visa only", sql="SELECT 4", kind="object", ref=O,
                               query_id=a["id"])
    assert updated["name"] == "Visa only" and updated["created"] == a["created"]
    assert query.rename_scope(settings, D, "object", O, "renamed") == 1
    assert query.list_saved(settings, D, "object", "renamed")[0]["id"] == a["id"]
    assert query.delete_saved(settings, D, b["id"]) == {"deleted": b["id"]}
    with pytest.raises(catalog.NotFound):
        query.delete_saved(settings, D, b["id"])


@pytest.mark.parametrize("kwargs, error", [
    ({"name": "x", "sql": "DELETE FROM datalake.t"}, query.QueryError),
    ({"name": " ", "sql": "SELECT 1"}, query.QueryError),
    ({"name": "x", "sql": "SELECT 1", "kind": "object", "ref": "nope"}, catalog.NotFound),
    ({"name": "x", "sql": "SELECT 1", "kind": "model"}, query.QueryError),
    ({"name": "x", "sql": "SELECT 1", "kind": "run_group", "ref": "g"}, query.QueryError),
])
def test_saved_query_rules(settings, kwargs, error):
    with pytest.raises(error):
        query.save_query(settings, D, **kwargs)


# API ---------------------------------------------------------------------------------------------------------

def test_api_routes(loaded):
    client = TestClient(create_app(loaded))
    tables = client.get(f"/api/domains/{D}/query/tables").json()
    assert any(t["name"] == f"datalake.{TABLE}" and t["exists"] for t in tables["tables"])
    start = client.get(f"/api/domains/{D}/query/starter", params={"object": O}).json()
    res = client.post(f"/api/domains/{D}/query", json={"sql": start["sql"], "limit": 10}).json()
    assert res["row_count"] == 10 and res["total"] == 40
    refused = client.post(f"/api/domains/{D}/query", json={"sql": f"DELETE FROM datalake.{TABLE}"})
    assert refused.status_code == 422 and "read-only" in refused.json()["detail"]
    assert client.post(f"/api/domains/{D}/query", json={"sql": "SELECT 1", "limit": 0}).status_code == 422
    assert client.get("/api/domains/nope/query/tables").status_code == 404

    saved = client.post(f"/api/domains/{D}/saved-queries",
                        json={"name": "All rows", "sql": "SELECT 1", "kind": "object", "ref": O}).json()
    assert client.get(f"/api/domains/{D}/saved-queries", params={"kind": "object", "ref": O}).json()[0]["id"] == saved["id"]
    put = client.put(f"/api/domains/{D}/saved-queries/{saved['id']}",
                     json={"name": "Renamed", "sql": "SELECT 2", "kind": "object", "ref": O})
    assert put.json()["name"] == "Renamed"
    assert client.delete(f"/api/domains/{D}/saved-queries/{saved['id']}").status_code == 200
    assert client.delete(f"/api/domains/{D}/saved-queries/{saved['id']}").status_code == 404


# Assistant tools ---------------------------------------------------------------------------------------------

def _tool(name, id_="t1", **args):
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=args)


def _response(*blocks):
    stop = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop)


def test_assistant_queries_and_checks_a_requirement(loaded, monkeypatch):
    replies, calls = [], []

    def converse(_llm, system, messages, tools, max_tokens=16000):
        calls.append({"system": system, "messages": [dict(m) for m in messages]})
        return replies.pop(0)

    monkeypatch.setattr(llm, "status", lambda s: {**s.public(), "available": True, "reason": None})
    monkeypatch.setattr(llm, "converse", converse)
    neg = f"SELECT * FROM datalake.{TABLE} WHERE gross_credit < 0"
    replies += [
        _response(_tool("list_query_tables", "a", domain=D),
                  _tool("query_data", "b", domain=D, sql=f"SELECT count(*) AS n FROM datalake.{TABLE}"),
                  _tool("query_data", "c", domain=D, sql=f"DELETE FROM datalake.{TABLE}"),
                  _tool("check_requirement", "d", domain=D, requirement="No negative credits", sql=neg,
                        expect="no_rows")),
        _response(SimpleNamespace(type="text", text="The requirement holds: no negative credits.")),
    ]
    out = assistant.chat(loaded, [{"role": "user", "content": "Are credits ever negative?"}],
                         {"page": "query", "domain": D, "sql": "SELECT 1"})
    assert [s["ok"] for s in out["steps"]] == [True, True, False, True]
    results = {r["tool_use_id"]: r for r in calls[1]["messages"][-1]["content"]}
    assert f"datalake.{TABLE}" in results["a"]["content"] and '"n": 40' in results["b"]["content"]
    assert results["c"]["is_error"] and "read-only" in results["c"]["content"]
    assert '"status": "passed"' in results["d"]["content"]
    check = out["checks"][0]
    assert check["status"] == "passed" and check["requirement"] == "No negative credits"
    assert check["href"].startswith(f"#/query/{D}?sql=")
    assert any(link["label"] == "Open in query" for link in out["links"])
    assert "SQL in the query panel's editor" in calls[0]["system"][1]["text"]


def test_assistant_query_links():
    assert assistant.page_href("query", domain=D) == f"#/query/{D}"
    assert assistant.page_href("query", domain=D, object=O) == f"#/query/{D}?object={O}"
    assert "sql=SELECT+1" in assistant.page_href("query", domain=D, sql="SELECT 1")
    assert assistant.suggestions_for({"page": "query"})[0] == "Which tables can I query?"
