# Test record: a first-time viewer understands PRISM in three minutes

- Spec: `./spec.md`
- Commit: 4362469 on `feat/project-thread-kcft35` (the walk and `make verify` ran on this code)
- Where: Linux, Python 3.13.18, Node 22; local engine; Chromium through Playwright
- Recorded: 2026-12-23

Status per line: PASS (seen, with evidence), FAIL or NOT OBSERVED.

## make verify
```
PRISM verify summary: commit 4362469, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2361 passed, 123 skipped, 1 warning [596s]
NOT OBSERVED  skipped python tests               123 skipped: 108 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             11 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [18s]
PASS          web tests                          512 passed [32s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

## How the app ran
`python -m prism --config <temp>/config.yaml serve --port 8010` on the seeded specs, with landing and warehouse in a
temporary folder. One sample file was loaded and one request was moved to the Spec step without an AI connection. An
earlier walk ran on a workspace with no load and no request.

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | Three walks of all twelve stops at 1440x900, 1280x720 and iPhone 14: each stop opened its page, its part was lit, the card covered none of it, and Finish closed the card. |
| A2 | PASS | Each walk opened `#/tour` signed out, signed in, and the first card showed. |
| A3 | PASS | The only calls that were not reads: the sign-in, and the model page's own preview (`POST .../models/preview`), which saves nothing. |
| A4 | PASS | Vitest "skips drafts, and says so when a table has no load or the domain has no request"; also seen in the walk on the empty workspace. |
| A5 | PASS | Vitest "ends with Escape or when another page opens, and starts again from the link". |
| A6 | PASS | Vitest "follows the browser's Back and Forward to the stop each page showed" and "moves with the arrow keys and keeps the page's shortcuts off". |
| A7 | PASS | iPhone 14 and dark theme walks: the card was inside the window at every stop. |

## Also seen
- On a phone the object page was wider than the screen because of its tabs, which pushed the card out of view. The
  tabs now scroll in their own row. The A7 walk covers this; there is no unit test for it.

## Not observed, and who checks it
- Safari and Firefox -> product owner, when needed.
- A screen reader -> not tried; the title and text are announced through `aria-live`.
