# Spec: keep rotated Salesforce refresh tokens

- Intent: `./intent.md`
- Decision: D122

## Acceptance lines
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | an app with rotation on | two sign-ins in one session | the second uses the new refresh token; the old one is refused by the org; on_rotate gets old and new |
| A2 | test | a second session built from the connection before the rotation | it signs in | it follows the rotation and succeeds |
| A3 | test | eight runs start at once | each signs in | none fails; one token request serves all |
| A4 | test | two sessions saw the same token refused | both renew | the second uses the first one's new token |
| A5 | test | a saved refresh-token connection on the demo org with rotation | list objects, restart, list objects | both succeed; the store holds the new token, other fields unchanged |
| A6 | test | a newer sign-in saved meanwhile | a late rotation is saved | the newer sign-in stays |
