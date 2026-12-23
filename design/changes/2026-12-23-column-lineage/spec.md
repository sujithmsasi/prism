# Spec: column lineage

- Intent: `./intent.md` (draft; reviewed with the pull request)
- Status: draft; reviewed with the pull request
- Decisions: adds D193; relies on D83, D94, D101, D161, D178, D182

## Design
- Spec fields: none.
- Core. `prism/core/sql_lineage.py` follows one query (DuckDB SQL) over named relations. It gives, for each output column,
  the input columns its value is made from and how, and the input columns that decide the rows. A traced query is a relation
  too, so the steps of a model are followed one by one. `prism/core/lineage.py` builds the graph of a domain from the
  published specs, and answers the map, a table, a column, the impact of a change, and the exports (`prism-lineage/v1`).
- Kinds. Values: copy, rename, cast, transform, aggregate, system. Rows: filter, join_key, group_by, order.
- What cannot be followed is marked with the reason on the column or the model. It is never guessed. The model still shows
  the tables it reads.
- Freshness. The graph is worked out on each request from the published specs, with the slow part (reading SQL) kept in
  memory by the content of the spec. Nothing is stored, so it cannot be out of date. A model that was never published is
  shown as a draft.
- API and CLI. `GET /api/domains/{domain}/lineage`, `/lineage/table?table=`, `/lineage/column?table=&column=`,
  `/lineage/export?format=csv|json`, `python -m prism lineage <domain> --format csv|json`. The answer of
  `POST` spec preview gains `impact`.
- UI. The Lineage page under Run and check, in place of the "Soon" entry. Links to it from the object page and the model
  page. The spec editor lists the models a breaking change reaches.
- Engines: no change.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | the seeded objects | the graph is built | every datalake column that is not added by PRISM leads back to one source field, also in child tables |
| A2 | test | the seeded models, one of each build mode | the graph is built | their columns lead to the right datalake columns, with the right kind, and nothing is unknown |
| A3 | test | a model that reads another model | its column is followed | it leads through both models to the source |
| A4 | test | SQL that cannot be followed | the graph is built | the model has the reason, and its links to the tables it reads stay |
| A5 | test | a change that removes, renames or retypes a column, or keeps it in staging | the spec is previewed | the models that use it are listed, also when it only decides their rows; other changes list nothing |
| A6 | ui | the seeded domain | the person opens Lineage | the tables are shown by layer with lines between them |
| A7 | ui | `merchant_activity` | the person picks the table and then `total_signed_amount` | the page shows the path from `aps.onetimetransaction` and the SQL of each step |
| A8 | ui | `onetimetransaction` | `amount` is removed in the spec editor | the editor names `card_transaction` and `merchant_activity` before Approve |
| A9 | api, cli | the seeded domain | the exports are downloaded | the CSV has one line for each pair of columns, and the JSON also has the row rules |
| A10 | ui | a table with columns that PRISM adds | the person opens it | those columns are hidden until "Show columns PRISM adds" is ticked |

## Tests to write first
- A2, A4: `tests/test_sql_lineage.py`
- A1 to A5, A9: `tests/test_lineage.py`
- A6 to A8, A10: `web/src/pages/lineage.test.tsx`

## Standards check
- thin-front-ends: the API, CLI, page and editor call `lineage` in core.
- plain-language: "Where it comes from", "Used by", "Decides which rows".
- decisions-log: D193.
- specs-from-the-ui: no new spec field.

## Risks and rollback
- A `sqlglot` update can change what is found. The version is pinned (D161), and the tests hold the lineage of the seeded
  models.
- Very wide domains: the page asks for one table at a time, and the map leaves out source and staging.
- Rollback: revert the merge. Nothing is stored.

## Not in this spec
- The lineage file in the publish pull request, the check `PRISM-LIN-01`, the assistant's answers, and the glossary.
