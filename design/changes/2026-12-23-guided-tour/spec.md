# Spec: a first-time viewer understands PRISM in three minutes

- Intent: `./intent.md`
- Status: draft (reviewed with the pull request)
- Decisions: D200

## Design
- `#/tour` is a route. The Tour link in the top bar, "Take a tour" in the account menu and in search (Ctrl+K) all
  open it, and it can be shared as a link. It waits through sign-in.
- `web/src/tour/steps.ts`: the list of stops (page, part of the page, title, text) and `pickExamples`, which chooses
  a loaded table, the request that went furthest and its model from the lists the pages already read.
- `web/src/tour/Tour.tsx`: moves the page, lights the part marked `data-tour="..."` and shows the card. A clear layer
  over the page takes the clicks. Esc, the arrow keys and Tab work; the page's shortcuts wait.
- Twelve stops: welcome, source systems, load steps, spec, new request, request steps, model, pull request, lineage,
  glossary, AI use, end. A stop with nothing to show is left out, or says that the domain has none yet.
- No API or core change.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | the seeded domain, any page | press Tour, then Next to the end, then Finish | twelve stops, each on its page with its part lit and not covered; the card closes |
| A2 | ui | signed out | open `#/tour` and sign in | the tour starts |
| A3 | ui | the whole tour | watch the calls to the server | no call that saves, loads, publishes or deletes. The model page still asks for its usual preview, which saves nothing |
| A4 | test | a domain with no request, no load or no model | start the tour | the stop says so or is left out |
| A5 | test | the tour is open | Esc, or open another page | it closes; the Tour link starts it again |
| A6 | test | the tour is open | browser Back, or the arrow keys | the tour moves to that stop |
| A7 | ui | an iPhone 14, and the dark theme | walk the tour | the card is inside the window and its text can be read |

## Tests to write first
- `web/src/tour/tour.test.tsx` (A1, A3 to A6).

## Standards check
- plain-language (all texts under 20 words a sentence), thin-front-ends (reads the existing lists),
  decisions-log (D200), company-free.

## Risks and rollback
- A page that drops its `data-tour` mark: the card still shows, in the middle, with nothing lit.
- Rollback: revert the D200 commits. Nothing is stored.
