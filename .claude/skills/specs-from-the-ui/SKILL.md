---
name: specs-from-the-ui
description: Use when a change creates or edits object, domain, model or run group specs. People onboard and edit specs from the UI form editor; nobody hand-writes YAML, and AI only drafts for a person to approve.
---
# Specs are edited from the UI, not hand-written

Decisions: D10, D11, D16, D27, D29, D70, D100. Code: `prism/core/spec.py`, `prism/core/spec_io.py`, `prism/core/lifecycle.py`, `web/src/editor/`.

## Rule
- A person creates and changes specs in the UI: onboarding wizard, spec editor, model designer, run group editor.
- Every change is a **draft**; a person approves and publishes it. The author is never the approver for a release.
- Pydantic models in `prism/core` are the only validator; the UI shows their errors by field path.
- YAML is written by the canonical writer (`spec_io`, `python -m prism fmt`): fixed key order, one column per line.
- AI (drafter, assistant, modelling agent) proposes; the result is saved as a draft only when a person clicks.
- Edits to a published spec are labelled compatible or breaking; breaking needs an extra confirmation.

## Do
- Add every new spec field to the Pydantic model, the editor form, and a test that round-trips it through the writer.
- Keep raw YAML read-only in the UI.
- Seeded specs come from generators (`data/synthetic/catalog_seed.py`); change the generator, then regenerate.

## Do not
- Ask people to edit YAML by hand, or add a field that only YAML can set.
- Let any agent write, approve or publish a spec without a person's click.
- Hand-edit generated files.
