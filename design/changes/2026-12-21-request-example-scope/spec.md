# Spec: request example scope and plain example failures (D173)

- A1. An example another request wrote runs on the build but decides none of this request's lines; the line waits (not observed) instead of failing.
- A2. An example with no request recorded that the published model already has counts as earlier work.
- A3. Examples the agent writes in a request record that request; a name taken by an earlier request's example gets the request id as a suffix, and the earlier one keeps its rows and lines.
- A4. Lines that only an earlier example covered are offered to Write example tests again.
- A5. A failing example's result names the columns that differ from the closest output row (expected and got), and says plainly when the row count is wrong.
- A6. The Verify page shows those columns in a small table; the full rows stay behind "Full rows". The Build report marks an earlier example "written for REQ-n; runs as a model test, checks none of this request's lines".
