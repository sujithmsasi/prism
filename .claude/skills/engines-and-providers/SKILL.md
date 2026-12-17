---
name: engines-and-providers
description: Use when touching engines, Spark, LLM calls or runtime settings. The spec never changes between engines, the engine is a runtime setting, and no code assumes one LLM provider.
---
# Engines and providers are settings, not spec content

Decisions: D19, D29, D40, D63, D64, D88, D103, D153. Code: `prism/engine/`, `prism/core/llm.py`, `prism/core/settings_store.py`.

## Rule
- Core calls an engine through `prism/engine/base.py`. The local PyIceberg engine is the default; Spark
  (PySpark pinned exactly, D88) is optional. The spec does not change between engines.
- Which engine runs a CDC object or run group in AWS (Lambda, split, Glue, EMR Serverless) is a runtime setting
  (D103), kept out of the spec. A run group has one engine.
- The LLM provider is `anthropic` or `bedrock`, chosen in config or Settings > LLM connection. No code assumes
  one; without a working connection, AI features fall back to the rule-based path and say why.
- Table values reach the AI only through `prism/core/sensitive_data.py` (D153): build a `Guard` (labels from
  the specs, then names and values) and pass rows, samples and value-quoting text through it. `llm` also strips
  emails, card numbers and IBANs from every message as a last line. Labels come only from the scheme in config.

## Do
- Make a behaviour change in both engines, with a test that runs on the local engine and a `spark` marked test.
- Keep Spark tests skippable: they need PySpark, Java 17+ and the Iceberg runtime (`make verify` reports skips
  as NOT OBSERVED).

## Do not
- Add an engine name or an LLM model id to an object spec.
- Import a provider SDK outside `prism/core/llm.py`.
- Put sample rows, profile examples or check messages into a prompt without the guard, or name a sensitivity
  label in code.
