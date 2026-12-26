# Spec: publish says when the AWS runtime has not passed the shared test cases

- Intent: `./intent.md` (approved 2026-12-26)
- Status: approved 2026-12-26
- Decisions: adds D224; relies on D90, D186, D223

## Design
- Spec fields: none.
- Release file: a LUMEN release may carry `shared_cases: {contract: "prism-shared-cases/v1", passed: {<case>: <digest>}}`
  in `lumen-release.json`. `lumen_releases.describe` keeps it as `cases` beside the capabilities. A release without
  the block has `cases: null`.
- Core: `prism/core/case_proof.py`.
  - `proof(settings, spec, lumen_version)`: the cases whose rules the spec uses too (D223), the ones the release has
    not passed with the digest of this PRISM's pack, and the rules of the spec that none of those cases has.
  - `notes(settings, specs, lumen_version)`: the same as plain sentences. Nothing when all is proven.
  - `required(settings)`: `runtime.require_cases` in `config.yaml`, off unless set.
  - `case_rules.words(rule)`: a rule id in plain words, for the notes.
- Publish (`job_bundle.render`, `render_group`): an object's bundle gets the notes as warnings. With
  `runtime.require_cases: true` they are reasons: the object is held back like any other thing the release cannot do.
  A run group has no notes, only reasons, so it shows them only when the setting is on.
- API, CLI, UI: no change. The publish preview already shows a bundle's warnings and its refusal.
- Engines: none.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a release file with a `shared_cases` block | PRISM reads the releases | the release has the passed cases and their digests; a release without the block has none |
| A2 | test | `payment_in_transit`, pinned to a release that lists nothing | the bundle is rendered | one warning says that the release does not say which cases it passed; the object can be published |
| A3 | test | the same object, a release that passed all its cases but one | the bundle is rendered | the warning names that case; the object can be published |
| A4 | test | a release that passed a case with another digest | the proof is worked out | that case counts as not passed |
| A5 | test | a release that passed every case the object needs | the bundle is rendered | no warning about cases |
| A6 | test | A3, with `runtime.require_cases: true` | the bundle is rendered | the object is blocked and the first warning is the reason |
| A7 | test | an object with a column that stays in staging only, and a release that passed every case | the proof is worked out | the note says that no case covers columns that stay in staging only |
| A8 | test | a run group with `payment_in_transit` | the group is rendered with the setting off, then on | off: no warning about cases; on: the group is refused with the reason |
| A9 | ui | the seeded `fin.payment_in_transit` and a linked repository | Publish to domain repo is opened | the preview shows the note about the shared test cases |

## Tests to write first
- A1: `tests/test_case_proof.py::test_the_release_file_says_which_cases_passed`
- A2 to A6: `::test_a_release_that_lists_nothing_gets_a_note`, `::test_a_case_that_did_not_pass_is_named`,
  `::test_an_older_version_of_a_case_does_not_count`, `::test_a_proven_object_has_no_note`,
  `::test_the_setting_turns_the_note_into_a_stop`
- A7: `::test_a_rule_without_a_case_is_named`
- A8: `::test_a_run_group_is_held_only_with_the_setting`

## Standards check
- deploy-through-iris: only the pinned release's own file is read, through `lumen_releases`.
- thin-front-ends: all logic in core; no route or screen changes.
- plain-language: notes use common words; a rule is shown in plain words (`case_rules.WORDS`), and a test fails when a
  rule of a case or of a seeded object has none.
- decisions-log: D224.

## Risks and rollback
- Every object publish shows one more note until a LUMEN release lists its cases. The note does not stop a publish.
- With the setting on, nothing can be published on a release that lists no cases. It is off by default.
- Rollback: remove `case_proof` and its two calls in `job_bundle`. No stored file changes shape; the kept release list
  only gains a key.

## Not in this spec
- Models, and "Check with LUMEN".
