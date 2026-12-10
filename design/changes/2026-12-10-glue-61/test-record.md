# Test record: new repository links default to Glue 6.1 on Graviton workers

- Spec: `./spec.md`
- Commit: f578cd5 on `feature/prism-glue-61` (clean tree)
- Where: Linux, Python 3.13.18, Node v22.23.5; local engine (local_iceberg), headless Chromium (Playwright)
- Recorded by: verifier agent, 2026-12-10

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run on cfad10d after the review fix (a LUMEN move rewrites worker types for the link's Glue version, with
`test_a_lumen_move_rewrites_worker_types_for_the_links_current_glue_version`); the only uncommitted file was this
test record.

```
PRISM verify summary: commit cfad10d + uncommitted changes, Linux 6.18.44-fc-v1478, Python 3.13.18, Node v22.23.5
========================================================================
PASS          python tests                       1005 passed, 27 skipped [74s]
NOT OBSERVED  skipped python tests               27 skipped: 16 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [12s]
PASS          web tests                          253 passed [14s]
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

The 4 cfn-lint tests, skipped above, pass with cfn-lint 1.62.0 on PATH (`4 passed`): its CloudFormation schema
lists `G.1X.GRAVITON` among the `AWS::Glue::Job` worker types. The acceptance lines below were walked on f578cd5;
the fix after it changes only the LUMEN-move path, covered by the new test.

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | `python -m pytest tests/test_glue_61.py -v` -> `test_new_links_default_to_glue_61_on_graviton PASSED`. The whole file: `19 passed in 2.95s` |
| A2 | PASS | `test_worker_type_follows_glue_version_and_workers[5.1-graviton-G.1X]`, `[6.0-graviton-G.1X.GRAVITON]`, `[6.1-graviton-G.1X.GRAVITON]`, `[7.0-graviton-G.1X.GRAVITON]`, `[6.1-x86-G.1X]` all PASSED (and `test_glue_release_compares_by_number` PASSED) |
| A3 | PASS | `test_object_on_a_default_link_is_glue_61_graviton PASSED`. Also seen in the running app: the publish preview of `adyen_settlement_detail` on a default link rendered `GlueVersion: '6.1'` and `WorkerType: G.1X.GRAVITON` in `prism/generated/cloudformation/adyen/adyen_settlement_detail.yaml`, and `"worker_type": "G.1X.GRAVITON"` in `prism/generated/jobs/adyen/adyen_settlement_detail.json` |
| A4 | PASS | `test_links_on_glue_51_render_as_before` (object), `test_run_group_on_glue_51_is_x86` (run group), `test_glue_model_on_glue_51_and_emr_model_untouched` (model): all PASSED |
| A5 | PASS | `test_split_datalake_job_is_graviton_and_the_lambda_is_unchanged PASSED` |
| A6 | PASS | `test_run_group_on_a_default_link_is_graviton PASSED`, `test_glue_model_on_a_default_link_is_graviton PASSED` |
| A7 | PASS | `test_glue_note_when_the_lumen_release_predates_glue_6 PASSED` (and `test_publish_preview_carries_the_glue_note PASSED`). Also seen via the API: the preview for a 6.1 link pinned to LUMEN 0.1.1 had `warnings: ["This link runs Glue 6.1 (Spark 4.1, Python 3.14) on Graviton (arm64) workers; set Glue workers to x86 on the link if a library has no arm64 build. LUMEN 0.1.1 is tested on Glue 5.1; LUMEN 0.2.0 is the first release planned for Glue 6. Pin 0.2.0 or later once it ships, or set the link's Glue version to 5.1 until then."]` |
| A8 | PASS | `test_a_saved_link_keeps_its_glue_version_when_the_domain_is_edited PASSED` |
| A9 | PASS | `test_unknown_worker_architecture_is_refused PASSED` |
| A10 | PASS | `cd web && npx vitest run src/pages/domainRepos.test.tsx -t "Glue version and workers"` -> `Tests 2 passed \| 21 skipped (23)`; verbose: `RepoLinksEditor Glue version and workers (D135) > defaults a new link to Glue 6.1 on Graviton and switches its workers to x86` and `> explains the workers for the link's Glue version`, both passed |
| A11 | PASS | App on port 8010 with throwaway landing, warehouse and SQLite metadata DB under a temp folder. Playwright: signed in as demo user `admin`, New domain, filled Details/Ownership/Source systems, step 4 Repositories, Link a repository, opened Repository layout. Read: `Repository 1 Glue version` value `6.1`; Glue workers group: `Graviton (arm64)` aria-pressed `true`, `x86` aria-pressed `false`; hint "Cheaper per DPU-hour; native libraries need arm64 builds". Screenshot: `/mnt/project-files/glue-61/01-link-glue-workers.png` (outside the repo). Console: one `401 (Unauthorized)` resource error, from `GET /api/auth/me` before sign-in (see Also seen) |

## Also seen
- Publish preview through the API (requested extra check): `PUT /api/domains/finance_accounting` with one link
  (`repo: example-org/fin-aws`, `lumen_version: 0.1.1`, no Glue fields) saved the link with `glue_version: "6.1"`
  and `glue_workers: "graviton"` filled in. `GET /api/objects/finance_accounting/adyen_settlement_detail/domain-repo/preview`
  -> HTTP 200, `adapter: glue_spark`, `lumen_version: 0.1.1`, 8 files rendered (spec, job, infra, lock, check script,
  checks workflow, buildspec, parameters), the Glue 6 warning quoted under A7, `repo_error: "No GitHub token: set
  PRISM_GITHUB_TOKEN in Settings > Domain repositories"` (expected: no GitHub here), `publishable: true`. The edit
  went to the temp warehouse's local overrides, not to `specs/`.
- Console 401: each fresh page load calls `GET /api/auth/me` before sign-in and gets 401 (app log:
  `WARNING prism.http ... GET /api/auth/me -> 401`). Expected for a signed-out page, not from this change.
- App log location: started with `--config <temp>/config.yaml` whose `logging.dir` pointed to the temp folder, the
  server still logged to `<repo>/logs/prism.log` (it printed "(config.yaml)"). `logs/` is gitignored, so the tree
  stays clean, but `serve --config` does not seem to apply the logging section. Not part of this change.
- Log masking: the app log line for the preview reads `No GitHub token: *** PRISM_GITHUB_TOKEN in Settings > Domain
  repositories`; the masker replaced the word "set" after "token:". The API response is not masked. Cosmetic, not
  part of this change.

## Not observed, and who checks it
- `make verify` summary block: not re-run here (HEAD unchanged at f578cd5); the block from the earlier run should
  be pasted by the session that ran it.
- Spark and boto3 python tests skipped by `make verify` -> engineer, on a machine with PySpark 4.1, Java 17 and
  boto3, before the pull request merges.
- scrub: secrets (gitleaks not installed) and scrub: personal patterns (`.scrub-patterns` missing) -> the person
  copying the repo out, with `make scrub` on their own machine.
- A real Glue 6.1 deploy on `G.1X.GRAVITON` workers (no AWS here) -> domain repository owner, after the first merged
  pull request on a 6.1 link.
