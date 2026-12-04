# Release governance: PRISM's gates and the IRIS evidence contract (D78, D82)

Plan only. Nothing here is built yet. It is the next phase after the 12-01 demo.

> **Updated by D83** (`docs/aws-integration.md`): PRISM no longer publishes to environments. Approve becomes the pull request review in the domain repository, and the domain pipeline (not PRISM's Publish) asks IRIS before preprod and prod. The data checks, data gates and the evidence contract below still hold.

The release dashboard and release governance are a separate product, **IRIS** (Integrated Release Inspection System; "IRiS Release Management"), in its own repository and owned by Data Operations. The product family:

| Product | Role |
| --- | --- |
| PRISM | Control plane: specs, onboarding, approve and publish, data checks, run control, lineage |
| LUMEN | Runtime: runs the loads (D79) |
| IRIS | Release governance: release records, risk tiers, gates, evidence log, change approval, promotion decisions, the release dashboard and delivery metrics |

This document covers PRISM's part: the gates PRISM keeps, the facts and results it publishes, and the evidence contract (`iris-evidence/v1`) that is IRIS's public API. PRISM and LUMEN only publish to IRIS through that contract; IRIS never reads their databases, and PRISM works the same as today when IRIS is not configured. The IRIS design itself (risk tiers, the nine stages, change approval and ITSM, the evidence log, control mapping to NIST SSDF, the FINOS SDLC controls, SLSA, ITIL and APRA CPS 234 and CPS 230, the dashboard and the DORA metrics) lives in the IRIS repository; D78 records the design as first planned here.

## Who does what

| Step | PRISM | LUMEN | IRIS |
| --- | --- | --- | --- |
| Draft, validate, change class | Owns | | Receives `change.proposed` with change facts |
| Risk tier | Publishes the facts | | Computes the tier from its policy |
| Data checks and data gates | Runs them and publishes `check.result` | Executes the runs they need | Gates on the results |
| Approve and publish a spec | Owns; the author is never the approver | | Receives `change.approved` and `deployment.activated` |
| Release record, release ID, stages | | | Owns |
| Change approval, ITSM change request | | | Owns |
| Promotion to a gated environment | Activates only when IRIS reports the release approved there | | Decides |
| Runs and post-deploy signals | Records run control | Publishes `run.event` | Watches the verification window and raises the rollback signal |
| Rollback | Carries it out (spec pointer, Iceberg snapshot) | | Records it |
| Evidence log, dashboard, metrics, control catalog | | | Owns |

The split follows one rule: PRISM and LUMEN report facts about what they own, and IRIS holds the policy that turns facts into decisions. PRISM does not know the tier thresholds or the change board's rules; IRIS does not know how to read a spec.

## PRISM's own gates

These stay in PRISM because they need the spec, the lineage or the data, and they run whether or not IRIS exists.

**Approve.** The draft validates, its change class is computed, a breaking change has its extra confirmation (D27), and core refuses an approval by the draft's author. An agent that drafted a spec is recorded as its author and can never approve. The API, the MCP server and the agents cannot bypass the check because they call core (D2). Role enforcement needs a real identity provider (D47 is demo sign-in); until then the check compares the signed-in names.

**Publish.** In a gated environment (listed in `config.yaml` under `iris.gated_environments`), Publish asks IRIS whether the release holding this spec version is approved for that environment and refuses if not, naming the release and its blocker. Ungated environments, and every environment when IRIS is not configured, publish as today.

**Data checks.** The existing checks, each reported as a `check.result`:
- spec validation and canonical round trip (D27)
- generated tests (`key_unique`, `key_not_null`, row counts) and business tests (D30) on the synthetic fixture made from the spec
- reconciliation landing to staging to datalake (D21), and datalake to base where base is on
- replay: loading the same file twice changes nothing; reprocess (D44) gives the same result
- schema drift: the sample or latest file against the new spec
- SCD2 integrity: one latest row per key, continuous windows (`run-control-and-controls.md`)
- model preview: the model SQL parses, runs on its inputs and its tests pass (D51)

**Data gates.** New checks PRISM computes because it owns the specs and lineage:
- **Consumers and data contracts.** A published spec is the contract for its object. Consumers are models (through their inputs) and registered external consumers (a report or an extract, with an owner) in a new `consumer` table. A breaking change to an object with consumers is Failed until each consumer owner signs off in PRISM, or the change adds a compatible path (a new column beside the old one, with a deprecation date).
- **SCD2 and backfill impact.** A change to the key, `history`, the change-detection columns or the `record_effective_date` rule changes how history is written. PRISM estimates what it touches (rows and versions per key, partitions) and requires a plan on the draft: forward only, rebuild from landing through the replay path, or a governed backfill. Before activation it records each affected table's Iceberg snapshot ID as the restore point.
- **Classification change.** Adding a `pii` or card-data column, lowering a column's classification, or exposing a classified column to a new consumer needs the data steward's sign-off. A column whose sample values look like a card number or a tax file number in clear is refused whatever its classification says.
- **Shadow reconciliation in preprod.** PRISM asks LUMEN to run the candidate spec and the current one on the same input, then compares row counts per layer, key sets (keys added, lost or duplicated) and column values for unchanged columns. Differences the impact analysis expects (a new column being filled) pass; an unexpected lost key fails and is listed inside PRISM.

**Rollback.** "Roll back" on an object moves its active spec version back to the previous one (nothing is rebuilt) and, when the change wrote data in the wrong shape, rolls the affected Iceberg tables back to the recorded snapshots. IRIS raises the signal; a person presses the button, except that IRIS may trigger the spec-pointer rollback by itself for standard changes. PRISM publishes `deployment.rolled_back`.

## The evidence contract: `iris-evidence/v1`

IRIS owns the contract and publishes its JSON Schemas; PRISM and LUMEN pin a version and run the schema's contract tests in their own suites.

**Envelope (every event).**

| Field | Meaning |
| --- | --- |
| `schema` | `iris-evidence/v1` |
| `event_id` | UUID; IRIS deduplicates on it, so producers can retry freely |
| `event_type` | One of the types below |
| `producer` | `prism` or `lumen`, with its version |
| `emitted_at` | UTC timestamp |
| `environment` | `dev`, `preprod`, `prod` or a configured name |
| `subject` | What the event is about: domain, object or model, spec version, draft reference, and `digest` (SHA-256 of the canonical YAML) |
| `actor` | Who or what caused it: a signed-in name, `agent:<name>` or `system` |

**Event types.**

| Type | From | Adds |
| --- | --- | --- |
| `change.proposed` | PRISM | Item kind (object, model, domain, run group), base version, change class, change facts (columns added, removed, retyped, reclassified; key or history changed; tests and controls changed; consumers affected; critical flow flag), work item references, author |
| `change.approved` | PRISM | Approver, approval time, breaking-change confirmation |
| `check.result` | PRISM, LUMEN | Control ID, check name and version, criterion, state, expected and actual, fixture version and seed, parameter fingerprint, start and end, attempt number, link to the run, owner |
| `run.event` | LUMEN | The `run-event/v1` fields of D79 (run ID, group run ID, adapter and unit, status, rows per layer, duration), so IRIS can watch the verification window |
| `deployment.activated` | PRISM | Spec versions now active in the environment, restore points (table and snapshot ID) |
| `deployment.rolled_back` | PRISM | Versions restored, snapshots rolled back, reason, who |

**States.** Producers send `passed`, `failed`, `not_applicable` (with a reason) or `deferred` (with the gate it is deferred to). `evidence_missing` and `stale` are derived by IRIS from its policy and from digests changing; `approved_exception` is granted in IRIS. A producer never sends those three.

**Example.**

```json
{
  "schema": "iris-evidence/v1",
  "event_id": "5b0f6c1e-7d4a-4c1b-9f43-2a8e1d0c9b77",
  "event_type": "check.result",
  "producer": {"name": "prism", "version": "0.9.0"},
  "emitted_at": "2027-01-15T03:12:44Z",
  "environment": "preprod",
  "subject": {"domain": "finance_accounting", "object": "adyen_settlement_detail",
              "spec_version": 7, "draft": "draft-0042", "digest": "sha256:9f2c..."},
  "actor": "system",
  "check": {"control_id": "DATA-RECON-01", "name": "shadow_reconciliation", "version": "1",
            "criterion": "No key lost or duplicated against the current version",
            "state": "failed", "expected": {"keys_lost": 0}, "actual": {"keys_lost": 1},
            "fixture": {"version": "preprod-2027-01-14", "seed": null},
            "parameters": "sha256:41ab...", "attempt": 2,
            "started_at": "2027-01-15T03:10:02Z", "ended_at": "2027-01-15T03:12:40Z",
            "run_link": "/runs/8c41", "owner": "data-owner:finance_accounting"}
}
```

**Rules.**
- No data rows in evidence. Counts, key hashes and links back to PRISM only; failing rows and clear keys stay in PRISM's `test_result` and `recon_result`, behind PRISM's access.
- At least once delivery. PRISM writes every event to an append-only outbox first (`warehouse/_prism/evidence/outbox.jsonl` locally, a table later), and a sender delivers it to IRIS's ingest endpoint (`iris.url` in `config.yaml`; an event bus in AWS). Losing IRIS for a while never blocks a run; it blocks only a gated Publish.
- Versioning. Additive fields are a minor version and producers may send them at once; anything else is `v2`, and IRIS accepts the current and previous major version during a stated deprecation period.
- `run.event` and `check.result` fields match D79's `run-event/v1` and `run-result/v1`, so LUMEN emits one record for both PRISM's run control and IRIS.

## What PRISM builds

1. **Evidence outbox.** Emit `change.proposed`, `change.approved`, `check.result` and `deployment.activated` from approve, publish and the existing checks into the local outbox; enforce author is not approver at Approve. Works with no IRIS; the outbox file is the demo of the contract.
2. **Data gates.** The `consumer` table and sign-off, SCD2 and backfill impact with restore points, classification review, shadow reconciliation through LUMEN.
3. **IRIS integration.** The sender, the gated Publish check, the rollback action and `deployment.rolled_back`.

## Open questions

- Event transport between the three products (an event bus, HTTPS ingest, or both); the same open item as D79.
- Who signs off for an external consumer that has no owner registered.
- Whether the gated Publish check also applies to run groups (D80), which are released like specs.
- The JSON Schema package name and where IRIS publishes it.
