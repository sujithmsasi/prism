# Intent: connect a Salesforce org by signing in, with no consumer secret

- Date: 2026-12-09
- Owner: data engineer in a domain team
- Status: approved 2026-12-09
- Ticket: none

## Problem
In some organisations developers get no consumer key or secret for Salesforce. AWS's own Salesforce connections
ask only for the instance URL, open the org's login window, and store the tokens they get back; PRISM's connection
form asks for client credentials, which these developers cannot fill in. The secret is also kept in plain text in
`.env`. Separately, on the object page the Key and base badges run outside their card.

## Outcome
A developer types the org URL, clicks Sign in with Salesforce, signs in in the window that opens, and the
connection works; the secret PRISM keeps is encrypted, and the badges stay inside their card.

## Result checked on one real case
New system `crm` (Salesforce): type `mock://demo-org`, Sign in with Salesforce, Allow in the window; the card shows
"Sign in with Salesforce (browser) as demo.user@example.com", "From PRISM's encrypted store", and the objects list.

## Constraints
- deploy-through-iris: PRISM opens pull requests and never deploys, so it never writes the secret to AWS
  (decided 2026-12-09); the deployment fills Secrets Manager per environment.
- company-free: no org names; `example.my.salesforce.com`, `mock://demo-org` only.
- New dependency `cryptography` as a core dependency, decided 2026-12-09.
- Windows laptops without admin rights: the key file lives in the user's own settings folder.

## Not in this intent
- As a platform owner, I can deploy one connections stack per domain repository that declares each Salesforce
  secret, so that jobs find it in every environment.
- As a release manager, I can sign in to each environment's org from IRIS, so that prod never uses a laptop's
  refresh token.

## Open questions
- OQ1 Who signs in for preprod and prod, IRIS or an administrator? -> platform owner
