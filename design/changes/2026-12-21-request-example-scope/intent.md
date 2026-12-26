# Intent: Verify judges a request's lines by its own checks, and says plainly what differs

## Problem
On a request that changes a published model, Verify failed lines the build said it had made, and kept failing
after each Fix with agent. The failure showed long raw JSON rows, so nobody could see what was wrong.

## Cause
Worked examples live on the model, and their `covers` name acceptance lines by id (A1, A2 ...). Every request
numbers its lines from A1, so examples an earlier request wrote for its A3, A4 and A8 were read as this request's
A3, A4 and A8, which say different things. Fix with agent then asked the build to match the old examples.

## Outcome wanted
- Another request's examples keep running as model tests, but decide none of this request's lines.
- A failing example shows only the columns that differ from the closest output row.
