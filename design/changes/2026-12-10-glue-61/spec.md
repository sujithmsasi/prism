# Spec: Glue 6.1 and Graviton workers on new repository links

- Intent: `./intent.md` (approved 2026-12-10)
- Status: approved 2026-12-10
- Decisions: D135 (relies on D86, D87, D91, D96, D97, D129)

## Design
- Core, `prism/core/repo_link.py`: `DEFAULT_GLUE_VERSION = "6.1"`; `DomainRepo.glue_version` defaults to it;
  new field `glue_workers: "graviton" | "x86"` (default `graviton`); `glue_release()`;
  `DomainRepo.glue_worker_type(size)` returns `<size>.GRAVITON` when `glue_workers` is `graviton` and the Glue
  version is 6.0 or later (Graviton workers need Glue 6.0), else the plain size; `GLUE6_LUMEN_SINCE = (0, 2, 0)`, the first LUMEN release planned
  for Glue 6 (Spark 4.1, Python 3.14, ANSI mode on).
- Core, `prism/core/job_bundle.py`: `glue_resources(resources, repo)` rewrites every `worker_type` (also the nested
  `glue` block of the split and AppFlow adapters) in the object, run group and Glue model job configs, so the job
  config and the template agree. `glue_notes(repo, adapter, lumen_version)` for the publish previews.
- Core, `prism/core/domain_publish.py`: object, run group and model previews add `glue_notes`; they inform and
  never block.
- Links saved before this change keep their stored `glue_version`: PRISM always writes the field when it saves a
  domain (`domains.update` dumps every field).
- UI: `RepoLinksEditor` defaults to `6.1` and `graviton`, and adds a "Glue workers" choice next to the Glue version.
  `api.ts` gains `glue_workers`.
- Spec fields, engines, API routes and CLI: unchanged.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a new `DomainRepo` | read defaults | `glue_version` 6.1, `glue_workers` graviton |
| A2 | test | links on 5.1, 6.0, 6.1, 7.0 with graviton, and 6.1 with x86 | `glue_worker_type("G.1X")` | `G.1X`, `G.1X.GRAVITON`, `G.1X.GRAVITON`, `G.1X.GRAVITON`, `G.1X` |
| A3 | test | the seeded Adyen object, a default link | render | template `GlueVersion` 6.1, `WorkerType` `G.1X.GRAVITON`, job config `resources.worker_type` the same |
| A4 | test | a link with `glue_version: "5.1"` | render object, run group and model | `G.1X` everywhere, as before |
| A5 | test | a Qlik split object on a default link | render | `DatalakeJob` `G.1X.GRAVITON`; job config `resources.glue.worker_type` the same; the Lambda block unchanged |
| A6 | test | a run group and a Glue model on a default link | render | `G.1X.GRAVITON` in template and job config |
| A7 | test | a 6.1 link pinned to LUMEN 0.1.1, and one pinned to 0.2.0 | `glue_notes` | a note naming 0.2.0 and the x86 choice; none |
| A8 | test | a saved domain whose link has `glue_version: "5.1"` | edit the domain's owner | the link still says 5.1 |
| A9 | test | `glue_workers: "arm"` | validate | refused |
| A10 | test (web) | the repository link editor | add a link | Glue version 6.1, Glue workers Graviton; clicking x86 sets `glue_workers: "x86"` |
| A11 | ui | New domain > repository link | open Repository layout | Glue version 6.1 and the Glue workers choice shown |

## Tests to write first
- `tests/test_glue_61.py` (A1 to A9); `web/src/pages/domainRepos.test.tsx` (A10).

## Standards check
- deploy-through-iris: templates only. engines-and-providers: spec unchanged. thin-front-ends: logic in core.
  tests-and-verify: pytest and Vitest per line, make verify. decisions-log: D135. company-free: generic names.

## Risks and rollback
- An org Region or account without Glue 6.1 or Graviton: set the link's Glue version to 5.1, or its workers to x86.
- LUMEN 0.1.x is tested on Glue 5.1: the preview says so; the job deploys, and a person pins 0.2.0 when it ships.
