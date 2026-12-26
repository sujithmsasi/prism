# Plan: Salesforce onboarding from the org, paged list, named connections

- Spec: `./spec.md`

1. Import takes an object name and an extract choice (`full` drops the watermark, loads `full_file`); tests first.
2. New object on a Salesforce system: searchable org object list with Fetch objects, extract select, Create draft from the org; typed columns stay as a fallback.
3. Connection and objects: no describeGlobal on open, Browse or search reads it once per session, 50 per page.
4. Named connections: `SystemMethod.connections`, `SalesforceSource.connection`, every Salesforce call takes `connection`, job config secret per connection, add/remove endpoints and UI.
5. D124, docs, make verify, test record.
