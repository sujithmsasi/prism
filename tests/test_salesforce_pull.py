"""Run now on Salesforce Bulk API and REST API objects pulls records from the org (D120): REST query/queryAll with
nextRecordsUrl paging, Bulk API 2.0 query jobs with Sforce-Locator paging, the SystemModstamp window and watermark,
deletes (queryAll with IsDeleted, Id comparison), and the load through staging and datalake. Everything runs against
the stand-in org; nothing calls Salesforce."""

import csv

import pytest

from prism.connectors.salesforce import Credentials, SalesforceError, SalesforceSession, forget_tokens
from prism.connectors.salesforce.mock_org import MockOrg, demo_org, reset_demo_org
from prism.core import catalog, job_bundle, salesforce_pull, salesforce_source, source_types
from prism.core.ledger import Ledger
from prism.core.spec import ObjectSpec, SalesforceSource

D = "finance_accounting"
REF = "PRISM_CRM_URL"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv(REF, "")
    monkeypatch.setattr(salesforce_pull, "_sleep", lambda s: None)
    forget_tokens()
    reset_demo_org()
    yield
    forget_tokens()
    reset_demo_org()


@pytest.fixture
def crm(settings):
    source_types.add_system(settings, D, "crm", "salesforce")
    salesforce_source.use_demo_org(settings, D, "crm")
    return settings


def imported(settings, name="Account", api="bulk_api", **source):
    salesforce_source.import_objects(settings, D, "crm", [{"name": name, "api": api}], publish=True)
    obj = salesforce_source.column_name(name)
    spec = catalog.load_object(settings, D, obj)
    if source:
        data = spec.model_dump(mode="json", exclude_none=True)
        data["source"].update(source)
        return ObjectSpec.model_validate(data)
    return spec


def session(org):
    creds = Credentials(flow="client_credentials", instance_url="mock://demo-org", client_id="k", client_secret="s")
    return SalesforceSession(creds, org)


def current(settings, spec):
    from prism.engine.local_iceberg import LocalIcebergEngine

    rows = LocalIcebergEngine(settings).read_table(spec, "datalake")
    flag, cur = settings.scd2_flags["current"], settings.scd2("is_current")
    return [r for r in rows if r.get(cur) in (None, flag)], rows


# Client: REST and Bulk API 2.0 -------------------------------------------------------------------------------

def test_rest_query_follows_next_records_url_and_query_all_adds_deleted_rows():
    org = MockOrg(page_size=10)
    s = session(org)
    pages = list(s.query_pages("SELECT Id, Name FROM Account"))
    assert [len(p) for p in pages] == [10, 10, 5]
    assert "attributes" not in pages[0][0]
    org.delete("Account", pages[0][0]["Id"])
    assert sum(map(len, s.query_pages("SELECT Id FROM Account"))) == 24
    everything = [r for p in s.query_pages("SELECT Id, IsDeleted FROM Account", include_deleted=True) for r in p]
    assert len(everything) == 25 and sum(r["IsDeleted"] for r in everything) == 1
    assert ("GET", "/services/data/v68.0/queryAll/") in org.calls


def test_bulk_query_polls_then_reads_csv_pages_by_locator_and_deletes_the_job():
    org = MockOrg(bulk_polls=3)
    s = session(org)
    waits = []
    states = []
    job = s.bulk_query("SELECT Id, Name, SystemModstamp FROM Account", max_records=10, sleep=waits.append,
                       on_state=states.append)
    assert job.records == 25 and states[-1] == "JobComplete" and len(waits) == 3
    assert waits == [2.0, 4.0, 8.0]  # waits grow
    pages = list(job.csv_pages())
    assert len(pages) == 3 and job.pages == 3
    rows = [r for p in pages for r in list(csv.reader(p.decode().splitlines()))[1:]]
    assert len(rows) == 25 and rows[0][2].endswith("Z")
    job.delete()
    assert ("DELETE", f"/services/data/v68.0/jobs/query/{job.job_id}") in org.calls


def test_bulk_job_failure_and_unsupported_fields_are_explained():
    org = MockOrg()
    org.fail_bulk = "InvalidBatch: the query timed out"
    with pytest.raises(SalesforceError, match="failed: InvalidBatch"):
        session(org).bulk_query("SELECT Id FROM Account", sleep=lambda s: None)
    with pytest.raises(SalesforceError, match="not supported by Bulk API 2.0"):
        session(org).bulk_query("SELECT Id, BillingAddress FROM Account", sleep=lambda s: None)


def test_bulk_job_that_runs_too_long_is_aborted():
    org = MockOrg(bulk_polls=100)
    with pytest.raises(SalesforceError, match="was aborted"):
        session(org).bulk_query("SELECT Id FROM Account", timeout_seconds=0, sleep=lambda s: None)
    assert any(m == "PATCH" for m, _ in org.calls)


def test_rest_values_are_written_as_bulk_writes_them():
    from decimal import Decimal

    assert salesforce_pull.rest_value(None) == ""
    assert salesforce_pull.rest_value(True) == "true"
    assert salesforce_pull.rest_value(Decimal("1037.0")) == "1037.0"
    assert salesforce_pull.rest_value("2026-12-09T20:00:00.000+0000") == "2026-12-09T20:00:00.000Z"
    assert salesforce_pull.rest_value("plain text") == "plain text"


# Spec and routing ---------------------------------------------------------------------------------------------

def test_rest_api_is_a_salesforce_api_with_its_own_adapter():
    src = SalesforceSource(system="crm", sobject="Account", api="rest_api", deletes="query_all")
    assert src.api == "rest_api"
    rule = next(r for r in job_bundle.DEFAULT_ROUTING if r["match"].get("api") == "rest_api")
    assert rule["adapter"] == "salesforce_rest" and "salesforce_rest" in job_bundle.NO_FALLBACK
    assert job_bundle.ONLY_ADAPTER["rest_api"] == "salesforce_rest"


def test_query_all_needs_an_is_deleted_column_on_bulk_and_rest(crm):
    spec = imported(crm)
    data = spec.model_dump(mode="json", exclude_none=True)
    data["columns"] = [c for c in data["columns"] if c["source"] != "IsDeleted"]
    with pytest.raises(ValueError, match="queryAll marks deleted records"):
        ObjectSpec.model_validate(data)


def test_soql_window_starts_ten_minutes_before_the_watermark(crm):
    from datetime import datetime, timezone

    spec = imported(crm)
    since = datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)
    end = salesforce_pull.window_end_for(datetime(2026, 12, 9, 21, 0, 0, 500, tzinfo=timezone.utc))
    soql = salesforce_pull.build_soql(spec, since=since, window_end=end)
    assert soql.endswith("FROM Account WHERE SystemModstamp > 2026-12-09T19:50:00Z AND SystemModstamp <= "
                         "2026-12-09T21:00:01Z")
    assert "BillingAddress" not in soql and soql.startswith("SELECT Id, IsDeleted, ")


# Run now ---------------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("api", ["bulk_api", "rest_api"])
def test_run_now_pulls_the_object_then_only_changes_with_deletes(crm, api):
    spec = imported(crm, api=api)
    assert catalog.runs_locally(spec)
    opts = {o["value"] for o in catalog.run_options(crm, spec)}
    assert {"pull", "pull_full", "demo_changes"} <= opts

    first = catalog.run_object(crm, spec)
    assert all(r["status"] == "succeeded" for r in first), first
    assert sum(r["rows"]["file"] for r in first) == 25
    assert first[0]["salesforce"]["operation"] == "queryAll" and first[0]["salesforce"]["mode"] == "full"
    assert salesforce_pull.watermark(crm, spec) is not None
    cur, _ = current(crm, spec)
    assert len(cur) == 25

    again = catalog.run_object(crm, spec)  # nothing changed: the overlap re-reads nothing new
    assert len(again) == 1 and again[0]["status"] == "skipped_already_loaded", again
    assert again[0]["rows"]["file"] == 0 and again[0]["message"] == "no records changed in the window"

    changed = catalog.run_object(crm, spec, sample="demo_changes")
    r = changed[-1]
    assert r["status"] == "succeeded", r
    assert r["salesforce"]["mode"] == "incremental"
    assert r["rows"]["file"] == 7  # 3 changed, 2 added, 1 deleted, 1 touched
    cur, every = current(crm, spec)
    assert len(cur) == 26  # 25 + 2 added - 1 deleted
    rows = r["rows"]
    assert (rows["datalake_inserted"], rows["datalake_updated"], rows["datalake_deleted"],
            rows["datalake_skipped"]) == (2, 4, 1, 1), rows  # as AppFlow counts: the delete is also an update; touched adds none


def test_full_extract_snapshot_closes_records_purged_in_the_org(crm):
    spec = imported(crm, api="rest_api", extract="full", watermark_column=None, deletes="none")
    spec = spec.model_copy(update={"load_mode": "full_file"})
    catalog.run_object(crm, spec)
    rid = next(iter(demo_org().records("Account")))
    demo_org().purge("Account", rid)
    out = catalog.run_object(crm, spec)
    assert out[-1]["status"] == "succeeded"
    assert out[-1]["rows"]["datalake_deleted"] == 1
    stored = next(x for x in Ledger(crm.warehouse).runs() if x["batch_id"] == out[-1]["batch_id"])
    assert stored["rows"]["datalake_deleted"] == 1  # the Runs tab shows the closed record too
    cur, _ = current(crm, spec)
    assert len(cur) == 24


def test_key_compare_closes_ids_deleted_for_good(crm):
    spec = imported(crm, api="bulk_api", deletes="key_compare")
    assert "pull_keys" in {o["value"] for o in catalog.run_options(crm, spec)}
    catalog.run_object(crm, spec)
    rid = next(iter(demo_org().records("Account")))
    demo_org().purge("Account", rid)
    out = catalog.run_object(crm, spec, sample="pull_keys")
    assert out[0]["status"] == "succeeded", out
    assert out[0]["rows"]["datalake_deleted"] == 1
    cur, _ = current(crm, spec)
    assert len(cur) == 24


def test_large_pulls_are_split_into_parts(crm):
    spec = imported(crm, api="rest_api")
    crm.salesforce["part_rows"] = 10
    out = catalog.run_object(crm, spec)
    assert [r["salesforce"]["part"] for r in out] == [1, 2, 3]
    assert sum(r["rows"]["file"] for r in out) == 25


def test_reprocess_reads_the_whole_object_again(crm):
    spec = imported(crm)
    catalog.run_object(crm, spec)
    out = catalog.run_object(crm, spec, force=True)
    assert out[0]["salesforce"]["mode"] == "full"


def test_unknown_option_and_missing_connection_are_refused(crm, monkeypatch):
    spec = imported(crm)
    with pytest.raises(catalog.NotFound):
        catalog.run_object(crm, spec, sample="appflow_initial")
    salesforce_source.write_secret(crm, REF, None)
    with pytest.raises(ValueError, match="connection for crm is not set"):
        catalog.run_object(crm, spec)
    assert not any(r.get("status") == "succeeded" for r in Ledger(crm.warehouse).runs())


def test_a_bulk_job_failure_stops_the_run_and_keeps_the_watermark(crm):
    spec = imported(crm)
    catalog.run_object(crm, spec)
    mark = salesforce_pull.watermark(crm, spec)
    demo_org().fail_bulk = "InvalidBatch: the query timed out"
    with pytest.raises(salesforce_pull.PullError, match="Bulk API 2.0: Bulk API query job .* failed"):
        catalog.run_object(crm, spec)
    assert salesforce_pull.watermark(crm, spec) == mark


def test_appflow_objects_still_simulate(crm):
    salesforce_source.import_objects(crm, D, "crm", [{"name": "Contact", "api": "appflow"}], publish=True)
    spec = catalog.load_object(crm, D, "contact")
    assert {o["value"] for o in catalog.run_options(crm, spec)} >= {"landed", "appflow_initial"}


def test_api_run_now_pulls(crm):
    from fastapi.testclient import TestClient

    from prism.api.app import create_app

    imported(crm, api="rest_api")
    client = TestClient(create_app(crm))
    opts = client.get(f"/api/objects/{D}/account/run-options").json()
    assert opts[0]["value"] == "pull" and "REST API" in opts[0]["label"]
    res = client.post(f"/api/objects/{D}/account/runs", json={"sample": "pull"})
    assert res.status_code == 200, res.text
    assert res.json()["results"][0]["status"] == "succeeded"


# Record counts and complete reads ------------------------------------------------------------------------------

def test_import_states_the_exact_record_count_not_the_cached_one(crm):
    """/limits/recordCount is a cached snapshot that can be far off (a picklist object showed 1,559 for 4 rows);
    the import counts with SELECT COUNT() and the pull loads that many."""
    spec = imported(crm)
    assert "25 records at import" in spec.description and "about" not in spec.description
    out = catalog.run_object(crm, spec)
    assert out[-1]["rows"]["file"] == 25


def test_import_falls_back_to_the_cached_count_when_count_fails(crm, monkeypatch):
    from prism.connectors.salesforce import SalesforceError

    def refuse(self, sobject):
        raise SalesforceError("COUNT() timed out")

    monkeypatch.setattr(SalesforceSession, "count", refuse)
    spec = imported(crm)
    assert "about 12,840 records at import (Salesforce's cached count)" in spec.description


def test_a_bulk_read_shorter_than_the_job_fails_and_lands_nothing(crm, monkeypatch):
    from prism.connectors.salesforce import client

    spec = imported(crm, api="bulk_api")
    crm.salesforce["part_rows"] = 10
    original = client.BulkResult.csv_pages

    def first_page_only(self):
        for raw in original(self):
            yield raw
            return

    monkeypatch.setattr(client.BulkResult, "csv_pages", first_page_only)
    with pytest.raises(Exception, match="read 10 of 25 records"):
        catalog.run_object(crm, spec)
    assert salesforce_pull.watermark(crm, spec) is None
    assert not list((crm.landing / "salesforce").rglob("*.csv"))


def test_run_now_signs_in_through_the_objects_named_connection(crm):
    from prism.core import system_methods

    system_methods.add_connection(crm, D, "crm", "service_org")
    salesforce_source.use_demo_org(crm, D, "crm", connection="service_org")
    salesforce_source.save_connection(crm, D, "crm", None)  # the default connection is not signed in
    salesforce_source.import_objects(crm, D, "crm", [{"name": "Account", "api": "rest_api"}], publish=True,
                                     connection="service_org")
    spec = catalog.load_object(crm, D, "account")
    assert spec.source.connection == "service_org"
    assert catalog.run_object(crm, spec)[-1]["rows"]["file"] == 25
