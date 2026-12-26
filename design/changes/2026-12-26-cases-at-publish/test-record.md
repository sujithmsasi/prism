# Test record: publish says when the AWS runtime has not passed the shared test cases

- Spec: `./spec.md`
- Commit: 924e683 on `feature/prism-cases-at-publish` (tree clean)
- Where: Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0; local engine in the walk; Spark (PySpark 4.1.4, Java 21) in `make verify`
- Recorded by: verifier agent, 2026-12-26; the `make verify` summary added by the author the same day

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
The run is of commit cdb5adc: the code of 924e683 with `feature/prism-demo` merged in and the decisions' new numbers.
```
PRISM verify summary: commit cdb5adc, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3533 passed, 15 skipped, 7 warning [3853s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [3s]
PASS          web build (type check + bundle)     [16s]
PASS          web tests                          653 passed [32s]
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
Test lines ran one by one, from the repo root, as
`python -m pytest tests/test_case_proof.py::<name> -q -p no:cacheprovider -m "not spark" --basetemp=<tmp>`.
The table gives the test name and the result line. The tests read the releases from a stand-in for GitHub.

| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `::test_the_release_file_says_which_cases_passed` -> `1 passed, 1 warning in 0.61s`. |
| A2 | PASS | `::test_a_release_that_lists_nothing_gets_a_note` -> `1 passed, 1 warning in 0.56s`. |
| A3 | PASS | `::test_a_case_that_did_not_pass_is_named` -> `1 passed, 1 warning in 0.54s`. Seen in the walk for A6 too, with the setting off: publishable `True`, and the note `LUMEN 0.5.0 has not passed 1 of the 6 shared test cases for a load like payment_in_transit. The rows in AWS can differ from the rows in PRISM. Not passed: qlik_older_file_comes_again.` |
| A4 | PASS | `::test_an_older_version_of_a_case_does_not_count` -> `1 passed, 1 warning in 0.54s`. |
| A5 | PASS | `::test_a_proven_object_has_no_note` -> `1 passed, 1 warning in 0.54s`. |
| A6 | PASS | `::test_the_setting_turns_the_note_into_a_stop` -> `1 passed, 1 warning in 0.54s`. This test uses a release that passed no case, and it reads the refusal, not the first warning. So the line was also walked through core as written: the release of A3 (every case but `qlik_older_file_comes_again`), the same stand-in for GitHub, `runtime.require_cases: true` in a `config.yaml` in `<tmp>`. Result: publishable `False`; refusal `LUMEN 0.5.0 has not passed 1 of the 6 shared test cases for a load like payment_in_transit. The rows in AWS can differ from the rows in PRISM. Not passed: qlik_older_file_comes_again. So it cannot be published yet. It still runs in PRISM.`; the bundle has one warning and it is that same sentence; no infra file. |
| A7 | PASS | `::test_a_rule_without_a_case_is_named` -> `1 passed, 1 warning in 0.54s`. |
| A8 | PASS | `::test_a_run_group_is_held_only_with_the_setting` -> `1 passed, 1 warning in 0.53s`. |
| A9 | NOT OBSERVED | Not seen in the browser: the publish preview needs a domain repository linked on GitHub, and this machine has none. The app was not started. Partial evidence through core only: `job_bundle.render` for the seeded `payment_in_transit`, adapter `glue_spark`, pinned to LUMEN 0.3.0, settings in `<tmp>`, printed `True` (publishable) and `['LUMEN 0.3.0 does not say which shared test cases it passed. So nobody has shown that payment_in_transit gets the same rows in AWS as in PRISM.']`. This shows the bundle carries the note. It does not show that the preview prints it. |

## Also seen
- Each test run printed one warning from a library, not from PRISM: `StarletteDeprecationWarning: Using httpx with starlette.testclient is deprecated; install httpx2 instead.`
- In the bundle rendered for A9 the note about the cases was the only warning.
- With the setting on, the note and the refusal are one sentence: the bundle's only warning is the reason in full.
- Nothing was written in the worktree. Each command ran with `PYTHONDONTWRITEBYTECODE=1` and pytest with `--basetemp=<tmp>`. `git status --porcelain --ignored` gave the same list before and after.
- `make verify` did not run in this walk. The author ran it after the walk; its summary is above. No screenshot and no
  browser console were taken.

## Not observed, and who checks it
- A9, the note in the publish preview, and the browser console -> the release owner, on a machine with a linked domain
  repository, before the pull request is merged.
- gitleaks and personal patterns (not installed here, see the summary) -> platform owner, before code leaves the repo.
