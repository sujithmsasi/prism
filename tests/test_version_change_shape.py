"""A version's change always reaches the UI as {kind, breaking, compatible} (D131).

Renaming a seeded source system once wrote a plain note as the change; the Versions card spread
`change.breaking` and the page crashed with "breaking is not iterable"."""

import json

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.core import catalog, lifecycle, system_renames

D = "finance_accounting"
OBJ = "eft_payment_instruction"


@pytest.fixture
def client(settings, tmp_path):
    return TestClient(create_app(settings, web_dist=tmp_path / "no-dist"), raise_server_exceptions=False)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        (None, None),
        ("source system renamed", {"kind": "compatible", "breaking": [], "compatible": ["source system renamed"]}),
        ("", {"kind": "none", "breaking": [], "compatible": []}),
        ({"kind": "breaking", "breaking": "column dropped"},
         {"kind": "breaking", "breaking": ["column dropped"], "compatible": []}),
        ({"kind": "compatible", "breaking": None, "compatible": ["a", "b"]},
         {"kind": "compatible", "breaking": [], "compatible": ["a", "b"]}),
        ({"breaking": False, "compatible": ["x"]}, {"kind": "compatible", "breaking": [], "compatible": ["x"]}),
        ({}, {"kind": "none", "breaking": [], "compatible": []}),
    ],
)
def test_change_record_has_one_shape(raw, expected):
    assert lifecycle.change_record(raw) == expected


def test_renaming_a_seeded_system_writes_a_change_with_lists(settings, client):
    spec = catalog.load_object(settings, D, OBJ)
    old = spec.source.system
    system_renames.rename_system(settings, D, old, "eft")

    versions = client.get(f"/api/objects/{D}/{OBJ}").json()["versions"]
    ui = [v for v in versions if v["source"] == "ui"]
    assert ui, versions
    change = ui[0]["change"]
    assert change["kind"] == "compatible" and change["breaking"] == []
    assert change["compatible"] == [f"source system renamed: {old} to eft"]


def test_a_version_saved_with_a_plain_note_reads_as_lists(settings, client):
    """Workspaces renamed before the fix keep their v<N>.json: reading them must not break the object page."""
    spec = catalog.load_object(settings, D, OBJ)
    version = lifecycle.publish_local(settings, spec.model_dump(mode="json"), spec,
                                      {"change": "source system renamed", "renamed_system": {"a": "b"}})
    meta_path = lifecycle._published_dir(settings, D, OBJ) / f"v{version}.json"
    assert json.loads(meta_path.read_text(encoding="utf-8"))["change"] == "source system renamed"

    r = client.get(f"/api/objects/{D}/{OBJ}")
    assert r.status_code == 200, r.text
    latest = next(v for v in r.json()["versions"] if v["version"] == version)
    assert latest["change"] == {"kind": "compatible", "breaking": [], "compatible": ["source system renamed"]}
