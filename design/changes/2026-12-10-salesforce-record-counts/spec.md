# Spec: exact Salesforce record counts and complete Bulk reads

- Intent: `./intent.md`
- Decision: D123

## Acceptance lines
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | the demo org: cached count 12,840, 25 live records | import Account | the description says "25 records at import"; a pull loads 25 |
| A2 | test | COUNT() fails | import | "about 12,840 records at import (Salesforce's cached count)" |
| A3 | test | a Bulk read that stops after one of three pages | Run now | fails with "read 10 of 25 records", no landing file, watermark unchanged |
| A4 | test (web) | the objects list | open it | the column reads "Records (approx.)" and its note says the figure is cached |
