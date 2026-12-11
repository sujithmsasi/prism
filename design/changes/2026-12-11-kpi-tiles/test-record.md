# Test record: coloured KPI tiles, and no stale UI after a pull

- Commit: a96e0d2 (branch feature/prism-kpi-tiles, base 7c17c9a)
- Date: 2026-12-11

## make verify
```
PRISM verify summary: commit a96e0d2, Linux, Python 3.13.18, Node v22.23.5
PASS          python tests                       1047 passed, 27 skipped
NOT OBSERVED  skipped python tests               27 skipped (PySpark, cfn-lint, boto3, anthropic, grpc not installed)
PASS          web build (type check + bundle)
PASS          web tests                          285 passed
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
| A1 | PASS | `tests/test_web_bundle.py`; also seen live: after touching `web/src/index.css`, `prism serve` logged "web/dist is older than the UI source (web/src/index.css) ... npm run build" |
| A2 | PASS | `tests/test_web_bundle.py` |
| A3 | PASS | `tests/test_web_bundle.py`; live GET / answered `cache-control: no-cache` |
| A4 | PASS | `web/src/theme.test.ts` |
| A5 | PASS | Playwright screenshots at 1680x1050 (scale 2) of Domains and domain pages, light and dark, checked by eye: teal, blue, green, amber tiles with corner circles; Needs attention uses the danger colour when it has failures |
