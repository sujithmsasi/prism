# What LUMEN asks of PRISM

LUMEN writes this file. It lists the PRISM changes LUMEN needs, and what LUMEN already reads, so
the PRISM side can plan without asking. PRISM decides how and when to make each change and
records it in `docs/decisions.md` as usual. LUMEN never changes PRISM's code.

Last updated 17 Dec 2026, against `feature/prism-demo` at the merge of PR 109 (D155 and D156).

## LUMEN release order

Agreed on 17 Dec 2026, and already written into PRISM by D155.

| LUMEN release | Content | Status |
| --- | --- | --- |
| 0.2.3 | Named Salesforce connections (D124), per-job pins in `prism.lock` (D96, D129), Glue 6.1 on Graviton workers (D135) | Merged in LUMEN; waiting for its tag |
| 0.3.0 | Model runner: `prism-model/v1` on Glue, with write-audit-publish (D94, D115, D129, D155, D156) | Being built |
| 0.4.0 | JDBC on Glue (D99) | Planned |
| 0.5.0 | Salesforce Bulk API, REST API and AppFlow (D107, D110, D112, D120, D123) | Planned |
| 0.6.0 | Salesforce Pub/Sub API (D107, D121) | Planned |

PRISM compiles each model to Spark SQL and ships it in the job config; LUMEN runs it. That keeps
one compiler, and LUMEN takes no SQL translation dependency.

## Open asks

### 1. Naming settings in `prism-model/v1` (needed for LUMEN 0.3.0)

The model job config's `settings` holds only `audit_columns`. To read an object input as
`current`, LUMEN needs the datalake's SCD2 columns and flags (the current-row indicator and its
`Y` value) and the landing column names (batch id and load time). LUMEN's rule is that these come
from the job config and are never hard-coded.

Please add `settings.landing_columns` and `settings.scd2` to `prism-model/v1`, in the same shape
`prism-job/v1` already writes them (`model_job_config` in `prism/core/job_bundle.py`).

Until this lands, LUMEN 0.3.0 refuses a model job config that has an object input and no naming
settings, and the message names the missing fields.

How LUMEN reads an object input as `current`: the rows marked current in the datalake table,
with every column except the landing and SCD2 columns, then the batch id and load time. LUMEN's
datalake keeps one current row per key, so this gives the same rows and columns as PRISM's
`_current_state`. An object table with no current-row indicator (append only) is refused for a
`current` read; use `read: history`.

### 2. Spark 3.5 safe SQL, or the lowest Spark version, in the compiled block

PRISM compiles for Spark 4.1. `merchant_activity` turns its `string_agg` measure into
`LISTAGG(DISTINCT ...) WITHIN GROUP (ORDER BY ...)`, which Spark 3.5 (Glue 5.1) cannot parse, so
that model fails on Glue 5.1. LUMEN 0.3.0 fails such a stage with a message naming the stage and
the Spark version. Either compile SQL both Spark versions read (for example
`array_join(array_sort(collect_set(CAST(x AS STRING))), ',')`), or add the lowest Spark version
the SQL needs to the compiled block (for example `spark_min: "4.0"`) so LUMEN can refuse before it
reads any table. Models on Graviton workers run on Glue 6, so they are not affected.

### 3. A spec digest for each input (wanted, not blocking)

Each input names its object's `spec_path` but not its digest. LUMEN 0.3.0 does not need to open
the object spec (see above). If a later release does, for the key or the business columns, it will
check the digest first, as it does for an object job. Adding `spec_digest` to each input now
(optional field, `sha256:<hex>` of the spec file's bytes) would make that possible without a
contract change. LUMEN already accepts the field.

### 4. `runtime.model_runner_since: 0.3.0` once LUMEN tags 0.3.0

Set it in `config.yaml` after the tag, so model publishes stop warning. Then name the release in
`docs/domain-repo-publish.md` and the D129 notes, which still say the model runner is awaited.

### 5. Glue versions from the manifest (when D90 is read)

`GLUE6_LUMEN_SINCE` in `prism/core/repo_link.py` is 0.2.0, which is right: 0.2.0 already ran on
Glue 6.0. LUMEN 0.2.3 is the first release tested on Glue 6.1 (Python 3.14, Graviton). From 0.2.3
on, the release manifest's `glue_runtimes` lists the Glue versions each release supports, which can
replace the constant (D135 "Revisit if").

## Done by PRISM

| Ask | Where |
| --- | --- |
| `compiled` block in `prism-model/v1`: Spark SQL, parameter places, inputs with filters, active rules, steps, digest | D155, PR 108 |
| Stages with keep, storage, hints and release | D156, PR 109 |
| Spec contract named in the job config (`spec.contract: prism-model-spec/v1`) | D155 |
| `--param_<name>` default arguments on the Glue template | D155 |
| `ADAPTER_SINCE`: `lambda_glue_split` 0.2.1; `appflow`, `salesforce_bulk`, `salesforce_rest` 0.5.0 | D155 |
| `JDBC_SINCE` 0.4.0 | Already right |
| Salesforce docs and notes on the new release order | D155 |
| D123 record-count rule (a Bulk read short of `numberRecordsProcessed` loads nothing) | In LUMEN 0.5.0's scope |

## What LUMEN reads today

- **0.2.2 (released):** every job config PRISM publishes up to D120: the D113 split trigger, the
  Lambda result, and the Salesforce and AppFlow fields, which are read and then refused until 0.5.0
  with a clear message.
- **0.2.3 (merged, waiting for its tag):** `source.connection` on Salesforce specs (D124), `jobs`
  pins in `prism.lock` (D129), Glue 6.1 with `G.1X.GRAVITON` workers (D135). The full LUMEN suite
  passes on Python 3.14 with Spark 4.1.
- **0.3.0 (being built):** `prism-model/v1` with the D155 `compiled` block and D156 stages, checked
  against its digest. Parameters are written in as typed literals at the marked places, as PRISM's
  `model_steps.bind_spark` does.
- **Not affected:** D121, D122, D125 to D128, D130 to D134, D136 to D154 are PRISM UI, AI and
  requests work that LUMEN never reads.
