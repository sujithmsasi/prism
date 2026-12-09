# Plan: pull real Salesforce records on Run now

- Spec: `./spec.md`

1. Client: raw call with headers, REST query pages, Bulk query job and results paging.
2. Demo org: records, SOQL subset, REST paging, Bulk jobs, change helpers.
3. Spec `rest_api`, the IsDeleted rule, routing to `salesforce_rest`.
4. `salesforce_pull`: options, window, parts, load, watermark, keys snapshot; catalog dispatch.
5. UI: REST API choices and the import note.
6. Docs: D120, `docs/salesforce-ingestion.md`, plan, publish page, config example.
7. `make verify`, the running app on the demo org, test record.
