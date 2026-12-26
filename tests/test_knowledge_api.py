"""The routes of the knowledge notes (D221). They only call prism/core/knowledge.py."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app

from test_knowledge import ROW, ROW_ID, SOURCE


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))


def sign_in(client):
    assert client.post("/api/auth/login", json={"username": "engineer", "password": "prism"}).status_code == 200
    return client.get("/api/auth/me").json()["user"]["name"]


def test_a_note_goes_from_draft_to_approved_to_retired(client):
    """A8, A9 and A13."""
    assert client.get("/api/knowledge").json()["notes"] == []
    saved = client.put("/api/knowledge/note", json={"values": {**ROW, "source": {"title": None}}})
    assert saved.status_code == 200 and saved.json()["id"] == ROW_ID
    refused = client.post("/api/knowledge/approve", json={"id": ROW_ID})
    assert refused.status_code == 422 and refused.json()["detail"] == "Sign in before you approve a note"
    name = sign_in(client)
    refused = client.post("/api/knowledge/approve", json={"id": ROW_ID})
    assert refused.status_code == 422 and refused.json()["detail"] == "Write where this comes from before you approve it"
    assert client.put("/api/knowledge/note", json={"id": ROW_ID, "values": ROW}).json()["draft"]["written_by"] == name
    assert client.get("/api/knowledge/search", params={"q": "entry"}).json() == []
    found = client.get("/api/knowledge/search", params={"q": "entry", "every_state": "true", "limit": 500}).json()
    assert [(h["id"], h["status"]) for h in found] == [(ROW_ID, "draft")]  # the Knowledge page finds drafts too
    stale = client.post("/api/knowledge/approve", json={"id": ROW_ID, "seen": "000000000000"})
    assert stale.status_code == 422 and "changed after you opened it" in stale.json()["detail"]
    note = client.post("/api/knowledge/approve", json={"id": ROW_ID, "seen": found[0]["hash"]}).json()["note"]
    assert note["status"] == "approved" and note["approved_by"] == name
    hits = client.get("/api/knowledge/search", params={"q": "entry", "system": "adyen"}).json()
    assert [h["id"] for h in hits] == [ROW_ID] and hits[0]["source"] == SOURCE
    assert client.get("/api/knowledge/note", params={"id": ROW_ID}).json()["note"]["text"] == ROW["text"]
    assert client.post("/api/knowledge/retire", json={"id": ROW_ID, "reason": " "}).status_code == 422
    retired = client.post("/api/knowledge/retire", json={"id": ROW_ID, "reason": "The report changed."}).json()["note"]
    assert retired["status"] == "retired" and retired["retire_reason"] == "The report changed."
    assert client.get("/api/knowledge/search", params={"q": "entry"}).json() == []
    seen = client.get("/api/knowledge").json()
    assert seen["counts"] == {"approved": 0, "draft": 0, "retired": 1} and seen["notes"][0]["status"] == "retired"
    assert seen["limits"] == {"title": 120, "text": 4000}


def test_a_draft_is_discarded_and_a_missing_note_is_not_found(client):
    client.put("/api/knowledge/note", json={"values": ROW})
    assert client.delete("/api/knowledge/draft", params={"id": ROW_ID}).status_code == 200
    assert client.get("/api/knowledge/note", params={"id": ROW_ID}).status_code == 404
    assert client.get("/api/knowledge/note", params={"id": "../../etc/passwd"}).status_code == 404
    assert client.post("/api/knowledge/approve", json={"id": "payments/none"}).status_code == 404
    assert client.delete("/api/knowledge/draft", params={"id": ROW_ID}).status_code == 404


def test_the_starter_notes_are_added_from_the_page(client):
    """A1."""
    sign_in(client)
    seen = client.post("/api/knowledge/starter", json={"area": "payments"})
    assert seen.status_code == 200 and seen.json()["counts"]["draft"] == 10
    assert client.post("/api/knowledge/starter", json={"area": "gardening"}).status_code == 422
