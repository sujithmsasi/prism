# Test record: Salesforce object combobox

- Spec: `./spec.md`
- Commit: 93e2e56 on `feature/prism-sf-object-picker` (clean tree)
- Where: Linux, Python 3.13, Node 22, Chromium (Playwright) at 1600x1000
- Recorded by: verifier, 2026-12-10

## make verify
```
PASS          python tests                       954 passed, 24 skipped, 1 warning [76s]
NOT OBSERVED  skipped python tests               24 skipped: 13 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [11s]
PASS          web tests                          228 passed [13s]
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
| A1 | PASS | web: "puts exact and prefix matches first, main objects before history, then label matches" |
| A2 | PASS | web: "caps the list for large orgs and reports the total" |
| A3 | PASS | web: "opens under the input with one compact row per object, badges and highlighted matches" |
| A4 | PASS | web: "moves with the arrow keys, picks with Enter and closes with Escape", "reopens on the object chosen, so Enter keeps it, and keeps it listed past the cap" |
| A5 | PASS | web: "picks the first match with Enter after the search narrows, even when a later row was active" |
| A6 | PASS | web: "picks with the mouse, clears, and says when nothing matches", "shows drafts, closes on Tab and when focus leaves, and links the hint" |
| A7 | PASS | web: "stays shut and disabled until the objects are fetched" |
| A8 | PASS | Running app, demo org on a `crm` Salesforce system, New object (Bulk API): Fetch objects, the list opened under the field at its width with badges (CDC, In PRISM, custom, history, share); "acc" marked the match in name and label; "opp" and Enter picked Opportunity and named the object opportunity; dark and light themes. Screenshots in project files `sf-object-picker/`. |

## Not observed
- A real org with about 1,460 objects (the demo org has seven; the cap is covered by A2).
- Screen readers (NVDA, JAWS, VoiceOver): judged from the markup only.
- Skipped Python tests and gitleaks, as listed above.
