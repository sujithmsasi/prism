import copy

import pytest
import yaml
from pydantic import ValidationError

from prism.core.spec import DomainSpec, ObjectSpec, parse_type
from prism.core.spec_io import (
    dump_domain_spec, dump_object_spec, json_schema, load_domain_spec, parse_object_spec,
)
from tests.conftest import REPO, SPEC_PATH


def _raw():
    return yaml.safe_load(SPEC_PATH.read_text(encoding="utf-8"))


def test_adyen_spec_validates(spec):
    assert spec.object == "adyen_settlement_detail"
    assert spec.table_name == "fin_adyen_settlement_detail"
    assert len(spec.columns) == 23
    assert spec.column("batch_number").type == "int"
    assert spec.column("creation_ts").time_zone_from == "time_zone"
    assert spec.tests.business[0].status == "to_confirm"


def test_domain_spec_validates():
    domain = load_domain_spec(REPO / "specs" / "finance_accounting" / "_domain.yaml")
    assert [s.name for s in domain.source_systems] == ["adyen", "aps", "bank_gateway", "customer_mdm", "fin", "treasury"]
    assert [s.connectors for s in domain.source_systems] == [["file_csv"], ["jdbc"], ["file_csv"], ["file_json"], ["cdc"], ["cdc"]]


@pytest.mark.parametrize("type_name,expected", [
    ("string", ("string", None, None)),
    ("decimal(18,2)", ("decimal", 18, 2)),
    ("decimal(18, 8)", ("decimal", 18, 8)),
    ("timestamp", ("timestamp", None, None)),
])
def test_parse_type(type_name, expected):
    assert parse_type(type_name) == expected


@pytest.mark.parametrize("bad", ["float", "decimal(40,2)", "decimal(2,4)", "varchar"])
def test_parse_type_rejects(bad):
    with pytest.raises(ValueError):
        parse_type(bad)


@pytest.mark.parametrize("mutate,message", [
    (lambda d: d["columns"][0].update(name="Company Account"), "snake_case"),
    (lambda d: d["columns"][0].update(type="float"), "unknown type"),
    (lambda d: d.update(key=["nope"]), "key columns not in columns"),
    (lambda d: d.update(key=["psp_reference"]), "at least one key column must be required"),
    (lambda d: d["columns"].append(dict(d["columns"][0])), "duplicate column names"),
    (lambda d: d["columns"][0].update(pattern="(["), "regular expression"),
    (lambda d: d["columns"][0].update(time_zone_from="time_zone"), "only allowed on timestamp"),
    (lambda d: d.update(surprise=1), "Extra inputs"),
    (lambda d: d["tests"].update(generated=["made_up"]), "generated"),
])
def test_invalid_specs_are_rejected(mutate, message):
    data = copy.deepcopy(_raw())
    mutate(data)
    with pytest.raises(ValidationError, match=message):
        ObjectSpec.model_validate(data)


def test_round_trip_gives_the_same_model(spec):
    text = dump_object_spec(spec)
    again = parse_object_spec(text)
    assert again == spec
    assert dump_object_spec(again) == text


def test_committed_spec_is_canonical(spec):
    assert SPEC_PATH.read_text(encoding="utf-8") == dump_object_spec(spec)


def test_writer_puts_each_column_on_one_line(spec):
    lines = dump_object_spec(spec).splitlines()
    column_lines = [line for line in lines if line.startswith("- {name:")]
    assert len(column_lines) == len(spec.columns)


def test_domain_round_trip():
    domain = load_domain_spec(REPO / "specs" / "finance_accounting" / "_domain.yaml")
    assert DomainSpec.model_validate(yaml.safe_load(dump_domain_spec(domain))) == domain


def test_json_schema_export():
    schema = json_schema()
    assert "columns" in schema["object_spec"]["properties"]
    assert "source_systems" in schema["domain_spec"]["properties"]
