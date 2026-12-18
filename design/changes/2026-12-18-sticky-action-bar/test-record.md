# Test record: next-step buttons stay in view

- Spec: `./spec.md`
- Commit: `feature/prism-sticky-action-bar` (this branch's head)
- Where: Linux, Python 3.13.18, Node 22.23.5; local engine (`local_iceberg`); Chromium through Playwright
- Recorded by: verifier, 2026-12-18

Status per line: PASS (seen, with evidence), FAIL (seen failing) or NOT OBSERVED (not run, with the reason).

## make verify
```
PASS          python tests                       1250 passed, 41 skipped [111s]
NOT OBSERVED  skipped python tests               41 skipped: 27 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [10s]
PASS          web tests                          353 passed [14s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines)
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```

## How the app ran
- `cd web && npm run build`, then `python -m prism --config <temp>/config.yaml serve --port 8010` with landing,
  warehouse and a SQLite metadata database in a temp folder. Signed in as the demo user "Data engineer".
- AI was not set up (no SDK), so Draft with AI fell back to the rule-based draft. To see the wait and the failure,
  the browser held the first `POST /api/onboard` for 6 s and answered 504 with a plain message, and held the
  second one for a moment before letting it through.

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1-A7 | PASS | Vitest `src/components/actionBar.test.tsx`, 8 of 8 passed. |
| A8 | PASS | At 1440x900: before drafting, the bar is the bottom strip of step 4 with "Pick how to write the draft." (01). After Draft with AI and a scroll to the top, the bar stayed at the bottom of the window reading "Drafting with AI… 3s" with the one-minute note, both buttons off (02). After the 504 it stayed there with the message in red (03). The second try opened the editor. Scrolled down to Tests, the editor's bar showed "Draft saved and checked. Approve it when it is right." with Discard draft and Approve (04); the header keeps only Delete object (05). |

Screenshots (deviceScaleFactor 2) are outside the repo, in the project files folder `sticky-action-bar/`.
