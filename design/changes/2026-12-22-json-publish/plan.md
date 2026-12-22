# Plan: publish a JSON object to the domain repository

- Spec: `./spec.md`
- Branch: `feature/prism-json-publish` off `feature/prism-json-files`

## Commits, in order
1. Job settings, stack, publish rule and pull request text, with `tests/test_json_publish.py`
2. D180, docs, repo map, change folder
3. Review fixes, `make verify`, test record, pull request

## Dependencies
None.

## Done when
- `make verify` ends `RESULT: PASS` on the branch head
- every acceptance line is PASS in the test record, or NOT OBSERVED with the reason
