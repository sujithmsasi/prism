# Spec: speed settings and the table register

- Intent: `./intent.md` (approved 2026-12-22)
- Status: approved 2026-12-22
- Decisions: adds D182; relies on D27, D83, D94, D178

## Design
- Spec fields. `ObjectSpec` and `ModelSpec` get an optional `refresh` block: `every` and `allowed_delay`, both written
  as a number and a unit (`30 minutes`, `1 month`). `ModelSpec` gets an optional `freshness_tier`. Blank fields stay
  out of the YAML, so older specs load and keep their digest. End of day refreshes once a day or slower; the other two
  speeds refresh more than once a day.
- Config. A `freshness:` block holds the standard refresh, allowed delay and slowest refresh of each speed. A blank
  field on a spec uses the standard. A value that cannot be read is logged and the built-in one is used.
- Core. `prism/core/freshness.py`: intervals, standards, the refresh a table really has. `prism/core/register.py`: the
  rows, who uses each table, the flags, and the CSV and JSON exports (`prism-register/v1`).
- Rows. One for each published object (datalake table), its child tables, its 1:1 base table when it is on, and each
  published model. Staging tables and drafts are left out.
- Owner. The spec's owner. When that is a placeholder such as "domain owner", the domain's owner is used.
- API and CLI. `GET /api/freshness/standards`, `GET /api/domains/{domain}/register`,
  `GET /api/domains/{domain}/register/export?format=csv|json`, `python -m prism register <domain> --format csv|json`.
- UI. Table register page under Run and check. Speed, refresh and allowed delay in the spec editor and in the model
  designer. The object page shows the speed with its refresh.
- Engines. No change: the settings do not start or time any run yet.

### Flags
| Code | Kind | When |
|---|---|---|
| `fast_unused` | speed | an object or base model is faster than end of day and no published master or mart uses it |
| `faster_than_users` | speed | it is an object or base model, it is faster than every master and mart that uses it, and each of those has a speed |
| `slow_input` | speed | a model faster than end of day reads a table that is refreshed less often |
| `slower_than_speed` | speed | the refresh is slower than the slowest one allowed for its speed |
| `no_speed` | details | a model has no speed |
| `no_owner` | details | neither the spec nor the domain names a real owner |

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a spec without `refresh` | it is loaded and written back | the YAML is unchanged, for all seeded objects |
| A2 | test | an intraday spec with `every: 1 day`, or an end of day one with `every: 30 minutes` | it is validated | it is refused, with the error on `refresh` |
| A3 | ui | the seeded domain | the person opens Table register | every published object, child table and model is listed with its speed and refresh |
| A4 | ui | `payment_in_transit` is intraday and unused | the person filters on Speed to check | it is listed with the reason |
| A5 | ui | the same object | its speed is changed to End of day in the editor, then approved and published | the register no longer flags its speed |
| A6 | ui | the model `merchant_activity` | its speed is set to Intraday and it is published | the register flags it, because its inputs are refreshed once a day |
| A7 | ui | a domain whose owner is a placeholder | the person gives the domain a real owner | rows with a placeholder owner show the domain's owner |
| A8 | api | the seeded domain | the CSV and JSON exports are downloaded | both hold one line per table, with the refresh also as an ISO 8601 duration |
| A9 | cli | the seeded domain | `python -m prism register finance_accounting --format csv` | it prints the same rows as the API export |
| A10 | test | a JSON object with child tables, where only one child table is used | the register is built | the object is not flagged as unused |
| A11 | test | a model with a speed and refresh | the agent or a suggestion redraws it in the designer | the speed and refresh are kept |

## Tests to write first
- A1, A2: `tests/test_freshness.py`
- A3, A4, A6 to A10: `tests/test_register.py`
- A3 to A5, A11: `web/src/pages/register.test.tsx`

## Standards check
- specs-from-the-ui: both new fields are in the forms, and the canonical writer round-trips them.
- thin-front-ends: the API, CLI and page call `register` and `freshness` in core.
- plain-language: labels say "Speed", "Refresh every" and "Allowed delay".
- company-free: no names; owners in the seeds stay placeholders.

## Risks and rollback
- A spec that sets `refresh`, or a model that sets a speed, carries fields that a LUMEN release may not know. LUMEN's
  spec readers must accept them before such a spec is run in AWS. Specs that leave them blank are not affected.
- Rollback: revert the merge, after clearing `refresh` on specs that use it.

## Not in this spec
- Starting runs by speed, the change list, and checking which tables are late now.
