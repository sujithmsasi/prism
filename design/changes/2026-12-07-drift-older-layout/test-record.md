# Test record: older-layout files and missing-columns flags (D106)

- Date: 2026-12-07, Linux, Python 3.13, Node 22, branch feature/prism-drift-older-file
- Failing tests committed first (bc66fb9): 9 of 10 in `tests/test_schema_drift_older_layout.py` failed before the fix.

## make verify
```
PASS          python tests                       694 passed, 21 skipped, 1 warning [60s]
NOT OBSERVED  skipped python tests               21 skipped: 13 x Spark engine not available: PySpark is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 2 x cfn-lint is not installed
PASS          web build (type check + bundle)     [8s]
PASS          web tests                          154 passed [8s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```

## Acceptance lines in the running app (local engine, throwaway landing and warehouse)
| # | Result | How |
|---|---|---|
| 1 | PASS | batch 101, batch 102 flagged, draft approved and published as version 2, Reprocess batch 101: succeeded, "the file is in the layout of spec version 1, so acquirer_reference loaded blank" |
| 2 | PASS (pytest only) | `test_a_new_file_in_an_earlier_layout_loads_without_force` |
| 3 | PASS (pytest only) | `test_loading_the_file_resolves_its_earlier_flag` |
| 4 | PASS | batch 104 without Interchange (NC) and Acquirer Reference: stopped, flag shows Load with blanks and Dismiss, no Review |
| 5 | PASS | a draft made the old way from that flag shows "Nothing to change for ..." with Discard; the API refuses a new one (pytest) |
| 6 | PASS | Load with blanks on batch 104: loaded 20 rows, flag closed, Schema changes count gone |
| 7 | PASS (pytest only) | `test_a_missing_key_column_cannot_load_with_blanks_but_can_be_dismissed` |
| 8 | PASS (pytest only) | `test_new_columns_flag_still_offers_review` |
| 9 | PASS | editor screenshot above; Vitest `NoChangeNotice` |

Not observed: Spark engine (PySpark not installed here); the Windows run.

## Follow-up 2026-12-08: editor page blank after the refusal
Reported from the demo branch: reloading the editor URL of the old empty draft (`?event=` names a missing-columns
flag) showed only "409: ... has no new columns" and no page. Fixed: that URL reopens the draft the flag made (with
Discard), and when there is none the editor shows "No draft for this schema change" with Go to Schema changes and
Edit the spec. Tests: `test_an_old_empty_draft_from_a_missing_columns_flag_still_opens`,
`web/src/editor/editor-refused.test.tsx` (both failed first, commit 5bc1540).
