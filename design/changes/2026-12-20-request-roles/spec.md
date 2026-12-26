# Spec: who may do each request step comes from directory groups

- Intent: `./intent.md` (approved 2026-12-20)
- Status: approved 2026-12-20
- Decisions: D169

## Design
- `prism/core/access.py`: roles, what each may do per step (shown read-only), the mock directory (groups and users
  with made-up ids e1001NN), the groups PRISM proposes per domain, their status (Proposed, Sent to IS, Created,
  Active), the CSV for IS, and the people source choice. State lives in the gitignored settings.local.yaml.
- `people.list_people(settings, domain)`: source `mock` lists the mock users with their roles in that domain.
  `prism` (default) is unchanged. `directory` still says it is not built.
- `auth`: with source `mock`, people sign in with their employee id; their groups are marked as seen.
- Role mode (source `mock` or `directory`), checked in `change_requests` on every action and in the picker:
  raise = product owner, a lead, an engineer or a data scientist; intent = area lead or product owner, not the
  starter; spec and Review = area lead (data engineering technical lead for base and master, data science lead for
  mart), not a builder; Plan, Build, Verify and Make it live = the area's builder role (engineer, or data scientist
  for mart). An admin with no other role cannot accept or approve. A person PRISM does not know is not checked.
- Make it live: when an engineer is named, approving at Review hands the request back to the engineer, who presses
  Make it live. The engineer (or an admin) can hand it to another builder, not the approver. Approval keeps a copy
  of the draft; a changed draft cannot go live. Take back the approval (`POST .../withdraw-approval`): the
  engineer, the approver or an admin, with a note. With no engineer named, approval publishes at once, as before.
- API: `GET /api/access`, `PUT /api/access/source`, `PUT /api/access/groups/{name}`, `POST /api/access/groups/sent`,
  `GET /api/access/groups.csv`. Changes need this machine (like other settings) and, in role mode, an admin or the
  data governance lead.
- Web: Settings > Access (source, roles and what they may do, groups with real name and status, mock users,
  Download for IS). The request page says "Approved. With X to make it live" and the button reads Make it live.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (python) | source mock | list people for finance | mock users with roles from their groups; ids are e and six digits |
| A2 | test (python) | source mock | sign in as e100101 | signed in as Data engineer; the engineer group shows Active |
| A3 | test (python) | role mode | a viewer or admin raises a request | refused; a product owner can |
| A4 | test (python) | role mode, base model request | pick who accepts the spec | only the data engineering technical lead is offered; naming an engineer is refused |
| A5 | test (python) | role mode | name the engineer at spec | only engineers are offered for base; only data scientists for mart |
| A6 | test (python) | role mode, at Review | the admin approves | refused; the lead approves |
| A7 | test (python) | engineer named | the lead approves | stage stays Review, approved, with the engineer; only the engineer makes it live |
| A8 | test (python) | approved | the engineer hands it to a second engineer | the second engineer makes it live; the timeline keeps the hand-over |
| A9 | test (python) | Access | mark groups sent, fill a real name, download CSV | statuses move Proposed, Sent to IS, Created; CSV lists every group |
| A10 | test (python) | role mode | a non-admin changes the Access page | refused |
| A11 | test (web) | Settings > Access | open | roles, groups and mock users show; Download for IS links the CSV |
| A12 | test (web) | approved request | open as the engineer | it says Approved and the button reads Make it live |
| A13 | test (python) | role mode | someone not signed in, or not in the people list, acts or changes the Access source | refused |
| A14 | test (python) | approved, then the draft changes | Make it live | refused; the engineer takes the approval back; the lead approves again; it goes live |
| A15 | test (python) | approved | the approver hands Make it live to someone | refused; an admin can |
