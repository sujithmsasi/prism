"""The contracts between PRISM and LUMEN (and IRIS): JSON Schemas plus golden sample files (D157).

    import prism_contracts
    prism_contracts.validate(job_config)            # raises ContractError when it breaks its contract
    prism_contracts.problems(job_config)            # the same, as a list of messages
    prism_contracts.schema("prism-model/v1")        # the JSON Schema, as a dict
    for case in prism_contracts.cases(): ...        # the golden samples (fixtures/index.json)

`validate` needs the `jsonschema` package; everything else is standard library.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
SCHEMAS = HERE / "schemas"
FIXTURES = HERE / "fixtures"


class ContractError(ValueError):
    """A document does not meet its contract; the message lists what is wrong."""


@lru_cache(maxsize=1)
def index() -> dict[str, Any]:
    return json.loads((HERE / "index.json").read_text(encoding="utf-8"))


def version() -> str:
    """The package version these schemas and samples belong to (LUMEN pins it)."""
    return index()["version"]


def names() -> list[str]:
    return sorted(index()["contracts"])


def schema(name: str) -> dict[str, Any]:
    """The JSON Schema of a contract, by its name (`prism-job/v1`)."""
    try:
        entry = index()["contracts"][name]
    except KeyError:
        raise ContractError(f"unknown contract {name!r}; known: {', '.join(names())}") from None
    return json.loads((HERE / entry["schema"]).read_text(encoding="utf-8"))


def contract_of(doc: Any) -> str | None:
    """The contract a document names: `contract` for PRISM and LUMEN files, `schema` for IRIS evidence."""
    if isinstance(doc, dict):
        value = doc.get("contract") or doc.get("schema")
        return value if isinstance(value, str) else None
    return None


def problems(doc: Any, name: str | None = None) -> list[str]:
    """What is wrong with `doc` against its contract (named, or read from the document); empty when it is fine."""
    from jsonschema import Draft202012Validator, FormatChecker

    name = name or contract_of(doc)
    if not name:
        return ["the document names no contract; pass the contract name"]
    validator = Draft202012Validator(schema(name), format_checker=FormatChecker())
    out = []
    for err in sorted(validator.iter_errors(doc), key=lambda e: list(e.absolute_path)):
        where = "/".join(str(p) for p in err.absolute_path) or "(top)"
        out.append(f"{name} {where}: {err.message}")
    return out


def validate(doc: Any, name: str | None = None) -> None:
    found = problems(doc, name)
    if found:
        raise ContractError("\n".join(found))


def cases() -> list[dict[str, Any]]:
    """The golden samples, as fixtures/index.json lists them; paths in a case are relative to fixture_dir(case)."""
    return json.loads((FIXTURES / "index.json").read_text(encoding="utf-8"))["cases"]


def fixture_dir(case: dict[str, Any] | str) -> Path:
    return FIXTURES / (case if isinstance(case, str) else case["name"])
