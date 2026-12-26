# Test record: part 5 (A20) of history in base and master tables

- Spec: `./spec.md`. Part 5 is the job configs for AWS (D219). Guide: `docs/base-history.md`, "In AWS"
- Contract for LUMEN: `docs/domain-repo-publish.md`, "History, keys and code lists in a model's job"
- Where: Linux. No AWS account and no LUMEN release was used
- Recorded by: the main session, 2026-12-25

A20 passed as a test. **Nothing of this ran in AWS**, because no LUMEN release can keep versions yet.

## make verify
The main session ran it on e9fad40, with Spark. This is the code of the pull request.

```
PRISM verify summary: commit e9fad40, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3408 passed, 15 skipped, 9 warning [1655s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [4s]
PASS          web build (type check + bundle)     [23s]
PASS          web tests                          632 passed [44s]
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

| # | Status | Evidence |
|---|---|---|
| A20 | PASS | `tests/test_history_job.py`: `test_a_table_that_gets_history_takes_its_readers_with_it` (two readers, both job configs in the pull request) and `test_a_release_that_cannot_keep_history_is_refused` |

## Seen in the browser
The app ran in a new folder outside the repo, with a stand-in for GitHub and the synthetic sample.

| Step | What was seen |
|---|---|
| The publish window of `payment_card`, which got history | "master.payment_card keeps old versions. A report or a query outside PRISM that reads it must take only the rows where latest_row_indicator is 'Y'" |
| The files in it | The job config of the reader `card_sales`, with "Its job reads only the latest rows" |
| Open pull request, and then a new version of the code list | The page of the model says "The domain repository has older values of the code list card_brand. Publish again to send the new values" |

## Review
The reviewer agent read the first commit, 73ad91f. It found three blocking points, and more. Corrected, each with a test:
- The check of a link looked at all versions in AWS, and PRISM looks at the latest rows. So a gone key was not counted
- A reader was missed when its repository was no longer linked, or its folder had changed
- A link that no longer fits gave a server error in place of a message
- A changed surrogate key left the jobs that link to it behind, and nobody was told
- A reader in an open pull request was missed
- A live mart did not ask for the newer release for its end of day check
- An older release got a field that it can refuse

Also done: the contract is written down, and each job file is read from GitHub one time. The corrections were not reviewed again.

Not changed: when a model loses its surrogate key, the contract tells LUMEN to take the property away. No test shows it.

## Not observed
- LUMEN writing versions, running the checks or reading `rows: latest` -> LUMEN, with the first release that can
- The check SQL on Spark. The tests ran it in DuckDB, after a change from Spark SQL
- A real GitHub repository. The tests and the walk used a stand-in
