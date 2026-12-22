# Test record: tables for the lists in a REST API answer (D179)

- Spec: `./spec.md`
- Where: Linux, Python 3.13, Node 22; local engine, and Spark 4.1.4 for one test
- Data: synthetic only, from the demo API

| Line | Evidence | Result |
| --- | --- | --- |
| A1 | In the running app: Try it suggests a table for `$.slots` with three columns | PASS |
| A2 | In the running app: set to one column, `slots` is a field; the suggestion brings the table back. `test_the_answer_says_what_each_list_becomes_and_a_new_choice_makes_no_call` | PASS |
| A3 | In the running app: draft, approve, publish, Run now. 240 records and 351 items loaded, with the counts of each table | PASS |
| A4 | `tests/test_rest_child_tables.py`, local engine. A changed item, a removed item and a removed record also on Spark: `tests/test_spark_engine.py -k rest_api` | PASS |
| A5 | `test_a_mass_delete_closes_no_items_either` | PASS |
| A6 | `test_a_bad_item_stops_the_window_and_the_next_run_reads_it_again` | PASS |
| A7 | `test_a_new_field_inside_an_item_is_told_once_and_added_to_the_right_table` | PASS |
| A8 | `test_lists_inside_lists_and_times_in_the_apis_own_zone` | PASS |
| A9 | `test_the_ai_never_sees_the_text_of_a_list_and_a_rename_is_followed`, with a stand-in AI | PASS |
| A10 | `test_rename_and_delete_take_the_item_tables_along` | PASS |

## Also seen
- A code review before the pull request found seven problems. The worst: two columns on one list got the same value in an
  object without tables. The failing tests were committed first, then the fixes.

## Not observed, and who checks it
- A real API with lists -> data engineer in the domain team
- Draft with AI on a real model -> anyone with a model connection
- A run in AWS -> LUMEN, when `rest_pull` is built
