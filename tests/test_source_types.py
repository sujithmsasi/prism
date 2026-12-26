"""Source types at onboarding: CDC (Qlik, AWS DMS), Kafka and Salesforce drafts that do not run yet (D53)."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, domains, source_types
from prism.core.spec import DomainSpec, KafkaSource, SalesforceSource, SourceSystem

D = "finance_accounting"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def publish(settings, draft):
    catalog.approve_draft(settings, draft["id"])
    catalog.publish_draft(settings, draft["id"])
    return catalog.load_object(settings, draft["domain"], draft["object"])


def test_source_type_list_matches_the_onboarding_choices():
    types = {t["id"]: t for t in source_types.source_types()}
    assert list(types) == ["file", "json", "jdbc", "cdc_qlik", "cdc_aws_dms", "kafka", "salesforce", "rest_api"]
    assert [k for k, t in types.items() if t["runs"]] == ["file", "json", "jdbc", "cdc_qlik", "cdc_aws_dms", "rest_api"]
    assert [o["id"] for o in types["salesforce"]["options"]] == ["bulk_api", "rest_api", "appflow", "pubsub_api"]


def test_system_rules_per_connector():
    assert SourceSystem(name="crm", connector="salesforce", connection_ref="PRISM_CRM_URL").connectors == ["salesforce"]
    with pytest.raises(ValueError, match="needs a connection_ref"):
        SourceSystem(name="events", connector="kafka")
    with pytest.raises(ValueError, match="only for cdc"):
        SourceSystem(name="crm", connector="salesforce", connection_ref="PRISM_CRM_URL", cdc_tool="qlik")
    dms = SourceSystem(name="dms", connector="cdc", landing_location="landing/x/dms/", cdc_tool="aws_dms")
    assert dms.method("cdc").cdc_tool == "aws_dms"


def test_salesforce_source_needs_the_fields_of_its_api():
    assert SalesforceSource(system="crm", api="bulk_api", sobject="Account").extract == "full"
    with pytest.raises(ValueError, match="needs appflow.schedule"):  # PRISM generates the flow (D112)
        SalesforceSource(system="crm", api="appflow", sobject="Account", appflow={"trigger": "scheduled"})
    with pytest.raises(ValueError, match="flow_name"):
        SalesforceSource(system="crm", api="appflow", sobject="Account",
                         appflow={"flow": "existing", "landing_prefix": "crm/account"})
    with pytest.raises(ValueError, match="channel"):
        SalesforceSource(system="crm", api="pubsub_api", sobject="Account")
    with pytest.raises(ValueError, match="API name"):
        SalesforceSource(system="crm", sobject="not an object")
    assert KafkaSource(system="events", topic="payments.v1").value_format == "json"


def test_existing_cdc_specs_still_load(settings):
    dom = catalog.load_domain(settings, D)
    assert {s.name: s.method("cdc").cdc_tool for s in dom.source_systems if s.method("cdc")}["fin"] == "qlik"


def test_domain_wizard_fills_connector_defaults():
    spec = domains._clean({"domain": "ops", "owner": "o", "source_systems": [
        {"name": "treasury_platform", "connector": "cdc", "cdc_tool": "aws_dms"},
        {"name": "events", "connector": "kafka"},
        {"name": "crm", "connector": "salesforce", "cdc_tool": "qlik"},
    ]})
    dom = DomainSpec.model_validate(spec)
    by = {s.name: s.methods[0] for s in dom.source_systems}
    assert by["treasury_platform"].landing_location == "landing/ops/treasury_platform/" and by["treasury_platform"].cdc_tool == "aws_dms"
    assert by["events"].connection_ref == "PRISM_EVENTS_URL"
    assert by["crm"].connection_ref == "PRISM_CRM_URL" and by["crm"].cdc_tool is None


def test_cdc_dms_object_from_column_names_adds_operation_columns(settings):
    source_types.add_system(settings, D, "treasury_platform", "cdc", "aws_dms")
    draft = source_types.draft_object(settings, D, "treasury_platform", "balance_changes", {},
                                      columns=["Account Id", "Balance"], key=["Account Id"])
    assert draft["valid"], draft["errors"]
    src = draft["spec"]["source"]
    assert src["connector"] == "cdc" and src["op_column"] == "op" and src["sequence_column"] == "transact_seq"
    # DMS layout (D98): Op first, the table's columns, then transact_seq; read by position without a header
    assert [c["source"] for c in draft["spec"]["columns"]] == ["Op", "Account Id", "Balance", "transact_seq"]
    assert src["csv_header"] is False and src["full_load_pattern"] == "LOAD*"
    spec = publish(settings, draft)
    summary = catalog.object_summary(settings, spec)
    assert summary["runnable"] is True  # cdc files run (D61)
    assert catalog.run_object(settings, spec) == []  # nothing landed yet


def test_qlik_object_from_a_sample_file(settings):
    from prism.core import onboard

    sample = onboard.synthetic_sample(settings, next(iter(onboard.SYNTHETIC_SAMPLES)))
    draft = source_types.draft_object(settings, D, "fin", "payout_changes", {}, sample_id=sample["id"])
    assert draft["valid"], draft["errors"]
    names = [c["name"] for c in draft["spec"]["columns"]]
    assert names[-2:] == ["header__change_oper", "header__change_seq"]


QLIK_CHANGE_FILE = (
    "header__change_seq,header__change_oper,header__timestamp,header__change_mask,header__stream_position,"
    "header__operation,header__transaction_id,payment_id,payment_reference,currency_code,amount,value_date\n"
    "202612080900000000000000000000101,I,2026-12-08 09:00:00.000,FF80,00000001:0001,INSERT,TX0001,700101,"
    "PAY-700101,EUR,12500.00,2026-12-08\n"
    "202612080915000000000000000000103,B,2026-12-08 09:15:00.000,,00000002:0001,BEFOREIMAGE,TX0002,700101,"
    "PAY-700101,EUR,12500.00,2026-12-08\n"
    "202612080915000000000000000000103,U,2026-12-08 09:15:00.000,0040,00000002:0001,UPDATE,TX0002,700101,"
    "PAY-700101,EUR,12600.00,2026-12-08\n"
).encode()


def test_qlik_change_file_profiles_and_names_the_object(client, settings):
    """A Qlik change-table file (header__ columns, before-images with an empty change mask) profiles at the
    source details step, and the suggested object name leaves out __ct and the time stamp (D130)."""
    up = client.post("/api/samples/upload?filename=adyen_receive__ct_20261208T090000.csv",
                     content=QLIK_CHANGE_FILE).json()
    profile = client.get(f"/api/samples/{up['id']}/profile").json()
    assert profile["rows"] == 3 and profile["columns"][0]["header"] == "header__change_seq"
    suggest = client.get(f"/api/onboard/suggest?domain={D}&system=fin&sample_id={up['id']}").json()
    assert suggest["object"] == "fin_adyen_receive" and suggest["loaded_before"] == []
    draft = source_types.draft_object(settings, D, "fin", suggest["object"], {}, sample_id=up["id"])
    assert draft["valid"], draft["errors"]
    assert draft["spec"]["key"] == ["payment_id"]
    assert draft["spec"]["source"]["sequence_column"] == "header__change_seq"


def test_kafka_and_salesforce_objects(settings):
    source_types.add_system(settings, D, "payment_events", "kafka")
    kafka = source_types.draft_object(settings, D, "payment_events", "payment_event",
                                      {"topic": "payments.v1", "value_format": "avro"},
                                      columns=["event_id", "amount"])
    assert kafka["valid"] and kafka["spec"]["source"]["topic"] == "payments.v1"
    assert kafka["spec"]["freshness_tier"] == "near_real_time"

    source_types.add_system(settings, D, "crm", "salesforce")
    bulk = source_types.draft_object(settings, D, "crm", "crm_account",
                                     {"api": "bulk_api", "sobject": "Account", "extract": "incremental"},
                                     columns=["Id", "Name"], key=["Id"])
    assert bulk["valid"], bulk["errors"]
    assert bulk["spec"]["source"]["watermark_column"] == "system_modstamp"
    assert bulk["spec"]["columns"][-1]["source"] == "SystemModstamp"
    pubsub = source_types.draft_object(settings, D, "crm", "crm_opportunity_events",
                                       {"api": "pubsub_api", "sobject": "Opportunity"}, columns=["Id"])
    assert pubsub["spec"]["source"]["channel"] == "/data/OpportunityChangeEvent"
    with pytest.raises(source_types.SourceTypeError, match="flow_name"):  # an existing flow is named
        source_types.draft_object(settings, D, "crm", "crm_case", {"api": "appflow", "sobject": "Case",
                                                                   "appflow": {"flow": "existing",
                                                                               "landing_prefix": "crm/case"}},
                                  columns=["Id"])
    spec = publish(settings, bulk)
    assert catalog.source_details(spec)["api"] == "bulk_api"


def test_draft_refusals(settings):
    with pytest.raises(source_types.SourceTypeError, match="sample file or from importing"):
        source_types.draft_object(settings, D, "adyen", "x_obj", {}, columns=["a"])
    with pytest.raises(source_types.SourceTypeError, match="columns"):
        source_types.draft_object(settings, D, "fin", "x_obj", {}, columns=[])
    with pytest.raises(source_types.SourceTypeError, match="key columns"):
        source_types.draft_object(settings, D, "fin", "x_obj", {}, columns=["a"], key=["b"])
    with pytest.raises(source_types.SourceTypeError, match="jdbc"):
        source_types.add_system(settings, D, "db2", "jdbc")


def test_api_source_types_add_system_and_onboard(client, settings):
    assert len(client.get("/api/source-types").json()) == 8
    r = client.post(f"/api/domains/{D}/source-systems", json={"name": "events", "connector": "kafka"})
    assert r.status_code == 200 and r.json()["methods"][0]["connection_ref"] == "PRISM_EVENTS_URL"
    r = client.post("/api/onboard/connector", json={"domain": D, "system": "events", "object": "events_payment",
                                                    "source": {"topic": "payments"}, "columns": ["id", "amount"]})
    assert r.status_code == 200 and r.json()["spec"]["source"]["connector"] == "kafka"
    r = client.post("/api/onboard/connector", json={"domain": D, "system": "events", "object": "bad_obj",
                                                    "source": {}, "columns": ["id"]})
    assert r.status_code == 422 and "topic" in r.json()["detail"].lower()


def test_system_names_must_name_the_business_system_not_the_method(settings):
    from prism.core import jdbc_source
    from prism.core.spec import method_only_name

    assert method_only_name("jdbc_extract_system") and method_only_name("cdc_feed") and method_only_name("files")
    assert method_only_name("erp_core") is None and method_only_name("bank_gateway") is None
    with pytest.raises(source_types.SourceTypeError, match="names the ingestion method"):
        source_types.add_system(settings, D, "kafka_feed", "kafka")
    with pytest.raises(jdbc_source.SourceError, match="names the ingestion method"):
        jdbc_source.add_system(settings, D, "jdbc_extract", use_sample_db=True)
    check = domains.preview(settings, {"domain": "ops", "owner": "o",
                                       "source_systems": [{"name": "csv_files", "connector": "file_csv"}]})
    assert not check["valid"] and check["errors"][0]["loc"] == ["source_systems", "0", "name"]


def _qlik_sample(settings, tmp_path, which="changes"):
    from data.synthetic import qlik_cdc
    from prism.core import onboard

    path = qlik_cdc.write_files(tmp_path / "qlik")[which]
    return path, onboard.save_sample(settings, path.name, path.read_bytes())


def test_a_qlik_change_file_profiles_into_a_valid_draft(settings, tmp_path):
    """Profiling a Qlik __ct sample used to fail: header__change_oper became header_change_oper, so
    source.op_column named an unknown column."""
    _, sample = _qlik_sample(settings, tmp_path)
    draft = source_types.draft_object(settings, D, "fin", "payment_changes", {}, sample_id=sample["id"])
    assert draft["valid"], draft["errors"]
    spec = draft["spec"]
    cols = {c["name"]: c for c in spec["columns"]}
    headers = [c for c in spec["columns"] if c["source"].startswith("header__")]
    assert headers and all(c["name"] == c["source"] for c in headers)  # Qlik's names, as the seeded spec keeps them
    src = spec["source"]
    assert (src["op_column"], src["sequence_column"]) == ("header__change_oper", "header__change_seq")
    assert src["timestamp_column"] == "header__timestamp" and src["header_prefix"] == "header__"
    # A 35-digit change sequence is text, not bigint; header columns other than op and sequence are optional
    assert cols["header__change_seq"]["type"] == "string" and cols["header__change_seq"]["required"]
    assert cols["header__change_mask"]["required"] is False
    # The key is the table's own column, not the per-change sequence and operation
    assert spec["key"] == ["payment_id"] and cols["payment_id"]["required"]


def test_a_drafted_qlik_object_loads_its_change_files(settings, tmp_path):
    from prism.connectors.file_csv import land_file
    from prism.connectors.file_csv.connector import hashed_columns

    path, sample = _qlik_sample(settings, tmp_path, "initial")
    draft = source_types.draft_object(settings, D, "fin", "payment_changes", {}, sample_id=sample["id"])
    spec = publish(settings, draft)
    assert not any(n.startswith("header__") for n in hashed_columns(spec))
    land_file(settings, spec, path)
    run = catalog.run_object(settings, spec)[0]
    assert run["status"] == "succeeded", run["message"]


def test_header_columns_stay_out_of_the_hash_even_when_renamed(settings):
    from prism.connectors.file_csv.connector import hashed_columns

    spec = catalog.load_object(settings, D, "payment_in_transit")
    data = spec.model_dump(mode="json")
    for c in data["columns"]:
        if c["name"] == "header__change_mask":
            c["name"] = "change_mask"
    from prism.core.spec import ObjectSpec

    assert "change_mask" not in hashed_columns(ObjectSpec.model_validate(data))
