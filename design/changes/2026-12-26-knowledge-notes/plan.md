# Plan: knowledge notes that an expert approves

- Spec: `./spec.md` (approved 2026-12-26)
- Branch: `feature/prism-knowledge-notes` off `feature/prism-demo`

## Commits, in order
Small commits, each green except the failing-test commits.

1. Refresh `analysis/repo-map.md`
2. This intent, spec and plan
3. Failing tests for A1 to A13 (`tests/test_knowledge.py`, `tests/test_knowledge_api.py`,
   `web/src/pages/knowledge.test.tsx`)
4. Core: `prism/core/knowledge.py`, the starter notes, the `knowledge:` block in config
5. The assistant tools, the routes and the command
6. The Knowledge page and its link in the side menu
7. Decision D221 in `docs/decisions.md`, `docs/knowledge.md`, the repo map
8. `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason and who will check it
