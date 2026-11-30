# Decisions

Newest last. Each entry: decision, why, and what would change it.

## D1. React and FastAPI for the UI
Why: Streamlit became hard to manage as the app grew. React keeps screens, state and components maintainable; FastAPI gives the UI a clean API that the MCP server can share through core.
Revisit if: the UI stays at one or two read-only screens.

## D2. One core, thin front ends
Why: the UI, Claude Code and the agent must never disagree. All logic lives in prism/core; FastAPI, the MCP server and the agent only call it.

## D3. Specs in Git, published to a database
Why: Git gives review and history; the database gives fast queries for the UI and agents. Git is the source of truth.

## D4. Spark Declarative Pipelines, with a MERGE fallback
Why: SDP is the declarative engine in Spark 4.1. If it cannot express the base upsert, base uses a plain PySpark MERGE and the spec stays the same.

## D5. SCD1 with duplicate skipping for Adyen settlement entries
Why: settlement entries do not change after a batch closes; re-delivered files must not create duplicates. SCD2 remains available per object.

## D6. Synthetic data only
Why: the prototype needs realistic shapes, not real payments. The generator follows Adyen's public report format.

## D7. Company-free code, moved as a snapshot
Why: the code will move to another organisation's repo. No company or personal references in the repo; the move copies the final code with `git archive`, not the history.

## D8. The UI edits specs through a form; YAML stays the stored format
Why: whoever onboards a source should not need to write YAML. A form with a column grid, key order and test toggles is faster and catches mistakes early. Git review, history and command-line tools still work on YAML, so YAML stays what is stored, and core generates it from the form.
Revisit if: people want to edit YAML directly in the UI often enough to justify a second editor kept in sync with the form.

## D9. Core writes YAML with a canonical writer; comments become descriptions
Why: generated YAML must be stable so diffs stay small and loading it back gives the same model. A canonical writer cannot keep free-form comments reliably, so what comments say moves into `description` fields on the spec, columns and tests.
Revisit if: a comment-preserving YAML library proves worth the extra dependency.

## D10. Pydantic in core is the only validator
Why: one set of rules for the UI, the agent and the MCP server. The form sends drafts to FastAPI and shows the returned errors by field path; TypeScript types are generated from the OpenAPI schema instead of copied into the UI.
Revisit if: round trips make the editor feel slow; then mirror only simple checks in the browser.

## D11. Spec lifecycle: draft in the database, approved in Git, published to the database
Why: drafts change on every keystroke and should not create commits. Approval is the point where a spec enters Git, which stays the source of truth for approved specs (D3). Publishing loads the approved YAML into the database. One open draft per object keeps edits from colliding.
Revisit if: several people edit the same object at once.

## D12. Two spec store modes: local Git for the demo, GitHub pull requests behind config
Why: the demo must not depend on the network or on someone merging a pull request mid-demo, so `local_git` commits to a local branch and the UI publishes it. `github_pr` keeps review in pull requests for shared use and never pushes to the default branch.
Revisit if: the target organisation reviews specs somewhere other than GitHub.

## D13. Domains and source systems are specs too
Why: if domains came from a seed script, the UI could not add one without a second source of truth. `specs/<domain>/_domain.yaml` goes through the same draft, approve and publish path as object specs.
Revisit if: domains and systems come from an existing catalogue in the target organisation.

## D14. A rule-based drafter in core comes before the agent
Why: the wizard and editor can be built and tested in week 3 without AI, the demo still works if the LLM is unavailable, and the agent starts from a sensible draft instead of a blank page.

## D15. The UI reaches the agent through a drafter interface in core; long steps are jobs
Why: FastAPI must stay thin and call only core (D2). Core defines the drafter interface; the rule-based drafter and the onboard agent are two implementations chosen by config. Profiling, AI drafting, runs and publishing can take seconds to minutes, so they run as jobs the UI polls.
Revisit if: jobs need to survive restarts or run on other machines; then use a real queue.

## D16. Edits to published specs are labelled compatible or breaking
Why: changing a key or narrowing a type affects data already in base. The editor labels the change, shows what it affects and asks for an extra confirmation when it is breaking. The prototype does not backfill.
Revisit if: breaking changes become common enough to need automatic rebuilds.

## D17. UI editor before the agent in the four-week plan
Why: onboarding sources and managing specs from the UI is the main ask. The editor and wizard move to week 3 and the agent to week 4, where it plugs into screens that already work. MCP tools are thin wrappers over core functions that exist by then. A cut order for late weeks is in docs/plan.md.
Revisit if: week 3 ends without the gate passing; then apply the cut order before moving on.

## Open
- Where Spark runs (Docker or a cloud sandbox)
- LLM provider on this machine (Anthropic API or Bedrock)
- Key for base: confirm on the first realistic sample
- Payout-balance rule: confirm on the first realistic sample
- Editor dependencies: React Hook Form, TanStack Table, openapi-typescript (approve before adding)
- Raw YAML editing in the UI: read-only preview for now
- Nullable columns in the key versus the `key_not_null` test: default is a null-safe key tested as a whole
- Approver identity with no logins: display name from an env var
- Sample upload size limit, and how long samples are kept
