# Test record: requests, plan to live

- Spec: `./spec.md`
- Date: 2026-12-10
- Environment: Linux, Python 3.13, Node 22, local engine, no LLM connection (rule-based agent), no domain repository linked

## make verify

```
PRISM verify summary: commit 49a0fde + uncommitted changes, Linux, Python 3.13.18, Node v22.23.5
PASS          python tests                       1022 passed, 27 skipped [97s]
NOT OBSERVED  skipped python tests               27 skipped: 16 x Spark engine not available: PySpark is not installed; 4 x cfn-lint is not installed; 3 x could not import 'boto3'; 3 x could not import 'anthropic'; 1 x could not import 'grpc'
PASS          web build (type check + bundle)     [11s]
PASS          web tests                          272 passed [16s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed
PASS          scrub: personal patterns
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
RESULT: PASS (2 not observed)
```

## Acceptance walk (running app, Playwright)

REQ-1 had been accepted at Spec before this slice, so it sat at Plan with no plan.md. The page showed "The agent has not written plan.md for this stage yet" with a Draft plan.md button; the walk used it.

| # | Result | Seen |
|---|---|---|
| A1 | PASS | Draft plan.md: plan.md v1 with a Checks row for A1 (test, key_unique), A2 and A3 (person) |
| A2 | PASS | Accept plan.md: stage Build, model draft settled_amount_merchant_day_reconciliation, link to the Models page, build.md "A new model" |
| A3 | PASS | Mark build ready: stage Verify, A1 PASS, A2 and A3 NOT OBSERVED, Send to review disabled with "A person confirms A2, A3 first" |
| A4 | PASS | A2 and A3 confirmed with a note: test-record.md v3 Result PASS, Send to review enabled |
| A5 | PASS | review.md with findings and the evidence table (file, version, accepted by). The card-like flag was not raised here because the output had no card-like column; it is covered by `test_build_verify_review_live` |
| A6 | PASS | signed in as engineer (the originator): Approve and publish refused, "another person approves it" |
| A7 | PASS | signed in as steward: stage Live, "settled_amount_merchant_day_reconciliation v1 published by Data steward" |
| A8 | PASS | Vitest (`blocks accepting the spec until the flags are decided`); the spec flags on REQ-1 had been decided before the walk |
| A9 | PASS | pytest only (`test_failing_check_blocks_and_send_back_rebuilds`) |
| A10 | PASS | pytest only (`test_verify_sql_cannot_read_files`) |
| A11 | PASS | Change requests on card_transaction. REQ-5 (before the rule-based build kept the SQL) showed 20 rows before and after, columns +7 and -1 with their names, impact (workflow card_activity_daily), tests with covers and results, SQL and spec diffs folded. REQ-6 (after) showed no column change and 5 tests passing |
| A12 | PASS | pytest only (`test_plan_sql_checks_become_model_rules_that_run_on_every_local_run`); the rule-based plan writes no SQL checks, so the running app did not show one |
| A13 | PASS | Vitest (`RunMessage.test.tsx`) with the Spark UNRESOLVED_COLUMN message; in the running app a local failure was short and shown whole. A real Spark failure was NOT OBSERVED (no PySpark here) |
| A14 | PASS | card_transaction's model page showed "Back to REQ-5" linking to the request |
| A15 | PASS | pytest with a stubbed LLM (`test_agent_writes_example_tests_for_waiting_lines_and_they_observe_them`); in the running app with no LLM, Write example tests answered "No example tests written: the AI agent is unavailable". A real LLM writing examples was NOT OBSERVED |
| A16 | PASS | REQ-5 in Verify: "2 pass · 0 fail · 1 waiting (A3)", A3 "Waiting for you", actions "Still open: A3 (not observed)" with Go to the checks; open questions folded as "left open when the intent was accepted" |
| A17 | PASS | card_transaction model page: Publish disabled; POST publish 409 naming REQ-5; pytest walks the request to Live and publishes |
| A18 | PASS | REQ-5 in Review: a change on F4 showed "change queued", no build started, accept refused while queued; "Send 1 queued change to Build" rebuilt once with the F4 words as the note (Vitest covers the same) |
| A19 | PASS | F5 kept, Undo, open again, kept again; the timeline shows "flag reopened"; pytest refuses an undo of an earlier stage's flag |
| A20 | PASS | the "Working…" panel showed in the bottom-right corner while the rebuild ran; after the stage changed the page was at the top (scrollY 0) |
| A21 | PASS | after the rebuild Verify showed A3 "confirmed before the rebuild; the line has not changed", A1 and A2 ran again; pytest checks the example tests are kept |
| A22 | PASS | REQ-5 Timeline table: 20 of 33 rows with Show 13 more; Vitest walks Show more, Show all and Show fewer |
| A23 | PASS | REQ-5 in Review as its author: Approve and publish showed the refusal under the actions (y 529 of 900) with the App logs link; Dismiss cleared it (screenshot 29); Vitest covers the same |
| A24 | PASS | Request changes with a note: 11 of 11 buttons in the request were off while the rebuild ran; Vitest checks every button in the request |
| A25 | PASS | "Working…" bottom edge at 661, Timeline top at 736 (screenshot 30) |
| A26 | PASS | REQ-5 Review: "ok" on F4 (high) refused 409; Override with a reason showed "Approving goes past 1 high finding" (screenshot 32); after approval by another person review.md had the Overrides table and live.overrides = F4 |
| A27 | PASS | pytest (`test_a_person_cannot_pass_a_check_the_built_model_fails`) and Vitest; the walk had no failing machine line, so the running app did not show one |
| A28 | PASS | change request on card_transaction "Daily settled totals per merchant per day": layer base, flag F1 high (screenshot 31); Build a new mart model instead gave a new-model request, layer mart, spec redrafted, no mismatch flag |
| A29 | PASS | live REQ-5: Open card_transaction went to the model page, which showed "Published by REQ-5" (screenshots 33, 34) |
| A30 | PASS | REQ-6 A4 "Transactions without a card token still appear, with a blank token": ? showed "Count the rows with a blank value (pan_token) in the input and in the output..." (screenshot 35) |
| A31 | PASS | Suggest a check (no LLM here, rules) gave a query counting blank pan_token in input `pan` and in `output`; result "holds, no rows break it"; Use this note offered (screenshot 36). An AI suggestion is pytest only with a stubbed LLM; a real LLM was NOT OBSERVED |
| A32 | PASS | Make it automatic: A4 PASS with "query", message "check query added by Data engineer" (screenshot 37); Back to a person via pytest and Vitest |
| A33 | PASS | Running app (walk 10): three failed lines show "This line failed" with Fix with agent, "What to do now" names A4, A5, A6 (screenshot 38); the popup lists what is wrong and each option's steps, suggested first, and the request did not change until Do it (screenshots 39, 40; pytest and Vitest too) |
| A34 | PASS | Running app: card check hit network_transaction_reference (Luhn-valid), not risk_profile_reference (16 digits, fails the check digit); "These are reference numbers" stored card_check with the author and A5 and A6 both passed, naming the column left out. A card or pan column is never offered: pytest |
| A35 | PASS | pytest: own check gives the line no_unmasked_personal_columns and it passes; Undo puts no_card_numbers back. Not walked in the app (A5's fix passed A6 first) |
| A36 | PASS | Running app: A4's example expected card_token; Do it sent the request back to Build with "Add column card_token to the output..." (screenshot 41). NOT OBSERVED: the agent actually adding the column, since no LLM is set up here and the rule-based build keeps the SQL |
| A37 | PASS | pytest and Vitest: two model fixes queue, both lines stay failed with "fix queued" and Undo, one Send makes one rebuild with the notes. NOT OBSERVED in the running app: model fixes need the AI, which is not installed here |
| A38 | PASS | Running app (walk 11): What is wrong lists "network_transaction_reference: 20 values" as a bullet; Tell the agent in your own words on every plan (screenshot 42) |
| A39 | PASS | Running app: with the AI off, A4's popup said "The AI is not working right now" with the reason, model fixes could not be picked, and Take card_token out of the worked example was suggested; Do it passed A4 (screenshot 43). The refused-key path is covered by pytest only (no key here) |
| A40 | PASS | Running app: in Verify the checks card took the full width (1180 px at a 1500 px window) and the conversation sits below (screenshot 44) |
| A41 | PASS | pytest (view names the unused .env key) and Vitest (note, locked box, Test connection by the key). NOT OBSERVED on Windows itself |
| A42 | PASS | pytest: an example naming an input the model lacks offers Remove the broken example (no model change) and removing it puts the line back to waiting; model inputs carry key_hash, created_ts, updated_ts; the DuckDB error is reworded. The exact REQ-3 example was not run here |
| A43 | PASS | Running app (walk 12): Next step "Fix A4, A5, A6. Press Fix with agent on each line.", panel folded with an edge button, opened and still open after a reload (screenshots 45, 46); Vitest for folding and the remembered choice |
| A44 | PASS | Running app (walk 13): REQ in Review showed the warn-only flags in plain words with the choice list and model link; Keep it as a warning saved "Kept it as a warning" (screenshots 47, 48); pytest for the flag text, Vitest for labels, link and old wording |
| A45 | PASS | Running app (walk 13): suggestions on the pan_token and warn-only flags, Use this suggestion queued F6, actions showed Send 1 queued change to Build and Add a note to these changes (screenshots 49, 50); table names from the AI reviewer: pytest with a stubbed AI reply (real AI reply not observed); Vitest for the suggestion and buttons |
| A46 | PASS (tests) | pytest: the rebuild prompt carries the earlier draft SQL, the build record and build.md carry the change results, without AI every change is Not made; Vitest for the list and the sent to Build mark. A real AI rebuild was not observed (no AI here): NOT OBSERVED in the running app |
| A47 | PASS | Running app (walk 13): REQ-9 written by Data engineer, signed in as engineer: Review pending note, flags read only, no Approve button (screenshots 51, 52); pytest for the server refusals and viewer_is_author on the API; Vitest for the locked page |
| A48 | PASS | Running app (walk 13): REQ-10 round 2 showed the back-in-review note with the one change, two decisions kept from round 1, the unmade change open again (screenshot 53); pytest for rounds, carried decisions, new marks, numbering, yes/no columns and kept rules; Vitest for the note and marks. A real AI rebuild was not observed |
| A49 | PASS | Running app (walk 13): Delete on REQ-10 (Review) showed what goes, what stays and the model draft choice; Cancel kept it (screenshot 54); pytest for the plan, Live refusal, archive, draft keep/remove and activity lines; Vitest for the box, draft choice and Archive. Archive in the running app not observed |
| A50 | PASS | Running app (walk 14): Roll back on REQ-10 (Live, card_transaction v3) showed the four steps and asked why (screenshot 55); Start opened REQ-11 at Build with version 2 restored, the two version 3 columns gone and key tests passing (56); REQ-10 then said REQ-11 rolls it back, with no Roll back button (57). pytest for kept versions, the refusals, Verify, Review by another person and Live as a new version, and deleting a roll back; Vitest for the box, the refusal and both notes. Verify, Review and Live of a roll back in the running app not observed |
| A51 | PASS | Running app (walk 15): REQ-12 started by Data engineer; the server refused their intent accept; Data steward accepted it; at Spec Data engineer saw Waiting for another person, no Accept and no flag choices (screenshot 58); Data steward queued changes on F2 and F3 and pressed Send 2 queued changes to the agent (59): one redraft, both points shown as Change sent to the agent with Undo; spec.md said intent.md (accepted 2026-12-12). pytest for the lock, queue, carried change, real date and own-input rule; Vitest for the note, locked flags, queue and send. Plan-stage queue in the running app not observed |
| A52 | PASS | Running app (walk 16): REQ-13 sent back from Review with one queued change; back in Review the note said every change is reviewed again and listed the change as Not made with the reason (screenshot 60). pytest for the change check (named column missing, removal skipped, prompt line) and the later-round linking and grouping; Vitest for the note, the Not made list, the link and the grouped flag. Linking and grouping in the running app not observed: they need the AI agent, which is not set up here |
| A53 | PASS | Running app (walk 17): REQ-13 on card_transaction in Verify; A3 "same column names in the same order" was checked by PRISM and failed with missing in this build: risk_profile_reference, network_transaction_reference (the draft is version 2, the live one version 3); A4 showed SELECT * FROM card_transaction__new (screenshot 61). pytest for the tables, a query on the live version, the shown name, the rule from a shown check and the column comparison; Vitest for the suggestion card. An AI suggested query on the live version in the running app not observed: no AI here |
| A54 | PASS | Running app (walk 18): REQ-14 started by Data engineer; Submit for review showed Who will accept intent.md? with Data steward chosen, Platform admin and Anyone allowed (the starter and the read-only viewer left out) (screenshot 62); after it, the bar said With Data steward, named by Data engineer, and Platform admin saw Waiting for Data steward with no Accept (screenshot 63); the server refused Platform admin's accept with "This stage is with Data steward"; Data steward accepted the intent and Spec went to Data steward; Platform admin changed the person to themselves (screenshot 65) and the Requests list showed Waiting for Platform admin (screenshot 64). pytest for the people source, the refusals, defaults, a second Review back with the same reviewer, reassign rights and the API; Vitest for the picker, the bar and the list column. The company directory as the people source is not built: NOT OBSERVED |

Open domain repo pull request was pressed on the live request and refused plainly because the domain links no repository; opening a real pull request was NOT OBSERVED. A real LLM drafting the plan, the model or the review was NOT OBSERVED.

## Found during the walk and fixed

- With no LLM, a change request's build replaced the model's SQL with a generic draft from its inputs (REQ-5: 7 columns added, signed_amount removed). The rule-based build now keeps the SQL and adds only the tests, and says so.
- Model tests not tied to an acceptance line showed "not run" although they ran; they now show their result.

- A request accepted at Spec before this slice raised a server error on accept (no plan.md). Fixed with the Draft button and an accept block.
- Building on payment_in_transit failed in synthetic rows for Qlik header columns (`header__change_seq`). Fixed in `sample_data`, with a regression test; a draft failure now returns a message instead of a server error.

## Known gap

With no LLM, the rule-based build takes the first input's key, so a "one row per merchant per day" request gets the input's key, and A1 checks that key. An LLM draft aggregates to the stated grain; a rule that compares the stated grain with the model key is not built.
