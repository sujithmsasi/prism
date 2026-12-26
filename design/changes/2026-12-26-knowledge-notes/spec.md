# Spec: knowledge notes that an expert approves

- Intent: `./intent.md` (approved 2026-12-26)
- Status: approved 2026-12-26
- Decisions: adds D221; relies on D100 (assistant), D154 (sensitive data), D195 (glossary)

## Design
- Spec fields: none. A note is not part of a spec, so it makes no spec version and never reaches LUMEN.
- The file: one note is one markdown file with a YAML block at the top, `<area>/<name>.md`. The id is `<area>/<name>`,
  made from the first title, and it never changes. Fields: `title`, `kind` (industry, company, learned, technology),
  `applies_to` (`systems`, `objects`, `columns`), `terms` (glossary term ids), `source` (`title`, `link`, `read_on`),
  `status` (draft, approved, retired), who wrote and approved it and when, `check_again_after`. The text is under the
  block, 4,000 letters at most.
- Where: drafts are in `<warehouse>/_prism/knowledge/drafts`. Approved and retired notes are in the folder named by
  `knowledge.folder` in config, or `<warehouse>/_prism/knowledge/notes` when it is blank. A change to an approved note
  is a draft with the same id. The approved text stays in use until the draft is approved.
- Core: `prism/core/knowledge.py`: `overview`, `view`, `save_draft`, `approve`, `discard`, `retire`, `search`,
  `starter_sets`, `add_starter`. The search reads the files each time: first the notes that name the system, object or
  column asked about, then by words. No index and no database. Starter notes are files in
  `prism/core/knowledge_starter/<area>/`.
- Assistant: two tools in `prism/core/assistant.py`, `search_knowledge` and `read_note`. They give approved notes only.
  The prompt tells the assistant to name the note and its source, and to say so when no approved note fits.
- API and CLI: `GET /api/knowledge`, `GET /api/knowledge/note`, `PUT /api/knowledge/note`,
  `POST /api/knowledge/approve`, `POST /api/knowledge/retire`, `DELETE /api/knowledge/draft`,
  `GET /api/knowledge/search`, `POST /api/knowledge/starter`. `python -m prism knowledge list` and
  `python -m prism knowledge search "<words>"`.
- UI: `web/src/pages/KnowledgePage.tsx` at `#/knowledge`, with a link in the side menu. A list with a search box and a
  filter by state, one note with its source and people, a form for a new note or a change, and the buttons Approve,
  Discard the draft and Retire. A card offers the starter notes.
- Engines: none.

## Acceptance
Each line is one observable check: given a state, when an action, then a result. Kind: ui, api, cli or test.

| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | ui | A fresh workspace | I open Knowledge and press Add the starter notes for payments | 10 notes show, each with the state Draft |
| A2 | test | A draft note | I search with approved notes only | The draft is not found |
| A3 | ui | The draft "One row is one entry, not one payment" | I open it and press Approve | Its state is Approved, with my name and today's date |
| A4 | ui | That approved note | I type "entry" in the search box | The note is in the list |
| A5 | test | That approved note | Ask PRISM calls `search_knowledge` for "what is one row of the settlement report" | The answer holds the note's id, title, source and hash |
| A6 | test | An approved note | I save a change to it | The approved text is still found, and the change waits as a draft |
| A7 | test | An approved note with a waiting change | I approve the change | The search gives the new text, and the hash is a new one |
| A8 | api | An approved note | I retire it with a reason | The search does not find it, and the page lists it under Retired with the reason |
| A9 | api | A draft with no source | I approve it | PRISM refuses and says: "Write where this comes from before you approve it" |
| A10 | test | `knowledge.folder` points to another folder | I approve a note | The file is in that folder, and its draft file is gone |
| A11 | cli | An approved note | `python -m prism knowledge search "entry"` | The note's id and title are printed |
| A12 | test | A note that names the system `adyen` | I search with no words, about the system `adyen` | The note is found first |
| A13 | api | Nobody is signed in | I approve a note | PRISM refuses and says: "Sign in before you approve a note" |

## Tests to write first
- A2, A6, A7, A10, A12: `tests/test_knowledge.py`
- A8, A9, A13 and the routes: `tests/test_knowledge_api.py`
- A5: `tests/test_knowledge.py::test_ask_prism_gets_only_approved_notes`
- A11: `tests/test_knowledge.py::test_the_command_line_searches_the_notes`
- A1, A3, A4: `web/src/pages/knowledge.test.tsx`

## Standards check
- thin-front-ends: routes, the command and the page call `prism/core/knowledge.py` and hold no rule of their own.
- plain-language: every text of the page, each refusal and the prompt lines follow the skill.
- company-free: the starter notes hold facts of a public report format, in our own words, with a link.
- specs-from-the-ui: no spec changes. Notes are written in the page, not by hand in a file.
- engines-and-providers: no engine. The assistant tools work with every LLM provider.
- decisions-log: D221.

## Risks and rollback
- A wrong note that is approved gives wrong answers with a source beside them. So only a person approves, the page shows
  who did it, and a note can be retired at once.
- Reset local data removes the notes unless `knowledge.folder` is set. The page says where the notes are kept.
- Rollback: remove the page link and the two assistant tools. The files stay where they are, and nothing else reads them.

## Not in this spec
- Everything under "Not in this intent".
- Roles for approval (OQ1), and a rule that the writer cannot approve.
- Committing the notes folder to a repository. People or a job of the organisation do that.
