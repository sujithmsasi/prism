# Test record: knowledge notes, `make verify` passes and all 13 lines pass

- Spec: `./spec.md`
- Commit: c614353 on `feature/prism-knowledge-notes`. The tree was clean but for one untracked file, the record of
  the first run (this file replaces it). That is why the summary below says "+ uncommitted changes".
- Where: Linux 6.18, Python 3.13.18, Node v22.24.0; local engine (`local_iceberg`). PySpark is not installed.
- Recorded by: verifier agent, 2026-12-26 (second run; the first run stopped at `make verify` on commit 5da3fd2)

Status per line: PASS (seen, with evidence), FAIL (seen failing, with evidence) or NOT OBSERVED (not run, with
the reason). A line nobody saw run is NOT OBSERVED, never PASS.

## make verify
```
PRISM verify summary: commit c614353 + uncommitted changes, Linux 6.18.44-fc-v5705, Python 3.13.18, Node v22.24.0
========================================================================
PASS          python tests                       3262 passed, 249 skipped, 6 warning [1384s]
NOT OBSERVED  skipped python tests               249 skipped: 234 x Spark engine not available: PySpark is not installed; 6 x could not import 'anthropic'; 5 x cfn-lint is not installed; 3 x could not import 'boto3'; 1 x could not import 'grpc'
PASS          AI evals (stand-in AI)             16 golden cases, score 1.00 [4s]
PASS          web build (type check + bundle)     [19s]
PASS          web tests                          647 passed [36s]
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

No knowledge test was among the skipped ones. The two web tests that failed in the first run
(`src/layout.test.ts`, `src/sideMenu.test.tsx`) pass now: 647 of 647.

## How the lines were walked
- The app: `python -m prism --config /tmp/verify-knowledge/run2/config.yaml serve --port 8010`, with a copy of
  `config.example.yaml` where `paths.landing` and `paths.warehouse` name folders under `/tmp/verify-knowledge/run2/`.
  Before the first click, `GET /api/knowledge` gave `"notes": []` and
  `"folder": {"path": "/tmp/verify-knowledge/run2/warehouse/_prism/knowledge/notes", "kept": false}`. No file of the
  repo's own `warehouse/` changed during the run. The app was stopped at the end.
- `ui` lines: Playwright (Chromium, window 1440 x 1000), signed in as `engineer` (shown name "Data engineer"), at
  `http://127.0.0.1:8010/#/knowledge`. Screenshots are in `./evidence/`. They show only demo users and `/tmp` paths.
- `api` lines: curl. A13 without a cookie, A8 and A9 with the cookie of `POST /api/auth/login`.
- `test` lines: `python -m pytest tests/test_knowledge.py -v -k "<names>"`, 9 passed, 29 deselected in 1.19s.

## Acceptance lines
| # | Status | Evidence |
|---|---|---|
| A1 | PASS | ui. Before: 0 rows, the text "No note yet", and the button "Add the starter notes for payments" (`evidence/a1-before-fresh-workspace.png`). After the press: 10 rows, and the State cell of each one reads exactly "Draft". The State filter reads `All (10)`, `Approved (0)`, `Draft (10)`, `Retired (0)`, and the starter card is gone. Screenshot: `evidence/a1-starter-notes-as-drafts.png`. |
| A2 | PASS | test. `tests/test_knowledge.py::test_a_draft_is_not_found_when_only_approved_notes_are_asked PASSED`. Also `test_a_file_put_in_the_notes_folder_without_approval_is_never_used[status: draft\n] PASSED` and `[...][] PASSED`. |
| A3 | PASS | ui. Opened the link "One row is one entry, not one payment": one card "Draft" and the button Approve (`evidence/a3-before-approve.png`). After Approve: the card is "Approved note" with the badge "Approved" and the line `Approved by: Data engineer · 2026-12-26`. The browser clock read 2026-12-26T07:23:47Z, and "Data engineer" is the name of the signed-in user `engineer`. The Approve button and the Draft card were gone. Screenshot: `evidence/a3-approved-with-name-and-date.png`. |
| A4 | PASS | ui. Typed "entry" in "Search the notes". The page asked `GET /api/knowledge/search?q=entry&every_state=true&limit=50` (200), and the list went from 10 rows to 4. Row 1: `Approved, One row is one entry, not one payment, approved by: Data engineer`. Rows 2 to 4 are three drafts that the server found too. Screenshot: `evidence/a4-search-entry.png`. |
| A5 | PASS | test. `tests/test_knowledge.py::test_ask_prism_gets_only_approved_notes PASSED`. The test uses a stand-in for the AI model. It calls `search_knowledge` with the words "one row settlement report" and the system `adyen`, and checks that the answer holds the id, the title, the link of the source and the hash. See "Not observed" for Ask PRISM with a real model. |
| A6 | PASS | test. `tests/test_knowledge.py::test_a_change_to_an_approved_note_waits_as_a_draft PASSED` (its first half: the approved text is still found with the old hash, and the list row says `change_waiting`). |
| A7 | PASS | test. The same test, `test_a_change_to_an_approved_note_waits_as_a_draft PASSED` (its second half: after approval the search gives the new text and the hash differs from the first one). |
| A8 | PASS | api. Signed in. Approved `payments/gross_and_net_amounts_have_their_own_currency` (200, `approved_by: Data engineer`). `GET /api/knowledge/search?q=currency` then gave that note, `approved`. `POST /api/knowledge/retire` with `"reason": "Verifier check: the currency columns changed."` gave 200, `status: retired`, `retired_by: Data engineer`. After that `GET /api/knowledge/search?q=currency` gave `[]`, and `GET /api/knowledge` gave `counts: {approved: 1, draft: 8, retired: 2}` with the row `status: retired, retire_reason: "Verifier check: the currency columns changed."`. In the browser, with State set to "Retired (2)", the page lists both retired notes with the badge "Retired" and the reason: `evidence/a8-retired-in-the-list.png`, and one note opened: `evidence/a8-retired-note.png`. A first try with `payments/debit_and_credit_are_in_separate_columns` retired that note too (same result after it: search `[]`, listed as retired with its reason), but my own output filter lost the answer of the search before the retire, so I walked the line again with the second note. |
| A9 | PASS | api. Signed in. `PUT /api/knowledge/note` saved the draft `payments/verifier_note_with_no_source` with `"source": {"title": null, "link": null, "read_on": null}` (200). `POST /api/knowledge/approve` with its id gave `{"detail":"Write where this comes from before you approve it", ...}` and HTTP 422. The note was still a draft after it. |
| A10 | PASS | test. `tests/test_knowledge.py::test_approved_notes_go_to_the_folder_in_config PASSED`. |
| A11 | PASS | cli. `python -m prism --config /tmp/verify-knowledge/run2/config.yaml knowledge search "entry"` printed `payments/one_row_is_one_entry_not_one_payment  One row is one entry, not one payment`, then the first lines of the text and `Source: Adyen documentation: Settlement details report https://docs.adyen.com/...`, exit code 0. Only this note was printed, and the drafts with the word "entry" were not. The named test also passed: `test_the_command_line_searches_the_notes PASSED`. |
| A12 | PASS | test. `tests/test_knowledge.py::test_notes_about_the_system_or_column_come_first PASSED` and `test_a_note_about_the_object_comes_before_a_note_with_more_of_the_words PASSED`. In the running app too: `GET /api/knowledge/search?system=adyen` with no words gave the one approved note about `adyen`. |
| A13 | PASS | api. No cookie: `GET /api/auth/me` gave 401 "Not signed in". `POST /api/knowledge/approve` with `{"id":"payments/the_journal_type_says_what_an_entry_is"}` (a draft that has a source) gave `{"detail":"Sign in before you approve a note", ...}` and HTTP 422. The same with the `seen` hash of the draft. The note was still a draft after both, and the counts did not change (`approved: 1, draft: 9`). |

## Also seen
Nothing here fails a line. Points 1 to 3 are worth a look before the pull request.

1. Long words break the page of one note. With a draft that has a 200-letter word in its text and a source title
   of 180 letters with no space, the page became wider than the window (1816 px against 1440 px). The text and the
   source title run out of the card on the right, and the Ask PRISM panel shows in the extra width:
   `evidence/extra-long-content-note.png`. A long link pasted into the text of a note would do the same. The starter
   notes do not do this.
2. The same note in the list makes the table 2556 px wide inside a card of 1118 px. The columns State and Approved by
   are out of view until the table is scrolled sideways, and the Note column shrinks to 144 px:
   `evidence/extra-long-content-list.png`, `evidence/extra-long-content-list-scrolled.png`. The page itself did not
   get wider.
3. For a retired note, the list shows the reason in the column with the heading "Approved by"
   (`evidence/a8-retired-in-the-list.png`). The heading does not fit what the cell holds.
4. Right after Approve, back on the list, the row of the note still read "Draft" when the list first showed. It read
   "Approved" about half a second later, when the page had asked the server again (app log: approve at 07:23:46.981,
   `GET /api/knowledge` at 07:23:47.465).
5. Browser console: one error on each fresh page load, before sign-in: `Failed to load resource: the server responded
   with a status of 401 (Unauthorized)` for `GET /api/auth/me`. No other console error or warning, no page error and
   no failed request on the Knowledge pages.
6. The top bar cuts the first breadcrumb to "Knowle..." on the page of one note, because the note id takes the room
   (`evidence/a3-approved-with-name-and-date.png`).
7. A refusal (A9, A13) answers with HTTP 422, also when nobody is signed in. The app log writes each such refusal
   as a WARNING with a full Python traceback, though it is an expected answer.
8. The id of a note is cut at 60 letters after the area: a title of 120 letters gave
   `payments/verifier_layout_check_with_a_very_long_title_that_has_no_sho`.
9. In the full-page screenshots the side menu ends at the window height (1000 px) while the page goes on. This is
   how a full-page screenshot draws a menu of fixed height. It was not seen as a fault in the window itself.
10. `make verify`: the 6 pytest warnings are DuckDB "Arrow output on a DB-API result" notes in
    `tests/test_day_check_job.py` and `tests/test_live_job.py`, the web build warns that some chunks are larger
    than 500 kB, and `src/pages/requests.test.tsx` prints `Error: Not implemented: window.scrollTo`. None is in this
    change. `make verify` also writes `logs/ai-evals.jsonl` and `logs/prism-cli.log` in the repo (gitignored).
11. `make verify` took about 25 minutes on this machine (its timed steps add up to 1443 s; the Python tests alone 1384 s).

## Not observed, and who checks it
- Ask PRISM with a real AI model that calls `search_knowledge` and `read_note` (A5 passed as a test with a stand-in
  model; the app said "AI: not set up" here, and `anthropic` and `boto3` are not installed) -> the engineer, on a
  machine with an LLM provider set up, before the pull request.
- 234 Spark tests (PySpark is not installed here) -> the engineer, on a machine with PySpark and Java, before the
  pull request. The spec says this change has no engine part.
- 6 tests that need `anthropic`, 3 that need `boto3`, 1 that needs `grpc`, 5 that need cfn-lint -> the engineer, on a
  machine with these installed.
- scrub: secrets (gitleaks is not installed) and scrub: personal patterns (no `.scrub-patterns` file) -> the
  engineer, with `make scrub` on the own machine, before anything is copied out of the repo.
- The Knowledge page in a narrow window or on a phone, and in the dark theme -> the reviewer, in the browser. Only a
  window of 1440 x 1000 in the light theme was seen.
- `knowledge.folder` set in a real `config.yaml` with the app running (A10 passed as a test only) -> the engineer,
  when the notes folder of the organisation is set up.

## After this record
One commit came after the run above. It changes only `web/src/pages/KnowledgePage.tsx`, for points 1 to 3 of "Also
seen": long words now wrap on the page of one note and in the list, and the reason of a retired note is under State,
not under "Approved by".

- Run again after it: `npx vitest run src/pages/knowledge.test.tsx src/layout.test.ts` (10 passed), the type check and
  `npm run build` (passed).
- Seen in the running app, 1440 x 1000, with a 200-letter word in the text and a 180-letter source title: the page of
  the note is 1440 px wide (was 1816), and the list table is 1118 px in its 1118 px card (was 2556).
- NOT OBSERVED after that commit: the whole of `make verify`, and the other acceptance lines in the app. No Python
  file changed in it.
