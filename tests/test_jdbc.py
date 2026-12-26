"""jdbc connector, sample database, table import and runnable jdbc objects (D49)."""

import sqlite3
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from data.synthetic import sample_db
from prism.api.app import create_app
from prism.connectors.jdbc import DbConnectionError, connect, safe_label, spec_type, split_url, to_text
from prism.core import catalog, jdbc_source, local_systems

DOMAIN = "finance_accounting"
SYSTEM = "aps"
REF = "PRISM_APS_URL"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    """The UI writes connection URLs into the process environment too; keep tests apart."""
    for name in (REF, "PRISM_ERP_DB_URL"):
        monkeypatch.setenv(name, "")


@pytest.fixture
def sample(settings):
    jdbc_source.use_sample(settings, DOMAIN, SYSTEM)
    return settings.root / jdbc_source.SAMPLE_DIR


# Driver and connector -------------------------------------------------------------------------------

def test_url_parsing_and_safe_label(tmp_path):
    driver, target = split_url("jdbc:sqlite:data/x.db")
    assert driver.name == "sqlite" and driver.path(target, tmp_path) == tmp_path / "data" / "x.db"
    driver, target = split_url("sqlite:///data/x.db")
    assert driver.path(target, tmp_path) == tmp_path / "data" / "x.db"
    driver, target = split_url("sqlite:////abs/x.db")
    assert driver.path(target, tmp_path) == tmp_path / "/abs/x.db"  # /abs/x.db; on Windows, on tmp_path's drive
    with pytest.raises(DbConnectionError, match="no driver"):
        split_url("informix://host")
    with pytest.raises(DbConnectionError, match="starts with a driver"):
        split_url("just text")
    assert safe_label("odbc:Driver={X};Server=db1;UID=u;PWD=secret") == "odbc: ODBC Server=db1"
    assert "secret" not in safe_label("odbc:DSN=fin;PWD=secret")


def test_odbc_without_pyodbc_explains_install(tmp_path, monkeypatch):
    import builtins

    real = builtins.__import__

    def no_pyodbc(name, *a, **k):
        if name == "pyodbc":
            raise ImportError("no pyodbc")
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_pyodbc)
    with pytest.raises(DbConnectionError, match="pip install pyodbc"):
        with connect("odbc:DSN=x", tmp_path):
            pass


@pytest.mark.parametrize("db_type, expected", [
    ("VARCHAR(100)", "string"), ("INT", "int"), ("INTEGER", "bigint"), ("BIGINT", "bigint"),
    ("DECIMAL(18,2)", "decimal(18,2)"), ("NUMBER(10)", "bigint"), ("numeric(9, 4)", "decimal(9,4)"),
    ("BOOLEAN", "boolean"), ("bit", "boolean"), ("DATE", "date"), ("TIMESTAMP", "timestamp"),
    ("datetime2", "timestamp"), ("REAL", "decimal(38,10)"), ("", None), ("uuid", "string"),
])
def test_spec_type(db_type, expected):
    assert spec_type(db_type) == expected


def test_to_text():
    assert to_text(None) == "" and to_text(True) == "true" and to_text(Decimal("1.50")) == "1.50"
    assert to_text(datetime(2026, 1, 2, 3, 4, 5)) == "2026-01-02 03:04:05"
    assert to_text(12.5) == "12.5"


def test_sample_db_matches_the_jdbc_specs(settings, tmp_path):
    main = sample_db.write_sample_db(tmp_path / "db")
    with connect(f"sqlite:///{main.relative_to(tmp_path).as_posix()}", tmp_path) as conn:
        tables = {(t.schema, t.table) for t in conn.tables()}
        assert ("aps", "chargeback") in tables and len(tables) == 5
        for path in sorted((settings.specs / DOMAIN / SYSTEM).glob("*.yaml")):
            spec = catalog.load_object(settings, DOMAIN, path.stem)
            cols = conn.describe(spec.source.source_schema, spec.source.source_table)
            assert [c.name for c in cols] == [c.source for c in spec.columns], spec.object
            assert [spec_type(c.db_type) for c in cols] == [c.type for c in spec.columns], spec.object
    # Same seed, same data
    again = sample_db.write_sample_db(tmp_path / "db2")
    assert _dump(main) == _dump(again)


def _dump(main: Path) -> list:
    conn = sqlite3.connect(main.parent / "finance.aps.db")
    try:
        return conn.execute("SELECT * FROM onetimetransaction ORDER BY transaction_id").fetchall()
    finally:
        conn.close()


# Connections ----------------------------------------------------------------------------------------

def test_connection_is_saved_to_env_file_not_the_spec(settings):
    view = jdbc_source.connection_view(settings, DOMAIN, SYSTEM)
    assert view["configured"] is False and view["connection_ref"] == REF
    result = jdbc_source.test_connection(settings, DOMAIN, SYSTEM)
    assert result["ok"] is False and "not set" in result["message"]

    view = jdbc_source.use_sample(settings, DOMAIN, SYSTEM)
    assert view["configured"] and view["is_sample"] and view["source"] == ".env"
    assert local_systems.env_file_value(settings, REF) == sample_db.SAMPLE_URL
    assert "url" not in view  # the URL itself is never returned
    ok = jdbc_source.test_connection(settings, DOMAIN, SYSTEM)
    assert ok["ok"] and ok["tables"] == 5 and "aps" in ok["schemas"]

    bad = jdbc_source.test_connection(settings, DOMAIN, SYSTEM, url="sqlite:///missing.db")
    assert bad["ok"] is False and "not found" in bad["message"]
    with pytest.raises(jdbc_source.SourceError):
        jdbc_source.save_connection(settings, DOMAIN, SYSTEM, "nonsense")
    jdbc_source.save_connection(settings, DOMAIN, SYSTEM, "")
    assert jdbc_source.connection_view(settings, DOMAIN, SYSTEM)["configured"] is False


def test_non_jdbc_system_is_refused(settings):
    with pytest.raises(jdbc_source.SourceError, match="no JDBC method"):
        jdbc_source.connection_view(settings, DOMAIN, "adyen")


def test_add_system_from_the_ui(settings):
    view = jdbc_source.add_system(settings, DOMAIN, "erp_db", "A finance database", use_sample_db=True)
    assert view["connection_ref"] == "PRISM_ERP_DB_URL" and view["local"] and view["is_sample"]
    names = [s.name for s in catalog.load_domain(settings, DOMAIN).source_systems]
    assert names[-1] == "erp_db"
    with pytest.raises(jdbc_source.SourceError, match="already has"):
        jdbc_source.add_system(settings, DOMAIN, "erp_db")
    with pytest.raises(jdbc_source.SourceError, match="snake_case"):
        jdbc_source.add_system(settings, DOMAIN, "ERP DB")
    catalog.reset_local_data(settings)  # local systems go with the rest of the local UI state
    assert "erp_db" not in [s.name for s in catalog.load_domain(settings, DOMAIN).source_systems]


# Listing and importing ------------------------------------------------------------------------------

def test_list_tables_marks_imported_ones(settings, sample):
    tables = {(t["schema"], t["table"]): t for t in jdbc_source.list_tables(settings, DOMAIN, SYSTEM)["tables"]}
    assert tables[("aps", "onetimetransaction")]["object"] == "onetimetransaction"
    new = tables[("aps", "chargeback")]
    assert new["object"] is None and new["primary_key"] == ["chargeback_id"] and new["rows"] == 40


def test_import_drafts_specs_from_table_metadata(settings, sample):
    out = jdbc_source.import_tables(settings, DOMAIN, SYSTEM, [
        {"schema": "aps", "table": "chargeback"},
        {"schema": "aps", "table": "paninfo"},
        {"schema": "aps", "table": "nope"},
    ])["results"]
    assert [r["status"] for r in out] == ["drafted", "exists", "error"]
    draft = catalog.get_draft(settings, out[0]["draft_id"])
    assert draft["valid"], draft["errors"]
    spec = draft["spec"]
    assert spec["source"] == {"system": SYSTEM, "connector": "jdbc", "source_schema": "aps",
                              "source_table": "chargeback", "extract": "incremental",
                              "watermark_column": "updated_at", "description": None}
    assert spec["key"] == ["chargeback_id"] and spec["group"] == "aps"
    types = {c["name"]: (c["type"], c["required"]) for c in spec["columns"]}
    assert types["amount"] == ("decimal(18,2)", True) and types["created_at"] == ("timestamp", False)
    # The draft shows up as a new table being imported, and importing again returns the same draft
    listed = {t["table"]: t for t in jdbc_source.list_tables(settings, DOMAIN, SYSTEM)["tables"]}
    assert listed["chargeback"]["draft_id"] == out[0]["draft_id"]
    again = jdbc_source.import_tables(settings, DOMAIN, SYSTEM, [{"schema": "aps", "table": "chargeback"}])
    assert again["results"][0]["draft_id"] == out[0]["draft_id"]


def test_import_table_without_primary_key_suggests_a_key(settings, tmp_path):
    db = tmp_path / "own.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE fx_deal (deal_ref TEXT, amount, traded_at TIMESTAMP, last_modified TIMESTAMP)")
    conn.executemany("INSERT INTO fx_deal VALUES (?, ?, ?, ?)",
                     [(f"D{i}", f"{i}.25", "2026-01-01 10:00:00", f"2026-01-0{i} 10:00:00") for i in range(1, 6)])
    conn.commit()
    conn.close()
    jdbc_source.save_connection(settings, DOMAIN, SYSTEM, "sqlite:///own.db")
    out = jdbc_source.import_tables(settings, DOMAIN, SYSTEM, [{"schema": "main", "table": "fx_deal"}])["results"]
    spec = catalog.get_draft(settings, out[0]["draft_id"])["spec"]
    assert spec["key"] == ["deal_ref"] and "no primary key" in spec["key_description"]
    assert {c["name"]: c["type"] for c in spec["columns"]}["amount"] == "decimal(18,2)"  # untyped: profiled
    assert spec["source"]["watermark_column"] == "last_modified"


# Running --------------------------------------------------------------------------------------------

def _incremental(spec):
    """The aps tables are full extracts; the same table read incrementally on updated_at."""
    return spec.model_copy(update={"load_mode": "incremental_file", "source": spec.source.model_copy(
        update={"extract": "incremental", "watermark_column": "updated_at"})})


def test_existing_jdbc_object_runs_full_then_incremental(settings, sample):
    spec = _incremental(catalog.load_object(settings, DOMAIN, "onetimetransaction"))
    assert catalog.object_summary(settings, spec)["runnable"] is True
    options = [o["value"] for o in catalog.run_options(settings, spec)]
    assert options == ["extract", "extract_full"]

    first = catalog.run_object(settings, spec, sample="extract")[0]
    assert first["status"] == "succeeded", first["message"]
    assert first["rows"]["file"] == 40 and first["rows"]["base_inserted"] == 40
    assert first["extract"]["mode"] == "full"
    assert jdbc_source.watermark(settings, spec) is not None

    nothing = catalog.run_object(settings, spec)[0]
    assert nothing["status"] == "skipped_already_loaded" and "no rows changed" in nothing["message"]

    sample_db.apply_changes(sample, seed=1)
    changes = catalog.run_object(settings, spec)[0]
    assert changes["status"] == "succeeded", changes["message"]
    assert changes["extract"]["mode"] == "incremental" and changes["rows"]["file"] == 4
    assert changes["rows"]["base_inserted"] == 2 and changes["rows"]["base_updated"] == 2
    assert catalog.preview(settings, spec, "base")["total"] == 42


def test_reprocess_of_an_incremental_object_re_reads_the_table(settings, sample):
    """Reprocess (force) after "no rows changed" reads the whole table again; base does not double."""
    spec = _incremental(catalog.load_object(settings, DOMAIN, "onetimetransaction"))
    assert catalog.run_object(settings, spec, sample="extract")[0]["status"] == "succeeded"
    assert catalog.run_object(settings, spec)[0]["status"] == "skipped_already_loaded"
    again = catalog.run_object(settings, spec, sample="extract", force=True)[0]
    assert again["status"] == "succeeded", again["message"]
    assert again["extract"]["mode"] == "full" and again["rows"]["file"] == 40
    assert again["rows"]["base_inserted"] == 0
    assert catalog.preview(settings, spec, "base")["total"] == 40


def test_source_changes_can_be_simulated_many_times(sample):
    """Each time two rows are new, also after rows were removed, and a row that is new was not there just before."""
    for seed in range(12):
        with sqlite3.connect(sample / "finance.aps.db") as conn:
            before = {r[0] for r in conn.execute("SELECT transaction_id FROM onetimetransaction")}
        found = sample_db.apply_changes(sample, seed=seed)["aps.onetimetransaction"]
        with sqlite3.connect(sample / "finance.aps.db") as conn:
            after = {r[0] for r in conn.execute("SELECT transaction_id FROM onetimetransaction")}
        assert found["inserted"] == 2 == len(after - before)
        assert found["deleted"] == len(before - after)


def test_full_load_reference_table_skips_unchanged_snapshot(settings, sample):
    spec = catalog.load_object(settings, DOMAIN, "paninfo")
    assert [o["value"] for o in catalog.run_options(settings, spec)] == ["extract"]
    first = catalog.run_object(settings, spec, business_date=date(2026, 11, 29))[0]
    assert first["status"] == "succeeded" and first["etl_business_date"] == "2026-11-29"
    again = catalog.run_object(settings, spec)[0]
    assert again["status"] == "skipped_already_loaded"
    forced = catalog.run_object(settings, spec, force=True)[0]
    assert forced["status"] == "succeeded"


def test_full_extract_closes_keys_removed_at_the_source(settings, sample):
    """APS is a full extract every day: the next day's changes and removals become versions and closures."""
    spec = catalog.load_object(settings, DOMAIN, "paninfo")
    day1 = catalog.run_object(settings, spec, business_date=date(2026, 11, 29))[0]
    assert day1["rows"]["datalake_inserted"] == 40
    summary = sample_db.apply_changes(sample, seed=7)["aps.paninfo"]
    day2 = catalog.run_object(settings, spec, business_date=date(2026, 11, 30))[0]
    assert day2["status"] == "succeeded", day2["message"]
    rows = day2["rows"]
    assert (rows["datalake_inserted"], rows["datalake_updated"], rows["datalake_deleted"]) == (2, 2, summary["deleted"])
    lake = catalog.preview(settings, spec, "datalake")
    assert lake["total"] == 40 + 2 + 2  # new versions; the closed ones are rewritten, not added
    with catalog.engine_session(settings) as engine:
        data = engine.read_table(spec, "datalake")
    current = [r for r in data if r["latest_row_indicator"] == "Y"]
    assert len(current) == 40 + 2 - 1
    new = [r for r in data if r["etl_business_date"] == date(2026, 11, 30) and r["latest_row_indicator"] == "Y"]
    assert {r["record_effective_date"].date() for r in new} == {date(2026, 11, 30)}  # effective_date business_date
    closed = [r for r in data if r["latest_row_indicator"] == "N"]
    assert len(closed) == 3 and {r["record_expiration_date"].date() for r in closed} == {date(2026, 11, 30)}


def test_new_database_column_is_flagged_like_a_file(settings, sample):
    spec = catalog.load_object(settings, DOMAIN, "paninfo")
    conn = sqlite3.connect(sample / "finance.aps.db")
    conn.execute("ALTER TABLE paninfo ADD COLUMN discount_percent DECIMAL(9,4)")
    conn.commit()
    conn.close()
    result = catalog.run_object(settings, spec)[0]
    assert result["status"] == "stopped_schema_change"
    assert catalog.schema_events_for(settings, spec)[0]["added"] == ["discount_percent"]


def test_run_without_connection_explains_what_to_do(settings):
    spec = catalog.load_object(settings, DOMAIN, "paninfo")
    with pytest.raises(jdbc_source.SourceError, match="Connection tab"):
        catalog.run_object(settings, spec)


# API ------------------------------------------------------------------------------------------------

@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def test_api_connect_list_import_publish_and_run(client, settings):
    base = f"/api/domains/{DOMAIN}/systems/{SYSTEM}"
    assert client.get(base + "/connection").json()["configured"] is False
    assert client.get(base + "/tables").status_code == 422
    assert client.post(base + "/connection/sample").json()["is_sample"] is True
    assert client.post(base + "/connection/test", json={}).json()["ok"] is True
    tables = client.get(base + "/tables").json()["tables"]
    assert any(t["table"] == "merchantinfo" and t["object"] is None for t in tables)

    out = client.post(base + "/import", json={"tables": [{"schema": "aps", "table": "merchantinfo"}],
                                              "run": True}).json()["results"][0]
    assert out["status"] == "published" and out["object"] == "merchantinfo"
    assert out["run"]["status"] == "succeeded", out["run"]["message"]
    page = client.get(base).json()
    assert any(o["object"] == "merchantinfo" and o["health"] == "healthy" for o in page["objects"])

    run = client.post(f"/api/objects/{DOMAIN}/merchantinfo/runs", json={"sample": "extract"}).json()
    assert run["results"][0]["status"] == "skipped_already_loaded"
    assert client.post(f"/api/objects/{DOMAIN}/merchantinfo/runs", json={"sample": "clean"}).status_code == 404
    changed = client.post(base + "/connection/sample-changes").json()
    assert changed["inserted"] > 0
    assert client.post(base + "/import", json={"tables": []}).status_code == 422
    assert client.get(f"/api/domains/{DOMAIN}/systems/adyen/connection").status_code == 422


def test_api_add_system_and_remote_writes_refused(client, settings):
    r = client.post(f"/api/domains/{DOMAIN}/systems", json={"name": "erp_db", "use_sample": True})
    assert r.status_code == 200 and r.json()["is_sample"]
    assert any(s["name"] == "erp_db" for s in client.get(f"/api/domains/{DOMAIN}/sidebar").json()["systems"])
    remote = TestClient(create_app(settings, web_dist=settings.root / "no-dist"), client=("10.1.2.3", 5000))
    assert remote.put(f"/api/domains/{DOMAIN}/systems/erp_db/connection", json={"url": "sqlite:///x.db"}).status_code == 403


# Large tables (D69) ---------------------------------------------------------------------------------

def test_limit_sql_per_database_style():
    from prism.connectors.jdbc.drivers import limit_sql

    assert limit_sql("limit", "a", "t", 5) == "SELECT a FROM t LIMIT 5"
    assert limit_sql("top", "a", "t", 5) == "SELECT TOP 5 a FROM t"
    assert limit_sql("fetch_first", "a", "t", 5) == "SELECT a FROM t FETCH FIRST 5 ROWS ONLY"
    assert limit_sql(None, "a", "t", 5) == "SELECT a FROM t"
    from prism.connectors.jdbc.vendors import DRIVERS

    assert {n: getattr(DRIVERS[n], "limit_style", None) for n in ("sqlserver", "oracle", "postgresql", "mysql",
                                                                   "teradata", "sqlite")} == {
        "sqlserver": "top", "oracle": "fetch_first", "postgresql": "limit", "mysql": "limit", "teradata": "top",
        "sqlite": "limit"}


def test_profile_sample_is_limited_by_the_database(settings, sample):
    """Import reads a profile sample with LIMIT, never SELECT * of the whole table."""
    seen = []
    with connect(jdbc_source.sample_url(), settings.root) as conn:
        conn.conn.set_trace_callback(seen.append)
        rows = conn.sample("aps", "paninfo", [c.name for c in conn.describe("aps", "paninfo")], 7)
    assert len(rows) == 7
    selects = [s for s in seen if s.upper().startswith("SELECT") and "paninfo" in s.lower()]
    assert selects and all("LIMIT 7" in s for s in selects)


def test_extract_streams_into_parts_of_chunk_rows(settings, sample, tmp_path):
    from prism.connectors.jdbc.extract import extract_table

    with connect(jdbc_source.sample_url(), settings.root) as conn:
        ex = extract_table(conn, "aps", "paninfo", tmp_path / "out" / "paninfo.csv", chunk_rows=15)
        exact = extract_table(conn, "aps", "paninfo", tmp_path / "exact" / "paninfo.csv", chunk_rows=20)
        one = extract_table(conn, "aps", "paninfo", tmp_path / "one" / "paninfo.csv", chunk_rows=100)
    assert ex.rows == 40 and [p.name for p in ex.paths] == [f"paninfo_part000{i}.csv" for i in (1, 2, 3)]
    lines = [p.read_text(encoding="utf-8").splitlines() for p in ex.paths]
    assert [len(x) - 1 for x in lines] == [15, 15, 10] and all(x[0] == lines[0][0] for x in lines)
    assert len(exact.paths) == 2  # no empty third part when the rows divide exactly
    assert one.paths == [tmp_path / "one" / "paninfo.csv"]
    assert not list(tmp_path.rglob("*.part"))


def test_chunked_full_extract_loads_parts_and_closes_missing_keys_once(settings, sample, monkeypatch):
    """A full snapshot in parts gives the same datalake as one file: no key closed by a later part, removed keys
    closed once at the end."""
    monkeypatch.setenv("PRISM_JDBC_CHUNK_ROWS", "15")
    spec = catalog.load_object(settings, DOMAIN, "paninfo")
    day1 = catalog.run_object(settings, spec, business_date=date(2026, 11, 29))
    assert [r["status"] for r in day1] == ["succeeded"] * 3
    assert [r["extract"]["part"] for r in day1] == [1, 2, 3] and day1[0]["extract"]["parts"] == 3
    assert sum(r["rows"]["datalake_inserted"] for r in day1) == 40
    assert sum(r["rows"].get("datalake_deleted", 0) for r in day1) == 0
    assert catalog.preview(settings, spec, "base")["total"] == 40

    summary = sample_db.apply_changes(sample, seed=7)["aps.paninfo"]
    day2 = catalog.run_object(settings, spec, business_date=date(2026, 11, 30))
    # A part whose rows did not change is skipped as already loaded; its keys still count as present.
    assert all(r["status"] in ("succeeded", "skipped_already_loaded") for r in day2), [r["message"] for r in day2]
    assert sum(r["rows"].get("datalake_inserted", 0) for r in day2) == 2
    assert sum(r["rows"].get("datalake_updated", 0) for r in day2) == 2
    assert sum(r["rows"].get("datalake_deleted", 0) for r in day2) == summary["deleted"]
    with catalog.engine_session(settings) as engine:
        data = engine.read_table(spec, "datalake")
    assert len([r for r in data if r["latest_row_indicator"] == "Y"]) == 40 + 2 - 1
    closed = [r for r in data if r["latest_row_indicator"] == "N"]
    assert len(closed) == 3 and {r["record_expiration_date"].date() for r in closed} == {date(2026, 11, 30)}


def test_a_base_turned_on_later_gets_the_parts_that_did_not_change(settings, sample, monkeypatch):
    """D215: a part with the same rows as in the extract before is not loaded again, so base takes them from the datalake."""
    monkeypatch.setenv("PRISM_JDBC_CHUNK_ROWS", "5")
    spec = catalog.load_object(settings, DOMAIN, "paninfo")
    off = spec.model_copy(update={"base": spec.base.model_copy(update={"enabled": False})})
    catalog.run_object(settings, off, business_date=date(2026, 11, 29))
    with sqlite3.connect(sample / "finance.aps.db") as conn:  # the last row goes, so only the last part differs
        conn.execute("DELETE FROM paninfo WHERE pan_id = (SELECT MAX(pan_id) FROM paninfo)")
    day2 = catalog.run_object(settings, spec, business_date=date(2026, 11, 30))
    assert [r["status"] for r in day2] == ["skipped_already_loaded"] * 7 + ["succeeded"]
    assert "40 rows that the datalake had already" in day2[0]["message"]
    with catalog.engine_session(settings) as engine:
        lake = {r["pan_id"]: r["record_hash"] for r in engine.read_table(spec, "datalake") if r["latest_row_indicator"] == "Y"}
        base = {r["pan_id"]: r["record_hash"] for r in engine.read_table(spec, "base")}
    assert {k: base.get(k) for k in lake} == lake
    assert len(base) == 40 and len(lake) == 39  # with scd1 a full extract removes nothing from base (D214)


def test_a_base_turned_on_later_gets_its_rows_when_nothing_changed_at_the_source(settings, sample):
    spec = catalog.load_object(settings, DOMAIN, "paninfo")
    off = spec.model_copy(update={"base": spec.base.model_copy(update={"enabled": False})})
    catalog.run_object(settings, off, business_date=date(2026, 11, 29))
    again = catalog.run_object(settings, spec, business_date=date(2026, 11, 30))
    assert [r["status"] for r in again] == ["skipped_already_loaded"] and "40 rows that the datalake" in again[0]["message"]
    assert catalog.preview(settings, spec, "base")["total"] == 40


def test_chunk_rows_setting(settings, monkeypatch):
    monkeypatch.delenv("PRISM_JDBC_CHUNK_ROWS", raising=False)
    assert jdbc_source.chunk_rows(settings) == 100_000
    settings.jdbc["chunk_rows"] = 5000
    assert jdbc_source.chunk_rows(settings) == 5000
    monkeypatch.setenv("PRISM_JDBC_CHUNK_ROWS", "0")
    assert jdbc_source.chunk_rows(settings) == 0


def test_unchanged_parts_keep_their_keys_when_another_part_changes(settings, sample, monkeypatch):
    """Day 2 removes one row from the last part only: the first two parts are skipped as already loaded, and their
    keys must not be closed; exactly the removed key is."""
    monkeypatch.setenv("PRISM_JDBC_CHUNK_ROWS", "15")
    spec = catalog.load_object(settings, DOMAIN, "paninfo")
    assert [r["status"] for r in catalog.run_object(settings, spec, business_date=date(2026, 11, 29))] == \
        ["succeeded"] * 3
    db = sqlite3.connect(sample / "finance.aps.db")
    last = db.execute("SELECT pan_id FROM paninfo ORDER BY pan_id DESC LIMIT 1").fetchone()[0]
    db.execute("DELETE FROM paninfo WHERE pan_id = ?", (last,))
    db.commit()
    db.close()
    day2 = catalog.run_object(settings, spec, business_date=date(2026, 11, 30))
    assert [r["status"] for r in day2] == ["skipped_already_loaded", "skipped_already_loaded", "succeeded"]
    assert day2[-1]["rows"]["datalake_deleted"] == 1
    with catalog.engine_session(settings) as engine:
        data = engine.read_table(spec, "datalake")
    assert len([r for r in data if r["latest_row_indicator"] == "Y"]) == 39
