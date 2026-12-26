# Test record: a light theme with clear borders and one palette

- Commit: 71822ea (branch feature/prism-light-theme, base 63c9a70)
- Date: 2026-12-11

## make verify
```
PRISM verify summary: commit 71822ea, Linux, Python 3.13.18, Node v22.23.5
PASS          python tests                       985 passed, 27 skipped
NOT OBSERVED  skipped python tests               27 skipped (PySpark, cfn-lint, boto3, anthropic, grpc not installed)
PASS          web build (type check + bundle)
PASS          web tests                          261 passed
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file in this checkout
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```

## Acceptance
| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `web/src/theme.test.ts` |
| A2 | PASS | `web/src/theme.test.ts` (light and dark) |
| A3 | PASS | `web/src/theme.test.ts` |
| A4 | PASS | `web/src/theme.test.ts` (light and dark sidebar) |
| A5 | PASS | `web/src/theme.test.ts` |
| A6 | PASS | Playwright screenshots at 1680x1050 of domains, domain, system, object runs and tests, models, requests and a request page, light and dark, before (base) and after (this branch merged locally onto the requests branch for the request pages), checked by eye: cards separate from the page, tinted table headers, bordered pills, navy sidebar, readable text. The request page's file card and agent panel share a top edge with the requests branch's own fix. |
