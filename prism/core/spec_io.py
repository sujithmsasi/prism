"""Load specs from YAML and write them back with a canonical writer (fixed key order, one column per line)."""

from __future__ import annotations

import json
import os
import threading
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


# Parsed specs by file version (D125). Every page reads every live spec of a domain, and several pages load at once;
# parsing and validating the same unchanged YAML again for each costs far more than one stat. A file is read again
# when its modification time, size or inode changes. Callers get their own deep copy, so a change they make to the
# model never reaches the next caller.
_PARSED: dict[tuple[str, str], tuple[tuple[int, int, int], Any]] = {}
_PARSED_MAX = 4096
_parsed_lock = threading.Lock()


def _file_version(path: Path) -> tuple[int, int, int]:
    st = os.stat(path)
    return st.st_mtime_ns, st.st_size, st.st_ino


def _cached_spec(path: str | Path, model):
    p = Path(path)
    key = (model.__name__, os.path.abspath(p))
    version = _file_version(p)
    with _parsed_lock:
        hit = _PARSED.get(key)
    if hit is None or hit[0] != version:
        parsed = model.model_validate(_load_yaml(p.read_text(encoding="utf-8")))
        with _parsed_lock:
            if len(_PARSED) >= _PARSED_MAX:
                _PARSED.pop(next(iter(_PARSED)))
            _PARSED[key] = (version, parsed)
        hit = (version, parsed)
    return hit[1].model_copy(deep=True)


def clear_spec_cache() -> None:
    with _parsed_lock:
        _PARSED.clear()


def load_object_spec(path: str | Path) -> ObjectSpec:
    return _cached_spec(path, ObjectSpec)


def load_domain_spec(path: str | Path) -> DomainSpec:
    return _cached_spec(path, DomainSpec)


def parse_object_spec(text: str) -> ObjectSpec:
    return ObjectSpec.model_validate(_load_yaml(text))


def _clean(data: Any) -> Any:
    if isinstance(data, dict):
        return {k: _clean(v) for k, v in data.items() if v is not None and v != []}
    if isinstance(data, list):
        return [_clean(v) for v in data]
    return data


LEFT_OUT = [("required", False), ("staging_only", False)]  # a column flag that is off is not written


def dump_object_spec(spec: ObjectSpec) -> str:
    """Canonical YAML: model field order, None values left out, each column on one line."""
    data = _clean(spec.model_dump(mode="json"))
    for table in (data, *data.get("child_tables", [])):
        table["columns"] = [_FlowDict({k: v for k, v in c.items() if (k, v) not in LEFT_OUT})
                            for c in table["columns"]]
    if not data.get("datalake", {}).get("change_list", True):  # off is not written, as before D187
        del data["datalake"]["change_list"]
    if data.get("datalake", {}).get("table_format") == 2:  # the default, as before D197
        del data["datalake"]["table_format"]
    for child in data.get("child_tables", []):
        child["key"] = _flow_list(child["key"])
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
