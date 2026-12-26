# Intent: a written plan for a PRISM extension in VS Code and Cursor

- Date: 2026-12-12
- Owner: data engineer in a domain team
- Status: approved 2026-12-12 (write-up only; building it must not hold up PRISM work)
- Ticket: none

## Problem
Data engineers write specs, model SQL and queries in an editor, with git and a terminal beside them. To find an
object, check a spec, run it or query its output they switch to the web app. While typing a spec in the editor they
get no checks and no autocomplete, so mistakes show up only when the spec is saved in PRISM.

## Outcome
A design page and a numbered decision that an engineer can build the first version from, in slices, without changing
how the web app works.

## Result checked on one real case
Docs only. `docs/vscode-extension.md` walks one engineer's day on seeded `finance_accounting.eft_return`: find it in the
side bar, change a column with checks while typing, save a draft, compare with published, run it, query the datalake
table, all against the same PRISM server the web app uses.

## Constraints
- thin-front-ends (D2, D15): the extension calls the PRISM API only; no logic or rule copied from core (D10).
- specs-from-the-ui and the lifecycle (D11, D27): a change is a PRISM draft, approved and published as in the web app.
- engines-and-providers (D29): AI runs in the PRISM server; the Windows laptop reaches Claude through Bedrock only.
- plain-language (D142) for every word on screen; company-free for names, hosts and the publisher id.
- New dependencies (TypeScript build tools, `@vscode/vsce`, `@vscode/test-cli`, the Red Hat YAML extension) need
  approval before slice 1.

## Not in this intent
- As a data engineer, I can install the extension, connect to or start PRISM, and sign in (slice 1).
- As a data engineer, I can browse domains, models, workflows, run groups and requests in the side bar (slice 2).
- As a data engineer, I can edit a spec with checks and autocomplete and save it as a draft (slice 3).
- As a data engineer, I can run an object and query its output from the editor (slice 4).

## Open questions
- OQ1 May the org laptop install a `.vsix`, and is Cursor allowed? -> platform owner
- OQ2 Does the organisation run VS Code's Private Marketplace or an Open VSX registry? -> platform owner
- OQ3 Is the Red Hat YAML extension allowed? -> platform owner
- OQ4 Should engineers ever save straight to repo files with git as the approval? -> domain owner
