# LUMEN capability catalogue (D90)

Status: the list of releases is built (D186, see "What is built" below); the rest is design. It changes where PRISM's lists of engines, source types and load patterns come from; it does not change what PRISM writes into a domain repository beyond a few additive job config fields.

## What is built (D186)

`prism/core/lumen_releases.py` finds the releases and what each one can do. Set the place in Settings > LUMEN releases:

| Place | What PRISM reads | Needs |
| --- | --- | --- |
| `owner/name` | The GitHub releases (tags `v<x.y.z>`), and `src/lumen/_release/lumen-release.json` at each tag | The GitHub token of Settings > Domain repositories, with read access to LUMEN's repository (Contents: read) |
| `s3://<bucket>/lumen` | `index.json` and `<version>/lumen-release.json` | The AWS profile set in PRISM, with `s3:GetObject` there; boto3 (the `aws` extra) |
| A folder | The same files as in S3 | A copy of them, for a machine that can reach neither |

The section "Fetching and caching" below was the design. As built, the setting is one line (`lumen.releases_from`), the list is
read again after six hours, and `warehouse/_prism/lumen/releases.json` holds the list with the parts of each file that PRISM
uses. The steps "Settings > LUMEN releases and the link's release list" and part of "Bundled catalogue" are done. The publish
gate covers the adapters, JDBC, models and staging-only columns that PRISM had typed release numbers for.

## The short answer

- **PRISM never calls LUMEN.** Each domain repository link pins a LUMEN release (`lumen_version`, D86), which goes into `prism.lock` and every job config. That stays.
- **Every LUMEN release publishes a capability manifest**, `lumen-release.json`, next to its wheel in S3 or CodeArtifact. It says what that release can do: its version and release notes, the PRISM spec schema versions it reads, and its runners (adapters), load patterns and source types. Every entry carries a JSON Schema for its options.
- **PRISM reads the manifest of the pinned release** and uses it to fill the Engine, adapter, load pattern and source type choices; to render option form fields from the schemas, so a new LUMEN adapter or option appears in the spec editor with no PRISM code change; to list the available releases on the domain link; to block Publish when a spec uses something the pinned release lacks, naming the release that has it; and to show "new in X" upgrade hints.
- **New spec features bump the PRISM spec schema version**, and LUMEN declares in its manifest which versions it reads. A spec that uses no new feature keeps its old version, so it still runs on an older LUMEN.
- **Reading the manifest is reading a published file, not talking to LUMEN.** It is static release metadata, like a package index. No run data comes back (D83 holds), PRISM never imports LUMEN code, and nothing in the manifest is executed.

## Why

Today PRISM hard-codes what LUMEN can do: the `ADAPTERS` table and `DEFAULT_ROUTING` in `prism/core/job_bundle.py`, the `Connector` and history literals in `prism/core/spec.py`, and the source type list of D53. Every new adapter, option or load pattern in LUMEN then needs a PRISM release, and PRISM cannot tell whether the release a domain pins can run a given spec. The first time anyone finds out is when the job fails in AWS. With the catalogue:

| Problem now | With the catalogue |
| --- | --- |
| A new LUMEN adapter needs a PRISM code change to show up | It appears in the editor from the manifest; only the routing rules (config) decide when it is used |
| PRISM may generate a job the pinned release cannot run | Publish checks the spec against the pinned release's manifest and refuses, naming the release that has it |
| The domain link's LUMEN release is a free-text field | A list of real releases, with their notes and status |
| Domains do not know what an upgrade brings | "New in 0.4.0" hints on the domain link and on objects that would use it |
| LUMEN cannot tell whether it reads a spec PRISM wrote | The job config carries the spec schema version; LUMEN refuses one it does not declare |

## The manifest: `lumen-release/v1`

Owned by LUMEN, written by LUMEN's release pipeline, one per release, immutable once published. PRISM reads it; the domain's pull request checks and IRIS read it too.

```json
{
  "contract": "lumen-release/v1",
  "version": "0.3.0",
  "released_at": "2027-01-20T10:00:00Z",
  "status": "current",
  "release_notes": {
    "summary": "Lambda runner for small CDC batches; Kafka options; txn load pattern",
    "url": "https://<git host>/<org>/lumen/releases/tag/v0.3.0",
    "changes": [
      {"kind": "added", "capability": "runner:lambda_pyiceberg", "text": "Small CDC and file batches on Lambda"},
      {"kind": "added", "capability": "load_pattern:txn", "text": "Transaction tables: insert once, never update"},
      {"kind": "changed", "capability": "source_type:kafka", "text": "New option max_offsets_per_trigger"},
      {"kind": "deprecated", "capability": "runner:glue_spark.options.glue_version=4.0", "text": "Glue 4.0 support ends in 0.5.0"}
    ],
    "breaking": false
  },
  "contracts": {
    "prism-spec": {"1": "1.2"},
    "prism-job": ["1"],
    "iris-evidence": ["1"]
  },
  "artefacts": {
    "python_package": {"name": "lumen", "version": "0.3.0", "sha256": "..."},
    "glue_wheel": {"key": "lumen/0.3.0/glue/lumen-0.3.0-py3-none-any.whl", "sha256": "..."},
    "glue_entry": {"key": "lumen/0.3.0/glue/lumen_glue_entry.py", "sha256": "..."},
    "lambda_image": {"repository": "lumen-lambda", "tag": "0.3.0", "digest": "sha256:..."}
  },
  "runners": [
    {
      "name": "lambda_pyiceberg",
      "label": "AWS Lambda (PyIceberg)",
      "since": "0.3.0",
      "status": "ga",
      "entry_point": "lumen.entry.lambda_handler.handler",
      "source_types": ["file_csv", "cdc", "salesforce/bulk_api"],
      "load_patterns": ["append", "full", "scd1", "scd2", "cdc", "txn"],
      "limits": {"timeout_minutes": 30, "memory_mb": 10240, "ephemeral_storage_mb": 10240, "max_target_rows": 5000000},
      "iac": {"cloudformation": "builtin"},
      "options_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "memory_mb": {"type": "integer", "title": "Memory (MB)", "minimum": 512, "maximum": 10240, "default": 3008},
          "timeout_seconds": {"type": "integer", "title": "Timeout (seconds)", "minimum": 60, "maximum": 1800, "default": 900},
          "reserved_concurrency": {"type": "integer", "title": "Reserved concurrency", "minimum": 0,
                                   "x-prism": {"advanced": true}}
        }
      }
    }
  ],
  "source_types": [
    {
      "name": "kafka",
      "label": "Kafka",
      "since": "0.2.0",
      "status": "preview",
      "options_schema": {
        "type": "object",
        "additionalProperties": false,
        "properties": {
          "max_offsets_per_trigger": {"type": "integer", "title": "Max offsets per micro-batch", "minimum": 1,
                                      "x-prism": {"since": "0.3.0"}},
          "sasl_secret": {"type": "string", "title": "SASL credentials",
                          "x-prism": {"widget": "secret_ref", "help": "Name of the secret, never the value"}}
        }
      }
    }
  ],
  "load_patterns": [
    {"name": "txn", "label": "Transactions (insert once)", "since": "0.3.0", "status": "ga",
     "layers": ["datalake"], "options_schema": {"type": "object", "additionalProperties": false, "properties": {}}}
  ],
  "checks": {"module": "lumen.check", "since": "0.1.0"}
}
```

Rules for the manifest:

| Field | Rule |
| --- | --- |
| `contract` | `lumen-release/v1`. Minor changes are additive and PRISM ignores fields it does not know; a new major runs alongside the old one for a stated period, as for every contract (`docs/aws-integration.md`, The contracts) |
| `status` | `current`, `supported`, `deprecated` or `yanked`. PRISM never offers a yanked release and warns on a link that pins one |
| `contracts.prism-spec` | Per major, the highest minor LUMEN reads (`{"1": "1.2"}` reads 1.0 to 1.2). A spec needs a major listed here and a minor no higher than its value |
| `runners`, `source_types`, `load_patterns` | Every entry has `name`, `label`, `since` (the release that added it), `status` (`preview`, `ga`, `deprecated`) and `options_schema`. A runner also lists the source types and load patterns it supports and its hard limits |
| Source type variants | Written `type/variant`: `cdc/qlik`, `cdc/aws_dms`, `salesforce/bulk_api`, `salesforce/appflow`, `salesforce/pubsub_api`, matching the spec's `cdc_tool` and `api` fields (D53) |
| `options_schema` | JSON Schema (draft 2020-12), always an object at the top. `x-prism` carries UI hints only (below); an option added in a later release carries `x-prism.since` |
| `iac` | How the runner's job is deployed: `builtin` (PRISM renders its own template for this runner, as today for `glue_spark` and `lambda_pyiceberg`), or the key of a template LUMEN publishes with the release (phase 6) |
| `release_notes.changes[].capability` | The capability id it touches, so PRISM can turn changes into hints and IRIS can class an upgrade |
| Secrets | Never a value in a manifest, a schema default or an option. An option that needs a credential is a `secret_ref` (the name of a secret or a connection), as JDBC connections are today |

A **capability id** names one thing a spec can need: `runner:<name>`, `source_type:<name>` or `source_type:<name>/<variant>`, `load_pattern:<name>`, `option:<entry id>.<option>` and `spec_schema:<major>.<minor>`.

### Where it is published

LUMEN's release pipeline writes the manifest next to the artefacts it already publishes (D83, `docs/domain-repo-publish.md`):

| Store | Manifest | Index of releases |
| --- | --- | --- |
| S3 (the LUMEN artefact bucket) | `s3://<LumenArtifactBucket>/lumen/<version>/lumen-release.json` | `s3://<LumenArtifactBucket>/lumen/index.json`: every release's version, status, `released_at` and manifest SHA-256 |
| CodeArtifact | Asset `lumen-release.json` of a generic package `lumen-release` with the same version as the Python package (CodeArtifact's generic format holds arbitrary files; read with `GetPackageVersionAsset`) | The package's versions (`ListPackageVersions`) and each version's status |
| Inside the wheel | `lumen/_release/lumen-release.json` | |

The copy inside the wheel lets `lumen.check` and the runtime know their own capabilities and compare digests with what PRISM recorded. Both stores are readable by any principal in the organisation and writable only by LUMEN's release pipeline (D83).

## What PRISM does with it

### 1. Choices in the editor and the dialogs

The pinned release is the release of the domain repository link that the object publishes through (D84, D86). With no link, it is the catalogue's default release (config, below).

| Place | Comes from the manifest |
| --- | --- |
| Onboarding, step 1 (source type, D53) and Add source system (D77) | `source_types`, with their variants; `preview` entries are labelled; types PRISM has an onboarding path for keep it (profile, JDBC table list) |
| Spec editor, Source section | The source type's options, as a form |
| Spec editor, Datalake and Base sections | `load_patterns` available for that layer |
| Spec editor, Runtime panel (new) | Engine: "Auto (routing)" or one of `runners` that supports the spec's source type and load pattern; the runner's options as a form |
| Publish to domain repo dialog | The adapter list, filtered the same way, and the runner's options |
| Run now (local) | PRISM's own local engines, described in a bundled manifest of the same format (`prism-local`), so the Engine menu reads one structure |

Entries the pinned release does not have are hidden by default; "Show newer" lists them greyed out with "needs LUMEN 0.4.0".

**The spec still never names an engine** (CLAUDE.md, D79). Source type options and load pattern options describe the data and live in the spec. The Runtime panel's engine pin and runner options describe how one deployment runs and live in the object's runtime settings, which are saved with the draft and approved with it but written to the job config, not the spec file. Changing only runtime settings publishes a new job config without a new spec version.

### 2. Option forms from JSON Schema

Core turns each `options_schema` into a list of form fields and the UI renders that list; the UI never reads the schema itself (validation stays in core, as for the spec).

| Schema | Form field |
| --- | --- |
| `string`, with `enum` | Select |
| `string`, with `pattern`, `format` or `maxLength` | Text, checked as typed |
| `integer`, `number`, with `minimum`, `maximum` | Number |
| `boolean` | Switch |
| `array` of strings or numbers | Tag input |
| `object` (one level) | A sub-group |
| `title`, `description`, `default` | Label, help text, placeholder |
| `x-prism.widget`: `secret_ref`, `textarea`, `duration`, `cron` | That widget; `secret_ref` offers the secret and connection names configured for the environment, never values |
| `x-prism.group`, `order`, `advanced` | Grouping, order, collapsed under Advanced |
| Anything else (`oneOf`, `$ref`, conditionals) | A JSON field, validated against the schema in core |

Only values the person sets are saved; defaults stay in the manifest, so the job runs with the defaults of the pinned release, and a default that changes is part of a reviewed upgrade. Core validates the saved values with the schema on every save and at Publish, and the errors come back with field paths like any other spec error. Text from the manifest is shown as plain text, never as HTML.

**Spec model.** `source` and the datalake and base layers gain an optional `options` map, validated against the pinned release's schema. A source type PRISM has no typed model for is kept as a generic source (`connector` plus `options`); it has no profiler, so its columns come from a sample file when the format allows, the AI draft or the column grid. A load pattern PRISM's local engine does not implement can be chosen, but local Run now says it runs on LUMEN only. Both changes are spec schema 1.1.

Dependency: `jsonschema` (4.26.0 is installed in the environment today only as another package's dependency) as a direct dependency of core, to approve when this is built. Pydantic validates models PRISM defines, not schemas that arrive at run time.

### 3. Releases on the domain link

The `lumen_version` field on a repository link (New domain, Edit domain) becomes a list of releases from the index: version, status, date and the release note summary, newest first, yanked releases left out. Picking a lower release, or a higher one, checks every published spec on that link against the new manifest first; a spec that would lose a capability blocks the change and is listed. Changing the pin of a linked repository is the "Upgrade LUMEN" pull request of D83 (`prism.lock` and every job config of the domain together), never part of an object's pull request, so IRIS can class it on its own. (As built in D96, a default change rides with the next publish, which moves every job that follows the default; jobs can also be pinned to their own release. The picker for those pins uses the same list and gate.)

### 4. The Publish gate

At Publish to domain repo, before the preview, core computes what the spec and its runtime settings need, as capability ids, and compares them with the pinned release's manifest:

1. The spec schema version the spec needs (below) is one the release reads.
2. The source type and variant, the load patterns of each layer, and every option set are in the release.
3. The adapter chosen by routing or by the person is in the release and supports that source type and those load patterns.
4. Option values validate against the release's schemas, and runner options stay within its `limits`.

Anything missing blocks Publish with what is missing, the release that first has it, and the action that fixes it: "This spec uses load pattern `txn`, which LUMEN 0.2.0 (pinned on link `default`) does not have. It is in 0.3.0 and later. Upgrade the link to 0.3.0 first." A `deprecated` capability is a warning naming the release that removes it. The editor runs the same check on save as a warning, so nobody finds out at the last step.

The job config records what was checked (additive fields of `prism-job/v1`):

```json
"spec": {"version": 3, "schema": "1.1", "path": "...", "digest": "sha256:..."},
"lumen": {"version": "0.3.0", "adapter": "lambda_pyiceberg", "entry_point": "...",
          "manifest_digest": "sha256:...", "catalogue": "s3"},
"requires": ["spec_schema:1.1", "source_type:cdc/qlik", "load_pattern:scd2", "runner:lambda_pyiceberg"],
"runner_options": {"memory_mb": 4096}
```

`catalogue` says where the manifest came from (`s3`, `codeartifact`, `https`, `cache` or `bundled`), and the pull request body says so too when it was not the live store.

### 5. Upgrade hints

From the `release_notes.changes` of every release newer than the pin:

- **Domain link**: "LUMEN 0.4.0 is available: 2 additions for source types this domain uses", with the notes and an Upgrade action.
- **Object page and editor**: a hint only when a change touches that object's source type, load pattern or adapter, for example "New in 0.4.0: `max_offsets_per_trigger` for Kafka".
- Hints for deprecations in the pinned release show on every affected object.

A hint can be dismissed per release. Nothing upgrades by itself.

## Spec schema versions

PRISM's spec model gets a version, `prism-spec` `<major>.<minor>`; what exists today is 1.0.

- **Adding a spec feature** (an optional field, a new allowed value) bumps the minor. Core keeps a feature table: each feature added after 1.0, the version that added it, and how to tell whether a spec uses it.
- **The version a spec needs** is the highest version among the features it uses, not PRISM's latest. A spec that uses nothing new stays 1.0 and still publishes to a domain pinned to an older LUMEN.
- **A breaking change** (a field removed or its meaning changed) is a new major. PRISM writes both majors for a stated period; the domain link's release decides which one LUMEN gets.
- **Published per version**: the JSON Schema of each version goes under `contracts/prism-spec/<major>/<minor>.json` with golden examples, so LUMEN's CI tests against every version it declares (the contract rule in `docs/aws-integration.md`).
- **LUMEN declares support** in `contracts.prism-spec` of its manifest, and refuses at run time a job config whose `spec.schema` it does not read, before touching any data.
- **The editor** shows a field whose version the pinned release cannot read as disabled, with the release that can, or "no LUMEN release reads this yet".

`spec_version` (the object's own version number, D27) and the landing column `schema_version` (CLAUDE.md) are different things and keep their names; the spec schema version is `spec.schema` in the job config and in the spec's JSON Schema `$id`.

## Fetching and caching

`config.yaml` (only the shape is committed, in `config.example.yaml`; locations come from env vars, never from the repo):

```yaml
lumen:
  catalogue:
    source: s3                 # s3 | codeartifact | https | local
    location: ${LUMEN_CATALOGUE_URI}   # s3://<bucket>/lumen, a CodeArtifact domain/repository, an https base URL, or a folder
    aws_profile: ${PRISM_AWS_PROFILE}  # an AWS profile picked as for Bedrock in Settings (D40); none for https and local
    index_ttl_minutes: 60
    default_release: 0.1.0     # for objects with no repository link
    fallback: bundled          # bundled | none
```

| Step | What happens |
| --- | --- |
| Index | Read from the store on first use and every `index_ttl_minutes`, or on Refresh in Settings > LUMEN releases |
| Manifest | Read once per release, its SHA-256 checked against the index, then cached in `warehouse/_prism/lumen/<version>/lumen-release.json`. A release's manifest is immutable, so the cache never expires; a digest that changes is an error, not an update |
| Store not reachable | The cache answers. Settings > LUMEN releases and the domain link show "Catalogue offline since 10:42, using cached releases" |
| Nothing cached for the pinned release | With `fallback: bundled`, the bundled manifest answers and every screen that uses it says "bundled catalogue"; with `fallback: none`, Publish is blocked: "Can't check capabilities: LUMEN 0.5.0's manifest is not available" |
| Bundled manifest | `prism/core/lumen_catalogue/bundled/` holds a manifest describing what PRISM generates today (`glue_spark`, `lambda_pyiceberg`, `emr_serverless_spark`, `appflow`; the D53 source types; the load patterns of D63) and the `prism-local` manifest for the local engines. It is what the demo and the tests use, and the source of truth until LUMEN publishes real manifests |

Reads need only `s3:GetObject` on the `lumen/` prefix, or `codeartifact:GetPackageVersionAsset`, `codeartifact:ListPackageVersions` and the bearer token call. The `https` source uses the standard library; S3 and CodeArtifact use boto3, which the `ai-bedrock` extra already installs; a separate `aws` extra is to approve when this is built. The demo default is `local` with the bundled manifest, so it needs no network and no AWS.

The bundled manifest can be stale. That is safe: the pull request check runs LUMEN's own `lumen.check` at the pinned release (below), which refuses what the release cannot do whatever PRISM believed.

## How it fits the existing design

**Routing rules (D79, D86).** They stay in PRISM's config and still pick the adapter. The catalogue filters them: a rule whose adapter is missing from the pinned release, or does not support the spec's source type and load pattern, is skipped, and the recorded reason says so (`rule 4 skipped: lambda_pyiceberg not in LUMEN 0.2.0; default glue_spark`). When no adapter fits, Publish is blocked. At start-up, a rule that names an adapter no known release has is a warning in the app log (D89).

**Size classes (D81).** The size class is still PRISM's estimate, later the control service's measurement (D83). The manifest's runner `limits` are hard ceilings that PRISM's class limits in config must sit within; config that sets `small` above the Lambda runner's ceiling is a warning. Runner options outside `limits` are refused at Publish.

**Adapters' `capabilities()` (D79).** The manifest is the published, static form of that call, so PRISM never needs to run an adapter to ask.

**`prism.lock` and job configs (D86).** Unchanged in purpose; the job config gains `spec.schema`, `lumen.manifest_digest`, `lumen.catalogue`, `requires` and `runner_options`, all additive to `prism-job/v1`.

**`lumen.check` and the pull request checks (D87).** `prism_check.py` gains `lumen_capabilities` (control `PRISM-BUNDLE-03`): the job config's `requires` must all be in the pinned release's manifest, read from the installed package (`lumen/_release/lumen-release.json`), and `lumen.manifest_digest` must match it, which catches a publish checked against a stale or bundled catalogue. `lumen.check` itself validates the spec at its declared `spec.schema` and options with the same schemas. Without LUMEN installable in CI, the check is `deferred`, as the data tests are today.

**IRIS (D82).** Each capability check at Publish is an `iris-evidence/v1` `check.result` in PRISM's outbox, with the manifest digest as the subject reference. A LUMEN upgrade pull request is classed from the manifest's `release_notes`: additive changes only (`added`, `fixed`) fit the standard tier, while `breaking: true` or a `removed` change moves it up. LUMEN's release pipeline publishes its conformance results against the same manifest digest, so IRIS can show that the release a domain moves to passed its own suite.

## What LUMEN must do

The manifest's shape, the publishing locations and the `lumen/_release/` copy are listed above; the LUMEN brief in the project files carries the same list for LUMEN's own project. In short: generate the manifest from LUMEN's code (each adapter's `capabilities()`, the load patterns, the source types and their option models exported as JSON Schema) so it cannot drift from what the release does; publish it with the index in the same pipeline step as the artefacts; never change a published one; refuse at run time a job config whose `spec.schema` or `requires` it does not have.

## Steps

1. **Bundled catalogue inside PRISM.** The `lumen-release/v1` Pydantic model, the bundled manifest equal to today's hard-coded lists, and `ADAPTERS`, the routing filter and the source type step reading from it. No behaviour change; tests compare the old and new lists.
2. **Settings > LUMEN releases and the link's release list.** Store, refresh, cache status and a capability matrix per release (runners against source types and load patterns).
3. **The Publish gate and the job config fields.** Capability ids, the feature table and spec schema 1.0, the block with the release that has it, `PRISM-BUNDLE-03` in the check script.
4. **Option forms.** `options` in the spec (spec schema 1.1), the generic source type, runtime settings, schema-to-field conversion in core and the form renderer (needs the `jsonschema` approval).
5. **Upgrade hints and the Upgrade LUMEN pull request** (the action of D83).
6. **LUMEN-published templates.** A runner with `iac` naming a template in the release is published with that template unchanged (with its digest), so a new runner is publishable end to end with no PRISM change. Until then, runners without a built-in template are refused at Publish as today.

## Open questions

- S3 or CodeArtifact as the organisation's catalogue store, or both (the index in S3, the package in CodeArtifact).
- Whether manifests are signed (for example with a KMS asymmetric key or Sigstore) on top of the digest in the index.
- How long PRISM writes an older spec major alongside a new one.
- Whether a `preview` capability may be used for `prod` deployments or only up to preprod (an IRIS policy question).
- Who keeps the bundled manifest current until LUMEN publishes real ones.
