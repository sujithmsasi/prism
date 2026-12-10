# Test record: wide tables stay inside the page

- Commit: 270b370 (branch feature/prism-wide-table-overflow, base de75e52)
- Date: 2026-12-10

## make verify
```
PRISM verify summary: commit 270b370, Linux, Python 3.13.18, Node v22.23.5
PASS          python tests                       954 passed, 24 skipped, 1 warning
NOT OBSERVED  skipped python tests               24 skipped (PySpark, cfn-lint, boto3, anthropic, grpc not installed)
PASS          web build (type check + bundle)
PASS          web tests                          231 passed
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
PASS          scrub: personal patterns
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (2 not observed)
```

## Acceptance
| # | Result | Evidence |
|---|---|---|
| A1 | PASS | `web/src/layout.test.ts` (failed on the base branch, passes at 270b370) |
| A2 | PASS | `web/src/layout.test.ts` |
| A3 | PASS | `web/src/layout.test.ts` |
| A4 | PASS | Playwright sweep of 16 views (model Steps, object overview/spec/runs/data, query results of a 26-column table, workflows, models, activity, logs, system, run groups, editor, settings, domains, onboarding) at 3440, 1600 and 1280px, Full and Centered, Ask PRISM open and shut: 192 measurements, page sideways overflow 0 and no element past the main area's right edge outside a scroll box in every one. Before the fix the Steps page overflowed by 1277px (Full) and 2149px (Centered) at 3440. |
| A5 | PASS | Same sweep: no card header with its last action dropped to the left edge under the title (0 of 192). Screenshots checked by eye: Steps at 3440 Full and Centered, Steps at 1600 with Ask PRISM open. |

## Not observed
- Windows browsers and real 34-inch display: checked in headless Chromium at the same viewport widths.
