# Spec: older-layout files and missing-columns flags (D106)

## Design
- `pipeline.run_file`: a file with no new columns whose source columns equal an earlier published version's
  (`catalog.earlier_layouts`: repo baseline plus UI versions older than the live one) loads with the later columns
  blank, when none is required or in the key (`pipeline.blank_problem`). The run records `layout_version` and
  `blank_columns`. `accept_missing=True` loads any file that only lacks such columns (Load with blanks).
- A successful load with blanks closes that file's pending missing-columns flags (`loaded_with_blanks`).
- `catalog.schema_events_for` adds `actions` (review, load_with_blanks, dismiss) and `actions_note` to each event.
- `catalog.load_with_blanks`, `catalog.dismiss_schema_event`; API `POST .../schema-events/{batch}/load-with-blanks`
  and `.../dismiss`. `start_draft` from a flag with no new columns is refused (409) with the reason.
- UI: the flag callout and the Schema changes tab show Review / Load with blanks / Dismiss as offered; the spec editor
  shows "No changes from version N" with Discard for a draft equal to the live spec.

## Acceptance
1. After version 2 adds a column, reprocessing a version 1 file succeeds with that column blank and no open flag.
2. A new file in the version 1 layout loads without Reprocess.
3. A flag left from before the fix closes when its file loads.
4. A file lacking a column no earlier version lacked is still stopped and flagged.
5. A missing-columns flag never opens a draft; the refusal says to use Load with blanks or Dismiss.
6. Load with blanks loads only that file; the same layout arriving again is flagged again.
7. A missing key or required column cannot load with blanks; the flag says why; Dismiss closes it.
8. A new-columns flag still offers Review.
9. An unchanged draft in the editor explains itself and offers Discard.
