# Test record: part 4 (A18 and A19) of history in base and master tables

- Spec: `./spec.md`. Part 4 is code lists (D218). Guide: `docs/code-lists.md`
- Commit: 65dd96e, clean tree
- Where: Linux. Local engine only in this walk, no Spark
- Recorded by: verifier agent, 2026-12-25

A18 passed in the browser. A19 passed in the full check. The walk also found faults. See "Faults" below.

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
The verifier did not run it. The main session ran it on 81bb24b, with Spark. This is the code of the pull request.

```
PRISM verify summary: commit 81bb24b, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3386 passed, 15 skipped, 9 warning [1795s]
NOT OBSERVED  skipped python tests               15 skipped: 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             14 golden cases, score 1.00 [4s]
PASS          web build (type check + bundle)     [21s]
PASS          web tests                          631 passed [41s]
PASS          line endings
NOT OBSERVED  scrub: secrets                     gitleaks is not installed: https://github.com/gitleaks/gitleaks
NOT OBSERVED  scrub: personal patterns           no .scrub-patterns file (or only blank lines): add your personal details, one per line
PASS          scrub: home-folder paths
PASS          scrub: files that must not travel
PASS          scrub: notebooks with outputs
PASS          scrub: licence and copyright
------------------------------------------------------------------------
RESULT: PASS (3 not observed)
```

## Acceptance lines
The app ran from the worktree, in a new folder outside the repo, with its own tables and the synthetic sample database.
The browser was Chromium, signed in as the engineer. The screenshots are not in the repo.

| # | Local engine | Spark | Evidence |
|---|---|---|---|
| A18 | PASS | NOT OBSERVED | Seen in the browser. See A18 below. The walk used no Spark |
| A19 | PASS | PASS | A test in the full check, `tests/test_code_lists.py`. In the walk, **View SQL** showed a join and no `CASE`, also with a list of 2,000 codes |

**The data**
- `paninfo` has 40 current rows. In `card_scheme`: 14 mastercard, 14 visa and 12 amex. In `issuer_country`, SE has 4 rows.
- These counts are from the landing file, not from PRISM. The datalake also has 40 rows with `latest_row_indicator` Y.
- The model `card_master` and its lists were made on the pages. One draft list, for a refusal, was saved with the API.

**A18. A code list with an unknown code**

| Step | Result | What was seen |
|---|---|---|
| 1. A typed list | PASS | `card_brand` has visa and mastercard for aps. amex was left out. "Before you publish" said "This is the first version". Then "Version 1, published just now by Data engineer" |
| 2. A list from Excel | PASS | `card_region` came from a file. The download gave the same rows again. A copy saved by LibreOffice was read too. `01` stayed `01`, and `A,B` stayed one code |
| 3. Files that are wrong | PASS | A text file: "PRISM cannot read this file. Save it in Excel as an Excel workbook (.xlsx), without a password". A missing heading: "It has no Source system" |
| 4. The run | PASS | 40 rows inserted. 14 visa and 14 mastercard have their value, and the 12 amex rows are blank |
| 5. The warning | PASS | In Verify and in the **Log**: "12 rows have a code that is not in the list card_brand for aps, so card_brand is blank there: amex (12)". The count is right. See fault 1 for the message of the run |
| 6. SQL, lineage, query page | PASS | The SQL has `LEFT JOIN (VALUES ...)` and no `CASE`. In the lineage, `card_brand` comes from `paninfo.card_scheme`, "Worked out". The query page showed 40 rows with the new column |
| 7. Change the list | PASS | Before the publish: "New codes (1)", "Changed (2)", "mastercard is now master_card", and "1 model uses this list: card_master" |
| 8. Run after the change | PASS | A run before the publish changed nothing. After it: 26 updated, 14 unchanged, and no warning. amex and master_card were in the table |

**What must be refused**

| What | Result | What was seen |
|---|---|---|
| Delete a list that a model uses | PASS | The page has no **Delete** button then. The API says "card_master still uses the code list card_brand. Remove it there first" (409) |
| No codes for the source system of a model | PASS | "You cannot publish this list yet", with the model and the system. **Publish** is off. The API refuses it too (409) |
| One code two times | PASS | "The code amex of aps is in the list two times. One code can have only one meaning" |
| A value without a meaning | PASS | "The standard value visa has no meaning. Write what it means" |
| A model with a list that is not published | PASS | The choice is off: "only_draft: not published yet". The API says "Publish it on the Code lists page first" (409) |
| More than 2,000 codes | PASS | "This list has 2,001 codes. A list can have up to 2,000. Load a larger one as a table, and join to it in the model" |

## What else was looked at
- **Window focus:** typed text stayed after another tab, a new focus and a lost network. The page did not read the list again.
- **A code with a comma:** `"C,D", E` was saved as two codes, C,D and E. It was shown again in quotes.
- **2,000 codes:** the page read the file in 0.2 seconds, and saved and published in 0.9 seconds each. The run took 0.3 seconds.
- **The meaning in words:** a second column got the meaning. The warning named SE (4), which is right.
- **Only the changed rows:** the page of the list said "run Check changed rows there again first".
  The run after it built all rows.
- **A name that the SQL has already:** "Leave it out of the SQL, or give the new column another name".
- **Width of 1000 px:** the pages of the lists and of the model were not wider than the window.
- **Browser console:** a 404 for each new list, and the 409 and 422 of what was refused. No other errors in the pages.
- **Server:** no error 500. The log has a long Python trace for each new list, because the page asks for a list that is not there.

## Faults, and what was done
The walk ran on 65dd96e. None of these failed the acceptance line. They are corrected in 81bb24b, if the line does not say more.
"Seen" is a second, short walk in the browser on 81bb24b. The others have a test.

1. The message of a run did not name the unknown code. Now it does: "26 rows have a code that is not in the list card_brand for
   aps, so brand is blank there: mastercard (14), amex (12)". Seen.
2. A new row was far out of sight in a list of more than 100 rows. Now it goes to the top of a long list.
3. An old error stayed on the page after a correction. Now the next change takes it away.
4. Verify said "Warnings 0" in green with a check that warned. Now it counts the checks too. No test, and not seen again.
5. **Delete the list** and **Discard the draft** asked nothing. Now they ask first. Seen for the delete.
6. Unsaved rows are lost when a person opens another page. **Not changed.** No page of PRISM warns of this.
7. A source system that PRISM does not know is accepted. **Still accepted**, but the page now says that the domain does not have it.
8. A date in Excel becomes a number. **Not changed.** The help on the page now says it.
9. The layout of the file field, and the example text in a list with rows. Seen.

A review of the code on the same commit found more. These are corrected too, each with a test:
- Odd spaces around a code gave different results on the local engine and on Spark
- A list that was published during a run could give two answers in one run
- A model with a key column from a list, that builds only changed rows, could keep old rows. It is refused now
- A meaning with `${`, a list file with the wrong shape, and a damaged Excel file gave an error that nobody could follow
- What a person typed was lost when the page read the list again

## Not observed, and who checks it
- A18 on Spark, and a job in AWS -> only the tests in the full check
- A list that is a file in the repository, and a list that another person has locked -> only the tests in the full check
- A table with history when a list is published during its run -> a test with that name, in the full check
- A file saved by Microsoft Excel -> a person with Excel. The walk used files of PRISM and of LibreOffice
- A20 -> verifier agent, in the next part
