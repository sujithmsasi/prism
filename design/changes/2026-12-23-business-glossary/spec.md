# Spec: business glossary

- Intent: `./intent.md` (approved 2026-12-23)
- Status: approved with the intent; details reviewed with the pull request
- Decisions: adds D195; relies on D52, D145, D154, D193, D194

## Design
- Spec fields: none. What a person or the agent writes is kept in a glossary file for each domain, not in the spec. So a
  new definition does not make a new spec version, does not run a job again, and LUMEN never sees it.
- Column rules. Each column has a description, a classification, a CDE mark with its criticality level, a business term and a
  calculation. A value comes from the first of these that has one:
  1. a person, on the Glossary page
  2. the spec, for the description and the sensitivity label
  3. the column it is a copy of (inherited)
  4. the agent's draft
  5. what PRISM can work out: a label from the name, a CDE sign, the calculation from the lineage
- Inheritance follows the lineage (D193) on every request, so a new model has the rules at once.
  - Same value (copy, new name or new type): it gets all the rules of the column it comes from. A UNION with another value
    is not a copy. A label that a person or the spec gave is stronger than a guess from the name.
  - The glossary starts at the datalake. Nothing comes from the source system tables.
  - A description that PRISM copied from an input into the model spec does not count as the model's own.
  - Worked out: it gets the highest classification of its inputs. It needs its own description, term and calculation.
  - A value that a person wrote stays. When the column is made in a new way later, PRISM asks for a new look. The person corrects it, or says that it is still right.
- The classification of a datalake column is changed on its spec, because it also decides what the AI sees (D154).
- CDE suggestion. Sensitive data is a CDE by the guide. Two other signs together also give a suggestion: it is a key, many
  tables use it, it is money that feeds a total, or a business test checks it. The level is `Tier 1` for restricted data, and
  is left open for the rest.
- Terms. The id `<domain>/<name in snake_case>` never changes. States: draft, checked, in the catalogue, retired. A term that
  is in the catalogue is read-only in PRISM, and is never deleted. A retired term stays out of the sheet. An approval state can be added later without a change to the file.
- Agent. It gets names, types, descriptions, SQL and the names of existing terms. It gets no table values. Core checks each
  name against the naming rules and sends the problems back, at most three tries. With no AI connection PRISM drafts the term
  names by itself.
- Sheet. 16 columns, one row for each column of the chosen tables, and a second tab with what is still to be confirmed.
  Written with the standard library (`prism/core/xlsx.py`). Headings, source and schema name are settings.
- Files: `<warehouse>/_prism/glossary/<domain>.json`, or the folder in `glossary.folder` of `config.yaml`.
- API: `GET .../glossary`, `GET .../glossary/table`, `PUT .../glossary/column`, `PUT .../glossary/table`,
  `POST .../glossary/draft`, `POST .../glossary/accept`, `PUT` and `DELETE .../glossary/term`, `POST .../glossary/check-name`,
  `GET .../glossary/export`. CLI: `python -m prism glossary <domain> --out file.xlsx`.
- UI. A Glossary page under Run and check with two tabs, Tables and Terms. Links from the object page and the model page.
- Engines: no change.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a person marks a datalake column as a CDE | a model copies or renames the column | the model column has the mark, and says where it comes from |
| A2 | test | a restricted column and an internal column | a model works out one column from both | the new column is restricted, and has no inherited description |
| A3 | test | a value written by a person on a model column | the datalake column or the agent gives another value | the person's value stays |
| A4 | test | a value written by a person | the SQL of the column changes | the column asks for a new look |
| A5 | test | a term name that breaks a naming rule | it is checked | the rule and a better name are given |
| A6 | test | a term that is in the catalogue | a person or the agent changes it | PRISM refuses, and says what to do |
| A7 | test | an agent answer with an owner or an unknown column | it is saved | the owner is left out, and the agent is asked again about the column |
| A8 | test | the AI call for a table | the messages are read | they hold no table value |
| A9 | test, cli | master and mart tables | the sheet is written | it is a valid Excel file with 16 headings in order, one row for each column, and `To Be Confirmed` where nothing is known |
| A10 | ui | the seeded domain | the person opens Glossary | the tables are listed with what is still to check |
| A11 | ui | `onetimetransaction` | the person marks `merchant_account` as a CDE | `merchant_activity` shows it as inherited |
| A12 | ui | a drafted column | the person presses Accept | the draft becomes theirs |
| A13 | ui | the Terms tab | the person types a name with a short form | the rule and a better name are shown |

## Tests to write first
- A1 to A6: `tests/test_glossary.py`
- A7, A8: `tests/test_glossary_agent.py`
- A9: `tests/test_glossary_sheet.py`
- A10 to A13: `web/src/pages/glossary.test.tsx`

## Standards check
- thin-front-ends: the API, CLI and page call core.
- plain-language: "Same value as", "Worked out", "To Be Confirmed", "Critical data element (CDE)".
- decisions-log: D195.
- company-free: only made-up terms in the tests.

## Risks and rollback
- Reset local data removes the glossary file too. `glossary.folder` can point to a private repository instead.
- A model with SQL that PRISM cannot follow inherits nothing. The page says so.
- Rollback: revert the merge. No table and no spec changes.

## Not in this spec
- An approval step, roles for terms, loading terms from the catalogue, shared terms of many domains, and labels that reach
  the AI guard through the lineage.
