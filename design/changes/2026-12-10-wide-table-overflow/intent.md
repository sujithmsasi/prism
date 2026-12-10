# Intent: wide tables stay inside the page

- Date: 2026-12-10
- Owner: data engineer in a domain team
- Status: approved 2026-12-10
- Ticket: none

## Problem
"UI is distorted": on the model Steps tab, the step form fields and the 116-column step preview ran past the right
edge of the card and the page, under Ask PRISM, and the page scrolled sideways, in Full width and in Centered width.

## Outcome
Every page stays within the window; a wide preview or result scrolls inside its own box.

## Result checked on one real case
A steps model over the settlement detail (26 columns) at 3440px Full and Centered, and at 1600px and 1280px with
and without Ask PRISM: the page does not scroll sideways and nothing spills out of its card.

## Constraints
- D126; tests-and-verify; UI only.

## Not in this intent
- Resizable columns in the data table.

## Open questions
- none
