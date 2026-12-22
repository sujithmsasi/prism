# Plan: tables for the lists in a REST API answer

- Spec: `./spec.md`
- Branch: `feature/prism-rest-child-tables`, on top of the JSON files and REST API source branches

## Commits, in order
1. Merge of the two source branches
2. Loader, sample tables and draft, with tests
3. Screens
4. D179, docs, repo map
5. `make verify`, test record, pull request

## Dependencies
The pull requests for JSON files (D178) and the REST API source (D177).

## Done when
- `make verify` ends `RESULT: PASS` on the branch head
- every acceptance line is PASS in the test record, or NOT OBSERVED with the reason
