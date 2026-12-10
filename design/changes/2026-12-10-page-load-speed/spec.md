# Spec: pages answer quickly after sign-in, also while a run is going

- Intent: `./intent.md`
- Decision: D125

## Acceptance lines
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | a spec file that has not changed | it is loaded twice | it is parsed once; a change a caller makes to its copy does not reach the next caller; an edited file is read again |
| A2 | test | an open draft | drafts are listed twice | the draft file is read once; a saved edit and a discard show at once |
| A3 | test | another thread holds the run lock | the source system page loads | it answers with row counts without waiting |
| A4 | test | an object that ran, whose base table is gone | the system page loads | base rows show 0 and no table is created |
| A5 | test | the health check | it is called | it names the default engine and opens no engine |
| A6 | test | a Java binary | its version is asked twice | `java -version` runs once; a changed binary is asked again |
| A7 | test | the server starts | warm-up runs | the local engine module is loaded on a background thread |
| A8 | manual | the laptop's warehouse | sign in and open the domains page, a system page and an object page | each answers in well under a second once the server has started |
