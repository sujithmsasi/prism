# Test record: full-width pages, query tables by layer, Salesforce objects table

- Spec: `./spec.md`
- Commit: dd918a9 on `feature/prism-wide-layout` (clean tree)
- Where: Linux, Python 3.13, Node 22, Chromium (Playwright) at 3440x1300
- Recorded by: verifier, 2026-12-10

## make verify
```
PASS          python tests                       954 passed, 24 skipped, 1 warning [80s]
NOT OBSERVED  skipped python tests               24 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          219 passed [13s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
PASS          scrub: personal patterns
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (2 not observed)
```

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | web: "uses the whole window by default and keeps the centred column as a choice", "renders pages full width and remembers Centered from the theme menu" |
| A2 | PASS | web: "opens with layers collapsed except the datalake, and hides tables without data" |
| A3 | PASS | web: same test, and "picks one database like a catalog browser, and a filter opens every layer with a match"; unit: "groups by layer in layer order, data first, and hides empty tables when asked" |
| A4 | PASS | web: "opens on the layer the link names", "opens the linked layer even when another database or a collapsed layer was saved" |
| A5 | PASS | web: "hides the table list to give the editor the width, and brings it back" |
| A6 | PASS | web: "shows every table with the hint when nothing has data yet" |
| A7 | PASS | web: "lists them as a table with the Salesforce object, API, extract, health, last run and links", "filters a long list and says when there is nothing yet" |
| A8 | PASS | Running app with throwaway data (temp config, SQLite metadata), seeded finance_accounting plus a `crm` Salesforce system on the demo org with Account (Bulk), Invoice__c (Pub/Sub) and Contact (AppFlow) published and run. At 3440px the domain overview and source system pages fill the width; Query data opened with only the datalake open and 31 empty tables hidden; the Database picker, staging expand, Hide toggle and hide list worked; Connection and objects showed the three objects as a table; Centered brought back the 1440px column. No console errors besides the expected 401 before sign-in. |

## Not observed
- A real 34-inch display: the browser window was 3440px wide at scale 1; the person's own display scaling was not reproduced.
- Skipped Python tests and gitleaks, as listed above.
