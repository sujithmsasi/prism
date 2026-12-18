# Test record: who wrote each worked example

- Spec: `./spec.md`
- Commit: `feature/prism-example-origin` at 895dfae
- Where: Linux, Python 3.13.18, Node 22.23.5; local engine; AI replies from a stand-in in tests
- Recorded by: verifier, 2026-12-18

Status per line: PASS (seen, with evidence), FAIL (seen failing) or NOT OBSERVED (not run, with the reason).

## make verify
```
PRISM verify summary: commit 895dfae, Linux 6.18.44-fc-v2836, Python 3.13.18, Node v22.23.5
PASS          python tests                       1286 passed, 32 skipped [139s]
NOT OBSERVED  skipped python tests               32 skipped: 27 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          357 passed [16s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines)
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `test_an_example_records_who_wrote_it_and_who_read_it`, `test_the_marks_survive_the_model_yaml` |
| A2 | PASS | `test_examples_the_agent_writes_are_marked_as_the_agents` |
| A3 | PASS | `test_the_agent_cannot_claim_a_person_wrote_or_read_its_example` |
| A4 | PASS | `test_verify_marks_a_line_only_the_agents_example_checks` |
| A5 | PASS | `test_reading_the_example_clears_the_mark_and_keeps_the_reader` |
| A6 | PASS | `test_reading_an_example_needs_verify_and_a_known_example` |
| A7 | PASS | `test_a_rebuild_keeps_who_wrote_and_read_the_examples` |
| A8 | PASS | `test_the_tests_list_says_who_wrote_each_example` |
| A9 | PASS | `test_a_person_written_example_is_not_marked` |
| A10 | PASS | `test_the_api_route_reads_an_example` |
| A11 | PASS | `requests.test.tsx`: keeps a line only the agent's own example checks in view until a person reads it |
| A12 | PASS | `test_a_client_save_cannot_set_who_wrote_or_read_an_example`, `test_changed_or_copied_examples_lose_their_marks` |

## Not observed
- The request page in a running app with a live AI agent: no AI provider here. The screen is covered by the web
  test only; no screenshot was taken.
