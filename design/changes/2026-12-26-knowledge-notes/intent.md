# Intent: knowledge notes that an expert approves

- Date: 2026-12-26
- Owner: data engineer who builds models, and the domain expert who knows the business
- Status: approved 2026-12-26
- Ticket: none

## Problem
A person who builds a model must know how the business and the source system work. Today that knowledge is in people's
heads, in pages outside PRISM, and in one skill file that only Ask PRISM reads. "Why is the payment reference blank on
some rows?" has no answer in PRISM that an expert stands behind. The AI answers such a question from its own memory, and
nobody can see where the answer came from.

## Outcome
A person writes a short note on how something works, with its source. An expert approves it. After that, everybody can
find the note on the Knowledge page, and Ask PRISM answers from it and names it.

## Result checked on one real case
The starter notes for payments, about the Adyen settlement details report. A person adds them on the Knowledge page and
sees 10 drafts. Ask PRISM does not use a draft. The person approves "One row is one entry, not one payment". A search
for "entry" on the page finds it, and Ask PRISM answers the question from it and shows its title and its source.

## Constraints
- thin-front-ends, plain-language, company-free, tests-and-verify, decisions-log
- A note is a plain text file outside the specs. The approved notes can stay in a folder of a private repository.
- Only an approved note reaches the AI. The sensitive-data guard (D154) still reads every AI call.
- A note explains how something works. The meaning of a term stays in the business glossary (D195). A note names the
  term by its id.
- No new dependency. No database for the notes, and no search service.
- The starter notes hold only facts of a public format. Notes of an organisation never go into this repository.

## Not in this intent
- As a data engineer, I get the notes in AI drafts of objects, requests and models, with a test that shows they help.
- As a platform owner, I tick the industries PRISM learns, and a job in the background drafts notes with a cost limit.
- As a platform owner, I see technology updates and a list of work for the next quarter.
- As a data engineer, I get notes from the pages linked on a Jira story.
- As a domain expert, I see the questions that no approved note covers.
- As a data steward, a changed or retired note marks the definitions that name it as "check again".

## Open questions
- OQ1 Which role may approve a note of each kind? -> platform owner. Until then every signed-in person may approve, and
  the page shows who wrote and who approved.
- OQ2 May PRISM keep short notes made from each public source? -> legal. Until then every note is in our own words,
  with a link to its source.
