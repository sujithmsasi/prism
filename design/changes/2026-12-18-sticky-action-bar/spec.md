# Spec: keep the next-step buttons in view on long pages

- Intent: `./intent.md` (approved 2026-12-18)
- Status: approved 2026-12-18
- Decisions: D159

## Design
- `web/src/components/ActionBar.tsx`: `ActionBar` (buttons, a status line, `working` with a seconds count and a
  note, `error` in plain words with the App logs link, `sticky` "always" or "working", `attached` to the card
  above) and `useElapsed`.
- `web/src/pages/OnboardWizard.tsx` (`FileOnboarding`): step 4's buttons move into an attached `ActionBar` that
  sticks while a draft is written; a draft failure shows in the bar (not again at the top) until the next try.
- `web/src/editor/SpecEditor.tsx`: Discard draft and the next step move from the header into an `ActionBar` that
  always sticks; `nextStepHint` writes its line. Delete object stays in the header.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test (web) | an `ActionBar` | work starts, runs 12 s, ends | it sticks, reads "… 12s" with the note, then stops sticking |
| A2 | test (web) | an `ActionBar` with a 500 error | render | it sticks and shows the plain message |
| A3 | test (web) | file onboarding with a profiled sample | press Draft with AI | the bar sticks with the drafting note and both buttons off; the editor opens when the draft is ready |
| A4 | test (web) | the draft call fails | press Draft with AI | the error shows once, in the bar, which still sticks; the next try clears it |
| A5 | test (web) | the spec editor on a new draft | render | Discard draft and Approve are in the bar (once each on the page), the bar sticks, the line says what is next |
| A6 | test (web) | the same editor | press Approve | Publish version 1 shows in the same bar |
| A7 | test (web) | `nextStepHint` | each blocking state | the line names what stops the next step |
| A8 | ui | the seeded finance domain at 1440x900 | onboard the synthetic sample, Draft with AI, scroll up; then scroll the editor | the bar stays at the bottom with the progress, then the error; the editor's Approve stays in view |

## Tests to write first
- `web/src/components/actionBar.test.tsx` (A1-A7).

## Standards check
- decisions-log (D159), plain-language (bar lines), thin-front-ends (no new API), tests-and-verify, company-free.

## Risks and rollback
- The stuck bar covers about 70 px at the bottom of the window; the page still scrolls to show everything.
- Rollback: revert the D159 commits; no data or API change.
