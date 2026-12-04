# Release governance (D78)

Plan only. Nothing here is built yet. It is the next phase after the 12-01 demo.

A regulated organisation does not let a change reach production on "it worked on my machine". It wants a release record that says what changed, why, who checked it, what evidence proves it works, who approved it and how to undo it. This document plans that record for PRISM: a release dashboard and the gates behind it, scaled to the risk of each change, with evidence the platform produces itself.

It started from a research note that proposed an AWS release dashboard for PRISM: a nine-stage rail from work-item intake to a numbered production deployment, impact discovery from the Git diff and the specs, CloudFormation change-set previews, isolated AWS runners per service, explicit result states, evidence bound to a revision and digest, and controls mapped to NIST SSDF, the FINOS SDLC controls framework and SLSA. That design is sound and most of it is kept. This plan changes four things:

1. **Start with PRISM's own unit of change.** A release is a set of spec and model publishes, not an arbitrary AWS stack. The data checks PRISM already runs become the first validation profile. AWS runners come later behind the same result format.
2. **Scale the gates to risk.** Standard, normal and emergency changes run different subsets of the stages. A new optional column should not wait for a change board.
3. **Add the data gates the note underplays.** Data contracts against downstream consumers, SCD2 and backfill impact, classification changes, and reconciliation in preprod.
4. **Make the controls hold up in an audit.** Separation of duties enforced in core, an append-only evidence log, a post-deploy verification window with a rollback signal, and a control catalog mapped to the frameworks a regulator expects.

## What a release is in PRISM

| Term | Meaning |
| --- | --- |
| Release item | One approved draft: an object spec, a model spec or a domain spec (D27, D50). Its change class (compatible or breaking) is already computed by the editor. |
| Release | One or more release items that go together, plus the engine version and the environment parameters they run with. A release starts with a draft reference (`draft-0042`) and gets a release ID (`R-2027.01.15-3`) only after merge verification packages it. |
| Package | The frozen YAML of every item, the engine version, the parameter fingerprint and a content digest (SHA-256 over the canonical YAML and the manifest). Promotion moves this exact package; nothing is rebuilt between preprod and production. |
| Evidence | A check result bound to the package digest (see "Result states and evidence"). |

The spec lifecycle stays as it is (Draft, Approved, Published). A release wraps it: approving a release approves its items; publishing to an environment is a deployment of the release to that environment. In `local_git` mode the release is a local record; in `github_pr` mode the release is a pull request, and its merge commit is what merge verification checks.

Code changes to PRISM itself (core, connectors, the runner) follow the same record with a different validation profile (unit tests, `make test`, image build). The first slice covers spec releases only.

## Risk tiers

The tier is computed from the release, shown with its reasons, and can be raised by a person but not lowered without an approval.

| Tier | When | Example |
| --- | --- | --- |
| Standard | Every item is compatible, no classified column is added or reclassified, no consumer is affected, and the object is not on a critical data flow. A pre-approved change type in ITIL terms. | New optional column; new or changed `warn` test; description, owner or tag change; widening a file pattern |
| Normal | Anything else that is planned. | Key change, column removed or renamed, type narrowed, `history` changed, new `fail` control, new model, change to a critical data flow, a column classified `pii` |
| Emergency | A production incident needs a fix now. | A file feed fails on a new value; a control blocks every run |

Which stages each tier runs:

| Stage | Standard | Normal | Emergency |
| --- | --- | --- | --- |
| 1 Intake and scope | Auto from the draft; work item optional | Work item required | Incident reference required |
| 2 Impact discovery | Yes (automatic) | Yes | Yes |
| 3 Validation | Profile 1 | Profiles 1 and 2 (and 3 when AWS resources change) | Profile 1; the rest deferred to the retro review |
| 4 Peer review and approval | One reviewer, not the author | Reviewer plus data owner; data steward for classification changes; consumer owners for breaking changes | One reviewer, not the author |
| 5 Merge verification and package | Yes | Yes | Yes |
| 6 Preprod deploy and verify | Yes, automatic | Yes, with the reconciliation gate | Skipped or shortened, recorded as Deferred |
| 7 Change approval | Pre-approved; a standard change record is created automatically | Change manager or change board, with a change request in the ITSM tool | Emergency approver; change request raised retrospectively |
| 8 Production promotion | Automatic in the next window | Release authority promotes the pinned package in the approved window | Release authority promotes |
| 9 Post-deploy verification | Yes | Yes | Yes, with a closer watch |
| Retro review | No | No | Within a set number of business days: deferred evidence is produced, the root cause is recorded, and a normal release follows if the fix was a workaround |

This is the main change from the research note, which runs all nine stages on every change. Heavy external approval on low-risk changes slows delivery without making it safer; DORA's research on change approval says the same. Spending review effort on the changes that can break consumers is what keeps the high-risk gates meaningful.

## The stages

The rail on the release page shows only the stages its tier needs. A persistent header shows the draft reference or release ID, the tier and its reasons, the owner, the target environment, the current blocker and the one action the viewer is allowed to take next.

**1 Intake and scope.** Release owner, data product or domain, business reason, linked work items (Jira or another tracker, read-only, with the last sync time), acceptance criteria with an owner and a planned check each, the affected objects, models and consumers, data classification, expected impact on runs, and the recovery plan. A draft can exist while later evidence is pending; fields become mandatory at the gate that needs them.

**2 Impact discovery.** Core compares the release with what is published in the target environment:
- per item: change class, columns added, removed, retyped or reclassified, key and history changes, test and control changes (the existing breaking-change detection);
- downstream: every model that reads a changed object, through `lineage_edge` and the model specs' inputs, and every external consumer registered on the object (see "Data contracts");
- runtime: which load pattern, connector and engine the item uses, so the right checks are selected;
- for AWS resources later: the CloudFormation or CDK change set (adds, changes, deletions, replacements) for the named account, Region and stack.

The output is the list of checks this release must pass, each with the rule that selected it.

**3 Validation.** The selected checks run, each producing a result in the shared format (see "Validation profiles").

**4 Peer review and approval.** Reviewers see the diff, the impact, the evidence and the tier reasons on one page. Core refuses an approval from the author of any item in the release (see "Separation of duties").

**5 Merge verification and package.** In `github_pr` mode, CI checks the exact merged commit: spec validation, `make test`, the profile 1 checks on the committed YAML. On success, core packages the release, records the digest and issues the release ID once. A failed run stays on the draft. In `local_git` mode the same steps run locally against the commit Approve made.

**6 Preprod deploy and verify.** The package is published to preprod (a separate catalog namespace locally; a separate account later) and run against a preprod data set. The reconciliation gate (below) runs here. Every result records the environment.

**7 Change approval.** For a normal release, the change manager or change board sees the approved scope, preprod results, residual risks, consumer impact, the proposed window and the rollback plan, and accepts or returns the exact revision. On acceptance, core submits the change request to the ITSM tool with an idempotency key of release ID plus revision, confirms the receipt, and locks the release. On a timeout it reads the ITSM state before retrying, so there are no duplicate tickets. Any substantive change after the lock creates a new revision and repeats the affected approvals.

**8 Production promotion.** The release authority (the role that owns production promotion) promotes the pinned package in the approved window. The runner verifies the digest before it activates the new spec versions. Production parameters are pinned separately from the package; a change to them reopens the approval.

**9 Post-deploy verification.** See "Post-deploy verification and rollback".

## Result states and evidence

Every check returns one of these states, as the research note proposes:

| State | Meaning |
| --- | --- |
| Passed | The check ran and met its expectation |
| Failed | The check ran and did not; the result names the criterion and links the run |
| Evidence missing | A required check has no usable result |
| Not applicable | The selection rule does not apply; the reason is recorded |
| Deferred | Allowed to run at a named later gate, with an owner (for example "Deferred to preprod") |
| Approved exception | Waived with a scope, an approver, a compensating control and an expiry date |
| Stale | An input the result depends on changed after it ran |

Only Passed, Not applicable, Approved exception (unexpired) and Deferred (to a later gate) let a gate open. Stale is computed, never set by a person: editing a draft makes every result bound to the old digest stale.

Each result records: control ID and criterion, release and revision, package digest, check and runner version, policy version, environment, parameter fingerprint, fixture version and seed, expected and actual values, start and end time, a link to the run and its logs, and the owner. Every attempt is kept. A result is reused only for the same inputs within the lifetime its policy allows.

**Append-only evidence log.** Results, approvals, exceptions and deployments are written to an append-only table. Each row carries the hash of the previous row, so a deleted or edited row breaks the chain and the check reports it. Corrections are new rows that reference the row they correct. Locally this is a table in the metadata database; in AWS the log is also written to an S3 bucket with Object Lock in compliance mode, so nobody, including an administrator, can rewrite it within the retention period. The release page can export the evidence package (JSON plus a PDF summary) for an auditor.

## Validation profiles

A profile is a named set of checks with selection rules. All profiles write the same result format, so the gate logic does not care what ran the check.

**Profile 1: PRISM data checks (exists today, needs wrapping).**
- Spec validation and canonical round trip (D27)
- Change class and breaking-change confirmation
- Generated tests (`key_unique`, `key_not_null`, row counts) and business tests (D30) on the synthetic fixture made from the spec
- Reconciliation landing to staging to datalake (D21), and datalake to base where base is on
- Replay: loading the same file twice changes nothing; reprocess (D44) gives the same result
- Schema drift: the sample or latest file against the new spec
- SCD2 integrity: one latest row per key, continuous windows (`run-control-and-controls.md`)
- Model preview: the model SQL parses, runs on its inputs, and its tests pass (D51)

**Profile 2: data contract and consumer checks (new, see below).**

**Profile 3: AWS runners (later).** Selected from the resource type that changed, run in an isolated account or prefix with synthetic fixtures: CloudFormation or CDK (lint, Guard rules, unexecuted change set), Glue or EMR Serverless (a bounded run of the generic runner on a fixture, with output assertions), Lambda (seeded invoke with a payload and side-effect assertion), AppFlow (on-demand test flow into an isolated destination, then key reconciliation), SQL migrations (ordered run on a disposable schema), shared IAM (Access Analyzer validation, then a real access test with the intended role). The research note's tables for these are a good starting point.

**Test-design agent (later).** An agent can propose edge cases and fixtures from past defects and the acceptance criteria. A person accepts the expected result; the runner reports what happened; the gate policy decides. The agent never sets a result or approves.

## Data-specific gates

These are what make this a data platform's release process rather than an application's.

**Data contracts and consumers.** A published spec is the contract for its object: columns, types, key, history, freshness and classification. Consumers register on an object (a model does so implicitly through its inputs; an external consumer, such as a report or an extract, is registered with an owner). A breaking change to a contracted object is Failed until each affected consumer owner approves, or the release adds a compatible path (for example a new column alongside the old one, with a deprecation date). The release page lists the consumers and who has signed off.

**SCD2 and backfill impact.** A change to the key, to `history`, to the change-detection columns or to `record_effective_date` rules changes how history is written. Impact discovery estimates what it touches (rows and versions per key, partitions), and the release must include a plan: forward only (history before the change stays as it was, recorded in the spec's description), rebuild from landing (the replay path, with the expected run time), or a governed backfill. The plan records the Iceberg snapshot ID of each affected table before the deploy as the restore point.

**Classification change review.** Adding a column classified `pii` or card data, reclassifying a column down (for example `pii` to `internal`), or exposing a classified column to a new consumer needs the data steward's approval. A column whose sample values look like a card number or a tax file number in clear is refused, whatever its classification says.

**Reconciliation in preprod.** In preprod the candidate runs on the same input as the current version (a shadow run), and the two outputs are compared: row counts per layer, key sets (keys added, lost or duplicated), and column-level differences for unchanged columns. Expected differences come from the impact analysis (a new column is expected to be filled; nothing else should move). An unexpected lost key fails the gate and names the keys, which is the "ten customers expected, nine arrived" failure from the research note caught on PRISM's own data.

## Separation of duties

- Core refuses an approval, a change approval or a promotion by the author of any item in the release. The API and the agents cannot bypass it, because they call core (D2).
- An agent can draft and propose; it is recorded as the author and can never approve.
- Roles: author, reviewer, data owner, data steward, consumer owner, change manager, release authority. Role-based permissions are shown but not enforced today (D47); enforcing them needs a real identity provider, so this phase ships with SSO or an equivalent.
- Approved exceptions need someone other than the release owner, and they expire.
- Emergency changes allow one reviewer, but the retro review is mandatory and shows on the dashboard until it is done.

## Post-deploy verification and rollback

Each release has an observation window after promotion (for example the next three scheduled runs or 24 hours, set per tier). During the window the dashboard watches:
- controls with severity `fail` on the changed objects and their consumers;
- run failures and run duration against the object's usual range;
- row counts per layer against the usual range for that object and weekday;
- freshness against the object's tier.

A breach raises a rollback signal on the release, notifies the owner and the release authority, and records it in the evidence log. Rolling back a spec release means re-activating the previous spec versions (the active-version pointer moves back; nothing is rebuilt) and, where data was written in the wrong shape, rolling the affected Iceberg tables back to the snapshots recorded before the deploy. The pointer can roll back automatically for standard releases. Data rollback stays a one-click action for a person, because downstream consumers may already have read the new data. The window closes with a Passed or Failed verification result, which is what change failure rate counts.

## Controls and regulatory framing

Gates enforce controls; controls come from a catalog that the organisation owns. PRISM ships an example catalog in config, not hard-coded rules, so another organisation can map it to its own policy.

| Control | PRISM evidence | NIST SSDF 1.1 | Other frameworks |
| --- | --- | --- | --- |
| Changes are linked to an approved requirement | Work item and acceptance criteria on the release | PO.1 | ITIL change enablement |
| Security and quality check criteria are defined and met | Versioned gate policy; result states | PO.4 | FINOS SDLC controls; CPS 234 control testing |
| Reviewed by someone other than the author | Approval rows; author check in core | PW.7 | ITIL; four-eyes principle |
| Tested before release | Profile results bound to the digest | PW.8 | FINOS SDLC controls |
| The released artefact is the one that was tested | Package digest verified at promotion | PS.2, PS.3 | SLSA build provenance |
| Change risk is assessed and approved at the right level | Tier, impact analysis, change request receipt | | CPS 230 change management; ITIL standard, normal and emergency changes; change board |
| Data protection impact is reviewed | Classification change review | | CPS 234 information assets; privacy obligations |
| Changes can be reversed | Restore point, rollback signal and action | | CPS 230 operational resilience |
| Evidence cannot be altered | Hash-chained log; Object Lock | PS.3 | Audit requirements |
| Incidents from changes are tracked and learned from | Post-deploy result, retro review | RV.2, RV.3 | ITIL problem management |

**For an Australian bank.** Two APRA prudential standards matter most. CPS 234 (information security, in force since 2019) expects information security controls to be implemented, tested and evidenced in proportion to the threat and the asset's criticality; classification review, separation of duties and the evidence log are the PRISM part of that. CPS 230 (operational risk management, in force since 1 July 2025) expects change to be managed as an operational risk, with controls monitored and critical operations kept within tolerance; risk tiers, preprod reconciliation, the verification window and rollback are the PRISM part of that. Most banks run change through an ITIL process with a change advisory board, and the tiers above map to ITIL's standard, normal and emergency change types so the ITSM integration is a field mapping, not a new process. The control mapping above names frameworks only; an organisation's own policy numbers go in its catalog config.

**About CMMI.** CMMI is a process maturity model: an appraisal rates how consistently an organisation plans, performs, measures and improves its work. It does not define release gates. A release process like this one produces the evidence an appraisal looks for (managed configuration, verification and validation, process quality assurance, measurement), so the right framing is "map controls to the catalog, collect the evidence automatically, and treat a CMMI level as the outcome", not "make each release CMMI compliant".

## Dashboard

**Portfolio view.** One row per domain or data product: versions in preprod and production, releases in flight with their stage and tier, the next change window, the oldest blocker with its owner and age, open exceptions and their expiry, overdue retro reviews.

**Release detail.** The header and rail described above; the main pane shows the evidence due at the current stage, grouped by check, with the reason each check was selected and a link to each run. Checks due at a later gate are shown separately with their gate and owner.

**Delivery metrics.** The DORA software delivery metrics, computed from the release records rather than surveyed: lead time for changes (first approval to production), deployment frequency, change failure rate (releases whose verification failed or that were rolled back) and failed deployment recovery time. DORA added rework rate (unplanned releases to fix a production problem) as a fifth measure, which maps directly to emergency releases. Alongside them, governance measures: time blocked per stage and per approver, share of standard versus normal versus emergency releases, Evidence missing and Stale counts at each gate, exceptions granted and expired.

## Data model

New tables in the metadata database, all keyed by release and revision:

| Table | Holds |
| --- | --- |
| `release` | Draft reference, release ID, title, owner, tier and reasons, status, current stage, work items, target window |
| `release_item` | Release, draft or spec version, kind (object, model, domain), change class |
| `release_package` | Release, revision, digest, engine version, parameter fingerprint, created time |
| `check_result` | The evidence record above; append-only |
| `approval` | Release, revision, stage, role, approver, decision, comment, time; append-only |
| `exception` | Control, scope, approver, compensating control, expiry |
| `deployment` | Release, environment, package digest, start, end, result, restore points (table and snapshot ID), rollback |
| `consumer` | Object, consumer name, kind (model, report, extract), owner |
| `control` | Catalog: control ID, description, owner, selection rule, due stage, evidence lifetime, framework mappings |

`spec_draft`, `spec_version`, `run`, `recon_result`, `test_result`, `lineage_edge` and `schema_event` stay as they are and are referenced as evidence.

## Phasing

The 12-01 demo is done; this starts after it. Each phase is one pull request or a short stack, with tests first.

1. **MVP: release record on the local engine.** `release`, `release_item`, `release_package`, `check_result` and `approval` tables; Publish goes through a release; tier classification with reasons; profile 1 checks wrapped in the result format, with Stale computed from the digest; author is not approver; hash-chained evidence log; release detail page with the rail; rollback to the previous spec versions. Demo: a standard change goes straight through, a breaking change becomes normal and waits for two approvers.
2. **Preprod and data gates.** A second environment namespace; shadow-run reconciliation; consumers and the data-contract gate; SCD2 and backfill impact with restore points; classification review; the post-deploy window and rollback signal.
3. **GitHub and ITSM.** `github_pr` store as the release PR; CI merge verification and packaging; work-item sync; change request submission with the idempotency key; the evidence package export.
4. **AWS.** The generic runner on Glue or EMR Serverless (D63, D64) with profile 3 runners, CloudFormation change sets, CodePipeline promotion of the pinned package, Object Lock for the evidence log.
5. **Portfolio and metrics.** Portfolio view, DORA and governance measures, exception and retro-review tracking.

## Open questions

- Which ITSM tool and work tracker the target organisation uses, and whether standard changes there are pre-approved by type.
- Who holds the release authority role, and whether production promotion needs a second person at the time of promotion.
- The observation window length and thresholds per tier.
- Whether preprod runs on a copy of production data (masked) or on synthetic data scaled up; the shadow-run comparison depends on it.
- How long evidence is kept, which sets the Object Lock retention.
- Which objects are on critical data flows (CPS 230 critical operations), which forces them out of the standard tier.
