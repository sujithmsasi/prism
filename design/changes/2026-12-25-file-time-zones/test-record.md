# Test record: local times load as the right UTC time, and the next file is found

- Spec: `./spec.md`
- Commit: 6019aa4 on `feature/prism-file-time-zones` (only this record was added after it)
- Where: Linux, Python 3.13.18, Node v22.24.0; local engine
- Recorded on: 2026-12-25

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
```
PRISM verify summary: commit 6019aa4, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       2850 passed, 144 skipped, 7 warning [1139s]
NOT OBSERVED  skipped python tests               144 skipped: 129 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [17s]
PASS          web tests                          595 passed [33s]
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

## Acceptance lines
The app lines used a made-up file, `payments_accounting_report_filtered_2023_08_08_2023_08_08_09b88550.csv`, with three
rows (one CET, two CEST) and Chromium.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `tests/test_file_time_zones.py`. Also in the app: 13:00 CET is stored as 12:00 UTC, 13:00 CEST as 11:00 UTC |
| A2 | PASS | `tests/test_file_time_zones.py`, with a stand-in AI that renames both columns |
| A3 | PASS | `tests/test_file_time_zones.py`: codes, offsets and names; `IST` stops with its message |
| A4 | PASS | `tests/test_file_time_zones.py`. Also in the app: the suggested pattern is `payments_accounting_report_filtered_*.csv` |
| A5 | PASS | App: the draft shows "Time zone from time_zone"; a change to UTC was saved and read back |
| A6 | PASS | App: the note "No time column uses time_zone" shows. The change is marked breaking, and approve without the tick is refused (409) |

## Also seen
- After the time zone was chosen on a live object, Reprocess kept the old time (13:00 UTC), as the message says.
- After the object was deleted and onboarded again, the same rows had the right time (11:00 UTC).
- No page errors in the browser.

## Not observed, and who checks it
- Spark tests: PySpark is not installed on this machine -> engineer, on a machine with Spark.
- A draft from a real AI model (`make eval-live`): no key here -> engineer, with a key.
- LUMEN and AWS: nothing ran there -> LUMEN needs the same zone code list first.
- gitleaks and personal patterns: not set up here -> engineer, before the code is copied out.
- A real Adyen file: only made-up files are allowed here.
