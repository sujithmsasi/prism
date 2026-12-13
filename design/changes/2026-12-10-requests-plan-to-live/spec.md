# Spec: take a request from an accepted spec to a published model

- Intent: `./intent.md` (approved 2026-12-10)
- Status: approved 2026-12-10
- Decisions: D136 (adds); relies on D52, D105, D129, D134

## Design
- Core: `request_delivery` (acceptance_lines, parse_checks, draft_plan, build_model, build_markdown, verify with
  `_run_sql` in DuckDB without external access, test_record, review_findings, review_markdown);
  `change_requests` (stage files, accept for every stage, `_refresh_build`, `_go_live`, `authors`,
  confirm_check, rerun_verify, open_pull_request, request_files, stage-scoped flags, durations);
  `domain_publish.open_model_pull_request(extra_files=)`; template `request_templates/plan.md`.
- API: `/requests/{id}/checks/{check}`, `/requests/{id}/verify`, `/requests/{id}/pull-request`.
- UI: request page tabs for every file, Build callout with the model link, Acceptance checks card with "It
  holds" and "It fails", stage actions for every stage, flags explained with "Keep the draft's choice" and "Ask
  the agent to change it", time in stages, Markdown code blocks and diffs.

## Acceptance

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | spec accepted | open the request | stage Plan; plan.md has a Checks row per acceptance line |
| A2 | ui | A1 | Accept plan.md | stage Build; the model draft exists; build.md shows "A new model" or the diff |
| A3 | ui | A2 | Mark build ready | stage Verify; test lines PASS, person lines NOT OBSERVED; Send to review disabled |
| A4 | ui | A3 | confirm each waiting line with a note | test-record.md Result PASS; Send to review enabled |
| A5 | ui | A4 | Send to review | review.md with findings and the evidence table; card-like column flagged |
| A6 | ui | A5, signed in as the originator | Approve and publish | refused: another person approves |
| A7 | ui | A5, signed in as the data steward | Approve and publish | stage Live; model published v1 |
| A8 | ui | a spec flag | Keep the draft's choice | flag decided with "Kept the draft's choice" |
| A9 | test | a failing sql check | Verify, then send back | accept blocked; back in Build with the failing line in the note |
| A10 | test | a check reading a file | Verify | refused, never run |
| A11 | ui | a change request at Plan | Accept plan.md | the request shows What this build changed: rows before and after, by key, columns, impact, tests with the line each covers and its result, SQL and spec diffs |
| A12 | test | a plan check `SELECT * FROM output WHERE x` | build | the model carries an active rule `NOT (x)` named after the request and line |
| A13 | ui | a failed model run with a long engine error | open the model page | one readable line; full text behind Show details in a scrolling box |
| A14 | ui | a model a request is building | open the model page | a link back to the request |
| A15 | test | a plan line with a test name the model does not have, AI connected | Write example tests | the agent's example runs, is saved in the model and observes the line; an example that does not run is dropped and named |
| A16 | ui | a request in Verify with a line not observed | open it | the checks come first with a summary; each waiting line says what to do; the actions say why Send to review is off and link to the checks |
| A17 | ui | a model under an open request | Publish on the model page | disabled with the request named; the API refuses with 409; the request's approval still publishes |
| A18 | ui | a request in Review with two flags | ask for a change on one, keep the other | the change is queued (badge "change queued"), no build starts; "Send 1 queued change to Build" rebuilds once with every queued change |
| A19 | ui | a decided flag of the current stage | Undo | the flag is open again and the timeline records the undo; a flag of an accepted earlier stage cannot be undone |
| A20 | ui | a rebuild started from Review or Verify | wait | a "Working…" panel shows in the corner of the screen whatever the scroll position; the page moves to the top when the stage changes |
| A21 | test | a person confirmed a line only a person can check, then the request went back to Build | rebuild and verify | the confirmation stands, marked as given before the rebuild; machine lines run again; the model's example tests are kept |
| A22 | ui | a request with more than 20 timeline events | open it | the Timeline is a table of the 20 newest rows with Show more, Show all and Show fewer |
| A23 | ui | an action the API refuses (for example the author approving) | press it | the refusal shows as a banner just under the stage actions, sticking to the bottom of the screen while the request is in view, with Dismiss |
| A24 | ui | the agent is working | look at the request | every button and field of the request is off until it finishes; the Timeline still pages |
| A25 | ui | the agent is working | look at the request | "Working…" sits under the stage actions and never covers the Timeline |
| A26 | ui | a high review finding in Review | answer "ok" or Keep | refused; the person writes a reason (Override); the reason shows beside Approve and in the approved review.md |
| A27 | ui | a line the built model fails in Verify | open it | no It holds button; the API refuses passing it; an older confirmation does not pass it |
| A28 | ui | a change request on a base model that describes daily totals | spec drafted | the header names the model's own layer; a high flag offers Build a new mart model instead, which redrafts the spec for a new model |
| A29 | ui | a request went Live | open it, then the model page | Open <model> links to the model; the model page names the request, version and approver |
| A30 | ui | a line waiting on a person in Verify | press ? | a balloon says what to look at for that kind of line |
| A31 | ui | a line about blank values | Suggest a check | a query comparing the input with the output, its result on the built model, and a note to accept; Try it runs an edited query |
| A32 | ui | a suggested query | Make it automatic | the line is checked by the query in Verify (PASS or FAIL), the test record names who added it; Back to a person undoes it |
| A33 | ui | a failed line in Verify | press Fix with agent | a popup says what is wrong and what the agent will do, option by option, suggested one first; nothing changes until Do it |
| A34 | core | card number check hits on reference columns | pick "These are reference numbers" | the check leaves those columns out, Verify runs again, other lines on the same check pass too; a column named card or pan is never offered |
| A35 | core | a line about personal columns on the card number check | pick "Give it its own check" | the line is checked by no_unmasked_personal_columns; Undo puts the plan's check back |
| A36 | core | a worked example expects a column the output lacks | pick the suggested option | back to Build with a note naming the column and the input it comes from; confirmed lines stay confirmed |
| A37 | ui | two failed lines that need model changes | Add to queue on each | both lines stay failed with "fix queued" and Undo; Send 2 queued changes to Build makes one rebuild with both notes |
| A38 | ui | a failed line | Fix with agent | What is wrong lists one finding per line; Tell the agent in your own words is always there |
| A39 | ui | the AI provider refused the key | Fix with agent | the popup says the AI is not working and why; model fixes cannot be picked; a check fix is suggested where there is one |
| A40 | ui | a request in Build, Verify, Review or Live | open it | the file takes the full width, the conversation is below, table cells wrap |
| A41 | ui | the API key comes from a system environment variable | open Settings > LLM connection | a note says the key comes from the computer, which key in .env is not used, and how to remove the variable; Test connection is beside the key |
| A42 | core | a worked example whose own rows lack a column the model reads | Fix with agent | the popup says the problem is in the example, in plain words, and offers Remove the broken example, not a model change |
| A43 | ui | a request in Verify | open it | one Next step line first, failed lines first, passing lines folded; the conversation panel folds to the right and the choice is remembered after a reload |
| A44 | ui | a request in Review with a check that only warns | read its flag | the flag says what the check makes sure, that the agent added it (or that it comes from this request), and that a breaking row only warns; choices read Keep it as a warning, Ask for a change and Save my answer, each explained in a short list; a link opens the check on the model page |
| A45 | ui | a request in Review with a serious finding and a queued change | read the flag and the actions | the finding names real tables, not SQL aliases; an Agent suggests line offers Use this suggestion, which queues it; with changes queued, the note button reads Add a note to these changes and sends the note with them, so there is one way back to Build |
| A46 | ui | a new-model request sent back to Build with queued changes | open Build | the agent got its earlier SQL with the changes; build.md and the Build card list each change as Made, Already in place, Not made or Not sure, with the agent's reason; flags whose change went to Build say sent to Build |
| A47 | ui | a request in Review, opened by a person who wrote it | open it | a Review pending note says another person reviews it; flags are read only (no choices, no Undo); Approve and publish is not offered; the server refuses an author deciding or undoing a Review flag |
| A48 | ui | a request back in Review after changes sent from Review | open Review | a note says which round it is, who sent which changes and why it is checked again; decisions on points that did not change are kept and say so; points raised for the first time are marked new; earlier rounds' flags stay readable; yes/no and count columns (has_iban) are not flagged as personal; a rebuild keeps the model's checks under their names and status |
| A49 | ui | any request | press Delete | a box says what goes and what stays before anything is removed; after Build it asks to keep or remove the model draft; a Live request offers Archive instead (files kept, hidden from the list behind Show archived); the server refuses deleting a Live request; Activity log records who deleted or archived it |
| A50 | ui | a Live request that changed a model | press Roll back | a box says what happens (a new request puts back the earlier version exactly, Build, Verify and Review, approved by someone who did not start it, the original stays) and asks why; Start opens the new request at Build with What this build changed; the original says which request rolls it back and offers no second Roll back; a new model, an earlier version PRISM did not keep, a later version or another open request is refused with the reason; Live publishes the old spec as a new version |
| A51 | ui | a request at Intent review or Spec, opened by the person who started it | look at the stage | a note says someone else accepts the file; the flags are read only and there is no Accept; the server refuses their accept and flag decisions; another person queues Ask for a change on spec flags and one Send queued changes to the agent makes one redraft; a point the rules raise again shows the change as sent, with Undo; spec.md and plan.md carry the real acceptance date; a new model does not list itself as an input |
| A52 | ui | a request back in Review after changes were sent to Build | look at the Review stage | the note says every change is reviewed again and lists the changes the build did not make, with why; a change the agent calls made whose named column is not in the model shows Not made; a finding about a column asked for last round says so and what the build said; checks the agent added in this build are one flag |
| A53 | ui | a change request on a live model, in Verify | look at the lines | a line about the same columns as before is checked by PRISM and says what is missing, new or moved; check queries show `<model>__new`, not `output`; Suggest a check and Try it can read `<model>__published`, the version live now, and say it runs in PRISM with no AWS |
| A54 | ui | sign-in on; a request at Capture, Intent review or Verify | submit, accept the intent or send to review | a picker asks who takes the next stage, lists only people allowed to take it (not the starter, not an author, not read-only), suggests a data steward and offers Anyone allowed; after it, a bar says who the stage is with and who named them, everyone else sees Waiting for <name> with no Accept and no flag choices, and the server refuses their actions; the person named, who named them or an admin can change the person; Spec goes to the intent's acceptor and a second Review to the same reviewer; the Requests list shows Waiting for |

## Tests to write first
- A1-A7, A9, A10: `tests/test_requests.py` (plan, build_verify_review_live, failing check, verify sql, API)
- UI: `web/src/pages/requests.test.tsx`

## Standards check
- thin-front-ends: three thin routes; every gate in core.
- engines-and-providers: LLM optional at plan, build and review; rules otherwise; Verify runs locally.
- deploy-through-iris: Live publishes in PRISM and opens a domain repo PR; no deployment from PRISM.
- decisions-log: D136 added.

## Risks and rollback
A request build writes a model draft (a new model gets a free name). Approving publishes it. Revert the commits;
drafts can be discarded on the Models page.

## Not in this spec
Checks against inputs, Spark verify, enforced roles, cross-request turnaround.
