"""Listen to a Salesforce Pub/Sub API channel for a short window (D121).

The Pub/Sub API is gRPC (`eventbus.v1.PubSub` at api.pubsub.salesforce.com:7443) with Avro-encoded event payloads.
Its libraries are the optional extra `salesforce-pubsub` (grpcio, protobuf, fastavro), imported only here and only
when a listen starts, so a normal install never needs them.

The messages are built at run time from the fields of Salesforce's published `pubsub_api.proto` (only the ones the
Subscribe and GetSchema calls use), so no generated code is kept in the repository and no proto compiler is needed.

A listen sends one FetchRequest (LATEST, or CUSTOM after a stored replay id), asks for more as each batch arrives, and
stops when the window ends. Each event's Avro payload is decoded with its schema (fetched once per schema id), and
its ChangeEventHeader gives the change type, the record Ids and the commit time. What the event says changed is not
used: the caller reads the records again by Id, which avoids decoding Salesforce's changed-field bitmaps and applying
partial images.
"""

from __future__ import annotations

import base64
import io
import json
import queue
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

DEFAULT_ENDPOINT = "api.pubsub.salesforce.com:7443"
BATCH = 100  # the most events one FetchRequest may ask for
INSTALL_HINT = 'install the Pub/Sub extra first: pip install -e ".[salesforce-pubsub]"'
UPSERT_TYPES = {"CREATE", "UPDATE", "UNDELETE", "GAP_CREATE", "GAP_UPDATE", "GAP_UNDELETE"}
DELETE_TYPES = {"DELETE", "GAP_DELETE"}
OVERFLOW_TYPE = "GAP_OVERFLOW"


class PubSubError(RuntimeError):
    """The listen could not start or stopped; the message is safe to show."""


class PubSubUnavailable(PubSubError):
    """The optional Pub/Sub libraries are not installed."""


@dataclass
class ChangeEvent:
    replay_id: bytes
    change_type: str
    entity: str
    record_ids: list[str]
    commit_ms: int = 0
    fields: dict[str, Any] = field(default_factory=dict)


@dataclass
class ListenResult:
    events: list[ChangeEvent]
    latest_replay_id: bytes | None
    seconds: float


class Subscriber(Protocol):
    def listen(self, topic: str, replay_id: bytes | None, seconds: float) -> ListenResult: ...


def encode_replay(replay_id: bytes | None) -> str | None:
    return base64.b64encode(replay_id).decode("ascii") if replay_id else None


def decode_replay(text: str | None) -> bytes | None:
    return base64.b64decode(text) if text else None


def from_payload(replay_id: bytes, payload: dict[str, Any]) -> ChangeEvent:
    header = payload.get("ChangeEventHeader") or {}
    return ChangeEvent(replay_id=replay_id, change_type=str(header.get("changeType") or ""),
                       entity=str(header.get("entityName") or ""),
                       record_ids=[str(i) for i in header.get("recordIds") or []],
                       commit_ms=int(header.get("commitTimestamp") or 0),
                       fields={k: v for k, v in payload.items() if k != "ChangeEventHeader"})


# The proto messages --------------------------------------------------------------------------------------------

# (message, [(field, number, type, label, type_name)]) from pubsub_api.proto, package eventbus.v1
_FIELDS = {
    "EventHeader": [("key", 1, "string"), ("value", 2, "bytes")],
    "ProducerEvent": [("id", 1, "string"), ("schema_id", 2, "string"), ("payload", 3, "bytes"),
                      ("headers", 4, "repeated:EventHeader")],
    "ConsumerEvent": [("event", 1, "ProducerEvent"), ("replay_id", 2, "bytes")],
    "FetchRequest": [("topic_name", 1, "string"), ("replay_preset", 2, "enum:ReplayPreset"), ("replay_id", 3, "bytes"),
                     ("num_requested", 4, "int32"), ("auth_refresh", 5, "string")],
    "FetchResponse": [("events", 1, "repeated:ConsumerEvent"), ("latest_replay_id", 2, "bytes"), ("rpc_id", 3, "string"),
                      ("pending_num_requested", 4, "int32")],
    "SchemaRequest": [("schema_id", 1, "string")],
    "SchemaInfo": [("schema_json", 1, "string"), ("schema_id", 2, "string"), ("rpc_id", 3, "string")],
}
LATEST, EARLIEST, CUSTOM = 0, 1, 2

_messages: dict[str, Any] | None = None


def messages() -> dict[str, Any]:
    """The message classes, built once from _FIELDS."""
    global _messages
    if _messages is not None:
        return _messages
    try:
        from google.protobuf import descriptor_pb2, descriptor_pool, message_factory
    except ImportError as exc:
        raise PubSubUnavailable(f"the Pub/Sub API needs protobuf, grpcio and fastavro: {INSTALL_HINT}") from exc
    f = descriptor_pb2.FieldDescriptorProto
    scalar = {"string": f.TYPE_STRING, "bytes": f.TYPE_BYTES, "int32": f.TYPE_INT32}
    proto = descriptor_pb2.FileDescriptorProto(name="prism_pubsub_api.proto", package="eventbus.v1", syntax="proto3")
    enum = proto.enum_type.add(name="ReplayPreset")
    for name, number in (("LATEST", LATEST), ("EARLIEST", EARLIEST), ("CUSTOM", CUSTOM)):
        enum.value.add(name=name, number=number)
    for msg, fields in _FIELDS.items():
        m = proto.message_type.add(name=msg)
        for name, number, kind in fields:
            label = f.LABEL_REPEATED if kind.startswith("repeated:") else f.LABEL_OPTIONAL
            kind = kind.removeprefix("repeated:")
            if kind in scalar:
                m.field.add(name=name, number=number, type=scalar[kind], label=label)
            elif kind.startswith("enum:"):
                m.field.add(name=name, number=number, type=f.TYPE_ENUM, label=label,
                            type_name=f".eventbus.v1.{kind.removeprefix('enum:')}")
            else:
                m.field.add(name=name, number=number, type=f.TYPE_MESSAGE, label=label, type_name=f".eventbus.v1.{kind}")
    pool = descriptor_pool.DescriptorPool()
    pool.Add(proto)
    _messages = {name: message_factory.GetMessageClass(pool.FindMessageTypeByName(f"eventbus.v1.{name}"))
                 for name in _FIELDS}
    return _messages


# gRPC subscriber ------------------------------------------------------------------------------------------------

class GrpcSubscriber:
    """Subscribe over gRPC with an access token. tenant_id is the org's Id (00D...)."""

    def __init__(self, access_token: str, instance_url: str, tenant_id: str, *, endpoint: str = DEFAULT_ENDPOINT,
                 secure: bool = True):
        try:
            import fastavro  # noqa: F401
            import grpc
        except ImportError as exc:
            raise PubSubUnavailable(f"the Pub/Sub API needs grpcio and fastavro: {INSTALL_HINT}") from exc
        self._grpc = grpc
        self.msgs = messages()
        self.metadata = (("accesstoken", access_token), ("instanceurl", instance_url), ("tenantid", tenant_id))
        # secure=False only for a test server on this machine; Salesforce's endpoint is always TLS
        self.channel = (grpc.secure_channel(endpoint, grpc.ssl_channel_credentials()) if secure
                        else grpc.insecure_channel(endpoint))
        self._schemas: dict[str, Any] = {}

    def close(self) -> None:
        self.channel.close()

    def _schema(self, schema_id: str) -> Any:
        import fastavro

        if schema_id not in self._schemas:
            call = self.channel.unary_unary("/eventbus.v1.PubSub/GetSchema",
                                            request_serializer=lambda m: m.SerializeToString(),
                                            response_deserializer=self.msgs["SchemaInfo"].FromString)
            info = call(self.msgs["SchemaRequest"](schema_id=schema_id), metadata=self.metadata, timeout=30)
            self._schemas[schema_id] = fastavro.parse_schema(json.loads(info.schema_json))
        return self._schemas[schema_id]

    def decode(self, schema_id: str, payload: bytes) -> dict[str, Any]:
        import fastavro

        return fastavro.schemaless_reader(io.BytesIO(payload), self._schema(schema_id))

    def listen(self, topic: str, replay_id: bytes | None, seconds: float) -> ListenResult:
        grpc = self._grpc
        fetch = self.msgs["FetchRequest"]
        requests: queue.Queue = queue.Queue()
        done = threading.Event()

        first = (fetch(topic_name=topic, replay_preset=CUSTOM, replay_id=replay_id, num_requested=BATCH) if replay_id
                 else fetch(topic_name=topic, replay_preset=LATEST, num_requested=BATCH))

        def stream():
            yield first
            while not done.is_set():
                try:
                    yield requests.get(timeout=1)
                except queue.Empty:
                    continue

        call = self.channel.stream_stream("/eventbus.v1.PubSub/Subscribe",
                                          request_serializer=lambda m: m.SerializeToString(),
                                          response_deserializer=self.msgs["FetchResponse"].FromString)
        started = time.monotonic()
        events: list[ChangeEvent] = []
        latest = replay_id
        try:
            for resp in call(stream(), metadata=self.metadata, timeout=seconds):
                if resp.latest_replay_id:
                    latest = bytes(resp.latest_replay_id)
                for ce in resp.events:
                    payload = self.decode(ce.event.schema_id, bytes(ce.event.payload))
                    events.append(from_payload(bytes(ce.replay_id), payload))
                    latest = bytes(ce.replay_id)
                if resp.pending_num_requested == 0:
                    requests.put(fetch(topic_name=topic, num_requested=BATCH))
        except grpc.RpcError as exc:
            if exc.code() != grpc.StatusCode.DEADLINE_EXCEEDED:  # the window ending is the normal stop
                raise PubSubError(explain(exc.code().name, exc.details() or "", topic)) from None
        finally:
            done.set()
        return ListenResult(events, latest, time.monotonic() - started)


def explain(code: str, details: str, topic: str) -> str:
    entity = topic.rsplit("/", 1)[-1].removesuffix("ChangeEvent")
    if code in ("NOT_FOUND", "PERMISSION_DENIED") or "not found" in details.lower():
        return (f"Pub/Sub refused {topic} ({code}: {details}). In Salesforce Setup, open Change Data Capture and add "
                f"{entity or 'the object'} to Selected Entities; the user needs the View All Data or View All for "
                "the object permission too")
    if code == "UNAUTHENTICATED":
        return f"Pub/Sub refused the access token ({details}); sign in with Salesforce again"
    if code == "INVALID_ARGUMENT" and "replay" in details.lower():
        return (f"Pub/Sub no longer has the stored replay id ({details}): events are kept 3 days. Pull the whole "
                "object, then listen again")
    if code == "UNAVAILABLE":
        return f"could not reach the Pub/Sub API ({details}); check that port 7443 is open to api.pubsub.salesforce.com"
    return f"Pub/Sub API: {code}: {details}"
