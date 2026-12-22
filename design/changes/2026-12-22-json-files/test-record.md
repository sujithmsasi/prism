# Test record: load very large JSON files cheaply (D178)

- Spec: `./spec.md`
- Where: Linux, Python 3.13, Node 22, 4 cores; local engine and Spark 4.1.4 with Java
- Data: synthetic only, from `data/synthetic/mdm_json.py`

| Line | Evidence | Result |
| --- | --- | --- |
| A1 | `json-split` on a 4,021 MB file with one long list: 229,388 records, all in 30 parts, 160 MB of memory at most, 89 s alone and 104 s beside the test run | PASS |
| A2 | `tests/test_json_split.py`: every layout, `.gz` and `.zip`, block sizes from a few bytes up. A 200 MB list in a zip also split by hand | PASS |
| A3 | In the running app: day 1 loads 294 records. Day 2 reads 302, leaves 281 out as unchanged, loads 15 (2 new, 9 changed, 4 with no real change, 1 closed) | PASS |
| A4 | `tests/test_json_source.py`: removed list items are closed, on the date of their record; other records keep theirs | PASS |
| A5 | `test_a_cut_off_file_loads_nothing` | PASS |
| A6 | `test_a_run_stopped_at_a_later_part_carries_on`, and tests that stop or crash a run at each step and then load again | PASS |
| A7 | In the running app: sample, suggestions, draft, approve, publish | PASS |
| A8 | In the running app: day 2 flags `LoyaltyTier`, Review in spec editor adds it as a column. A 200 MB file with 52 new attributes was published and loaded again | PASS |
| A9 | `tests/test_spark_engine.py -k json`: both days, all four tables, the same rows on both engines | PASS |
| A10 | `tests/test_json_onboard.py`: publishing is refused until the LUMEN release has `json_split` | PASS |
| A11 | In the running app with a 1.0 GB `.gz`: 1,090 columns and 49 tables drafted and published; five letters typed in the editor take 0.2 s, before 1.1 s | PASS |
| A12 | `prism.core.json_source` on the same file (8.2 GB unpacked, 95,753 records): 49 tables, 5,621,629 rows, one file in each table, 7 to 8 minutes | PASS |
| A13 | The run of A12 killed after 30 of 62 parts, then run again: 32 parts prepared, no key twice in any table. Run once more after the review: killed after 20 of 62 parts, then killed again with 19 of 49 tables saved. The third run saved the other 30: the same 5,621,629 rows, no key twice. Also `tests/test_json_first_load.py` | PASS |
| A14 | 2,000 changed records after A13: 1,375 rows changed, 625 new, 750 list items closed, 45 to 57 s. Records not in the file stay open | PASS |
| A15 | `tests/test_json_source.py`, `tests/test_json_onboard.py -k "inside or nested"` | PASS |
| A16 | In the running app: 60 orders with five lists. Two set to one column at onboarding. In the editor one of them became a table again and another table became a column. Published and loaded: 60, 180 and 180 rows in three tables. Also `tests/test_json_onboard.py` | PASS |

## Also seen
- A code review before the pull request found cases where a run that stopped halfway could leave a wrong row current. The
  failing tests were committed first, then the fix.
- Loading needs more memory than splitting: 876 MB for the 1 GB file on day 1, with the local engine.

## Not observed, and who checks it
- A real export -> data engineer in the domain team, with `python -m prism json-split`
- The Lambda step, its speed and its cost -> LUMEN, when `json_split` is built
- The Windows laptop -> data engineer, on the next pull
