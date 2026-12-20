# Plan: only the person who holds an asset's lock changes it

- Spec: `./spec.md` (approved 2026-12-20)
- Branch: `feature/prism-request-locks` off `feature/prism-request-types` (PR for D170)

## Commits, in order
1. Tests for asset locks (Python and Vitest)
2. `asset_locks`, the guards in core, the request lock, the API and the lock card (D171), with the change folder
3. Review fixes, test record; `make verify`; pull request

## Done when
- `make verify` ends `RESULT: PASS`
