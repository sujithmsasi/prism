# Intent: a business glossary that fills the data catalogue sheet

- Date: 2026-12-23
- Owner: data steward
- Status: approved 2026-12-23
- Ticket: none

## Problem
The data catalogue needs one row for every column of a master or mart: what it holds, its business term, whether it is a
critical data element (CDE), and how it is worked out. Today a domain owner types this by hand. The facts are already in
PRISM: the specs, the sensitivity labels and the lineage. Work done for a datalake column is typed again for every model
that uses it.

## Outcome
A person sets the rules of a column once, at the datalake. Every model that uses the column gets them. The agent drafts what
is missing, with its reason. The person corrects the drafts and downloads the Excel sheet that is sent to data governance.

## Result checked on one real case
The seeded `finance_accounting` domain. `merchant_account` of `onetimetransaction` gets a CDE mark at the datalake, and
`merchant_account` of `merchant_activity` has the mark too. The sheet of `merchant_activity` opens in Excel with 16 headings
and one row for each column.

## Constraints
- thin-front-ends, plain-language, company-free, specs-from-the-ui, deploy-through-iris
- `skills/business-glossary`, `skills/data-classification`, `skills/data-governance`
- The catalogue is the only place for approved terms. A term in PRISM is a draft for it.
- The agent never makes up an owner, a source, a classification or a criticality level.
- No new dependency. Terms of an organisation never go into this repository.

## Not in this intent
- As a data steward, I can approve a term in PRISM with a role, and send it to the catalogue without a file.
- As a data steward, I can load the approved terms of the catalogue into PRISM.
- As a data engineer, I can use one term in many domains.

## Open questions
- OQ1 Do columns that are not CDEs also need a business term? -> data governance. Until then only a CDE needs one.
- OQ2 Which values can Master Layer have? -> data governance. Until then it is free text.
- OQ3 Who approves a change to a Tier 2 CDE? -> data governance. PRISM has no approval step, so nothing waits on it.
