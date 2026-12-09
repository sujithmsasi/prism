# Plan: try Salesforce change data capture locally

- Spec: `./spec.md`

1. gRPC subscriber with run-time messages; check the wire format against the official proto.
2. Demo org change events and stand-in subscriber.
3. `salesforce_pubsub` and catalog dispatch; optional extra in `pyproject.toml`.
4. UI notes; docs (D121, test steps for a Developer Edition org).
5. `make verify`, the running app on the demo org, test record.
