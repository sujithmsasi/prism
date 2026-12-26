"""Who wrote each worked example (D162). The agent that drafts a model can also write the example rows that check
it, and both can share one misreading of the spec. Each example records who wrote it, Verify marks a line that only
the agent's own unread examples check, and a person can read such an example and say its rows are right."""

from __future__ import annotations

import json

import pytest

from prism.core import change_requests as cr
from prism.core import llm, modelling, request_delivery
from prism.core.model_spec import ModelExample
from test_requests import D, _to_verify_on_card_transaction

EXAMPLE = {"name": "refund_is_negative", "description": "A refund of 25.50 gives -25.50.",
           "inputs": {"txn": [{"transaction_id": 1, "transaction_type": "refund", "amount": "25.50", "pan_id": None}]},
           "expect": [{"transaction_id": 1, "signed_amount": "-25.50"}], "match": "exact"}


def _agent_writes(settings, monkeypatch, req, **extra):
    line = next(r for r in req["verify"]["results"] if r["status"] == "not_observed")["id"]
    reply = {"examples": [{**EXAMPLE, "covers": [line], **extra}], "skipped": []}
    monkeypatch.setattr(llm, "status", lambda _l: {"available": True, "reason": None})
    monkeypatch.setattr(llm, "complete", lambda _l, system, messages, max_tokens=0: json.dumps(reply))
    return cr.write_examples(settings, D, req["id"], "engineer"), line


def _line(req, line):
    return next(r for r in req["verify"]["results"] if r["id"] == line)


def test_an_example_records_who_wrote_it_and_who_read_it():  # A1
    ex = ModelExample.model_validate({**EXAMPLE, "covers": ["A1"]})
    assert ex.written_by is None and ex.read_by is None and not ex.independent()
    assert ModelExample.model_validate({**EXAMPLE, "written_by": "person"}).independent()
    assert ModelExample.model_validate({**EXAMPLE, "written_by": "agent", "read_by": "steward"}).independent()
    assert not ModelExample.model_validate({**EXAMPLE, "written_by": "agent"}).independent()
    with pytest.raises(ValueError):
        ModelExample.model_validate({**EXAMPLE, "written_by": "someone"})


def test_examples_the_agent_writes_are_marked_as_the_agents(settings, monkeypatch):  # A2
    req, _ = _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    assert [(e.name, e.written_by, e.read_by) for e in spec.tests.examples] == [("refund_is_negative", "agent", None)]


def test_the_agent_cannot_claim_a_person_wrote_or_read_its_example(settings, monkeypatch):  # A3
    req, line = _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings),
                              written_by="person", read_by="owner")
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    ex = spec.tests.examples[0]
    assert (ex.written_by, ex.read_by) == ("agent", None)
    assert _line(req, line).get("agent_only") == ["refund_is_negative"]


def test_verify_marks_a_line_only_the_agents_example_checks(settings, monkeypatch):  # A4
    req, line = _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    r = _line(req, line)
    assert r["status"] == "passed" and r["agent_only"] == ["refund_is_negative"]
    assert "Only the agent's own example checks this line" in r["message"]
    assert r["agent_examples"][0]["expect"] == [{"transaction_id": 1, "signed_amount": "-25.50"}]
    others = [x for x in req["verify"]["results"] if x["id"] != line]
    assert not any(x.get("agent_only") for x in others)  # key tests and person lines are not examples
    record = req["current"]["test-record"]
    assert "## Checked only by the agent's own examples" in record and line in record


def test_reading_the_example_clears_the_mark_and_keeps_the_reader(settings, monkeypatch):  # A5
    req, line = _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    req = cr.read_example(settings, D, req["id"], "refund_is_negative", "steward")
    r = _line(req, line)
    assert r["status"] == "passed" and not r.get("agent_only") and "Only the agent" not in r["message"]
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    assert (spec.tests.examples[0].written_by, spec.tests.examples[0].read_by) == ("agent", "steward")
    assert any(e["event"] == "read_example" and e["actor"] == "steward" for e in req["timeline"])
    assert "## Checked only by the agent's own examples" not in req["current"]["test-record"]
    with pytest.raises(cr.RequestError, match="already counts as checked by a person"):
        cr.read_example(settings, D, req["id"], "refund_is_negative", "owner")


def test_reading_an_example_needs_verify_and_a_known_example(settings, monkeypatch):  # A6
    req, _ = _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    from prism.core import catalog
    with pytest.raises(catalog.NotFound):
        cr.read_example(settings, D, req["id"], "no_such_example", "steward")


def test_a_rebuild_keeps_who_wrote_and_read_the_examples(settings, monkeypatch):  # A7
    req, _ = _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    cr.read_example(settings, D, req["id"], "refund_is_negative", "steward")
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    kept = request_delivery._keep_examples(settings, D, "card_transaction",
                                           {"tests": {"generated": ["key_unique"]}})
    assert kept["tests"]["examples"][0]["written_by"] == "agent"
    assert kept["tests"]["examples"][0]["read_by"] == "steward"


def test_the_tests_list_says_who_wrote_each_example(settings, monkeypatch):  # A8
    req, _ = _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    spec, _ = modelling.load_model(settings, D, "card_transaction")
    rows = [t for t in request_delivery.tests_for_build(req, spec, []) if t["kind"] == "example"]
    assert rows == [{**rows[0], "written_by": "agent", "read_by": None}]


def test_a_person_written_example_is_not_marked(settings):  # A9
    tests = {"ex": {"name": "ex", "kind": "example", "covers": ["A1"], "status": "passed", "message": "ok",
                    "written_by": "person"}}
    c = {"id": "A1", "text": "t", "how": "person", "check": "look"}
    out = request_delivery._run_checks(None, tests, [c], {})
    assert out[0]["status"] == "passed" and not out[0].get("agent_only")
    tests["ex"]["written_by"] = None  # not recorded: written before D162, so it does not count as a person's
    assert request_delivery._run_checks(None, tests, [c], {})[0]["agent_only"] == ["ex"]


def test_the_api_route_reads_an_example(settings, monkeypatch):  # A10
    from fastapi.testclient import TestClient
    from prism.api.app import create_app
    req, line = _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    client = TestClient(create_app(settings))
    res = client.post(f"/api/domains/{D}/requests/{req['id']}/examples/refund_is_negative/read")
    assert res.status_code == 200, res.text
    assert not _line(res.json(), line).get("agent_only")
    again = client.post(f"/api/domains/{D}/requests/{req['id']}/examples/refund_is_negative/read")
    assert again.status_code == 409


def test_a_client_save_cannot_set_who_wrote_or_read_an_example(settings, monkeypatch):  # A12
    from fastapi.testclient import TestClient
    from prism.api.app import create_app
    _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    client = TestClient(create_app(settings))
    spec = client.get(f"/api/domains/{D}/models/card_transaction").json()["spec"]
    forged = json.loads(json.dumps(spec))
    forged["tests"]["examples"][0].update(written_by="person", read_by="someone")
    assert client.put(f"/api/domains/{D}/models/card_transaction", json={"spec": forged}).status_code == 200
    ex = modelling.load_model(settings, D, "card_transaction")[0].tests.examples[0]
    assert (ex.written_by, ex.read_by) == ("agent", None)  # same rows: the stored marks stay, the forged ones go


def test_changed_or_copied_examples_lose_their_marks(settings, monkeypatch):  # A12
    req, _ = _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    cr.read_example(settings, D, req["id"], "refund_is_negative", "steward")
    data = modelling.load_model(settings, D, "card_transaction")[0].model_dump(exclude_none=True)
    modelling.save_model_from_client(settings, D, data)  # unchanged: the reader stays
    assert modelling.load_model(settings, D, "card_transaction")[0].tests.examples[0].read_by == "steward"
    data["tests"]["examples"][0]["expect"] = [{"transaction_id": 1, "signed_amount": "25.50"}]
    modelling.save_model_from_client(settings, D, data)  # changed rows: nobody has read these
    ex = modelling.load_model(settings, D, "card_transaction")[0].tests.examples[0]
    assert (ex.written_by, ex.read_by) == (None, None)
    copy = modelling.load_model(settings, D, "card_transaction")[0].model_dump(exclude_none=True)
    copy["tests"]["examples"][0].update(written_by="agent", read_by="steward")
    modelling.save_model_from_client(settings, D, {**copy, "model": "card_transaction_copy"})
    ex = modelling.load_model(settings, D, "card_transaction_copy")[0].tests.examples[0]
    assert (ex.written_by, ex.read_by) == (None, None)


def test_the_marks_survive_the_model_yaml(settings, monkeypatch):  # A1
    _agent_writes(settings, monkeypatch, _to_verify_on_card_transaction(settings))
    spec = modelling.load_model(settings, D, "card_transaction")[0]
    text = modelling.dump_model(spec)
    assert "written_by: agent" in text
    import yaml
    from prism.core.model_spec import ModelSpec
    again = ModelSpec.model_validate(yaml.safe_load(text))
    assert again.tests.examples[0].written_by == "agent"
