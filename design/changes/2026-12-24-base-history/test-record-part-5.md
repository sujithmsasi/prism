# Test record: part 5 (A20) of history in base and master tables

- Spec: `./spec.md`. Part 5 is the job configs for AWS (D219). Guide: `docs/base-history.md`, "In AWS"
- Contract for LUMEN: `docs/domain-repo-publish.md`, "History, keys and code lists in a model's job"
- Where: Linux. No AWS account and no LUMEN release was used
- Recorded by: the main session, 2026-12-25

A20 passed as a test. **Nothing of this ran in AWS**, because no LUMEN release can keep versions yet.

## make verify

```
>>> TO FILL IN <<<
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
