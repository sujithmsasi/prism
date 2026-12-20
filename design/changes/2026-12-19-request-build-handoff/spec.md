# Spec: request builds read the real rows, and the engineer owns the build after the spec

- Intent: `./intent.md` (approved 2026-12-19)
- Status: approved 2026-12-19
- Decisions: D164, D165

## Design
- `spark_iceberg.static_table`, `read_static`: a Spark warehouse table through PyIceberg, no Java; the query
  panel's reader uses it too.
- `modelling._raw_input` (local engine): local datalake, else Spark datalake (`SPARK_ONLY_SOURCE`), else the
  sample (`SAMPLE_SOURCE`). A model input built on the way carries `computed from sample rows of ...`.
  `modelling.sample_inputs` names the objects read as sample rows.
- `request_delivery`: `change_report` and `verify` record `sample_inputs`; `_run_checks(sample=...)` turns a
  failing output check into NOT OBSERVED with what the sample rows gave (`sample_result`), marks passes
  `on_sample`, leaves worked examples as they are. build.md, test-record.md and the agent's messages carry
  `sample_note`. The Verify card's next step asks to load data before any fix.
- `change_requests`: `ENGINEER_STAGES` share the `engineer` slot; `NEXT_ASSIGNED["spec"] = "plan"`; default
  engineer = the starter; accept hands over only when the slot changes; `_owner_only` on confirm, automate,
  manual, examples and Fix with agent; `reopen_spec` + `POST .../spec-change`.
- Web: picker "Who will build, verify and fix it?", "Ask to change the spec", engineer stages in the
  Waiting for column, the steward's Build and Verify cards read only.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | an object loaded only on Spark | a model previews on the local engine | it reads the Spark rows; source says so |
| A2 | test (python) | the object on both engines | preview | local rows come first |
| A3 | test (python) | a broken Spark table | preview | sample rows, no error |
| A4 | test (python) | a request whose inputs have no rows | build and verify | a failing SQL line is NOT OBSERVED with the sample result; build.md, test record and message name the objects |
| A5 | test (python) | the same request with loaded inputs | verify | the line fails and blocks, as before |
| A6 | test (web) | Verify on sample rows | render | next step says load data first, no Fix with agent |
| A7 | test (python) | the steward accepts the spec, picks no one | accept | the starter is named for the build; the steward cannot act on Plan, Build or Verify |
| A8 | test (python) | Verify with the engineer named | engineer asks to change the spec | back to Spec with the steward named; the new spec goes back to the engineer |
| A9 | test (python) | Review sends it back to Build | send back | the engineer is named |
| A10 | test (web) | the steward opens Verify | render | waits for the engineer, no next step, no spec-change button |
| A11 | test (web) | Build | Ask to change the spec | posts the note |
