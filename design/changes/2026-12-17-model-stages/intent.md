# Intent: a big model runs as stages, with keep and Spark hints per step

- Date: 2026-12-17
- Owner: data engineer in a domain team
- Status: approved 2026-12-17 (stages for big single jobs, also in Import existing job)
- Ticket: none

## Problem
A multi-step model reaches Spark as one large query. Hand-written jobs split the same work into DataFrames, keep
the ones that are read again (cache, persist, checkpoint) and steer big joins (broadcast, repartition, coalesce).
A model cannot say any of that, and Import existing job drops it, so an imported job can run slower than the
script it replaced.

## Outcome
A step can keep its rows and carry Spark hints. The model runs as stages on PRISM's Spark engine and in LUMEN,
from one compiled format, and Import existing job carries the script's calls over to the steps.

## Result checked on one real case
The seeded `merchant_activity` with `txn_card` cached and broadcasting `pan`, `by_currency` persisted on disk and
the output coalesced: three stages in the compiled block, and the same rows on Spark as the local one-query build.

## Constraints
- D94, D115, D116, D118, D155; tests-and-verify; plain-language for the editor and tips; company-free.

## Not in this intent
- Salting (adaptive query execution handles skew); per-stage resources or retries; suggestions from run history.
