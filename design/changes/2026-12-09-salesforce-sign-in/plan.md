# Plan: Sign in with Salesforce and encrypted connection secrets

- Spec: `./spec.md` (approved 2026-12-09)
- Branch: `feature/prism-salesforce-signin` off `feature/prism-demo` (c770b19)

## Commits, in order
1. Wrap the Key and base badges on the object page
2. Connector and demo org: PKCE, authorize URL, code exchange, with tests
3. Encrypted secret store, `cryptography` as a core dependency, with tests
4. Sign-in core, API and UI, with pytest and Vitest
5. D111, docs, repo map, design files, test record

## Dependencies
`cryptography>=42` becomes a core dependency (decided 2026-12-09): Python has no built-in encryption, and it was
already the optional extra for JWT bearer sign-in. It ships wheels for Windows and Python 3.14.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head, summary pasted in the PR
- test record has every acceptance line PASS, or NOT OBSERVED with the reason
