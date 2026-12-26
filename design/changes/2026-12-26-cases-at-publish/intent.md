# Intent: publish says when the AWS runtime has not passed the shared test cases

- Date: 2026-12-26
- Owner: release owner of a domain team
- Status: approved 2026-12-26
- Ticket: none

## Problem
The shared test cases (D221) show whether a runtime gives the same rows as PRISM. But a person who publishes an object
cannot see whether the LUMEN release that the job is pinned to has passed them. In the owner's words: "tested in prism
is not a proof that it will work in aws and give same result".

## Outcome
At publish, the preview says in plain words when the pinned LUMEN release has not shown that it loads this kind of
object as PRISM does, and a setting turns that note into a stop.

## Result checked on one real case
The seeded `fin.payment_in_transit` (Qlik change files with a base copy), pinned to a LUMEN release whose release
file lists the cases it passed but not `qlik_older_file_comes_again`. The publish preview names that case and says
that the rows in AWS can differ. With `runtime.require_cases: true` the object cannot be published.

## Constraints
- deploy-through-iris: PRISM reads only the release file of the pinned release (D90, D186). It calls nothing.
- plain-language: the note is plain English.
- The default must not stop today's publishes: no release lists cases yet.
- No new dependency.

## Not in this intent
- As a release owner, I see the same for models (there are no shared cases for models yet).
- As a release owner, I can run the pinned LUMEN release on my own samples before I approve ("Check with LUMEN").

## Open questions
- OQ1 When does the stop become the default? -> platform owner, once a LUMEN release lists the cases it passed.
