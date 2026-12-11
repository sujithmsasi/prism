# Test record: requests, capture to spec

- Spec: `./spec.md`
- Date: 2026-12-10
- Environment: Linux, Python 3.13, Node 22, local engine, no LLM connection (rule-based agent), mock Jira and Confluence

## make verify

```
PRISM verify summary: commit 63c9a70 + uncommitted changes, Linux, Python 3.13.18, Node v22.23.5
PASS          python tests                       1001 passed, 27 skipped [72s]
NOT OBSERVED  skipped python tests               27 skipped: 16 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [11s]
PASS          web tests                          261 passed [14s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
PASS          scrub: personal patterns
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (2 not observed)
```

## Acceptance walk (running app, Playwright, sign-in engineer)

| # | Result | Seen |
|---|---|---|
| A1 | PASS | REQ-1: intent.md v1 by Agent, rule-based draft, words quoted, mart model, three matched inputs, two questions with answer chips |
| A2 | PASS | answer chip "Daily, ready by 06:00 UTC" gave v2 with the answer in Outcome |
| A3 | PASS | "Correct it" saved v3 by the person with its note; after a message the agent replied "I kept your edited intent" and v3 stayed |
| A4 | PASS | Start from Jira FIN-102: sources FIN-102 and Card data handling rules (mock), Ticket FIN-102 and the criteria in the intent |
| A5 | PASS | Submit, Accept: stage Spec, timeline shows the self-accept, spec.md cites star_schema, acceptance table, three flags |
| A6 | PASS | Accept spec.md disabled with "Clear the open flags first: F1, F2, F3" |
| A7 | PASS | flags cleared, spec accepted, stage Plan with "Build it on the Models page" |
| A8 | PASS | Jira set to MCP server with an https URL, saved; Test said the MCP client is not built yet; set back to Mock |
| A9 | PASS | pytest only (`test_sources_text_upload_and_limits`, `test_requests_api_round_trip`) |
| A10 | PASS | pytest only with a stubbed LLM (`test_ai_analyst_and_design_agent`, `test_ai_reply_missing_headings_falls_back_to_rules`); a real LLM call was NOT OBSERVED |
| A11 | PASS | Models page Enter opened REQ-4; Vitest covers Quick draft; a model page shows "Change with a request" |

Screenshots: project files `requests-space/01` to `10`.
