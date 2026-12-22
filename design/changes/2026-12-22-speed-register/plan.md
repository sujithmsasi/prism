# Plan: speed settings and the table register

- Spec: `./spec.md` (approved 2026-12-22)
- Branch: `feature/prism-speed-register` off `feature/prism-demo`

## Commits, in order
1. Intent, spec and plan
2. Spec fields, standards and their tests (A1, A2)
3. Register, API, CLI and their tests (A3 to A10)
4. Editor, model designer and register page with Vitest (A3 to A6, A11)
5. Decision D183, `docs/table-register.md`, `config.example.yaml`, `analysis/repo-map.md`
6. `make verify`, test record, pull request

Found while building, fixed with a failing test first: a model that reads a child table of a JSON object could not be
saved, although the input picker offers it. A10 needs it.

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- reviewer agent has no open findings
- verifier agent's test record has every acceptance line PASS, or NOT OBSERVED with the reason
