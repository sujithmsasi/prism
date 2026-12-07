# Test record: <outcome in a few words>

- Spec: `./spec.md`
- Commit: <short sha> on `feature/<topic>`
- Where: <OS, Python, Node; local engine or Spark>
- Recorded by: verifier agent, <YYYY-MM-DD>

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
```
<paste the block from "PRISM verify summary" to "RESULT:">
```

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS / FAIL / NOT OBSERVED | <command and output excerpt, API response, screenshot path, or why not observed> |

## Also seen
<Anything unexpected while walking the lines: console errors, warnings in the app log, slow steps.>

## Not observed, and who checks it
- <line or check> -> <role>, <when> (for example: Spark tests on the Windows laptop)
