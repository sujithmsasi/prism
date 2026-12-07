# Plan: <outcome in a few words>

- Spec: `./spec.md` (approved <YYYY-MM-DD>)
- Branch: `feature/<topic>` off `feature/prism-demo`

## Commits, in order
Small commits, each green except the failing-test commits. For a bug, the failing test is its own commit first.

1. Failing tests for A1, A2 (`tests/...`, `web/src/...`)
2. <core change>
3. <API, CLI and UI change>
4. Decision D<n> in `docs/decisions.md`; docs; refresh `analysis/repo-map.md` if modules moved
5. `make verify`, test record, pull request

## Dependencies
<None, or each new package with why it is needed. Ask before adding.>

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason and who will check it
