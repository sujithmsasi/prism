# Test record: part 2 (A12 to A15) of history in base and master tables

- Spec: `./spec.md`. Part 2 is surrogate keys and links between models (D216)
- Commit: b9a0a04 on `feature/prism-surrogate-keys`, clean tree
- Where: Linux, Python 3.13.18, Node v22.24.0. Local engine in the app and in the tests of this walk
- Recorded by: verifier agent, 2026-12-24

A15 passed in the browser. The walk also found faults on the page. The author corrected them after the walk. See "Faults" below.

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
Run by the author at b9a0a04, with the Spark tests. The verifier did not see it.

```
PRISM verify summary: commit b9a0a04, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                        3188 passed, 15 skipped, 9 warning [1463s]
NOT OBSERVED  skipped python tests                15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)              14 golden cases, score 1.00 [4s]
PASS          web dependencies (missing: npm ci)   [4s]
PASS          web build (type check + bundle)      [21s]
PASS          web tests                           608 passed [41s]
PASS          line endings
NOT OBSERVED  scrub: secrets                      gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns            no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

After this run came the corrections of the faults below, a text, and one more test for A14. For these only the parts that they touch
were run again: the model tests without Spark (241 passed), the link tests of A14 on Spark, and all web tests (609 passed).

## Acceptance lines
The tests ran once, without Spark:
`python -m pytest -p no:cacheprovider tests/test_model_links.py -v -k "not spark" -n 0`.
The result was `73 passed, 40 deselected, 1 warning in 68.88s`. The 40 that did not run are the Spark tests.
The web test `npx vitest run src/pages/modelLinks.test.tsx` gave `6 passed`.

The app ran from a copy of the commit, in a new folder outside the repo, with its own tables and the synthetic sample database.
The browser was Chromium, signed in as the engineer. The screenshots are not in the repo.

| # | Local engine | Spark | Evidence |
|---|---|---|---|
| A12 | PASS | PASS in the author's full run | `test_both_engines_and_python_make_the_same_number[local]` (one column, with a blank) and `test_two_key_columns_with_blanks_and_other_types[local]` passed. The second has three key columns, with blanks. Both compare the table with the number from Python. That Spark gives the same number was not seen here |
| A13 | PASS | PASS in the author's full run | `test_two_keys_with_one_number_stop_the_run[local]` passed: the run fails, the message names both keys, and the table has only the row it had. The test allows only three numbers, so that keys clash. `test_a_clash_with_a_row_that_the_run_does_not_build_is_found[local]` passed too. Not tried in the browser |
| A14 | PASS | PASS in the author's full run | `test_a_link_finds_its_row_from_another_type[local]` passed for a decimal and for a text, and it reads the count of rows without a match. No test in this file starts from a date column, so this was done in the app. See A14 below |
| A15 | PASS | not asked | Seen in the browser. See A15 below |

**A14. A link from a date column, in the app**
- `pay_day` has one row for each day, without 2026-01-08. `day_payment` links to it with the date column `paid_on`.
- The log said "7 rows have no match in base.pay_day". The query gave the right day for the other 34 payments, and a blank for
  the 7 payments of 2026-01-08.

**A15. The country at the time of the payment**
- `payment_card` is a component master with **Keep history**. It ran first without a surrogate key, and got 40 rows. Then
  **Surrogate key** was ticked. PRISM proposed `payment_card_sk`. It was published and run: 40 latest rows and 0 old versions.
- `card_payment` is a base table. **Add a link** to `payment_card` proposed the column `card` for `card_id`, and
  `payment_card_sk` as the name. **The version at paid_at** was chosen. It was saved and run: 40 rows.
- Then the country of card 20 was changed from DE to JP in the source. After a load and a run, `payment_card` had 40 latest rows
  and 1 old version. A new payment with card 20 was added in the source, loaded, and `card_payment` was run again.
- The query of the guide, for card 20:

| payment_id | paid_at | country |
|---|---|---|
| 15 | 2026-01-07 04:00 | DE |
| 20 | 2026-01-07 18:00 | DE |
| 32 | 2026-01-09 07:00 | DE |
| 33 | 2026-01-09 09:00 | DE |
| 41 | 2026-12-24 21:54 | JP |

- The old payments are from before the first version of the card, so they got the first version. The log says this for 39 rows.
  An old payment from between two versions was not tried in the browser.
- Later the amount of payment 15 was changed in the source. Its latest version still had DE.

## What else was looked at
- **No surrogate key in the other model:** the list **Add a link** shows "payment_card (master): has no surrogate key yet". This
  line cannot be chosen. The list does not say where to add the key.
- **Rows without a match:** one payment was given a card that does not exist. The log said "1 row has no match in
  master.payment_card. 39 rows are from before the first version and got that one".
- **Remove the surrogate key** of `payment_card`: refused with "card_payment links to the surrogate key of payment_card. Remove
  the link there first".
- **Delete `payment_card`:** refused with "payment_card is still used by model card_payment; remove it there first".
- **Another type for the key:** `payment_card_sk` was changed to text, published and run. The next run of `card_payment` failed
  with "Rows that stay in base.card_payment have values in payment_card_sk that do not fit the surrogate key of payment_card
  now. Nothing is written. Give the link another name". With the name `card_sk` it ran, and the latest rows had the same countries.
  The old version of payment 15 has a blank in the new column, and keeps its number in the old one.
- **Width of 1000 px:** the page of `card_payment` was not wider than the window.
- **Browser console:** the 401 before each sign-in, the 409 and 422 of what was refused, and a 422 for a wrong query of the
  verifier. No other errors.

## Faults
None of these fails an acceptance line. The verifier corrected nothing. The author corrected 1, 2, 3, 4 and 6 after the walk. Faults 1, 3 and
the missing test of A14 have tests now. The author looked at the corrected page in the browser: a new model offers `paid_on`, the refusal
is in sight, and the run says "1 check gives a warning: pay_day_sk_match". Number 5 stays: a
plain read leaves this column out too, as it does with the history columns.

1. **A link in a new model cannot be finished when PRISM proposes no column.** The list **Column for day** has only "Choose a
   column", and **Target columns** goes to 0. **Save draft** is refused with "on: a link needs at least one column, and a column of
   this model for each key column there". From the code: the page runs the preview again with the blank link, and the columns come
   from that preview.
   - To repeat: make a new base model on `onetimetransaction` with
     `SELECT t.transaction_id AS payment_id, CAST(t.transaction_ts AS DATE) AS paid_on FROM t` and the key `payment_id`. Do not save.
     In **Review and publish**, add a link to a model with the key `day`, of type date.
   - A way out: remove the link, save the draft, and add the link again. Then `paid_on` is in the list.
   - When PRISM proposes a column, as with `card` for `card_id`, the form works in a new model too.
2. **The refusal can be out of sight.** With the lower **Save draft** button, the message comes at the top of the page, about
   1,000 px above. The person sees nothing change. To repeat: untick **Surrogate key** in `payment_card`, scroll down, and choose
   the lower **Save draft**.
3. **A link without a match is only in the log.** The run has a green "passed" and "Audited 4 checks", with no word about the
   warning. The guide says "It says how many rows have no match". A person who does not open **Log** does not see it.
4. **The run speaks of a change that did not happen.** After only the surrogate key was added, the run said "The logic of the model
   changed, so 40 latest rows got the new values and no new version. A real change of this run is among them." No card had
   changed. From the code, this text is always the same.
5. **`payment_card_sk_version` is not in Target columns** of `payment_card`, though the table has it. The link columns of
   `card_payment` are both there.
6. The label "Engine: Local" is cut off in its box, as in part 1.

## Not observed, and who checks it
- A clash of two keys in the browser -> only the tests ran
- An old payment from between two versions of a card, in the browser -> only the test
  `test_a_link_as_of_a_time_finds_the_version_of_that_time[local]` ran
- A16 to A20 -> verifier agent, in the later parts
