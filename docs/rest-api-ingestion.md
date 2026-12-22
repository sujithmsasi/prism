# REST API ingestion: one source type for any JSON API (D176, D177)

**Built in PRISM (D177):** steps 1 and 2, so the source type, the connection, onboarding, Try it and Run now on a laptop.
**Still design:** publishing (step 3), and everything that runs in AWS. The section "What is built" says how to try it.

It adds a source type, **REST API**, that reads any HTTP API returning JSON.
How to sign in, page and filter by date are settings on the spec, so a new API needs no new code. The first object is
a booking times API. Its documents may not be available, so the design also covers starting from one sample response.

The rule stays the same: **PRISM authors, tests and publishes; LUMEN runs; Control-M (through `lumen-launch`, D95)
starts the job; IRIS gates every deployment.**

## The short answer

1. **Lambda pulls, and Glue loads only when the batch is heavy.** A Lambda reads the API page by page and saves each
   page, unchanged, in landing. The load is the existing split (D97): staging on the Lambda, then the datalake on the
   Lambda for a small batch or on Glue for a heavy one.
2. **A long pull does not need Glue either.** A Lambda can run for 30 minutes. The pull stops cleanly at 25, saves its
   place, and the next call carries on from the same page. Most of the time goes in waiting for the API, so Spark
   workers would sit idle.
3. **Control-M starts it by default (D113)**, as one job for each object.
4. **Sign-in, paging and date filter are choices, not code.** Sign-in: API key, bearer token, basic, OAuth client
   credentials. Paging: page number, offset, cursor, next link in the body, `Link` header. Date filter: changed since,
   date range, or a full pull.
5. **No documents needed to start.** Paste a curl command or a sample response. PRISM works out what it can, tries it
   against the API, and lists what is still not known. Nothing is guessed silently.

## What is built (D177)

**Where to find it.** Add source data shows **REST API** as its own tile, beside Salesforce. A source system with this
method has a "REST API connection" tab.

**Try it without a real API.**

1. Add source data, pick REST API, and name a new source system, such as `bookings`.
2. Click "Use the demo API". It answers with synthetic booking times and needs no network.
3. Click "Use a demo command", read it, then click "Try it". Sign-in, paging, key and date filter show "Checked".
4. For deletes, pick "A field marks it", with the path `$.status` and the value `deleted`.
5. Draft it, approve it, publish it, and click Run now. Then pick "Change records in the demo API, then pull".

**What the build settled, beyond the design below:**

- **Fixed headers.** `request.headers` holds fixed headers that are not secret. A header whose name looks like a key or
  token is refused, because it belongs in the connection.
- **Checking a new date filter.** `window.date_column` names the date that a `date_range` filter works on. Try it reads
  it to see if the filter did its job.
- **Deletes.** `full_compare` closes missing keys only on a run that reads everything.
- **New fields.** A new field shows on the object page once and never stops a load. After you add it as a column, older
  records stay blank until you run "Pull everything again".
- **Short pulls.** If the API says it has more records than came back, PRISM tries once more. If it is still short,
  nothing is loaded.
- **Date range again.** Run now can read one range of dates again. This does not move the saved place.
- **Totals.** A field named `count` often counts one page only. PRISM takes it as the total only when it is larger than
  the page, and asks for page 2 before it trusts it.
- **Missed runs.** A `date_range` pull starts from the last run when some days had none.
- **Lists.** The AI never sees the text inside a list. A list column takes the strictest label found inside it.
- **Checks stay with the sample.** Try it results are kept beside the sample with a fingerprint of the settings and the
  connection. A change to either needs a new check, or a tick from a person before Approve.
- **Run groups** do not take REST API objects yet, and there is one connection for each source system.

The code is in `prism/connectors/rest_api/`, `prism/core/rest_pull.py`, `rest_curl.py` and `rest_source.py`.

## Where the pull runs in AWS

Checked against AWS documentation on 2026-12-21.

| Option | Good for | Limits | Verdict |
| --- | --- | --- | --- |
| **Lambda pull, then the split load** (D97) | Almost every API. Cheap, starts fast, same image as the other LUMEN Lambdas | 30 minutes for one call, 10,240 MB memory | **Default** (`rest_pull` adapter) |
| Lambda pull over several calls | Big first loads and catch-ups | The API must let us continue from a saved page or cursor | **Same adapter**, no extra setting |
| Glue Spark job for the pull too | One request, or one cursor that cannot be continued, needs more than 25 minutes | At least 2 workers, mostly waiting | Runtime choice `pull_engine: glue`, built only when an API needs it |
| Glue Python shell | Plain Python scripts of any length | Only Python 3.9. PRISM needs 3.11 or later and LUMEN's Glue versions run 3.11 or later, so it would need its own LUMEN build | Not used |
| Glue REST connector (`RegisterConnectionType`) | A simple API read straight into a Spark job. Handles basic, OAuth, cursor and offset paging | Always a Spark job. Set up through the AWS API only. No POST body filter, no choice of fields, no custom certificate on private APIs. We would still keep the window and the raw pages ourselves, and PRISM's local run could not use it | Not used now; the first thing to look at again |
| Amazon AppFlow | A SaaS product on its connector list | Does not fit an internal API without writing a custom connector | Check first for a SaaS API (D112 has the pattern) |
| Step Functions HTTP Task | One small call inside a workflow | 60 seconds for each request | Not used |

**A rough size check.** At one call a second and 500 records a page, one 25-minute pull reads about 750,000 records
(1,500 calls). A daily change pull is normally far smaller. A bigger first load takes several calls of the Lambda.

**Network.** Two cases, set by the optional stack parameters `SubnetIds` and `SecurityGroupIds` (named in D107):

- *Public API*: leave both empty. If the API allows only known IP addresses, run in private subnets behind a NAT
  gateway with a fixed address.
- *Internal API*: set both, so the Lambda sits in the VPC that can reach the API. That VPC also needs a way to S3,
  Secrets Manager and CloudWatch Logs (endpoints or NAT). A private certificate authority goes in the connection as
  `ca_bundle`; certificate checks are never turned off.

## What the spec holds

The spec says **which data and how the API works**. The job config says **how it runs** (D90). The source system is the
business system (D57), here `reservations`; `rest_api` is one more ingestion method on it (D104).

```yaml
# specs/<domain>/reservations/booking_time.yaml   (synthetic example: every path and name is a placeholder)
source:
  system: reservations
  connector: rest_api
  request:
    method: GET                       # GET | POST (POST only for a search that changes nothing)
    path: /v1/booking-times           # joined to the connection's base_url
    params: {include: slots}          # fixed values; never a secret
  response:
    records_path: "$.data"            # where the list of records is
    total_path: "$.meta.total"        # optional: how many records the API says there are
  paging:
    style: cursor                     # none | page_number | offset | cursor | next_link | link_header
    param: after
    next_path: "$.meta.next_cursor"
    size_param: limit
    size: 500
  extract: incremental                # full | incremental
  window:
    kind: changed_since               # changed_since | date_range
    from_param: updated_from
    to_param: updated_to              # optional: leave out when the API has no upper limit
    format: iso_utc                   # iso_utc | date | epoch_seconds | epoch_millis | a strftime pattern
  watermark_column: updated_at
  initial_from: 2026-01-01
  deletes: flag                       # none | flag | full_compare
  deleted_when: {path: "$.status", equals: deleted}
  time_zone: UTC                      # for times the API sends without a zone
columns:
  - {name: booking_id,   source: "$.id",            type: string, required: true}
  - {name: booking_time, source: "$.booking_time",  type: timestamp}
  - {name: site_code,    source: "$.site.code",     type: string}
  - {name: status,       source: "$.status",        type: string}
  - {name: updated_at,   source: "$.updated_at",    type: timestamp}
key: [booking_id]
child_tables:                         # a list with its own table; left out, a list is a column with its JSON text
  - name: slot
    path: "$.slots"
    key: [item_number]
    columns:
      - {name: item_number, source: "@index",    type: int, required: true}
      - {name: minutes,     source: "$.minutes", type: int}
```

Paths use a small part of JSONPath only: `$.a.b`, and `$['a name']` for names with spaces. PRISM reads them itself, so
there is no new dependency.

### Sign-in

The spec never holds a secret or a host. The method names a secret (`connection_ref`, such as
`PRISM_RESERVATIONS_URL`), as for databases and Salesforce. Named connections (D124), for an API that has a second
account, come later. The secret is one JSON document:

```json
{"base_url": "https://api.example.com",
 "auth": {"flow": "oauth_client_credentials", "token_url": "https://login.example.com/token",
          "client_id": "<id>", "client_secret": "<secret>", "scope": "<optional>", "audience": "<optional>",
          "client_auth": "basic_header"}}
```

| `auth.flow` | Fields | Notes |
| --- | --- | --- |
| `none` | | An open API |
| `api_key` | `name`, `value`, `in`: `header` or `query` | Header is better: a query value can end up in other systems' logs |
| `bearer_token` | `token` | A fixed token someone issued. PRISM says when a 401 means it has expired |
| `basic` | `username`, `password` | |
| `oauth_client_credentials` | As above. `client_auth`: `basic_header` or `body` | The token stays in memory, is renewed a minute before it ends, and once after a 401 |

Later, only when an API needs one: client certificates (mTLS), AWS signed requests (SigV4) for a private API Gateway,
and a sign-in tied to a person. A pasted browser cookie is refused, because it belongs to a person and expires.

- **Locally** the secret sits encrypted in PRISM's store (`secret_store`, D111).
- **In AWS** it is the Secrets Manager secret of the same name, put there by the deployment, never by PRISM (D111). The
  job config carries only the name.
- **Safe calls.** `https` only (plain `http` only for `localhost`). Redirects and next-page links are followed only on
  the same host, so a sign-in header never reaches another server. Logs show the method, path, status and time, never
  headers, secrets or bodies.

### Paging

| `style` | How the next page is asked for | Stops when |
| --- | --- | --- |
| `none` | One call | After the call |
| `page_number` | `param` = 1, 2, 3 (`first_page: 0` when the API counts from 0) | An empty page, or `more_path` says no |
| `offset` | `param` = 0, 500, 1000 | The same |
| `cursor` | `param` = the value at `next_path` in the last page (or in `next_header`) | The value is missing or blank |
| `next_link` | The full link at `next_path` | The link is missing |
| `link_header` | The `Link` header's `rel="next"` | There is no `rel="next"` |

A page shorter than `size` does **not** end the pull, because some APIs filter a page after cutting it. The pull fails,
and loads nothing, when:

- a page or a cursor comes back twice (a paging setting is wrong);
- the pull passes `max_pages` (default 10,000);
- it reads fewer records than the total the API gave on the first page (D123's rule). A record can change while we
  page, so the window is pulled once more before it fails.

**The same record can come twice in one pull**, when it changes or moves to another page meanwhile. The load keeps the
one with the latest `watermark_column` (else the last one read) and counts the others, so `key_unique` does not fail for
this reason.

**Page number and offset can miss rows.** If a record changes while we page, later records shift up by one and one can
be skipped. No error shows. So for these two styles the draft also turns on `recheck: {every: weekly, days: 30}`, a
spec setting that reads the last 30 days again once a week. A cursor is safer; use it when the API has both.

### Date filter: which rows each run asks for

| Setting | Use it when | How it works |
| --- | --- | --- |
| `changed_since` | The API can filter on the time a record **last changed** | From the last loaded window's end minus 10 minutes, up to 2 minutes before now: the window rules of D107 and D120 |
| `date_range` | The API can filter only on a **business date**, such as the booking date | Every run reads the same moving range again: `days_back` (default 7) to `days_ahead` (default 0). Rows that did not change add nothing |
| `extract: full` | The API has no date filter, or the data is small | Every run reads everything |

**This is the most important question for the booking times API.** A filter on the booking date does not show a booking
that was changed today for a date three months ahead. With `date_range` such a change is seen only if the range covers
that date, so `days_ahead` must cover how far ahead people can book. With `changed_since` it is seen on the next run.

If the API has no upper limit (`to_param` left out), the window still ends 2 minutes before the pull started. Newer
records that come along are loaded, and read again next time. The watermark moves only when the load succeeds, one
window runs at a time, and a failed window is retried with the same start and end. `watermark_column` is left out of the
record hash, so a record touched without a real change adds no new version.

**First load.** From `initial_from`, in slices of `initial_slice_days` (default 30), one after another (D107).

### Deleted records

| `deletes` | How | Use it when |
| --- | --- | --- |
| `flag` | `deleted_when` names the field and value that mark a deleted record; the row closes in the datalake (D58) | The API keeps deleted records and marks them |
| `full_compare` | A scheduled full pull; keys that are gone are closed. Refused when it would close more than 5% of the current rows (D107), when the page count does not add up, or when the API returns nothing | Deleted records just disappear, and a full pull is possible |
| `none` | Deletes are not tracked. The object page says so | Records are never deleted, or it does not matter |

A record missing from a `date_range` pull is **not** treated as deleted. It may only have moved to a date outside the
range. A `cancelled` status is normally a real state to keep, not a delete; onboarding asks which one it is.

### Turning JSON into rows

- One record becomes one row. Fields inside objects are read by path (`$.site.code`).
- **A list inside a record** becomes its own table, one column with its JSON text, or nothing (D179). See below.
- Numbers are read as text and then typed, so an amount never loses digits.
- JSON often leaves out empty fields. A missing optional field is a blank, not a schema change. A missing **required**
  field stops the load.
- A **new field** in the response is reported on the object page with a count. It does not stop the load, because the
  raw page keeps it. Adding it as a column is the usual reviewed change.
- A time without a zone uses the spec's `time_zone`. Today such a time is read as UTC, which would be wrong for a
  booking time given in local time.

### Lists with their own table

The rules are the ones for JSON files (`docs/json-files.md`, "Tables only where they are needed"). What differs for an API:

- PRISM suggests a table for each list of objects as soon as it has a first answer. Changing a choice does not call the
  API again.
- The answer for a record must hold its whole list. If an API sends only the changed items of a list, the other items
  look gone and are closed. Keep such a list as text, or read it from its own endpoint as a separate object.
- A record that comes without the list has no items, so its rows are closed.
- Every table loads from the same pages, so a list costs no extra calls.
- A table added later fills as records come again. "Pull everything again" fills it at once.

## How a run works

One Lambda step, `run`, moves the object's window forward as far as it can in one call:

```
PENDING -> PULLING -> DOWNLOADED -> LOADING -> LOADED
              |  25 minutes used: save the place, answer "more"; the next call carries on
              '-> FAILED: the reason, the page and the API's status
```

1. **Open the window.** Write the control row first (`PENDING`), with a conditional write so two starts cannot both win.
   A window that is half done is continued instead.
2. **Pull.** Save each response, unchanged and compressed, then save the next page or cursor on the control row:
   `landing/<domain>/<system>/<object>/window=<start>_<end>/attempt=<n>/page-<nnnnnn>.json.gz`. A crash repeats at most
   one page, which overwrites the same file.
3. **Close the pull.** Write `_manifest.json` with the pages, record counts and the request without secrets. Only then
   is the window `DOWNLOADED`.
4. **Load.** D97's split, unchanged. When there is too little time left in this call, it answers "more" and the next call
   does the load. A Glue hand-off is waited for by `lumen-launch` (D113).

If a saved cursor is refused later (some expire), the window starts again from page one as a new `attempt`. The load
reads only the attempt named in the manifest.

**Limits and retries**

| Answer from the API | What happens |
| --- | --- |
| 429, or 503 with `Retry-After` | Wait as long as it says (seconds or a date). A wait longer than the time left saves the place and answers "more" |
| 408, 500, 502, 503, 504, a dropped connection | Up to 5 tries, waiting 1, 2, 4, 8 seconds with a little randomness |
| 401 | New token once, then fail with "sign-in refused" |
| 400, 403, 404, 422 | Fail at once with the status and a short, masked part of the message |
| 200 with something that is not JSON, or no `records_path` | Fail: this is often a login page or an error page sent with status 200 |

`requests_per_minute` (default 60) and `max_parallel_requests` (default 1) sit on the system's method, because a limit
belongs to the API account and not to one object. Objects that share an account should share one run group, which pulls
its members one after another.

**The control row** is D107's window row, one for each object and window. It holds `next_page` and `pages` in place of
the Salesforce job fields.

## Control-M

One job for each object: `<PREFIX>_AWS_<domain>_<object>_RUN` runs `lumen-launch` with `target = lambda`, `step = run`.
"More" is exit code **42** (D107): Control-M runs the job again after a short wait until the window is loaded or the
timeout passes. A quiet API gives a green job that says "no new records".

- File arrival (D113) does not apply, because the API does not send files. An optional schedule in the stack
  (EventBridge Scheduler) is possible later and would need the same SNS alert.
- A pull can take most of 30 minutes. `lumen-launch` should start it without holding the connection open, and check the
  result file (D95 has this mode).
- `lumen-launch` is not built yet. Until it is, any scheduler that can invoke a Lambda again on "more" will do.

## Trying it locally

Run now works as it does for Salesforce (D120): the same window, landing files, load and watermark.

- **Stand-in API.** `mock://demo-api` answers with synthetic booking times from `data/synthetic/`. It covers all the
  sign-in and paging styles, a 429, an expired token, a repeated cursor, a changed record, a flagged delete and a new
  field. It needs no network, and tests use the same stand-in.
- **Run options.** Pull changes, Pull everything, Pull a date range again, and Change records in the demo API then pull.
- **A real API** works when the laptop can reach it. If it cannot, onboarding still works from a pasted sample, and the
  first real pull happens in the lowest AWS environment.
- **Shared code.** The HTTP client and the watermark store move out of the Salesforce connector into shared modules.
  Standard library only, so no new dependency. The existing Salesforce tests must pass unchanged.

## Onboarding when there are no documents

New object, then REST API, then one of three ways to start:

1. **Paste a curl command.** Someone who can already call the API has one. PRISM reads the text and never runs it. It
   takes the address, parameters and headers. Any key, token or password goes straight to the encrypted store and is
   replaced with `[secret]` before the text is saved or shown to the AI.
2. **Paste or upload a sample response.** Two pages, or two samples, are much better than one.
3. **Fill in the form.** For an API with documents. Reading an OpenAPI file is a later addition.

**PRISM's own rules come first, with no AI.** They find the list of records, every field path with its type and how
often it is filled, likely keys, likely change times, and signs of paging (`next`, `cursor`, `total`, a `Link` header).

**Then the AI drafts the spec** (D29): names, descriptions, key, labels and date filter. It gets the field list and
masked samples through the sensitive-data guard (D154). It must point to the sample or curl text behind each paging and
filter setting. A setting with no evidence comes back as a question, not as a value. Without an AI connection, the
rule-based draft is used.

**Then "Try it" checks the draft with small real calls:**

| Check | What it proves |
| --- | --- |
| Read one page | Address, sign-in and `records_path` are right |
| Read the next page | Paging works: the second page has different keys |
| Ask for a short date range | The filter works: fewer records come back, and their dates fall inside it |
| Compare keys over the pages read | The key is unique |

Each setting shows **Checked**, **From the sample** or **Not known yet**. An API that ignores an unknown parameter and
returns everything is common, and the third check is what finds it. Sign-in, paging, key and date filter must each be
checked, or ticked by the person, before Approve (D153's tick list). If PRISM cannot reach the API, the ticks say so.

"Not known yet" items can be copied as a short plain-English list to send to the API's owner.

## Sensitive data

Bookings can carry names, phone numbers and emails. Raw pages hold **every** field the API returns, including ones the
spec does not list. So the landing folder takes the strictest label found on the object, the profile flags
sensitive-looking paths that are not columns, and the draft asks the API for fewer fields when it has a setting for it.
How long raw pages are kept follows the landing archive rules (D93).

## Job config and publish

The adapter is `rest_pull`: D97's stack (the Lambda and the datalake Glue job, no file-arrival rule) plus the optional
network parameters. The job config gains a section only for these jobs, so other job configs keep their shape:

```json
"rest_api": {
  "connection": {"ref": "PRISM_RESERVATIONS_URL"},
  "requests_per_minute": 60, "max_parallel_requests": 1, "timeout_seconds": 60, "max_attempts": 5, "max_pages": 10000,
  "window": {"overlap_minutes": 10, "settle_minutes": 2, "max_window_hours": 24, "initial_slice_days": 30},
  "pull_engine": "lambda", "time_budget_minutes": 25
}
```

The Lambda timeout is 1,800 seconds for this adapter (other Lambda jobs keep 900). The job role needs
`secretsmanager:GetSecretValue` on that one secret. A `rest_api` object never falls back to another adapter, as for
`salesforce_rest` (D120).

## What LUMEN needs

1. A `rest_api` connector: the sign-in flows, paging styles, retries, rate limit and same-host rule above.
2. The `rest_pull` runner: the `run` step with the control row, resume, manifest and "more" answer, then D97's load. The
   window rules are the same as for `salesforce_rest`, so both should share one module.
3. A JSON page reader: paths to columns, numbers kept as text, missing and new fields, `time_zone`.
4. `lumen-launch`: exit code 42, `step`, and starting a long Lambda without holding the connection.
5. Capability ids for the release manifest (D90): `runner:rest_pull`, `source_type:rest_api`, and the `spec_schema` minor
   with these fields. The sign-in flows and paging styles are listed in the source type's option schema, so PRISM offers
   only what the pinned release can run.

**Release.** Proposed for 0.7.0, after Pub/Sub API (D155's order). It depends only on the split (0.2.1), so it can come
earlier, for example beside `salesforce_rest` in 0.5.0. LUMEN's owner decides. PRISM's Publish names the release until
the manifest exists.

## Steps

1. **Read an API locally** (built, D177): spec fields, connector, stand-in API, JSON reader, Run now. Demo: synthetic booking times,
   two runs, one changed booking with two versions.
2. **Onboard without documents** (built, D177): curl and sample paste, field profile, Try it checks, and an AI draft. An eval case
   (D166) is still to come.
3. **Publish**: the `rest_pull` template, job config, network parameters and pull request checks.
4. **LUMEN release**, then a first run in the lowest AWS environment against the real API.
5. **Later, when needed**: OpenAPI files, client certificates, SigV4, `pull_engine: glue`.

Slices 1 and 2 need nothing from AWS or LUMEN.

## Questions for the first API (booking times)

One real curl command, or one sample response with personal details removed, answers most of these.

| Question | Why it matters | Assumed until answered |
| --- | --- | --- |
| How do we sign in: API key, OAuth client id and secret, or basic? Is there a service account? | Sets the connection | OAuth client credentials |
| Can it filter by **last changed time**, or only by booking date? What are the parameter names? | Decides `changed_since` or `date_range` | `changed_since` on an `updated_at` field |
| How does it page, and what is the biggest page? | Sets `paging` | Cursor, 500 a page |
| About how many records a day, and in total? Is there a call limit? | Run time, first-load slices | Under 100,000 a day, 60 calls a minute |
| Is it reachable from AWS: public address, or internal network only? | Lambda network settings | Internal, through a VPC |
| Which field is the unique id, and how do deleted or cancelled bookings show? | Key and `deletes` | `id`; cancelled is a status, no deletes |
| Which time zone are the booking times in? | A wrong zone shifts every booking | The API sends a zone |

(Owner: domain owner, with the API's team.)

## Sources

Checked 2026-12-21:

- AWS Lambda, [Lambda quotas](https://docs.aws.amazon.com/lambda/latest/dg/gettingstarted-limits.html): 1,800 seconds,
  10,240 MB; and the [30-minute timeout announcement](https://aws.amazon.com/about-aws/whats-new/2026/11/aws-lambda-30-minute-ondemand-event-functions/).
- AWS Glue, [Python shell jobs](https://docs.aws.amazon.com/glue/latest/dg/add-job-python.html): Python 3.9, 0.0625 or 1 DPU.
- AWS Glue, [Connecting to a REST API](https://docs.aws.amazon.com/glue/latest/dg/connecting-to-data-rest-api.html), its
  [limitations](https://docs.aws.amazon.com/glue/latest/dg/rest-api-limitations.html) and
  [private APIs](https://docs.aws.amazon.com/glue/latest/dg/rest-api-vpc.html).
- AWS Step Functions, [HTTP Task](https://docs.aws.amazon.com/step-functions/latest/dg/call-https-apis.html): 60 seconds.
- AWS re:Post, [internet access for a Lambda in a VPC](https://repost.aws/knowledge-center/internet-access-lambda-function).
- HTTP standards: RFC 9110 (`Retry-After`), RFC 6585 (429), RFC 8288 (`Link` header).
