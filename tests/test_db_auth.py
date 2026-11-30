"""Database types and sign-in for Add database source (D55): URL building, driver arguments, secrets."""

import sys
import types

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.connectors.jdbc import DRIVERS, DB_TYPES, DbConnectionError, Details, build_url, connect, db_types, \
    parse_url, safe_label
from prism.connectors.jdbc.vendors import SqlServerDriver
from prism.core import jdbc_source, local_systems

DOMAIN = "finance_accounting"


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("PRISM_JDBC_EXTRACT_URL", "PRISM_ERP_DB_URL", "PRISM_TD_URL"):
        monkeypatch.setenv(name, "")


def test_catalogue_lists_types_libraries_and_sign_in_methods():
    by = {t["name"]: t for t in db_types()}
    assert list(by) == ["sqlserver", "oracle", "postgresql", "mysql", "teradata", "sqlite"]
    assert [a["name"] for a in by["sqlserver"]["auth"]] == ["sql", "windows", "entra_password", "entra_integrated"]
    assert by["sqlserver"]["install"] == "python -m pip install pyodbc" and by["sqlserver"]["default_port"] == 1433
    assert by["teradata"]["package"] == "teradatasql" and by["oracle"]["database_label"] == "Service name"
    assert by["sqlite"]["installed"] is True and by["sqlite"]["install"] is None
    assert set(DB_TYPES) <= set(DRIVERS)


@pytest.mark.parametrize("details, expected", [
    (Details("sqlserver", "db01", 1433, "Finance", "sql", "reader", "p@ss:w/rd"),
     "sqlserver://reader:p%40ss%3Aw%2Frd@db01:1433/Finance?auth=sql"),
    (Details("sqlserver", "db01\\SQLEXPRESS", None, "Finance", "windows", "ignored", "ignored"),
     "sqlserver://db01%5CSQLEXPRESS/Finance?auth=windows"),
    (Details("oracle", "ora.example", 1521, "FINPDB", "password", "app", "x"),
     "oracle://app:x@ora.example:1521/FINPDB?auth=password"),
    (Details("teradata", "td.example", None, "", "krb5"), "teradata://td.example/?auth=krb5"),
    (Details("sqlite", database="data/x.db"), "sqlite:///data/x.db"),
])
def test_build_and_parse_round_trip(details, expected):
    url = build_url(details)
    assert url == expected
    back = parse_url(url)
    assert (back.db_type, back.host, back.database) == (details.db_type, details.host, details.database)
    if DB_TYPES[details.db_type].auth[0].needs_password and details.auth in ("sql", "password"):
        assert back.password == details.password


@pytest.mark.parametrize("details, message", [
    (Details("sqlserver", "", None, "Finance", "sql", "u", "p"), "host"),
    (Details("sqlserver", "db01", None, "Finance", "sql", "", "p"), "user name"),
    (Details("sqlserver", "db01", None, "Finance", "sql", "u", ""), "password"),
    (Details("sqlserver", "db01", 70000, "Finance", "sql", "u", "p"), "port"),
    (Details("oracle", "ora", None, "", "password", "u", "p"), "service name"),
    (Details("mysql", "db", None, "x", "kerberos", "u"), "does not support"),
    (Details("db2", "db"), "unknown database type"),
])
def test_build_rejects_incomplete_forms(details, message):
    with pytest.raises(DbConnectionError, match=message):
        build_url(details)


def test_labels_never_show_secrets():
    url = build_url(Details("sqlserver", "db01", 1433, "Finance", "sql", "reader", "TopSecret1"))
    label = safe_label(url)
    assert label == "sqlserver: db01:1433/Finance (sql sign-in)" and "TopSecret1" not in label and "reader" not in label
    assert parse_url(url).public()["password_set"] is True and "password" not in parse_url(url).public()


def test_sql_server_connection_strings():
    drv = SqlServerDriver()
    win = drv.connection_string(parse_url(build_url(Details("sqlserver", "db01", None, "Finance", "windows"))))
    assert "Trusted_Connection=yes" in win and "UID" not in win and "PWD" not in win
    sql = drv.connection_string(parse_url(build_url(Details("sqlserver", "db01", 1433, "Finance", "sql", "u", "a}b",
                                                            options={"odbc_driver": "ODBC Driver 17 for SQL Server"}))))
    assert sql.startswith("Driver={ODBC Driver 17 for SQL Server};Server=db01,1433;Database=Finance")
    assert "PWD={a}}b}" in sql and "ApplicationIntent=ReadOnly" in sql
    entra = drv.connection_string(parse_url(build_url(Details("sqlserver", "db01", None, "F", "entra_password", "u@x", "p"))))
    assert "Authentication=ActiveDirectoryPassword" in entra


def _fake_module(monkeypatch, name, calls):
    mod = types.ModuleType(name)

    class Conn:
        read_only = False

        def close(self):
            pass

        def cursor(self):  # noqa: D401 - minimal DB-API cursor
            class Cur:
                def execute(self, *a):
                    calls.append(("execute", a))

                def fetchall(self):
                    return [("FIN", "LEDGER", "T")]
            return Cur()

    mod.connect = lambda *a, **k: (calls.append(("connect", k)), Conn())[1]
    monkeypatch.setitem(sys.modules, name, mod)


@pytest.mark.parametrize("details, module, expected", [
    (Details("oracle", "ora", 1521, "FINPDB", "password", "app", "pw"), "oracledb",
     {"user": "app", "password": "pw", "dsn": "ora:1521/FINPDB"}),
    (Details("teradata", "td", None, "fin", "ldap", "me", "pw"), "teradatasql",
     {"host": "td", "logmech": "LDAP", "database": "fin", "user": "me", "password": "pw"}),
    (Details("teradata", "td", None, "", "krb5"), "teradatasql", {"host": "td", "logmech": "KRB5"}),
    (Details("mysql", "my", None, "fin", "password", "me", "pw"), "pymysql",
     {"host": "my", "port": 3306, "user": "me", "password": "pw", "database": "fin", "connect_timeout": 15}),
])
def test_vendor_drivers_pass_the_right_arguments(monkeypatch, tmp_path, details, module, expected):
    calls = []
    _fake_module(monkeypatch, module, calls)
    with connect(build_url(details), tmp_path) as conn:
        tables = conn.tables()
    assert calls[0] == ("connect", expected)
    assert (tables[0].schema, tables[0].table, tables[0].kind) == ("FIN", "LEDGER", "table")


def test_postgres_kerberos_sends_no_password(monkeypatch, tmp_path):
    calls = []
    _fake_module(monkeypatch, "psycopg", calls)
    with connect(build_url(Details("postgresql", "pg", None, "fin", "kerberos", "me")), tmp_path):
        pass
    args = calls[0][1]
    assert "password" not in args and args["gssencmode"] == "prefer" and args["user"] == "me"


def test_missing_library_says_what_to_install(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "teradatasql", None)
    with pytest.raises(DbConnectionError, match="pip install teradatasql"):
        with connect(build_url(Details("teradata", "td", None, "", "td2", "u", "p")), tmp_path):
            pass


# Core and API ---------------------------------------------------------------------------------------

def test_saved_connection_refills_the_form_and_keeps_the_password(settings):
    details = {"db_type": "sqlserver", "host": "db01", "port": 1433, "database": "Finance", "auth": "sql",
               "username": "reader", "password": "TopSecret1", "options": {"encrypt": "yes"}}
    view = jdbc_source.save_connection(settings, DOMAIN, "jdbc_extract_system", None, details)
    assert view["details"] == {"db_type": "sqlserver", "host": "db01", "port": 1433, "database": "Finance",
                               "auth": "sql", "username": "reader", "password_set": True,
                               "options": {"encrypt": "yes"}}
    assert "TopSecret1" in local_systems.env_file_value(settings, "PRISM_JDBC_EXTRACT_URL")
    # Change the port, leave the password blank: the saved password is kept
    jdbc_source.save_connection(settings, DOMAIN, "jdbc_extract_system", None, {**details, "port": 1444, "password": ""})
    assert parse_url(local_systems.env_file_value(settings, "PRISM_JDBC_EXTRACT_URL")).password == "TopSecret1"
    # A different user must type a password
    with pytest.raises(jdbc_source.SourceError, match="password"):
        jdbc_source.save_connection(settings, DOMAIN, "jdbc_extract_system", None,
                                    {**details, "username": "other", "password": ""})


def test_test_connection_reports_a_missing_library(settings, monkeypatch):
    monkeypatch.setitem(sys.modules, "oracledb", None)
    result = jdbc_source.test_new_connection(settings, details={
        "db_type": "oracle", "host": "ora", "database": "FINPDB", "auth": "password", "username": "u", "password": "p"})
    assert result["ok"] is False and "pip install oracledb" in result["message"]


def test_api_add_source_with_type_and_sign_in(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    types_ = client.get("/api/connectors/database-types").json()
    assert types_[0]["name"] == "sqlserver"
    bad = client.post("/api/connectors/test", json={"details": {"db_type": "sqlserver", "host": "db01", "auth": "sql"}})
    assert bad.json()["ok"] is False and "user name" in bad.json()["message"]
    r = client.post(f"/api/domains/{DOMAIN}/systems", json={
        "name": "td", "details": {"db_type": "teradata", "host": "td.example", "auth": "krb5"}})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["details"]["db_type"] == "teradata" and body["label"].startswith("teradata: td.example")
    systems = client.get(f"/api/domains/{DOMAIN}").json()["source_systems"]
    assert next(s for s in systems if s["name"] == "td")["description"] == "Teradata Vantage database added from the UI."
    assert client.post(f"/api/domains/{DOMAIN}/systems", json={
        "name": "td2", "details": {"db_type": "teradata", "host": "", "auth": "td2"}}).status_code == 422


def test_sample_database_still_works_through_the_sqlite_form(settings):
    jdbc_source.ensure_sample(settings)
    result = jdbc_source.test_new_connection(settings, details={
        "db_type": "sqlite", "database": "data/synthetic/out/sample_db/finance.db"})
    assert result["ok"] and result["tables"] == 28
