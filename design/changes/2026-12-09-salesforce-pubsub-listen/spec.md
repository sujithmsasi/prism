# Spec: try Salesforce change data capture locally

- Intent: `./intent.md` (approved 2026-12-09)
- Status: approved 2026-12-09
- Decisions: D121 (adds); relies on D107, D111, D120

## Design
- `prism/connectors/salesforce/pubsub.py`: messages built at run time from `pubsub_api.proto`'s fields (wire-checked
  against the official generated classes), `GrpcSubscriber.listen` (CUSTOM or LATEST, more requests as batches
  arrive, the window as the call deadline, Avro decode with the schema per id), `explain` for gRPC errors, and
  `PubSubUnavailable` naming the extra.
- Demo org: a change event per change on objects with a change event entity, `tip`, `MockSubscriber`.
- `prism/core/salesforce_pubsub.py`: options (listen, listen_5, pull_full, demo_listen), last change per Id, read
  changed records by Id through REST, close deletes and vanished records, replay id after a good load.
- Catalog: Pub/Sub objects run locally; dispatch; delete forgets the replay id. `pyproject.toml` extra
  `salesforce-pubsub`.
- UI: onboarding, import tab and system page say what Run now does and name the extra.

## Acceptance
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | events for three records with mixed types and an overflow | reduce | the last change per record wins; overflow flagged |
| A2 | test | Account imported with pubsub_api | run options | listen, listen_5, pull_full, demo_listen |
| A3 | test | A2 after Pull the whole object | demo listen, then listen | 7 events, 6 read again, 1 closed, 26 current, touched record skipped; nothing new after |
| A4 | test | a delete only, or a change then a purge | listen | the record is closed, a run is recorded |
| A5 | test | a channel not selected for CDC | listen | the message says to add it under Change Data Capture |
| A6 | test | an in-process Pub/Sub gRPC server | GrpcSubscriber.listen | headers sent, CUSTOM replay, two Avro events decoded, keepalive id kept |
| A7 | test | grpc not installed | start a listen | the error names `salesforce-pubsub` |
| A8 | ui | the running app on the demo org | Pull the whole object, then Change records while listening | 25 loaded, then the 7 events load |

## Tests to write first
- `tests/test_salesforce_pubsub.py`; onboarding note in `web/src/pages/sourceTypes.test.tsx`.
