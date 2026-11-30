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

## Open
- Where Spark runs (Docker or a cloud sandbox)
- LLM provider on this machine (Anthropic API or Bedrock)
- Key for base: confirm on the first realistic sample
- Payout-balance rule: confirm on the first realistic sample
