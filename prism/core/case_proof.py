"""Has the pinned LUMEN release shown that it loads an object as PRISM does (D224)?

A release file may list the shared test cases (D223) the release passed. The cases that say something about an object
are the ones whose rules the object uses too. This module compares the two and says what is missing in plain words.
It reads the release list PRISM keeps; it calls nothing."""

from __future__ import annotations

from dataclasses import dataclass

from prism.core import case_rules, lumen_releases, shared_cases
from prism.core.config import Settings
from prism.core.domain_repos import _config
from prism.core.spec import ObjectSpec


@dataclass
class Proof:
    """What a release has shown for one object."""

    listed: bool  # the release file lists the cases it passed
    needed: list[str]  # the cases whose rules the object uses too
    not_passed: list[str]  # those the release did not pass, or passed in another version
    not_covered: list[str]  # rules of the object that none of the needed cases has


def required(settings: Settings) -> bool:
    """True when config.yaml has runtime.require_cases: an object that is not proven is then held back."""
    return bool((_config(settings).get("runtime") or {}).get("require_cases"))


def _passed(settings: Settings, lumen_version: str) -> dict[str, str] | None:
    """The cases the release lists with their digests, or None when it lists nothing."""
    for entry in lumen_releases.releases(settings):
        if entry["version"] == lumen_version:
            return entry.get("cases")
    return None


def proof(settings: Settings, spec: ObjectSpec, lumen_version: str) -> Proof | None:
    """What the release has shown for this spec. None when this PRISM has no pack to compare with."""
    try:
        index = shared_cases.read_index()
    except shared_cases.PackError:
        return None
    rules = set(case_rules.rules_of(spec))
    needed = [entry for entry in index.cases if set(entry.rules) <= rules]
    covered = set()
    for entry in needed:
        covered.update(entry.rules)
    passed = _passed(settings, lumen_version)
    not_passed = [entry.name for entry in needed if (passed or {}).get(entry.name) != entry.digest]
    return Proof(listed=passed is not None, needed=[entry.name for entry in needed], not_passed=not_passed,
                 not_covered=sorted(rules - covered))


def notes(settings: Settings, specs: list[ObjectSpec], lumen_version: str) -> list[str]:
    """What is not proven for these objects on this release, one sentence each. Nothing when all of it is."""
    found = [(spec.object, proof(settings, spec, lumen_version)) for spec in specs]
    found = [(name, p) for name, p in found if p is not None]
    if not found:
        return []
    names = ", ".join(name for name, _ in found)
    if not any(p.listed for _, p in found):
        verb = "gets" if len(found) == 1 else "get"
        return [f"LUMEN {lumen_version} does not say which shared test cases it passed. So nobody has shown that {names} "
                f"{verb} the same rows in AWS as in PRISM."]
    out = []
    for name, p in found:
        if p.not_passed:
            out.append(f"LUMEN {lumen_version} has not passed {len(p.not_passed)} of the {len(p.needed)} shared test cases "
                       f"for a load like {name}. The rows in AWS can differ from the rows in PRISM. Not passed: "
                       f"{', '.join(p.not_passed)}.")
        if p.not_covered:
            what = ", ".join(case_rules.words(rule) for rule in p.not_covered)
            out.append(f"No shared test case covers this yet for {name}: {what}. So nothing shows that AWS loads it as "
                       "PRISM does.")
    return out


def reasons(settings: Settings, specs: list[ObjectSpec], lumen_version: str) -> list[str]:
    """The notes as reasons that hold a publish back, when the setting asks for proof. Nothing without the setting."""
    if not required(settings):
        return []
    held = " So it cannot be published yet. It still runs in PRISM."
    unknown = [spec.object for spec in specs if proof(settings, spec, lumen_version) is None]
    if unknown:  # asked for proof, and nothing to compare with: never a silent pass
        return [f"This PRISM has no shared test cases to compare with, so nothing shows that {', '.join(unknown)} is loaded "
                f"in AWS as in PRISM.{held}"]
    return [note + held for note in notes(settings, specs, lumen_version)]
