"""Database (jdbc) jobs on Glue (D99): the job config names the connection secret, the repository link names the
Glue connection the job attaches, and the sample database can be copied to a real server for a test."""

import json
from datetime import date, datetime
from decimal import Decimal

import pytest
import yaml
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, domain_publish, job_bundle, run_groups
from prism.core import domains as domain_ops
from prism.core.repo_link import DomainRepo
from data.synthetic import sample_db

from test_domain_publish import FakeGitHub

DOMAIN = "finance_accounting"
REPO = {"repo": "example-org/finance-accounting-aws", "lumen_version": "0.1.0"}


def link(settings, **over):
    current = catalog.load_domain(settings, DOMAIN)
    domain_ops.update(settings, DOMAIN, {"owner": current.owner, "description": current.description,
                                         "repositories": [{**REPO, **over}]})


def bundle_for(settings, obj="paninfo"):
    return domain_publish._bundle(settings, DOMAIN, obj, None)[2]


def infra(bundle):
    return yaml.safe_load(next(f.content for f in bundle.files if f.kind == "infra"))


# Link field -----------------------------------------------------------------------------------------------------

def test_link_keeps_named_glue_connections_and_drops_empty_ones():
    repo = DomainRepo(repo="o/r", glue_connections={"erp": " ${Environment}-erp ", "aps": "dev-aps", "adyen": ""})
    assert repo.glue_connections == {"aps": "dev-aps", "erp": "${Environment}-erp"}
    assert DomainRepo(repo="o/r").glue_connections == {}


@pytest.mark.parametrize("bad", ["has space", "db;drop", "${Account}-aps", "x" * 256])
def test_link_refuses_a_glue_connection_name_that_is_not_one(bad):
    with pytest.raises(ValueError, match="glue connection"):
        DomainRepo(repo="o/r", glue_connections={"aps": bad})


def test_link_refuses_a_key_that_is_not_a_system_name():
    with pytest.raises(ValueError, match="not a source system name"):
        DomainRepo(repo="o/r", glue_connections={"APS URL": "dev-aps"})


def test_edit_domain_keeps_glue_connections(settings):
    link(settings, glue_connections={"aps": "${Environment}-aps"})
    repo = catalog.load_domain(settings, DOMAIN).repository_for("aps")
    assert repo.glue_connections == {"aps": "${Environment}-aps"}


# Job config and template ------------------------------------------------------------------------------------------

def test_jdbc_job_names_its_secret_and_has_no_connection_without_one_on_the_link(settings):
    link(settings)
    bundle = bundle_for(settings)
    assert bundle.job["connector"] == "jdbc"
    assert bundle.job["connection"] == {"ref": "PRISM_APS_URL", "glue_connection": None}
    assert "Connections" not in infra(bundle)["Resources"]["Job"]["Properties"]


def test_jdbc_job_attaches_the_links_glue_connection_per_environment(settings):
    link(settings, glue_connections={"aps": "${Environment}-aps"})
    bundle = bundle_for(settings)
    assert bundle.job["connection"] == {"ref": "PRISM_APS_URL", "glue_connection": "${Environment}-aps"}
    props = infra(bundle)["Resources"]["Job"]["Properties"]
    assert props["Connections"] == {"Connections": [{"Fn::Sub": "${Environment}-aps"}]}
    job_file = next(f for f in bundle.files if f.kind == "job")
    assert json.loads(job_file.content)["connection"]["ref"] == "PRISM_APS_URL"


def test_a_fixed_glue_connection_name_is_written_as_is(settings):
    link(settings, glue_connections={"aps": "shared-aps-network"})
    props = infra(bundle_for(settings))["Resources"]["Job"]["Properties"]
    assert props["Connections"] == {"Connections": ["shared-aps-network"]}


def test_moving_a_jdbc_job_to_another_lumen_release_keeps_its_connection(settings):
    """render_job_template re-renders from the job config alone (D96), so the connection must live there."""
    link(settings, glue_connections={"aps": "${Environment}-aps"})
    bundle = bundle_for(settings)
    repo = catalog.load_domain(settings, DOMAIN).repository_for("aps")
    again = yaml.safe_load(job_bundle.render_job_template(bundle.job, repo, bundle.job_path))
    assert again["Resources"]["Job"]["Properties"]["Connections"] == {"Connections": [{"Fn::Sub": "${Environment}-aps"}]}


def test_file_job_config_keeps_the_shape_lumen_0_1_0_accepts(settings):
    link(settings, glue_connections={"aps": "dev-aps"})
    bundle = bundle_for(settings, "adyen_settlement_detail")
    assert "connection" not in bundle.job
    assert "Connections" not in infra(bundle)["Resources"]["Job"]["Properties"]


def test_other_links_connections_do_not_leak_into_a_job(settings):
    link(settings, glue_connections={"erp_core": "dev-erp"})
    bundle = bundle_for(settings)
    assert bundle.job["connection"]["glue_connection"] is None


# Preview notes -------------------------------------------------------------------------------------------------

def _preview(settings, monkeypatch):
    from prism.core import domain_repos

    monkeypatch.setattr(domain_repos, "client", lambda settings: FakeGitHub())
    return domain_publish.preview(settings, DOMAIN, "paninfo")


def test_preview_says_what_a_jdbc_job_needs_in_aws(settings, monkeypatch):
    link(settings)
    notes = " ".join(_preview(settings, monkeypatch)["warnings"])
    assert "No Glue connection for aps" in notes
    assert "Secrets Manager secret PRISM_APS_URL" in notes and "secretsmanager:GetSecretValue" in notes
    assert "LUMEN 0.1.0 does not run JDBC extracts yet (planned for 0.4.0)" in notes


def test_preview_is_quiet_about_what_is_already_in_place(settings, monkeypatch):
    link(settings, glue_connections={"aps": "${Environment}-aps"}, lumen_version="0.4.0")
    notes = " ".join(_preview(settings, monkeypatch)["warnings"])
    assert "No Glue connection" not in notes and "does not run JDBC" not in notes
    assert "Secrets Manager secret PRISM_APS_URL" in notes


def test_preview_of_a_file_object_has_no_database_notes(settings, monkeypatch):
    from prism.core import domain_repos

    link(settings)
    monkeypatch.setattr(domain_repos, "client", lambda settings: FakeGitHub())
    notes = " ".join(domain_publish.preview(settings, DOMAIN, "adyen_settlement_detail")["warnings"])
    assert "Glue connection" not in notes and "JDBC" not in notes


def test_lambda_jdbc_job_is_told_it_gets_no_network_path(settings):
    notes = job_bundle.connection_notes(settings, DomainRepo(repo="o/r"), "lambda_pyiceberg",
                                        [{"system": "aps", "connection": {"ref": "PRISM_APS_URL", "glue_connection": None}}])
    assert any("Lambda function gets no network path" in n for n in notes)
    assert not any("No Glue connection" in n for n in notes)


def test_missing_connection_ref_is_named(settings):
    notes = job_bundle.connection_notes(settings, DomainRepo(repo="o/r", lumen_version="0.4.0"), "glue_spark",
                                        [{"system": "aps", "connection": {"ref": None, "glue_connection": "c"}}])
    assert notes == ["aps has no connection_ref, so the job cannot name the Secrets Manager secret that holds its "
                     "database connection."]


# Run groups ------------------------------------------------------------------------------------------------------

def test_run_group_job_attaches_its_database_members_connections(settings):
    link(settings, glue_connections={"aps": "${Environment}-aps"})
    run_groups.save_draft(settings, DOMAIN, "daily_small", {"name": "daily_small", "domain": DOMAIN,
                                                             "members": ["paninfo", "adyen_settlement_detail"]})
    run_groups.publish(settings, DOMAIN, "daily_small")
    spec = run_groups.live_group(settings, DOMAIN, "daily_small")
    members = [catalog.load_object(settings, DOMAIN, m.object) for m in spec.members]
    repo = catalog.load_domain(settings, DOMAIN).repository_for("aps")
    bundle = job_bundle.render_group(settings, spec, run_groups.dump_group(spec), members, repo)
    by_object = {m["object"]: m for m in bundle.job["members"]}
    assert by_object["paninfo"]["connection"] == {"ref": "PRISM_APS_URL", "glue_connection": "${Environment}-aps"}
    assert "connection" not in by_object["adyen_settlement_detail"]
    props = infra(bundle)["Resources"]["Job"]["Properties"]
    assert props["Connections"] == {"Connections": [{"Fn::Sub": "${Environment}-aps"}]}
    notes = job_bundle.connection_notes(settings, repo, bundle.adapter, bundle.job["members"], bundle.lumen_version)
    assert any("does not run JDBC" in n for n in notes)


# API -------------------------------------------------------------------------------------------------------------

def test_edit_domain_api_round_trips_glue_connections(settings):
    client = TestClient(create_app(settings))
    current = client.get(f"/api/domains/{DOMAIN}").json()
    body = {"owner": current["owner"], "repositories": [{**REPO, "glue_connections": {"aps": "${Environment}-aps"}}]}
    saved = client.put(f"/api/domains/{DOMAIN}", json=body)
    assert saved.status_code == 200, saved.text
    assert saved.json()["repositories"][0]["glue_connections"] == {"aps": "${Environment}-aps"}
    bad = client.put(f"/api/domains/{DOMAIN}", json={**body, "repositories": [{**REPO, "glue_connections": {"aps": "a b"}}]})
    assert bad.status_code == 422 and "glue connection" in bad.text


# Copying the sample database to a server --------------------------------------------------------------------------

def test_copy_values_take_the_server_column_types():
    assert sample_db._copy_value("boolean", 1) is True
    assert sample_db._copy_value("decimal(18,2)", 12.5) == Decimal("12.5")
    assert sample_db._copy_value("date", "2026-01-05") == date(2026, 1, 5)
    assert sample_db._copy_value("timestamp", "2026-01-05 08:00:00") == datetime(2026, 1, 5, 8)
    assert sample_db._copy_value("string", "EUR") == "EUR" and sample_db._copy_value("int", None) is None


class FakeServer:
    def __init__(self):
        self.statements, self.rows, self.committed, self.closed = [], {}, False, False

    def cursor(self):
        return self

    def execute(self, sql):
        self.statements.append(sql)

    def executemany(self, sql, values):
        table = sql.split()[2]
        self.rows[table] = list(values)

    def commit(self):
        self.committed = True

    def close(self):
        self.closed = True


def test_copy_to_server_recreates_every_sample_table(tmp_path, monkeypatch):
    from prism.connectors.jdbc.vendors import parse_url

    server = FakeServer()
    url = "postgresql://u:p@db.example.test:5432/postgres?auth=password"
    monkeypatch.setattr(sample_db, "_server_connection", lambda u: (parse_url(u), server))
    copied = sample_db.copy_to_server(url, tmp_path)
    assert copied["aps.paninfo"] == 40 and copied["aps.merchantinfo"] == 10
    assert 'CREATE SCHEMA IF NOT EXISTS "aps"' in server.statements
    assert 'DROP TABLE IF EXISTS "aps"."paninfo"' in server.statements
    create = next(s for s in server.statements if s.startswith('CREATE TABLE "aps"."paninfo"'))
    assert '"is_active" BOOLEAN NOT NULL' in create and 'PRIMARY KEY ("pan_id")' in create
    first = server.rows['"aps"."paninfo"'][0]
    assert first[0] == 1 and any(isinstance(v, bool) for v in first) and any(isinstance(v, datetime) for v in first)
    assert server.committed and server.closed


def test_copy_to_mysql_uses_backticks_and_databases(tmp_path, monkeypatch):
    from prism.connectors.jdbc.vendors import parse_url

    server = FakeServer()
    monkeypatch.setattr(sample_db, "_server_connection", lambda u: (parse_url(u), server))
    sample_db.copy_to_server("mysql://u:p@db.example.test:3306/aps?auth=password", tmp_path)
    assert "CREATE DATABASE IF NOT EXISTS `aps`" in server.statements
    assert any(s.startswith("CREATE TABLE `aps`.`paninfo`") for s in server.statements)


def test_copy_to_refuses_a_database_type_it_cannot_write():
    from prism.connectors.jdbc.drivers import DbConnectionError

    with pytest.raises(DbConnectionError, match="postgresql and mysql"):
        sample_db._server_connection("sqlite:///x.db")


def test_copy_to_command_needs_the_env_var(monkeypatch, capsys):
    monkeypatch.delenv("PRISM_TEST_COPY_URL", raising=False)
    assert sample_db.main(["--copy-to", "PRISM_TEST_COPY_URL"]) == 2
    assert "PRISM_TEST_COPY_URL is not set" in capsys.readouterr().err
