# Spec: <outcome in a few words>

- Intent: `./intent.md` (approved <YYYY-MM-DD>)
- Status: draft | approved <YYYY-MM-DD>
- Decisions: <D-numbers this adds or relies on>

## Design
<What changes, layer by layer. Name files and functions; reuse what analysis/repo-map.md lists.>
- Spec fields: <new or changed fields, defaults, how old specs still load>
- Core: <functions in prism/core or prism/connectors>
- API and CLI: <routes and commands; thin, they only call core>
- UI: <screens and controls in web/src; specs stay editable from the UI>
- Engines: <local and Spark behaviour; the spec does not change between engines>

## Acceptance
Each line is one observable check: given a state, when an action, then a result. Kind: ui, api, cli or test.

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | <seeded object or synthetic file> | <action> | <exact result a person can see> |
| A2 | test | | | |

## Tests to write first
- A1: `tests/test_<area>.py::test_<behaviour>` (and `web/src/<area>.test.tsx` for the screen)
- A2:

## Standards check
<For each relevant skill in .claude/skills/, one line on how this design follows it.>

## Risks and rollback
<What could break for existing specs, local warehouses or domain repos, and how to undo it.>

## Not in this spec
<Anything from the intent's "Not in this intent", plus anything deferred while designing.>
