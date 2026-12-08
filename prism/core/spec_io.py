"""Load specs from YAML and write them back with a canonical writer (fixed key order, one column per line)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import yaml

from prism.core.spec import DomainSpec, ObjectSpec


class _FlowDict(dict):
    """A mapping written on one line, used for columns."""


class _CanonicalDumper(yaml.SafeDumper):
    pass


def _represent_flow(dumper: yaml.SafeDumper, data: _FlowDict) -> yaml.Node:
    return dumper.represent_mapping("tag:yaml.org,2002:map", data.items(), flow_style=True)


def _represent_dict(dumper: yaml.SafeDumper, data: dict) -> yaml.Node:
    return dumper.represent_mapping("tag:yaml.org,2002:map", data.items(), flow_style=False)


def _represent_str(dumper: yaml.SafeDumper, data: str) -> yaml.Node:
    # Quote strings that contain spaces, brackets or YAML specials so headers stay readable and safe.
    style = None
    if data == "" or any(ch in data for ch in " ()[]{}:#,*&!|>'\"%@`^$\\") or data.lower() in {
        "yes", "no", "true", "false", "on", "off", "null", "~",
    }:
        style = '"'
    return dumper.represent_scalar("tag:yaml.org,2002:str", data, style=style)


_CanonicalDumper.add_representer(_FlowDict, _represent_flow)
_CanonicalDumper.add_representer(dict, _represent_dict)
_CanonicalDumper.add_representer(str, _represent_str)


# The libyaml parser reads the same YAML several times faster than the pure Python one; pages read every spec of
# a domain. PyYAML wheels ship it; without it the pure Python loader is used.
_SafeLoader = getattr(yaml, "CSafeLoader", yaml.SafeLoader)


def safe_load(text: str) -> Any:
    return yaml.load(text, Loader=_SafeLoader)  # noqa: S506 - a safe loader


def _load_yaml(text: str) -> dict[str, Any]:
    data = safe_load(text)
    if not isinstance(data, dict):
        raise ValueError("spec YAML must be a mapping at the top level")
    return data


def load_object_spec(path: str | Path) -> ObjectSpec:
    return ObjectSpec.model_validate(_load_yaml(Path(path).read_text(encoding="utf-8")))


def load_domain_spec(path: str | Path) -> DomainSpec:
    return DomainSpec.model_validate(_load_yaml(Path(path).read_text(encoding="utf-8")))


def parse_object_spec(text: str) -> ObjectSpec:
    return ObjectSpec.model_validate(_load_yaml(text))


def _clean(data: Any) -> Any:
    if isinstance(data, dict):
        return {k: _clean(v) for k, v in data.items() if v is not None and v != []}
    if isinstance(data, list):
        return [_clean(v) for v in data]
    return data


def dump_object_spec(spec: ObjectSpec) -> str:
    """Canonical YAML: model field order, None values left out, each column on one line."""
    data = _clean(spec.model_dump(mode="json"))
    columns = []
    for c in data["columns"]:
        if c.get("required") is False:
            c.pop("required")
        columns.append(_FlowDict(c))
    data["columns"] = columns
    if "key" in data:
        data["key"] = _flow_list(data["key"])
    tests = data.get("tests", {})
    if "generated" in tests:
        tests["generated"] = _flow_list(tests["generated"])
    return yaml.dump(data, Dumper=_CanonicalDumper, sort_keys=False, allow_unicode=True, width=1000)


def dump_domain_spec(spec: DomainSpec) -> str:
    data = _clean(spec.model_dump(mode="json"))
    return yaml.dump(data, Dumper=_CanonicalDumper, sort_keys=False, allow_unicode=True, width=1000)


class _FlowList(list):
    pass


def _flow_list(items: list) -> _FlowList:
    return _FlowList(items)


_CanonicalDumper.add_representer(
    _FlowList,
    lambda d, data: d.represent_sequence("tag:yaml.org,2002:seq", data, flow_style=True),
)


def json_schema() -> dict[str, Any]:
    """JSON Schema of the object and domain spec models, for form hints in the UI."""
    return {
        "object_spec": ObjectSpec.model_json_schema(),
        "domain_spec": DomainSpec.model_json_schema(),
    }


def json_schema_text() -> str:
    return json.dumps(json_schema(), indent=2, sort_keys=True)
