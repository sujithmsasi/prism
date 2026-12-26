# Knowledge notes (D225)

A knowledge note is a short text on how the business or a source system works. A person writes it with its source, and
a person approves it. After that everybody finds it on the Knowledge page, and Ask PRISM answers from it and names
it.

## What a note holds

| Field | What it is |
|---|---|
| Title | What the note says, in one line. The id of the note is made from the first title and never changes |
| Kind | Industry, Company, Learned in PRISM or Technology |
| The note | How it works and what to do, in a few short sentences. At most 4,000 letters |
| About | The source systems, objects and columns the note is about. The search shows such a note first |
| Glossary terms | The id of each term the note uses. The meaning of a term stays in the glossary (D195) |
| Source | Where the fact comes from, with a link and the day it was read. A note cannot be approved without it |

A note is written in our own words. It does not copy the page it comes from.

## The three states

| State | Where the file is | Who uses it |
|---|---|---|
| Draft | `<warehouse>/_prism/knowledge/drafts/<area>/<name>.md` | Only the Knowledge page |
| Approved | The notes folder, `<area>/<name>.md` | The Knowledge page, the command line and Ask PRISM |
| Retired | The same file in the notes folder, with the reason | Only the Knowledge page |

A change to an approved note is a draft with the same id. The approved text stays in use until a person approves the
change. Approval needs a signed-in person. The file keeps who wrote the note, who approved it and when. Six months after
approval the note is marked "Check again", and it stays in use until a person looks.

The page tells PRISM which draft the person read. When the draft changed after that, PRISM approves nothing and asks
the person to read it again.

A file in the notes folder counts only when its block says approved or retired. Any other file there is not used, and
the Knowledge page lists it under "Some files cannot be read as notes". A file with a wrong field is listed there too,
and the other notes work as before.

## Where the notes are kept

The notes folder is `<warehouse>/_prism/knowledge/notes`, and Reset local data removes it. To keep the notes, name a
folder in `config.yaml`. It can be a folder of a private repository, so that every change has a history:

```yaml
knowledge:
  folder: ${PRISM_NOTES_FOLDER}   # or a path; a path that does not start at the root is under the PRISM folder
  check_again_months: 6
```

PRISM writes the files. It does not commit them. Notes of an organisation never go into the PRISM repository, so name
a folder outside the PRISM folder. PRISM refuses a folder from a variable that is not set.

A person who can write to the notes folder can write an approved note by hand. So keep the folder in a repository
where every change is reviewed.

## One note as a file

```markdown
---
id: payments/one_row_is_one_entry_not_one_payment
title: One row is one entry, not one payment
kind: industry
applies_to:
  systems: [adyen]
  objects: [adyen_settlement_detail]
  columns: [journal_type, psp_reference]
terms: []
source:
  title: 'Adyen documentation: Settlement details report'
  link: https://docs.adyen.com/reporting/settlement-reconciliation/transaction-level/settlement-details-report
  read_on: '2026-12-26'
status: approved
written_by: PRISM starter notes
approved_by: Payments expert
check_again_after: '2027-06-26'
---
Each line of the report is one journal entry. One payment can have many entries.
```

## Search

`knowledge.search` reads the files each time. A note about the system, object or column asked about comes before every
note that is not. Then the words of the question count, and a word in the title counts more. A word fits a whole word
of the note, or one part of a name: `journal` fits `journal_type`, and `fee` fits `fees`. Drafts and retired notes are
never found. Only the Knowledge page asks for every state. A thousand notes of one page take about a third of a second.
Each result has the id of the note and a hash of what it says. The hash changes only
when the title, the text, the names or the source change.

```
python -m prism knowledge list
python -m prism knowledge search "payout reference" --system adyen
python -m prism knowledge search "payout reference" --json
```

## Ask PRISM

Ask PRISM has two tools. `search_knowledge` takes the words of the question, and the system, object and columns when it
knows them. `read_note` gives one approved note in full. Ask PRISM gives the title and the source of the note it used.
An email, a card number or an IBAN in a note is taken out before the text goes to the AI (D154).
When no approved note fits, it says so, and it marks what it adds from its own memory as not checked.

## Starter notes

PRISM comes with ten notes on the Adyen settlement details report, in `prism/core/knowledge_starter/payments`. The
button on the Knowledge page adds them as drafts. Nine come from Adyen's page for the report. One says so in its source:
it comes from PRISM's own skill for this report, and a person must check it on a real file first.

## Not built yet

- Notes in AI drafts of objects, requests and models.
- A job in the background that drafts notes for the industries ticked in Settings.
- Roles for approval. Today every signed-in person may approve, and the page shows who did.
