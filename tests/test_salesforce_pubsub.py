"""Run now on Salesforce Pub/Sub API objects listens to the change event channel for a short window (D121): the
demo org's stand-in subscriber, the apply rules (read changed records again by Id, close deletes, keep the replay id),
and the gRPC subscriber against an in-process Pub/Sub server built from the same messages."""

import io
import json

import pytest

from prism.connectors.salesforce import forget_tokens
from prism.connectors.salesforce import pubsub
from prism.connectors.salesforce.mock_org import demo_org, reset_demo_org
from prism.core import catalog, salesforce_pubsub, salesforce_source, source_types
from prism.core.ledger import Ledger

D = "finance_accounting"
REF = "PRISM_CRM_URL"


@pytest.fixture(autouse=True)
def _clean(monkeypatch):
    monkeypatch.setenv(REF, "")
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


def imported(settings, name="Account"):
    salesforce_source.import_objects(settings, D, "crm", [{"name": name, "api": "pubsub_api"}], publish=True)
    return catalog.load_object(settings, D, salesforce_source.column_name(name))


def current(settings, spec):
    from prism.engine.local_iceberg import LocalIcebergEngine

    flag, cur = settings.scd2_flags["current"], settings.scd2("is_current")
    return [r for r in LocalIcebergEngine(settings).read_table(spec, "datalake") if r.get(cur) in (None, flag)]


# Apply rules --------------------------------------------------------------------------------------------------------

def ev(n, kind, *ids):
    return pubsub.ChangeEvent(replay_id=n.to_bytes(8, "big"), change_type=kind, entity="Account", record_ids=list(ids))


def test_last_change_per_record_wins_and_overflow_is_flagged():
    a, b, c = "001Mk0000000000001", "001Mk0000000000002", "001Mk0000000000003"
    last, overflow, counts = salesforce_pubsub.final_changes([
        ev(1, "CREATE", a), ev(2, "UPDATE", a, b), ev(3, "DELETE", b), ev(4, "UNDELETE", b), ev(5, "GAP_DELETE", c),
        ev(6, "GAP_OVERFLOW"), ev(7, "UPDATE", "not an id!")])
    assert last == {a: "upsert", b: "upsert", c: "delete"}
    assert overflow and counts["UPDATE"] == 2 and counts["GAP_OVERFLOW"] == 1


# Run now on the demo org ---------------------------------------------------------------------------------------------

def test_pubsub_objects_run_locally_with_listen_options(crm):
    spec = imported(crm)
    assert catalog.runs_locally(spec)
    opts = {o["value"]: o for o in catalog.run_options(crm, spec)}
    assert set(opts) == {"listen", "listen_5", "pull_full", "demo_listen"}
    assert opts["listen"]["hint"].startswith("Starts now")


def test_initial_pull_then_a_listen_loads_changes_and_deletes(crm):
    spec = imported(crm)
    first = catalog.run_object(crm, spec, sample="pull_full")
    assert first[-1]["status"] == "succeeded" and first[-1]["rows"]["file"] == 25
    assert len(current(crm, spec)) == 25

    out = catalog.run_object(crm, spec, sample="demo_listen")
    r = out[-1]
    assert r["status"] == "succeeded", r
    info = r["salesforce"]
    assert info["events"] == 7 and info["by_type"] == {"UPDATE": 4, "CREATE": 2, "DELETE": 1}
    assert r["rows"]["file"] == 6  # 3 changed, 2 new, 1 touched; the deleted record is not read again
    assert r["rows"]["datalake_deleted"] == 1
    stored = next(x for x in Ledger(crm.warehouse).runs() if x["batch_id"] == r["batch_id"])
    assert stored["rows"]["datalake_deleted"] == 1  # the Runs tab shows the closed record too
    assert r["rows"]["datalake_skipped"] == 1  # the touched record adds no version
    assert len(current(crm, spec)) == 26
    assert salesforce_pubsub.replay_id(crm, spec) == demo_org().tip()

    again = catalog.run_object(crm, spec)  # after the stored replay id: nothing new
    assert again[0]["status"] == "skipped_already_loaded" and again[0]["message"] == "no change events in the window"


def test_demo_listen_after_an_app_restart_still_hears_the_changes(crm):
    spec = imported(crm)
    catalog.run_object(crm, spec, sample="pull_full")
    catalog.run_object(crm, spec, sample="demo_listen")
    reset_demo_org()  # the demo org lives in memory: a restart starts its event numbers again
    out = catalog.run_object(crm, spec, sample="pull_full")
    out = catalog.run_object(crm, spec, sample="demo_listen")
    assert out[-1]["status"] == "succeeded", out
    assert out[-1]["salesforce"]["events"] == 7


def test_a_listen_with_only_deletes_records_a_run(crm):
    spec = imported(crm)
    catalog.run_object(crm, spec, sample="pull_full")
    start = demo_org().tip()
    rid = next(iter(demo_org().records("Account")))
    demo_org().delete("Account", rid)
    salesforce_pubsub._save_replay(crm, spec, start, "seed")
    out = catalog.run_object(crm, spec, sample="listen")
    assert out[-1]["status"] == "succeeded" and out[-1]["rows"] == {"file": 0, "datalake_deleted": 1}
    assert len(current(crm, spec)) == 24
    assert any(r.get("batch_id", "").endswith("_deletes") for r in Ledger(crm.warehouse).runs())


def test_a_record_changed_then_purged_before_the_read_is_closed(crm):
    spec = imported(crm)
    catalog.run_object(crm, spec, sample="pull_full")
    start = demo_org().tip()
    rid = next(iter(demo_org().records("Account")))
    demo_org().update("Account", rid, Name="Renamed")
    demo_org().purge("Account", rid)
    salesforce_pubsub._save_replay(crm, spec, start, "seed")
    out = catalog.run_object(crm, spec)
    assert out[-1]["rows"]["datalake_deleted"] == 1
    assert len(current(crm, spec)) == 24


def test_a_channel_not_selected_for_cdc_is_explained(crm):
    salesforce_source.import_objects(crm, D, "crm", [{"name": "Contact", "api": "pubsub_api"}], publish=True)
    spec = catalog.load_object(crm, D, "contact")
    data = spec.model_dump(mode="json", exclude_none=True)
    data["source"]["channel"] = "/data/PaymentChangeEvent"
    from prism.core.spec import ObjectSpec

    with pytest.raises(salesforce_pubsub.ListenError, match="Change Data Capture and add Payment"):
        catalog.run_object(crm, ObjectSpec.model_validate(data))


def test_unknown_option_is_refused(crm):
    spec = imported(crm)
    with pytest.raises(catalog.NotFound):
        catalog.run_object(crm, spec, sample="pull_keys")


# gRPC subscriber ----------------------------------------------------------------------------------------------------

SCHEMA = {"type": "record", "name": "AccountChangeEvent", "namespace": "com.sforce.eventbus", "fields": [
    {"name": "ChangeEventHeader", "type": {"type": "record", "name": "ChangeEventHeader", "fields": [
        {"name": "entityName", "type": "string"}, {"name": "recordIds", "type": {"type": "array", "items": "string"}},
        {"name": "changeType", "type": "string"}, {"name": "commitTimestamp", "type": "long"}]}},
    {"name": "Name", "type": ["null", "string"], "default": None}]}


def test_grpc_subscriber_talks_to_a_pubsub_server():
    grpc = pytest.importorskip("grpc")
    fastavro = pytest.importorskip("fastavro")
    from concurrent import futures

    m = pubsub.messages()
    parsed = fastavro.parse_schema(SCHEMA)

    def payload(n):
        buf = io.BytesIO()
        fastavro.schemaless_writer(buf, parsed, {"ChangeEventHeader": {
            "entityName": "Account", "recordIds": [f"001Mk{n:013d}"], "changeType": "UPDATE",
            "commitTimestamp": 1765300000000 + n}, "Name": f"Account {n}"})
        return buf.getvalue()

    seen = {}

    def subscribe(requests, context):
        seen["metadata"] = dict(context.invocation_metadata())
        first = next(requests)
        seen["first"] = first
        events = [m["ConsumerEvent"](event=m["ProducerEvent"](id=f"e{n}", schema_id="s1", payload=payload(n)),
                                     replay_id=n.to_bytes(8, "big")) for n in (1, 2)]
        yield m["FetchResponse"](events=events, latest_replay_id=(2).to_bytes(8, "big"), pending_num_requested=98)
        yield m["FetchResponse"](latest_replay_id=(3).to_bytes(8, "big"), pending_num_requested=98)  # keepalive

    def get_schema(request, context):
        return m["SchemaInfo"](schema_json=json.dumps(SCHEMA), schema_id=request.schema_id)

    handler = grpc.method_handlers_generic_handler("eventbus.v1.PubSub", {
        "Subscribe": grpc.stream_stream_rpc_method_handler(subscribe, request_deserializer=m["FetchRequest"].FromString,
                                                           response_serializer=lambda x: x.SerializeToString()),
        "GetSchema": grpc.unary_unary_rpc_method_handler(get_schema, request_deserializer=m["SchemaRequest"].FromString,
                                                         response_serializer=lambda x: x.SerializeToString())})
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    server.add_generic_rpc_handlers((handler,))
    port = server.add_insecure_port("127.0.0.1:0")
    server.start()
    try:
        sub = pubsub.GrpcSubscriber("token-1", "https://example.my.salesforce.com", "00Dmock",
                                    endpoint=f"127.0.0.1:{port}", secure=False)
        heard = sub.listen("/data/AccountChangeEvent", (7).to_bytes(8, "big"), 1.5)
        sub.close()
    finally:
        server.stop(None)
    assert seen["metadata"]["accesstoken"] == "token-1" and seen["metadata"]["tenantid"] == "00Dmock"
    assert seen["first"].replay_preset == pubsub.CUSTOM and seen["first"].replay_id == (7).to_bytes(8, "big")
    assert [e.record_ids for e in heard.events] == [["001Mk0000000000001"], ["001Mk0000000000002"]]
    assert heard.events[0].change_type == "UPDATE" and heard.events[1].fields["Name"] == "Account 2"
    assert heard.latest_replay_id == (3).to_bytes(8, "big")  # the keepalive's id is kept


def test_grpc_errors_are_explained():
    assert "Selected Entities" in pubsub.explain("NOT_FOUND", "topic not found", "/data/AccountChangeEvent")
    assert "3 days" in pubsub.explain("INVALID_ARGUMENT", "replay id is invalid", "/data/AccountChangeEvent")
    assert "7443" in pubsub.explain("UNAVAILABLE", "connect failed", "/data/AccountChangeEvent")


def test_missing_libraries_name_the_extra(monkeypatch):
    import builtins

    real = builtins.__import__

    def no_grpc(name, *a, **k):
        if name == "grpc" or name.startswith("grpc."):
            raise ImportError(name)
        return real(name, *a, **k)

    monkeypatch.setattr(builtins, "__import__", no_grpc)
    with pytest.raises(pubsub.PubSubUnavailable, match=r"salesforce-pubsub"):
        pubsub.GrpcSubscriber("t", "https://x", "00D")
