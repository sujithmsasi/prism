"""The delivery loop files (D105): skills, agents, analysis map, design templates and the CLAUDE.md rule.

These keep the kit honest: a skill without front matter is never loaded, a repo map that misses a module is out
of date, and a decisions log with a repeated number breaks every reference to it.
"""

import re
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[1]
SKILLS = REPO / ".claude" / "skills"
AGENTS = REPO / ".claude" / "agents"

STANDARD_SKILLS = [
    "source-system-and-method",
    "datalake-scd2",
    "onboarding-and-models",
    "specs-from-the-ui",
    "deploy-through-iris",
    "decisions-log",
    "git-workflow",
    "company-free",
    "thin-front-ends",
    "data-standards",
    "engines-and-providers",
    "tests-and-verify",
    "plain-language",
]
STAGE_SKILLS = ["comprehend", "intent", "spec"]


def _front_matter(path: Path) -> tuple[dict, str]:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    assert match, f"{path} has no front matter"
    return yaml.safe_load(match.group(1)), match.group(2)


@pytest.mark.parametrize("name", STANDARD_SKILLS + STAGE_SKILLS)
def test_skill_has_front_matter_and_stays_short(name):
    path = SKILLS / name / "SKILL.md"
    meta, body = _front_matter(path)
    assert meta["name"] == name
    assert 20 <= len(meta["description"]) <= 300
    assert len(body.splitlines()) <= 70, f"{name} is too long: keep a skill to one standard"


def test_every_skill_folder_is_known():
    folders = sorted(p.name for p in SKILLS.iterdir() if p.is_dir())
    assert folders == sorted(STANDARD_SKILLS + STAGE_SKILLS)


@pytest.mark.parametrize("name", ["reviewer", "verifier"])
def test_agents_have_front_matter_and_record_not_observed(name):
    meta, body = _front_matter(AGENTS / f"{name}.md")
    assert meta["name"] == name and meta["description"] and meta["tools"]
    assert "not observed" in body.lower()


def test_reviewer_reads_every_skill_and_does_not_edit():
    meta, body = _front_matter(AGENTS / "reviewer.md")
    assert ".claude/skills" in body
    assert "Edit" not in meta["tools"] and "Write" not in meta["tools"]


def test_intent_template_sections():
    text = (REPO / "design" / "templates" / "intent.md").read_text(encoding="utf-8")
    for heading in ("## Problem", "## Outcome", "## Result checked on one real case", "## Constraints",
                    "## Not in this intent", "## Open questions"):
        assert heading in text, heading
    assert "OQ1" in text


def test_spec_plan_and_test_record_templates():
    spec = (REPO / "design" / "templates" / "spec.md").read_text(encoding="utf-8")
    assert "## Acceptance" in spec and "A1" in spec
    plan = (REPO / "design" / "templates" / "plan.md").read_text(encoding="utf-8")
    assert "failing test" in plan.lower()
    record = (REPO / "design" / "templates" / "test-record.md").read_text(encoding="utf-8")
    assert "NOT OBSERVED" in record and "make verify" in record


def _modules() -> list[str]:
    out = []
    for folder in ("prism/core", "prism/engine", "prism/connectors"):
        for path in sorted((REPO / folder).rglob("*.py")):
            if path.name != "__init__.py":
                out.append(path.relative_to(REPO).as_posix())
    return out


def test_repo_map_names_every_module():
    text = (REPO / "analysis" / "repo-map.md").read_text(encoding="utf-8")
    missing = [m for m in _modules() if m.rsplit("/", 1)[-1].removesuffix(".py") not in text]
    assert missing == [], f"refresh analysis/repo-map.md (comprehend skill): {missing}"


def test_repo_map_has_flows_modules_and_risks():
    text = (REPO / "analysis" / "repo-map.md").read_text(encoding="utf-8")
    for heading in ("## Main flows", "## Modules", "## Risky areas"):
        assert heading in text


def test_decision_numbers_are_unique_and_increasing():
    text = (REPO / "docs" / "decisions.md").read_text(encoding="utf-8")
    numbers = [int(n) for n in re.findall(r"^## D(\d+)\.", text, re.M)]
    assert numbers == sorted(set(numbers)), "decision numbers must be unique and in order"
    assert 105 in numbers


def test_claude_md_requires_verify_output_and_failing_test_first():
    text = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    assert "make verify" in text and "paste" in text.lower()
    assert "failing test first" in text.lower()
    assert "not observed" in text.lower()


def test_makefile_has_verify():
    text = (REPO / "Makefile").read_text(encoding="utf-8")
    assert re.search(r"^verify:", text, re.M)
    assert "scripts/verify.py" in text


def test_vitest_timeouts_allow_slow_windows_machines():
    """A Windows laptop ran the UI tests about 30 times slower than Linux: 16 flows passed but went past
    Vitest's 5 s default (the slowest took 21 s). The limits must leave room for that."""
    config = (REPO / "web" / "vite.config.ts").read_text(encoding="utf-8")
    match = re.search(r"testTimeout:\s*([\d_]+)", config)
    assert match and int(match.group(1).replace("_", "")) >= 30_000
    assert re.search(r"hookTimeout:\s*([\d_]+)", config)
    setup = (REPO / "web" / "src" / "test-setup.ts").read_text(encoding="utf-8")
    match = re.search(r"asyncUtilTimeout:\s*([\d_]+)", setup)
    assert match and int(match.group(1).replace("_", "")) >= 5_000
    assert "src/test-setup.ts" in config


# Rationale is stated in neutral terms (decisions-log skill): never who asked, chose or approved, or where an idea
# was seen. Product text about the user ("the person reviews the diff") is fine, so only narration is matched.
_NARRATION = re.compile(
    r"\bthe person (?:asked|wants|wanted|said|shared|confirmed|adopted|described|approved|needed|saw)\b"
    r"|\bthe person's (?:choice|order|team|organisation|case|examples|test domain|fin repository|windows clone)\b"
    r"|\b(?:approved by|per) the person\b"
    r"|\bvendor session\b",
    re.I,
)
_NARRATION_ROOTS = [".claude", "analysis", "design", "docs", "prism", "scripts", "tests", "web/src"]
_NARRATION_SKIP = {
    REPO / ".claude" / "skills" / "decisions-log" / "SKILL.md",  # quotes the phrases it forbids
    Path(__file__).resolve(),
}


def test_no_narrated_rationale():
    files = [REPO / "README.md", REPO / "CLAUDE.md"]
    for root in _NARRATION_ROOTS:
        files += [p for p in (REPO / root).rglob("*") if p.suffix in {".md", ".py", ".ts", ".tsx", ".ps1"}]
    hits = []
    for path in files:
        if path.resolve() in _NARRATION_SKIP or "node_modules" in path.parts or not path.is_file():
            continue
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if _NARRATION.search(line):
                hits.append(f"{path.relative_to(REPO)}:{number}")
    assert not hits, "rationale narrates who asked or where an idea came from (decisions-log skill): " + ", ".join(hits)
