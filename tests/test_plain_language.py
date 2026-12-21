"""Plain language on every screen (D142): short sentences, common words, Indian English spelling.

The guard scans the UI text in web/src and the error messages raised in prism/. A file may not have more problems
than tests/plain_language_baseline.json allows (no entry means none). It also checks that every LLM call carries
the writing rules, and that the checker itself catches what the skill says it catches.
"""

import json
import sys
import types
from pathlib import Path

import pytest

from prism.core import llm as llm_mod
from prism.core.plain_language import JARGON, WRITING_RULES, check_text, with_writing_rules

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "scripts"))

import plain_language as scanner  # noqa: E402


def test_no_screen_or_error_message_adds_long_sentences_or_hard_words():
    baseline = json.loads((REPO / "tests" / "plain_language_baseline.json").read_text(encoding="utf-8"))
    over = []
    for path in scanner.scanned_files():
        rel = path.relative_to(REPO).as_posix()
        problems = scanner.problems_in(path)
        if len(problems) > baseline.get(rel, 0):
            over.append(f"{rel}: {len(problems)} (allowed {baseline.get(rel, 0)})\n    "
                        + "\n    ".join(str(p) for p in problems))
    assert not over, ("Text a person reads must be plain (skill: plain-language). Fix these, or run "
                      "python scripts/plain_language.py <file> to see them:\n" + "\n".join(over))


def test_baseline_only_lists_files_that_still_have_problems():
    baseline = json.loads((REPO / "tests" / "plain_language_baseline.json").read_text(encoding="utf-8"))
    for rel, allowed in baseline.items():
        found = len(scanner.problems_in(REPO / rel)) if (REPO / rel).exists() else 0
        assert found <= allowed, rel
    assert sum(baseline.values()) <= 2, "the baseline only shrinks: fix text instead of adding to it"


@pytest.mark.parametrize("text,kind", [
    ("Keep payments with a null card_token.", "word"),
    ("Use a LEFT JOIN on psp_reference.", "word"),
    ("The datalake is SCD2.", "word"),
    ("Pick a color.", "word"),
    ("Upload a file, e.g. a CSV.", "word"),
    ("This sentence is far too long because it keeps adding one more clause after another clause until the "
     "reader gives up on it.", "long"),
])
def test_checker_finds_hard_words_and_long_sentences(text, kind):
    assert [p.kind for p in check_text(text)] == [kind]


@pytest.mark.parametrize("text", [
    "Keep all rows, even with no match (left join).",
    "The datalake keeps every old version of a row (SCD2).",
    "SCD2 (keeps every old version of a row) is the standard.",
    "The output has no column `null_count`.",
    "Press Send back to Build and say what is wrong in your own words.",
    "Pick a colour.",
])
def test_checker_allows_plain_or_explained_text(text):
    assert check_text(text) == []


def test_ui_text_extraction_reads_jsx_and_strings_but_not_code():
    src = '''
    const [x, setX] = useState<string | null>(null);
    const label = "Keep only matching rows (inner join)";
    return <p className="text-xs text-muted-foreground">Rows with a null key are dropped.</p>;
    '''
    texts = scanner.ui_texts(src)
    assert "Rows with a null key are dropped." in texts
    assert "Keep only matching rows (inner join)" in texts
    assert not any("useState" in t for t in texts)


def test_error_extraction_reads_raised_messages():
    texts = scanner.error_texts('def f(x):\n    raise ValueError(f"not a boolean: {x!r}")\n')
    assert texts == ["not a boolean: X"]


def test_every_llm_call_carries_the_writing_rules(monkeypatch):
    sent = []

    class Messages:
        def create(self, **params):
            sent.append(params)
            raise RuntimeError("stop")

    class Client:
        messages = Messages()

    fake = types.ModuleType("anthropic")
    for name in ("AuthenticationError", "PermissionDeniedError", "NotFoundError", "RateLimitError", "APIStatusError",
                 "APIConnectionError"):
        setattr(fake, name, type(name, (Exception,), {}))
    monkeypatch.setitem(sys.modules, "anthropic", fake)
    monkeypatch.setattr(llm_mod, "status", lambda llm: {"available": True})
    monkeypatch.setattr(llm_mod, "_client", lambda llm: Client())
    settings = llm_mod.LLMSettings()
    for system in ("You are the test agent.", [{"type": "text", "text": "You are the assistant."}]):
        with pytest.raises(llm_mod.LLMUnavailable):
            llm_mod.complete(settings, system, [{"role": "user", "content": "hi"}])
    for params in sent:  # the rules go last and carry the prompt-cache mark (D145)
        assert params["system"][-1] == {"type": "text", "text": WRITING_RULES, "cache_control": {"type": "ephemeral"}}
        assert sum(WRITING_RULES in b["text"] for b in params["system"]) == 1


def test_writing_rules_are_added_once_and_name_the_main_swaps():
    once = with_writing_rules(with_writing_rules("You are an agent."))
    assert once.count(WRITING_RULES) == 1
    for plain in ("blank", "British spelling", "short", "button"):
        assert plain in WRITING_RULES


def test_skill_points_at_the_word_list():
    skill = (REPO / ".claude" / "skills" / "plain-language" / "SKILL.md").read_text(encoding="utf-8")
    assert "prism/core/plain_language.py" in skill and "JARGON" in skill
    for term in ("null", "left join", "grain", "scd2", "orchestrator", "e.g."):
        assert term in JARGON


def test_each_list_item_is_its_own_sentence():
    # A reply with a short lead-in and short bullets has no long sentence, even without full stops.
    text = ("Start the reprocess in one of two ways:\n- Open the object and press Reprocess on the file row\n"
            "- Open Runs, pick the run and press Run again for the same file\n1. Then check the run result")
    assert [p for p in check_text(text) if p.kind == "long"] == []
    assert len([p for p in check_text("- " + " ".join(["word"] * 21)) if p.kind == "long"]) == 1
