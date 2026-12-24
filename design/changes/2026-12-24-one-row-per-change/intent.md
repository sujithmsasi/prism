# Intent: read each asked change on its own row

- Date: 2026-12-24
- Owner: data engineer
- Status: draft; reviewed with the pull request
- Ticket: none

## Problem
A person can send many changes to a build at once. When the AI gives no usable answer, the request page and build.md show
all of them as one block of text, with one result. The points F24, F25 and so on are hard to find. Some sentences end
with two full stops. The page also says "The AI is not working" when the AI did answer, but wrote too much.

## Outcome
Each change has its own row: its number, the problem, the fix asked for and its own result. Old builds read the same way.
The page gives the true reason when an AI answer was not used. A build of a wide table does not reach the limit so soon.

## Result checked on one real case
A build with five asked changes and an AI answer that was too long. Today it is one row. It must be five rows, each "Not
made", on the page and in build.md.

## Constraints
- Reading an old build changes nothing that is saved.
- No new dependency.

## Not in this intent
- Queued spec and plan changes on the page (they have no result list).
