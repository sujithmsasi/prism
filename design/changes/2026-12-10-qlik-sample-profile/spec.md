# Spec: CDC sample profiled at the source details step

- Intent: `./intent.md` (approved 2026-12-10)
- Status: approved 2026-12-10
- Decisions: D128 (relies on D44, D61, D108)

## Design
- Spec fields: none.
- Core: `onboard.suggest_object_name` / `suggest_file_pattern` drop a trailing date or date-time stamp and the
  `__ct` suffix. `Ledger.loaded_by_hash(hash)` lists ledger entries for one content hash across engines.
  `catalog.onboard_suggestions` adds `loaded_before` from `catalog.sample_loaded_before`, matching ledger tables to
  live specs' `table_name`.
- API: `GET /api/onboard/suggest` answers `{object, file_pattern, loaded_before}`.
- UI: `ConnectorOnboarding` profiles and suggests as soon as a sample is chosen (`SampleColumns`,
  `LoadedBeforeNote`), fills a blank Object name, shows why Create draft is disabled; `FileOnboarding` shows
  `LoadedBeforeNote` above the profile.
- Engines: unchanged.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | Qlik and dated file names | suggest | `adyen_receive`, `adyen_receive__ct_*.csv`, `settlement_*.csv`; earlier names unchanged |
| A2 | test (python) | a Qlik change file with before-images | upload, profile, suggest, draft | profiles; `fin_adyen_receive`; draft valid, key `payment_id` |
| A3 | test (python) | a sample loaded by an object | the same content uploaded again, suggest | `loaded_before` names that object and batch |
| A4 | test (web) | CDC (Qlik) form | choose a sample | rows and columns shown, 3 Qlik badges, name filled, loaded-before link, draft sends sample_id |
| A5 | test (web) | CDC (Qlik) form | sample with a bad header | the reason shown, typed columns stay |
| A6 | test (web) | blank form; taken name | look at Create draft | "Name the object…"; "… already exists" |
| A7 | ui | running app, the change file above | choose it on New object, CDC (Qlik) | as in the intent |

## Tests to write first
- `tests/test_onboard.py`, `tests/test_source_types.py`, `web/src/pages/sourceTypes.test.tsx`.

## Standards check
- thin-front-ends: logic in core, UI calls the API. tests-and-verify: pytest and Vitest per line, make verify.
  decisions-log: D128. company-free: synthetic file and names.

## Risks and rollback
- Two requests more per sample choice (profile, suggest), both read-only and fast on samples up to 20 MB.
