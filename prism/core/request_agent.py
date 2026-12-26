"""The request agent: brainstorms a model request like an analyst and drafts intent.md and spec.md (D134).

The agent works from everything the request holds: the originator's messages, the sources they attached
(text, uploaded notes, Jira stories, Confluence pages), the answers they picked and the current files. It
fills the organisation's templates in prism/core/request_templates/ and cites the standards it applied.

With an LLM connection (Settings > LLM connection) the agent writes the files and picks its questions. Without
one, the rule-based analyst below does the same job more plainly, so the flow always works and the person can
see which drafter wrote each version. Flags that a reviewer must clear are computed by rules either way: an
LLM can add concerns but never remove a rule's flag.
"""

from __future__ import annotations

import re
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import yaml

from prism.core import ai_log, catalog, context_budget, llm as llm_mod, model_agent, model_history, modelling, sensitive_data
from prism.core.ai_draft import extract_json
from prism.core.config import Settings

TEMPLATES_DIR = Path(__file__).with_name("request_templates")
LAYERS = ("base", "master", "mart")
MAX_QUESTIONS = 4
STOP = {"that", "this", "with", "from", "have", "need", "want", "into", "they", "them", "their", "every", "each",
        "should", "would", "could", "about", "when", "where", "which", "what", "also", "like", "only", "there",
        "table", "data", "report", "able", "make", "able", "show", "please", "build", "model", "using", "day",
        "days", "daily", "month", "monthly", "same", "time", "row", "rows", "never", "still", "full"}
MART_WORDS = re.compile(r"\b(dashboard|report|reporting|summary|summaries|totals?|kpis?|aggregat\w*|monthly|"
                        r"per (day|month|week)|month-end|trend)\b", re.I)
MASTER_WORDS = re.compile(r"\b(golden|master|single view|one view|deduplicat\w*|survivorship|best record)\b", re.I)
def sensitive_name(name: str) -> bool:
    """A column whose name suggests it holds a personal, card or bank detail: the name parts of the
    sensitive-data scheme (D154). Yes/no and count columns (has_iban, is_email_verified, iban_count) say whether
    a detail exists, not what it is, so they are not flagged."""
    return sensitive_data.Scheme().label_from_name(name) is not None


TOPICS: dict[str, dict[str, Any]] = {
    "grain": {"answered": re.compile(r"\b(one row|per [a-z]+|grain)\b", re.I),
              "text": "What is one row of the table?",
              "why": "This decides which columns identify a row, and the test that no row repeats."},
    "timing": {"answered": re.compile(r"\b(daily|hourly|weekly|every|by \d{1,2}(:\d\d)?|morning|real.?time|"
                                      r"on arrival|end of day)\b", re.I),
               "text": "How fresh must it be?",
               "why": "Freshness sets when the model runs and what the run waits for.",
               "options": ["Daily, ready by 06:00 UTC", "Hourly", "As soon as the inputs load"]},
    "consumer": {"answered": re.compile(r"\b(so that|for the|analysts?|team|dashboard|report|controller)\b", re.I),
                 "text": "Who reads it, and what do they do with it?",
                 "why": "Knowing the reader keeps the outcome in their terms and names who accepts it.",
                 "options": ["Finance reporting dashboard", "A reconciliation check", "Another model reads it"]},
    "history": {"answered": re.compile(r"\b(history|historic\w*|scd2|latest|current|as of|over time)\b", re.I),
                "text": "Keep the old versions of a row, or only the latest one?",
                "why": "Keeping history adds date columns to the table and uses more storage.",
                "options": list(model_history.ANSWERS["base"])},
}
MASTER_HISTORY = {"text": "What type of master is it?", "why": "The type decides if the table keeps the old versions of a row.",
                  "options": list(model_history.ANSWERS["master"])}
GRAIN_OPTIONS = {
    "mart": ["One row per merchant per day", "One row per merchant per month", "One row per transaction"],
    "base": ["One row per transaction", "One row per source record, latest version", "One row per business key"],
    "master": ["One row per merchant", "One row per card", "One row per business entity"],
}
LAYER_SKILL = {"base": "conform_and_join", "master": "master_golden_record", "mart": "star_schema"}
# The skills a request's spec may name as a standard. A request is built with LAYER_SKILL, so the skills that
# only the model page offers are not listed here, and the prompt stays the same when a skill is added (D223).
SPEC_SKILLS = ("conform_and_join", "latest_record", "master_golden_record", "reconcile", "star_schema")

BRAINSTORM_SYSTEM = """You are the requirements analyst inside PRISM, an AI-native data platform. An originator \
describes, in their own words, a {layer_hint} table they need built or changed in the {domain} domain. Brainstorm \
like a business analyst: restate the need, find the gaps that change the design, and draft intent.md from the \
organisation's template. The originator corrects your draft; a product owner accepts it. Rules:
- Quote the originator's own words in Problem. One outcome only; split anything else into "Not in this intent".
- Never invent facts. Anything you assume goes in "Assumptions" and in the assumptions list.
- No SQL and no solution design: this is the intent, not the spec.
- Ask at most {max_q} new questions, only ones whose answer changes the design, each with 2 to 4 likely answers \
the originator can pick. Never ask again what the answered questions already settle.
- If the latest intent was edited by a person, keep their wording and change only what new information requires.
- Refer to loaded data only by the catalog names below.

Template (keep every heading):
{template}

Catalog of this domain (name, system, data status, columns):
{catalog}

Reply with one JSON object and nothing else:
{{"title": "<outcome in a few words>", "layer": "base|master|mart", "model_name": "<snake_case>",
  "reply": "<2 to 4 sentences to the originator: what you understood and what you need from them>",
  "intent_markdown": "<the full intent.md>",
  "questions": [{{"text": "<question>", "options": ["<answer>", "..."], "why": "<why it matters>"}}],
  "assumptions": ["<one assumption>"],
  "inputs": ["<catalog name>"]}}"""

SPEC_SYSTEM = """You are the design agent inside PRISM, an AI-native data platform. Write spec.md for a model \
from the accepted intent below, using the organisation's template and standards. A reviewer reads and accepts \
your spec; they do not write it. Rules:
- Keep every template heading. Acceptance lines are observable checks (given, when, then) a verifier can run.
- Cite each standard you applied by its name from the list below, and say how the design follows it.
- Use only catalog names for inputs. No SQL yet: the build stage drafts the SQL.
- Put anything a reviewer must decide in concerns, one sentence each. Do not repeat an open question listed in \
the message: PRISM already raises each one as its own flag.
- The accepted intent holds the reviewer's corrections. Where it differs from the conversation, the intent wins. \
Use the title, model name and inputs PRISM gives in the message.

Template:
{template}

Standards (skills):
{skills}

Catalog of this domain:
{catalog}

Reply with one JSON object and nothing else:
{{"spec_markdown": "<the full spec.md>", "concerns": ["<one sentence>"]}}"""


# Templates and catalog ---------------------------------------------------------------------------

def template(name: str) -> dict[str, Any]:
    text = (TEMPLATES_DIR / f"{name}.md").read_text(encoding="utf-8")
    _, front, body = text.split("---", 2)
    return {**(yaml.safe_load(front) or {}), "body": body.strip()}


def list_templates() -> list[dict[str, Any]]:
    return [template(p.stem) for p in sorted(TEMPLATES_DIR.glob("*.md"))]


def _headings(body: str) -> list[str]:
    return [line[3:].strip() for line in body.splitlines() if line.startswith("## ")]


def _stem(word: str) -> str:
    if len(word) > 5 and word.endswith("ies"):
        return word[:-3] + "y"
    return word[:-1] if len(word) > 4 and word.endswith("s") and not word.endswith("ss") else word


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z][a-z0-9]{3,}", text.lower())
    return {_stem(w) for w in words if w not in STOP and _stem(w) not in STOP}


def _hit(word: str, names: set[str], whole: str = "") -> bool:
    if word in names or (len(word) >= 5 and word in whole):
        return True
    if len(word) >= 6:
        return any(len(n) >= 6 and n[:6] == word[:6] for n in names)
    return False


def domain_catalog(settings: Settings, domain: str) -> list[dict[str, Any]]:
    picks = modelling.input_catalog(settings, domain)
    return picks["objects"] + picks["models"]


def match_inputs(catalog_items: list[dict[str, Any]], text: str, limit: int = 3) -> list[dict[str, Any]]:
    """Catalog items whose names or columns the text mentions, best first."""
    words = _tokens(text)
    scored = []
    for item in catalog_items:
        name_parts = {_stem(p) for p in item["ref"].lower().split("_")}
        col_parts = {_stem(p) for c in item["columns"] for p in c["name"].lower().split("_") if len(p) >= 3}
        desc_parts = _tokens(item.get("description") or "")
        hits_name = sorted(w for w in words if _hit(w, name_parts, item["ref"].lower()))
        hits_col = sorted(w for w in words if w not in hits_name and _hit(w, col_parts))
        hits_desc = sorted(w for w in words if w not in hits_name and w not in hits_col and _hit(w, desc_parts))
        score = 3 * len(hits_name) + 2 * len(hits_col) + len(hits_desc)
        if score >= 3:
            scored.append((score, item["ref"], {**item, "matched": hits_name + hits_col + hits_desc}))
    scored.sort(key=lambda t: (-t[0], t[1]))
    return [s[2] for s in scored[:limit]]


def guess_layer(text: str, model_layer: str | None = None) -> str:
    if model_layer in LAYERS:
        return model_layer
    if MASTER_WORDS.search(text):
        return "master"
    if MART_WORDS.search(text):
        return "mart"
    return "base"


SLUG_SKIP = {"a", "an", "the", "of", "for", "and", "per", "with", "to", "by", "in", "on", "i", "we", "need", "want",
             "team", "our", "my", "every", "each", "so", "that", "can"}


def _slug(text: str, limit: int = 48) -> str:
    name = ""
    for word in (w for w in re.findall(r"[a-z0-9]+", text.lower()) if w not in SLUG_SKIP):
        if len(name) + len(word) + 1 > limit:
            break
        name = f"{name}_{word}" if name else word
    return name if name and name[0].isalpha() else f"model_{name}" if name else "new_model"


def _title(text: str) -> str:
    first = re.split(r"(?<=[.!?])\s|\n", text.strip(), maxsplit=1)[0].strip()
    first = re.sub(r"^(as an? [a-z ]+?,?\s+)?(i|we)\s+(need|want|would like)\s+(to\s+)?", "", first, flags=re.I)
    first = re.sub(r"^(the|a|an)\s+", "", first.rstrip(".!?"), flags=re.I)
    return (first[:1].upper() + first[1:])[:80] if first else "New model request"


def _sensitive_columns(inputs: list[dict[str, Any]]) -> list[str]:
    return [f"{i['ref']}.{c['name']}" for i in inputs for c in i["columns"] if sensitive_name(c["name"])]


# Context from a request ---------------------------------------------------------------------------

def corpus(req: dict[str, Any]) -> str:
    """Everything people said or attached, as one text (agent messages excluded)."""
    parts = [m["text"] for m in req.get("messages", []) if m.get("role") == "person"]
    parts += [s.get("text") or "" for s in req.get("sources", [])]
    parts += [f"{q['text']} {q['answer']}" for q in req.get("questions", []) if q.get("answer")]
    return "\n".join(p for p in parts if p)


def analyse(settings: Settings, req: dict[str, Any]) -> dict[str, Any]:
    text = corpus(req)
    items = domain_catalog(settings, req["domain"])
    inputs = match_inputs(items, text)
    if req.get("model"):
        current = [{**i, "matched": ["the model being changed"]} for i in items if i["ref"] == req["model"]]
        inputs = current + [i for i in inputs if i["ref"] != req["model"]]
    model_layer = None
    if req.get("model"):
        try:
            model_layer = modelling.load_model(settings, req["domain"], req["model"])[0].layer
        except catalog.NotFound:
            model_layer = None
    layer = req.get("layer") or guess_layer(text, model_layer)
    answered = {t for t, spec in TOPICS.items() if spec["answered"].search(text)}
    answers = inferred(text)
    if latest := model_history.said(layer, text):
        answered.add("history")
        answers["history"] = latest
    for q in req.get("questions", []):
        if q.get("answer") and q.get("topic"):
            answered.add(q["topic"])
            answers[q["topic"]] = q["answer"]
    return {"text": text, "inputs": inputs, "catalog": items, "layer": layer, "answered": answered,
            "answers": answers,
            "sensitive": _sensitive_columns(inputs), "model_name": req.get("model") or _slug(req["title"])}


GRAIN_PHRASE = re.compile(r"\bone row (?:per|for each) [a-z ,]+?(?=[.;\n]|$)|\bper [a-z]+(?:,? (?:and |per )[a-z]+)*",
                          re.I)
TIMING_PHRASE = re.compile(r"\b(?:daily|hourly|weekly|(?:available |ready )?by \d{1,2}:\d\d(?: utc)?[a-z ]*?(?=[.;,\n]|$)|"
                           r"real.?time|on arrival|end of day)\b", re.I)


def inferred(text: str) -> dict[str, str]:
    """Grain and timing stated in the people's own words, so the agent does not ask again."""
    out: dict[str, str] = {}
    grain = GRAIN_PHRASE.search(text)
    if grain:
        phrase = grain.group(0).strip().rstrip(",")
        out["grain"] = phrase[0].upper() + phrase[1:] if phrase.lower().startswith("one row") else f"One row {phrase}"
    timing = TIMING_PHRASE.search(text)
    if timing:
        phrase = timing.group(0).strip()
        out["timing"] = phrase[0].upper() + phrase[1:]
    return out


def _catalog_for_prompt(items: list[dict[str, Any]], focus: set[str] | None = None) -> str:
    """The domain's objects for a prompt, within the context budget (D145): the ones in focus with every column
    and type, the rest with a few column names, then names only."""
    return context_budget.catalog_lines(items, focus)


def _transcript(req: dict[str, Any]) -> str:
    out = []
    for m in req.get("messages", []):
        out.append(f"{'Originator' if m['role'] == 'person' else 'Agent'} ({m.get('author') or m['role']}): {m['text']}")
    for s in req.get("sources", []):
        out.append(f"Source [{s['kind']}] {s.get('name') or s.get('ref')}:\n{(s.get('text') or '')[:6000]}")
    for q in req.get("questions", []):
        if q.get("answer"):
            out.append(f"Answered: {q['text']} -> {q['answer']}")
    return "\n\n".join(out)


# What a person changed in the intent, and what changed in the catalog (D160) ------------------------

NAME = re.compile(r"(?<![a-z0-9_])[a-z][a-z0-9]*(?:_[a-z0-9]+)+(?![a-z0-9_])")
NOT_IN_CATALOG = re.compile(r"\bnot (?:yet )?(?:in the catalog|loaded|onboarded)\b|\bmissing from the catalog\b", re.I)
MODEL_LINE = re.compile(r"^\s*[-*]\s*(?:\*\*)?Model(?:\*\*)?\s*:\s*`?([a-z][a-z0-9_]{0,62})`?\s*$", re.MULTILINE)
KEPT = ("Kept as it is", "Kept it as a warning", "Kept the draft's choice")


def _mentions(text: str, name: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9_]){re.escape(name)}(?![a-z0-9_])", text))


def intent_title(text: str) -> str | None:
    """The title on the first line of intent.md ("# Intent: <title>")."""
    first = (text or "").lstrip().split("\n", 1)[0]
    m = re.match(r"#\s*Intent\s*:\s*(.+)", first)
    title = m.group(1).strip() if m else ""
    return title[:120] if title and not title.startswith("<") else None


def intent_model(before: str, after: str, current: str | None, known: set[str] | None = None) -> str | None:
    """The model name a person gave in their edit of intent.md, or None if they kept it. The "- Model:" line wins;
    without it, a rename is the old name gone and exactly one new snake_case name in its place (not a catalog
    name), as when a steward writes payment_gateway_base where the draft said adyen_payment_event."""
    line = MODEL_LINE.search(after or "")
    if line:
        return line.group(1) if line.group(1) != current else None
    if not current or _mentions(after, current) or not _mentions(before, current):
        return None
    fresh = set(NAME.findall(after)) - set(NAME.findall(before)) - (known or set())
    return fresh.pop() if len(fresh) == 1 else None


def catalog_check(settings: Settings, req: dict[str, Any]) -> dict[str, Any]:
    """Look at the domain's catalog again. Objects are often onboarded after the intent was written, so the inputs
    and the questions asked then can be out of date: keep inputs that still exist, add the catalog names people
    wrote, and list each open question about missing data whose names are all in the catalog now."""
    items = domain_catalog(settings, req["domain"])
    known = {i["ref"] for i in items}
    own = None if req.get("model") else req.get("model_name")
    words = corpus(req)
    before = list(req.get("inputs") or [])
    named = [i["ref"] for i in items if i["ref"] != own and _mentions(words, i["ref"])]
    inputs = list(dict.fromkeys([i for i in before if i in known] + named))
    if req.get("model") in known:
        inputs = [req["model"]] + [i for i in inputs if i != req["model"]]
    found = []
    for q in req.get("questions", []):
        if q.get("answer") or not NOT_IN_CATALOG.search(q["text"]):
            continue
        names = list(dict.fromkeys(re.findall(r"`([a-z][a-z0-9_]*)`", q["text"]) or NAME.findall(q["text"])))
        if names and all(n in known for n in names):
            found.append({"question": q["id"], "names": names})
    return {"inputs": inputs[:8], "added": [i for i in inputs if i not in before],
            "gone": [i for i in before if i not in known], "found": found}


def _root(word: str) -> str:
    """A rough word root for comparing two sentences: matches, matched and matching all read as match."""
    for end in ("ing", "es", "ed", "s"):
        if len(word) > len(end) + 3 and word.endswith(end) and not word.endswith("ss"):
            return word[:-len(end)]
    return word


def _content_words(text: str) -> set[str]:
    return {_root(w) for w in re.findall(r"[a-z][a-z0-9_]{2,}", text.lower())
            if w not in STOP and w not in QUESTION_STOP}


QUESTION_STOP = {"the", "and", "for", "are", "can", "one", "two", "more", "than", "same", "will", "how", "why",
                 "who", "decide", "choose", "confirm", "whether", "happen", "has", "its", "his", "her", "not", "any",
                 "rule", "pick", "say"}


def repeats_question(concern: str, questions: list[str]) -> bool:
    """A spec concern that asks again what an open question already asks. PRISM raises each open question as its
    own flag, so the same point is not flagged twice."""
    mine = _content_words(concern)
    for q in questions:
        theirs = _content_words(q)
        shared = mine & theirs
        if len(shared) >= 3 and len(shared) >= 0.5 * min(len(mine), len(theirs)):
            return True
    return False


# Rule-based analyst -------------------------------------------------------------------------------

def _fill(name: str, title: str, sections: dict[str, list[str]], meta: dict[str, str]) -> str:
    """Fill a template's headings in order; a heading the rules know nothing about keeps a placeholder."""
    body = template(name)["body"]
    head = body.split("\n## ", 1)[0].splitlines()
    out = [f"# {name.capitalize()}: {title}", ""]
    for line in head[1:]:
        if line.startswith("- ") and ":" in line:
            key = line[2:].split(":", 1)[0]
            out.append(f"- {key}: {meta.get(key, line.split(':', 1)[1].strip())}")
        elif line.strip() and not line.startswith("- "):
            out.append(line)
    for heading in _headings(body):
        out += ["", f"## {heading}"]
        out += sections.get(heading) or ["(to fill)"]
    return "\n".join(out).rstrip() + "\n"


def _questions(analysis: dict[str, Any], existing: list[dict[str, Any]]) -> list[dict[str, Any]]:
    asked = {q.get("topic") for q in existing}
    out = []
    if not analysis["inputs"] and "inputs" not in asked:
        names = [i["ref"] for i in analysis["catalog"]][:3]
        out.append({"topic": "inputs", "text": "Which loaded data should this start from?",
                    "options": names + ["It is not loaded yet"],
                    "why": "The agent could not match your words to loaded data."})
    for topic, spec in TOPICS.items():
        said = topic in analysis["answered"] and not (  # words such as "keep history" do not give the type of a master
            topic == "history" and analysis["layer"] == "master" and topic not in analysis["answers"])
        if said or topic in asked or (topic == "history" and analysis["layer"] == "mart"):
            continue  # a mart keeps no history (D214)
        if topic == "history" and analysis["layer"] == "master":
            spec = MASTER_HISTORY
        options = GRAIN_OPTIONS[analysis["layer"]] if topic == "grain" else spec["options"]
        out.append({"topic": topic, "text": spec["text"], "options": list(options), "why": spec["why"]})
    return out[:MAX_QUESTIONS]


def _assumptions(analysis: dict[str, Any]) -> list[str]:
    out = []
    if analysis["inputs"]:
        named = ", ".join(f"{i['ref']} (matched {', '.join(i['matched'][:3])})" for i in analysis["inputs"])
        out.append(f"Starts from {named}.")
    out.append(f"It is a {analysis['layer']} table named {analysis['model_name']}.")
    for topic, label in (("grain", "Rows"), ("timing", "Freshness")):
        if topic in analysis["answers"]:
            out.append(f"{label}: {analysis['answers'][topic]}.")
    if analysis["sensitive"]:
        out.append(f"Sensitive-looking columns stay masked or out: {', '.join(analysis['sensitive'][:4])}.")
    return out


def rules_intent(req: dict[str, Any], analysis: dict[str, Any], questions: list[dict[str, Any]],
                 assumptions: list[str], originator: str) -> str:
    people = [m["text"] for m in req.get("messages", []) if m.get("role") == "person"]
    story = next((s for s in req.get("sources", []) if s["kind"] == "jira"), None)
    problem = [f"> {line}" for line in (people[0] if people else req["title"]).splitlines() if line.strip()]
    if story:
        problem += ["", f"From {story['ref']}: {story.get('summary') or ''}".rstrip()]
    answers = analysis["answers"]
    for extra in people[1:]:
        problem += ["", f"> {extra.splitlines()[0]}"]
    grain = answers.get("grain")
    timing = answers.get("timing")
    reader = answers.get("consumer")
    outcome = f"A {analysis['layer']} table `{analysis['model_name']}`"
    outcome += f", {grain[0].lower() + grain[1:]}" if grain else ""
    outcome += f", {timing[0].lower() + timing[1:]}" if timing else ""
    outcome += f", for {reader[0].lower() + reader[1:]}" if reader else ""
    outcome += ", that answers the problem above."
    inputs = ", ".join(i["ref"] for i in analysis["inputs"]) or "the inputs named below"
    check = [f"Run the model on the synthetic rows of {inputs} and compare a handful of rows by hand."]
    if story:
        check += [f"- {c}" for c in story.get("acceptance_criteria") or []]
    skill = LAYER_SKILL[analysis["layer"]]
    constraints = [f"- {skill} skill for {analysis['layer']} tables.",
                   "- Data standards: snake_case names, decimal amounts, UTC timestamps, audit columns.",
                   "- Synthetic data only in this environment."]
    open_q = [f"- {q['text']} -> originator" for q in questions if not q.get("answer")] or ["- None."]
    sections = {
        "Problem": problem, "Outcome": [outcome], "Result checked on one case": check,
        "Constraints": constraints, "Assumptions": [f"- {a}" for a in assumptions] or ["- None."],
        "Not in this intent": ["- Publishing the model to the domain repo (a later stage)."],
        "Open questions": open_q,
    }
    meta = {"Date": datetime.now(UTC).date().isoformat(), "Originator": originator,
            "Ticket": story["ref"] if story else "none", "Model": analysis["model_name"]}
    return _fill("intent", req["title"], sections, meta)


def _reply(analysis: dict[str, Any], questions: list[dict[str, Any]], first: bool) -> str:
    lead = "Here is a first intent from what you wrote." if first else "I updated the intent."
    if analysis["inputs"]:
        lead += f" It looks like a {analysis['layer']} table built from " + \
                ", ".join(i["ref"] for i in analysis["inputs"]) + "."
    if questions:
        lead += f" {len(questions)} question{'s' if len(questions) > 1 else ''} below would change the design: pick an answer or type your own."
    else:
        lead += " Nothing is open on my side: correct anything that is wrong, then submit it for review."
    return lead


# Turns ----------------------------------------------------------------------------------------------

def brainstorm(settings: Settings, llm: llm_mod.LLMSettings, req: dict[str, Any], originator: str,
               person_edited: str | None = None) -> dict[str, Any]:
    """One analyst turn. Returns intent markdown (None to keep a person's edit), reply, questions, assumptions."""
    analysis = analyse(settings, req)
    first = not req.get("files", {}).get("intent")
    existing = [q for q in req.get("questions", []) if q.get("answer")]
    status = llm_mod.status(llm)
    notice = None
    if status["available"]:
        try:
            return _brainstorm_ai(llm, req, analysis, person_edited)
        except (llm_mod.LLMUnavailable, ValueError, KeyError, TypeError) as exc:
            notice = f"AI analyst unavailable ({str(exc).rstrip('.')}). The rule-based analyst wrote this turn."
    else:
        notice = f"AI analyst unavailable: {status['reason']} The rule-based analyst wrote this turn."
    questions = _questions(analysis, existing)
    assumptions = _assumptions(analysis)
    keep = person_edited is not None
    intent = None if keep else rules_intent(req, analysis, questions + existing, assumptions, originator)
    reply = _reply(analysis, questions, first)
    if keep:
        reply = "I kept your edited intent as it is. " + reply.split(". ", 1)[-1]
    return {"drafter": "rules", "notice": notice, "intent": intent, "reply": reply, "questions": questions,
            "assumptions": assumptions, "layer": analysis["layer"], "model_name": analysis["model_name"],
            "inputs": [i["ref"] for i in analysis["inputs"]], "title": None}


def _brainstorm_ai(llm: llm_mod.LLMSettings, req: dict[str, Any], analysis: dict[str, Any],
                   person_edited: str | None) -> dict[str, Any]:
    system = BRAINSTORM_SYSTEM.format(layer_hint=analysis["layer"], domain=req["domain"], max_q=MAX_QUESTIONS,
                                      template=template("intent")["body"], catalog=_catalog_for_prompt(analysis["catalog"],
                                                                   {i["ref"] for i in analysis["inputs"]}))
    current = person_edited if person_edited is not None else req.get("current", {}).get("intent")
    user = _transcript(req)
    if current:
        who = "a person (keep their wording)" if person_edited is not None else "you"
        user += f"\n\nLatest intent.md, written by {who}:\n{current}"
    with ai_log.scope(feature="intent"):
        reply = extract_json(llm_mod.complete(llm, system, [{"role": "user", "content": user}]))
        intent = str(reply.get("intent_markdown") or "").strip()
        missing = [h for h in _headings(template("intent")["body"]) if f"## {h}" not in intent]
        if not intent or missing:
            ai_log.result("dropped", f"the intent misses headings: {', '.join(missing) or 'all'}")
            raise ValueError(f"the intent misses headings: {', '.join(missing) or 'all'}")
        ai_log.result("used")
    known = {i["ref"] for i in analysis["catalog"]}
    questions = []
    for q in reply.get("questions") or []:
        if isinstance(q, dict) and q.get("text"):
            opts = [str(o) for o in q.get("options") or []][:4]
            questions.append({"topic": None, "text": str(q["text"]), "options": opts, "why": str(q.get("why") or "")})
    layer = reply.get("layer") if reply.get("layer") in LAYERS else analysis["layer"]
    return {"drafter": "ai", "notice": None, "intent": intent + "\n", "reply": str(reply.get("reply") or ""),
            "questions": questions[:MAX_QUESTIONS],
            "assumptions": [str(a) for a in reply.get("assumptions") or []][:8], "layer": layer,
            "model_name": req.get("model") or _slug(str(reply.get("model_name") or req["title"])),
            "inputs": [i for i in (reply.get("inputs") or []) if i in known][:6],
            "title": str(reply.get("title") or "")[:80] or None}


def flags(settings: Settings, req: dict[str, Any]) -> list[dict[str, Any]]:
    """What a reviewer must clear before the spec is accepted. Rules only, so an LLM cannot hide one."""
    analysis = analyse(settings, req)
    chosen = [i for i in analysis["catalog"] if i["ref"] in set(req.get("inputs") or [])] or analysis["inputs"]
    out = []
    if not chosen:
        out.append({"kind": "no_inputs", "severity": "high",
                    "text": "PRISM found no loaded data for this request. Name the tables it should read before the build."})
    synthetic = [i["ref"] for i in chosen if i["data"] in ("synthetic", "preview")]
    if synthetic:
        out.append({"kind": "synthetic_only", "severity": "medium",
                    "text": f"{', '.join(synthetic)} {'has' if len(synthetic) == 1 else 'have'} no real rows loaded here yet. "
                            "Until data is loaded, checks run on made-up sample rows."})
    sensitive = _sensitive_columns(chosen)
    if sensitive:
        out.append({"kind": "sensitive_columns", "severity": "high",
                    "text": f"These columns may hold personal or card details: {', '.join(sensitive[:6])}. "
                            "Make sure they are hidden or left out."})
    if "grain" not in analysis["answers"]:
        out.append({"kind": "no_grain", "severity": "medium",
                    "text": "Nobody said what one row of the table stands for. So the agent guessed which columns make a row unique."})
    for q in req.get("questions", []):  # one flag each, so the answer typed on it goes back to the question
        if not q.get("answer"):
            text = q["text"] if q["text"].rstrip()[-1:] in ".?!" else q["text"] + "?"
            out.append({"kind": "open_question", "key": q["id"], "severity": "medium",
                        "text": f"Still open from the intent ({q['id']}): {text}"})
    return out


def rules_spec(settings: Settings, req: dict[str, Any], note: str | None = None) -> str:
    analysis = analyse(settings, req)
    chosen = [i for i in analysis["catalog"] if i["ref"] in set(req.get("inputs") or [])] or analysis["inputs"]
    answers = analysis["answers"]
    layer = req.get("layer") or analysis["layer"]
    skill = model_agent.get_skill(LAYER_SKILL[layer])
    grain = answers.get("grain") or "Still to confirm what one row is (see flags)"
    named = ", ".join(f"{i['ref']} ({i['system']}, data: {i['data']})" for i in chosen) or "to name"
    design = [f"- Inputs: {named}.",
              f"- Rows and key: {grain}. The key is the columns that tell one row from another.",
              f"- Build: the agent drafts the SQL on the Models page with the {skill['name']} skill; a person "
              "reviews it as Visual, SQL or Steps.",
              f"- Output: the {layer} table `{req.get('model_name') or analysis['model_name']}` with audit columns."]
    if answers.get("timing"):
        design.append(f"- Schedule: {answers['timing']}.")
    if answers.get("history"):
        design.append(f"- History: {answers['history']}.")
    if note:
        design.append(f"- Reviewer note applied: {note}")
    rows = [("the model has run on its inputs", "a reviewer queries the output",
             f"no two rows share the key ({grain.lower()})" if answers.get("grain") else "the key is unique")]
    story = next((s for s in req.get("sources", []) if s["kind"] == "jira"), None)
    for c in (story or {}).get("acceptance_criteria") or []:
        rows.append(("the model has run on synthetic rows", "the verifier compares with the inputs", c.rstrip(".")))
    if analysis["sensitive"]:
        rows.append(("the model has run", "a reviewer lists the output columns",
                     "no full card number or personal column appears unmasked"))
    if answers.get("timing"):
        rows.append(("the inputs for a day have loaded", "the scheduled run finishes", answers["timing"]))
    table = ["Each line is one observable check: given a state, when an action, then a result.", "",
             "| # | Given | When | Then |", "|---|---|---|---|"]
    table += [f"| A{n} | {g} | {w} | {t} |" for n, (g, w, t) in enumerate(rows, 1)]
    standards = [f"- {skill['name']} ({skill['title']}): {skill['description']}",
                 "- data-standards: snake_case columns, decimal amounts, UTC timestamps, created_ts and updated_ts.",
                 "- specs-from-the-ui: the model spec is edited on the Models page, never by hand."]
    sections = {
        "Design": design, "Acceptance": table, "Standards applied": standards,
        "Risks and rollback": ["A new model adds a table and changes nothing that exists; deleting the model "
                               "removes it. A change to an existing model shows its diff before publish."],
        "Not in this spec": ["- Plan, build, verify and publish are the next stages of this request."],
    }
    meta = {"Intent": accepted_line(req, "intent"), "Layer": layer,
            "Model": req.get("model_name") or analysis["model_name"]}
    return _fill("spec", req["title"], sections, meta)


def accepted_line(req: dict[str, Any], name: str) -> str:
    """The header line naming the accepted file before this one, with the real date it was accepted."""
    accepted = (req.get("accepted") or {}).get(name) or {}
    return f"{name}.md (accepted {str(accepted.get('time', ''))[:10] or 'not yet'})"


def set_meta(text: str, label: str, value: str) -> str:
    """Put PRISM's own value on a header line ("- Intent: ...") of an AI draft. The agent does not know when a
    file was accepted and may invent a date, so the facts PRISM records win."""
    line = re.compile(rf"^(\s*[-*]\s*)(\*\*)?{re.escape(label)}(\*\*)?\s*:.*$", re.MULTILINE)
    return line.sub(lambda m: f"{m.group(1)}{label}: {value}", text, count=1)


def _spec_facts(req: dict[str, Any]) -> str:
    """What PRISM knows for certain, ahead of the intent and the conversation, so the agent does not fall back to
    an older title or name from the conversation (D160)."""
    accepted = (req.get("accepted") or {}).get("intent") or {}
    by = accepted.get("by")
    lines = [f"Title: {req['title']}", f"Model name: {req.get('model') or req.get('model_name')}",
             f"Layer: {req.get('layer')}",
             f"Inputs in the catalog now: {', '.join(req.get('inputs') or []) or 'none matched yet'}",
             f"The intent below is version {accepted.get('version', '?')}, accepted by {by or 'a reviewer'}."]
    answered = [f"- {q['text']} -> {q['answer']}" for q in req.get("questions", []) if q.get("answer")]
    open_q = [f"- {q['id']}: {q['text']}" for q in req.get("questions", []) if not q.get("answer")]
    if answered:
        lines += ["Answered questions:"] + answered
    if open_q:
        lines += ["Open questions (PRISM flags each one itself; do not repeat them in concerns):"] + open_q
    return "\n".join(lines)


def _spec_head(spec: str, req: dict[str, Any]) -> str:
    """PRISM's own facts on the spec's title and header lines: the accepted date, the request title (which a
    person may have corrected in the intent) and the model name and layer."""
    spec = re.sub(r"\A\s*#\s*Spec\s*:.*", f"# Spec: {req['title']}", spec, count=1)
    spec = set_meta(spec, "Intent", accepted_line(req, "intent"))
    if req.get("layer"):
        spec = set_meta(spec, "Layer", req["layer"])
    model = req.get("model") or req.get("model_name")
    return set_meta(spec, "Model", model) if model else spec


def draft_spec(settings: Settings, llm: llm_mod.LLMSettings, req: dict[str, Any], note: str | None = None
               ) -> dict[str, Any]:
    status = llm_mod.status(llm)
    notice = None
    if status["available"]:
        try:
            skills = "\n".join(f"- {name}: {s['title']}. {s['description']}"
                               for name in SPEC_SKILLS for s in [model_agent.get_skill(name)])
            skills += "\n- data-standards: snake_case, decimal amounts, UTC timestamps, audit columns."
            system = SPEC_SYSTEM.format(template=template("spec")["body"], skills=skills,
                                        catalog=_catalog_for_prompt(domain_catalog(settings, req["domain"]),
                                                                    set(req.get("inputs") or [])))
            user = (_spec_facts(req) + f"\n\nAccepted intent.md:\n{req['current'].get('intent', '')}\n\n"
                    f"Conversation:\n{_transcript(req)}"
                    + (f"\n\nReviewer note for this redraft: {note}" if note else ""))
            with ai_log.scope(feature="spec"):
                reply = extract_json(llm_mod.complete(llm, system, [{"role": "user", "content": user}]))
                spec = str(reply.get("spec_markdown") or "").strip()
                missing = [h for h in _headings(template("spec")["body"]) if f"## {h}" not in spec]
                if not spec or missing:
                    ai_log.result("dropped", f"the spec misses headings: {', '.join(missing) or 'all'}")
                    raise ValueError(f"the spec misses headings: {', '.join(missing) or 'all'}")
                ai_log.result("used")
            open_q = [q["text"] for q in req.get("questions", []) if not q.get("answer")]
            concerns = [{"kind": "agent_concern", "severity": "medium", "text": str(c)}
                        for c in reply.get("concerns") or [] if str(c).strip() and not repeats_question(str(c), open_q)][:5]
            spec = _spec_head(spec, req)
            return {"drafter": "ai", "notice": None, "spec": spec + "\n", "concerns": concerns}
        except (llm_mod.LLMUnavailable, ValueError, KeyError, TypeError) as exc:
            notice = f"AI design agent unavailable ({str(exc).rstrip('.')}). The rule-based agent wrote this spec."
    else:
        notice = f"AI design agent unavailable: {status['reason']} The rule-based agent wrote this spec."
    return {"drafter": "rules", "notice": notice, "spec": rules_spec(settings, req, note), "concerns": []}
