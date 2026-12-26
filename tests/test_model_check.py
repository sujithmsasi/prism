"""The quick check of a model while it is built: what is wrong, and on which row, with nothing run (D223)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from prism.api.app import create_app
from prism.core import modelling
from prism.core.model_spec import ModelSpec, repeated_names

D = "finance_accounting"


def spec_with(names: list[str], **over):
    spec = {
        "domain": D, "model": "m1", "layer": "base",
        "inputs": [{"ref": "onetimetransaction", "alias": "txn"}],
        "build": {"mode": "mapping", "mapping": {
            "primary": "txn", "joins": [], "filters": [],
            "columns": [{"name": n, "expr": "txn.transaction_id"} for n in names]}},
        "key": ["transaction_id"],
    }
    spec.update(over)
    return spec


def by_path(result) -> dict[str, str]:
    return {e["path"]: e["message"] for e in result["errors"]}


def test_repeated_names_gives_the_places_of_each_name():
    assert repeated_names(["a", "b", "a", "c", "b", "a"]) == {"a": [0, 2, 5], "b": [1, 4]}
    assert repeated_names(["a", "b"]) == {}
    assert repeated_names(["", "", " "]) == {}  # a name not typed yet is its own fault, not a repeat


def test_a_good_model_passes_the_check_and_nothing_is_built(settings, monkeypatch):
    def no_build(*args, **kwargs):
        raise AssertionError("the check must not build the model")

    monkeypatch.setattr(modelling, "_build", no_build)
    assert modelling.check(settings, D, spec_with(["transaction_id", "currency_code"])) == {"ok": True, "errors": []}


def test_the_spec_error_names_the_repeated_columns_and_their_places():
    with pytest.raises(ValidationError) as caught:
        ModelSpec.model_validate(spec_with(["transaction_id", "amount", "currency_code", "amount"]))
    message = modelling.validation_errors(caught.value)[0]["message"]
    assert "amount" in message and "columns 2 and 4" in message
    assert "own name" in message


def test_the_check_points_at_every_row_with_a_repeated_name(settings):
    names = ["transaction_id", "amount", "currency_code", "amount", "currency_code", "amount"]
    result = modelling.check(settings, D, spec_with(names))
    assert result["ok"] is False
    faults = by_path(result)
    assert faults["build.mapping.columns.1.name"] == "Columns 4 and 6 have the same name. Give each column its own name."
    assert faults["build.mapping.columns.3.name"] == "Columns 2 and 6 have the same name. Give each column its own name."
    assert faults["build.mapping.columns.2.name"] == "Column 5 has the same name. Give each column its own name."
    assert set(faults) == {f"build.mapping.columns.{i}.name" for i in (1, 2, 3, 4, 5)}  # no second line for the list


def test_a_wrong_name_and_a_repeated_name_show_together(settings):
    faults = by_path(modelling.check(settings, D, spec_with(["transaction_id", "Amount Paid", "fee", "fee"])))
    assert "snake_case" in faults["build.mapping.columns.1.name"]
    assert "Column 4 has the same name" in faults["build.mapping.columns.2.name"]
    assert "Column 3 has the same name" in faults["build.mapping.columns.3.name"]


def test_the_check_shows_other_faults_of_the_model_too(settings):
    faults = by_path(modelling.check(settings, D, spec_with(["transaction_id"], key=["gone"])))
    assert "not target columns" in faults["spec"]


def test_verify_says_which_names_are_repeated(settings):
    result = modelling.preview(settings, D, spec_with(["transaction_id", "amount", "amount"]))
    assert result["ok"] is False
    assert any("amount" in e["message"] and "columns 2 and 3" in e["message"] for e in result["errors"])


def test_check_api(settings, tmp_path):
    client = TestClient(create_app(settings, web_dist=tmp_path / "no-dist"))
    good = client.post(f"/api/domains/{D}/models/check", json={"spec": spec_with(["transaction_id"])})
    assert good.status_code == 200 and good.json() == {"ok": True, "errors": []}
    bad = client.post(f"/api/domains/{D}/models/check", json={"spec": spec_with(["transaction_id", "transaction_id"])})
    assert bad.status_code == 200
    assert [e["path"] for e in bad.json()["errors"]] == ["build.mapping.columns.0.name", "build.mapping.columns.1.name"]
    assert client.post("/api/domains/nope/models/check", json={"spec": spec_with(["a"])}).status_code == 404
