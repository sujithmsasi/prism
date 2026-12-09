# Test record: Salesforce through Amazon AppFlow (D112)

- Date: 2026-12-09, Linux, Python 3.13, Node 22, branch feature/prism-salesforce-appflow
- New feature, not a bug fix: tests were written with the code. cfn-lint was installed for this run only; both
  generated AppFlow templates (scheduled incremental with initial and keys flows; on-demand full with filters)
  passed it (`test_appflow_templates_pass_cfn_lint`).

## make verify
```
PRISM verify summary: commit b0d35d0, Linux 6.18.44-fc-v1401, Python 3.13.18, Node v22.23.5
PASS          python tests                       777 passed, 19 skipped [100s]
NOT OBSERVED  skipped python tests               19 skipped: 13 x Spark engine not available: PySpark is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'
PASS          web build (type check + bundle)     [11s]
PASS          web tests                          172 passed [10s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (3 not observed)
```
PySpark could not be installed in this environment, so the Spark engine tests are not observed. AppFlow local runs
use the local engine; the reader changes (IsDeleted as a delete, Salesforce time fields out of the hash) apply only
to Salesforce objects and are shared by both engines.

## Acceptance lines (local engine, throwaway copy of the repo)
| # | Result | How |
|---|---|---|
| A1 | PASS (pytest only) | the three spec tests named in the spec, plus `test_query_all_on_appflow_needs_an_isdeleted_column` and the writer round trip |
| A2 | PASS | running app: demo org, Connection and objects, "Import with AppFlow", Opportunity imported and published |
| A3 | PASS | running app: Publish to domain repo shows the job config, CloudFormation with the flows, and the notes as checks; pytest asserts the resources |
| A4 | PASS (pytest only) | the three tests named in the spec |
| A5 | PASS (pytest only) | `test_on_demand_full_flow_with_filters`, `test_an_existing_flow_gets_only_the_load_and_its_rule` |
| A6 | PASS (pytest only) | `test_pr_check_needs_a_landing_bucket_for_appflow_jobs` |
| A7 | PASS | running app: Run now with "AppFlow run 1" (40 loaded), "AppFlow run 2" (7 rows: 2 new, 4 updated incl. 1 delete, 1 skipped), "AppFlow keys flow" (1 closed); pytest covers the guard (`would close 39 of 40`, `would close 5 of 40` with new Ids) |
| A8 | PASS | running app as above; Edit domain AppFlow connection saved; spec editor shows every AppFlow field; Vitest files named in the spec pass |

Fixed during the walk: publish notes on a publishable job were titled "Cannot publish with this engine" (now
"Check before publishing"); the method card and the editor said Run was not available for AppFlow objects; a keys
run showed no datalake count.

Screenshots are kept outside the repo.

## Reviewer
Reviewer agent findings fixed: keys guard counts current keys missing from the snapshot; executions load by day
then pull time, initial first; `query_all` on AppFlow needs an IsDeleted column; LandingBucket is seeded for AppFlow
jobs; the guard path uses the SCD2 check; every AppFlow field is in the editor with a writer round-trip test; flow
names capped at 200. FlowStatus: the CloudFormation reference says on-demand flows default to Active and accept it;
it is now set only on scheduled flows. Not done: the deploy workflow's manual run_object input does not start
AppFlow jobs (AppFlow's schedule or Control-M starts them).
