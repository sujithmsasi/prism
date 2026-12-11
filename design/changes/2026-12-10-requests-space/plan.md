# Plan: requests, capture to spec

1. Failing pytest for work_items, change_requests and request_agent (rules path and monkeypatched LLM path).
2. Core: `work_items`, `request_templates/`, `request_agent`, `change_requests`; sidebar count; activity kinds.
3. API routes, thin.
4. Web: router, `requestsApi.ts`, `Markdown`, `RequestsPage`, `RequestPage`, `WorkItemsSettings`, side bar item,
   Models Describe box (request first, Quick draft kept), "Change with a request" on a model; Vitest.
5. D134, repo map, this folder.
6. make verify; walk A1-A8 and A11 in the running app with screenshots; test record.
7. Pull request into feature/prism-demo, left open for testing on the branch.
