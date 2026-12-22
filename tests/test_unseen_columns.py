"""A column added by hand that no file has (D190): the editor says so and Approve needs a confirmation."""

import pytest
from fastapi.testclient import TestClient

from prism.api.app import create_app
from prism.connectors.file_csv.connector import land_file
from prism.core import catalog, lifecycle

D, OBJ = "finance_accounting", "adyen_settlement_detail"
NEW = {"name": "load_date_pst", "source": "Load Date", "type": "date"}


def _land(settings, header_extra=""):
    spec = catalog.load_object(settings, D, OBJ)
    header = ",".join([c.source for c in spec.columns] + ([header_extra] if header_extra else []))
    src = settings.root / spec.source.file_pattern.replace("*", "9001")
    src.write_text(header + "\n", encoding="utf-8")
    return land_file(settings, spec, src)


def _draft(settings, column=NEW):
    draft = catalog.start_draft(settings, D, OBJ)
    spec = {**draft["spec"], "columns": [*draft["spec"]["columns"], column]}
    return catalog.save_draft(settings, draft["id"], spec)


@pytest.mark.parametrize("landed", [True, False])
def test_a_column_no_file_has_needs_a_confirmation(settings, landed):
    if landed:
        _land(settings)
    draft = _draft(settings)
    seen = catalog.preview_spec(draft["spec"], catalog.load_object(settings, D, OBJ), settings)
    assert seen["valid"] and seen["unseen"] == [{"name": "load_date_pst", "source": "Load Date"}]
    with pytest.raises(lifecycle.LifecycleError, match="No file PRISM has seen contains Load Date"):
        catalog.approve_draft(settings, draft["id"])
    done = catalog.approve_draft(settings, draft["id"], confirm_unseen=True)
    assert done["status"] == "approved" and done["unseen_confirmed"]["columns"] == ["load_date_pst"]


def test_a_column_that_a_landed_file_has_needs_none(settings):
    _land(settings, "Load Date")
    draft = _draft(settings)
    assert catalog.preview_spec(draft["spec"], catalog.load_object(settings, D, OBJ), settings)["unseen"] == []
    assert catalog.approve_draft(settings, draft["id"])["status"] == "approved"


def test_only_columns_new_to_the_live_spec_are_checked(settings):
    _land(settings)
    live = catalog.load_object(settings, D, OBJ)
    data = {**live.model_dump(mode="json"), "description": "Another text."}
    assert catalog.preview_spec(data, live, settings)["unseen"] == []
    renamed = {**data, "columns": [*data["columns"][:-1], {**data["columns"][-1], "source": "Batch No"}]}
    assert [u["source"] for u in catalog.preview_spec(renamed, live, settings)["unseen"]] == ["Batch No"]


def test_the_api_takes_the_confirmation(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    draft = _draft(settings)
    refused = client.post(f"/api/drafts/{draft['id']}/approve", json={})
    assert refused.status_code == 409 and "Load Date" in refused.json()["detail"]
    assert client.post(f"/api/drafts/{draft['id']}/approve", json={"confirm_unseen": True}).status_code == 200
