---
name: decisions-log
description: Use whenever a change makes or changes a design choice. Every decision is numbered in docs/decisions.md, newest last, with why and what would change it.
---
# Numbered decisions in docs/decisions.md

## Rule
- Every design decision gets an entry in `docs/decisions.md`: `## D<n>. <decision as a sentence>`, then what was
  decided, `Why:` and `Revisit if:`. A decision that undoes an earlier one says `Reverses: D<m>`.
- Numbers are unique and increasing; the next number is the highest `## D<n>` in the file plus one. Never reuse
  or renumber a number that is on a merged branch (gaps such as D31 to D39 stay gaps).
- Open questions go in the `## Open` list at the end, each saying what decides it.
- Code comments, docs and commit messages cite decisions by number (`(D58)`).
- `Why:` states the engineering or product reason in neutral terms: the problem, the constraint, the evidence.
  It never narrates who asked, chose or approved something, or where an idea came from (a meeting, a vendor
  session, a call, a chat). Write "small specs pay a per-run minimum each", not "the person wants to club
  small specs". The same goes for every doc, skill, design file, code comment and test in the repo.

## Do
- Check the file on the base branch just before you pick a number: parallel branches can take the same one.
  If two open PRs collide, the later one renumbers before merge.
- Keep an entry short; put the design in a `docs/*.md` page and link it.
- For a choice made by the owner rather than derived, say it was decided and when ("decided 2026-12-04"),
  not by whom.
- Name the user of PRISM as "the user" or "a person" when describing product behaviour ("the person reviews
  the diff"); that is product language, not narration.

## Do not
- Change a merged decision's text to mean something else: add a new decision that reverses it.
- Record a decision only in a PR description or a chat.
- Write "the person asked for", "approved by the person", "the person's choice", "seen in a vendor session"
  or similar in a decision, doc or PR description.
