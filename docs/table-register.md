# Latency settings and the table register

Decisions: D183, D206. Code: `prism/core/freshness.py`, `prism/core/register.py`, `web/src/pages/RegisterPage.tsx`,
`web/src/components/SpeedFields.tsx`.

Every table has a latency (how soon new data reaches it), an expected refresh, an allowed delay and an owner. The
register lists them in one place, so that people can see which tables are refreshed more often than needed and a
freshness dashboard knows what to expect of each table.

## On a spec

```yaml
owner: card data team
freshness_tier: intraday      # end_of_day | intraday | near_real_time
refresh:                      # optional; a blank value uses the standard of the latency
  every: 20 minutes
  allowed_delay: 10 minutes
```

- Objects and models have the same fields. An object always has a latency (end of day unless changed). A model may have
  none yet, and the register asks for one.
- A time is a whole number and a unit: minutes, hours, days, weeks or months.
- End of day means once a day or slower, so a weekly or monthly table is end of day with its own refresh. The other two
  refresh more than once a day.
- Child tables and the 1:1 base table follow their object, because one load fills them all.
- Blank fields stay out of the YAML. A spec that does not use them keeps its digest.

## The standard of each latency

`freshness:` in `config.yaml`:

| Latency | Refresh every | Allowed delay | Slowest without a flag |
|---|---|---|---|
| Near real time | 5 minutes | 5 minutes | 15 minutes |
| Intraday | 30 minutes | 15 minutes | 1 hour |
| End of day | 1 day | 4 hours | no limit |

Changing `intraday.every` to 15 minutes changes every intraday table that has no refresh of its own.

## The end of day check

The register also shows the last word of the end of day check for each datalake table (`docs/day-check.md`).

## What the register shows

One row for each published object, child table, 1:1 base table and published model. Staging tables are working space and
are left out. Draft-only models are named under the list.

- **Owner**: the spec's owner. A stand-in such as "domain owner" does not count. The domain's owner is used then.
- **Used by**: the models that read the table, and every master and mart it reaches through other models.
- **Latency to check**:
  - a fast object or base model that no published master or mart uses;
  - an object or base model faster than every master and mart that uses it (nothing is said while one of them has no latency);
  - a fast model that reads a table refreshed less often;
  - a refresh slower than the limit of its latency.
- **Owner or latency missing**.

A flag shows below its table, across the full width. Refresh every and Allowed delay show the standard, and a table
with its own time says **Own value**.

A flag is advice. It never stops a publish. A slow input is fine for data that rarely changes, such as a code list.

## Export

- `GET /api/domains/{domain}/register/export?format=csv|json`, also the two Export buttons
- `python -m prism register <domain> --format csv|json [--out <file>]`

The JSON has `contract: prism-register/v1`. Each table carries its refresh and allowed delay twice: as text
(`1 month`) and as an ISO 8601 duration (`P1M`), which a dashboard can add to the last load time.
The latency is in the field `speed`: the name is part of the contract, so it did not change with the screens (D206).

## What it does not do yet

- The settings do not start or time any run. A scheduler still does that.
- The register does not know the last load in AWS, so it cannot say that a table is late now.
- LUMEN's spec readers must accept the new fields before a spec that uses them runs in AWS.
- A table read by something outside PRISM looks unused here.
