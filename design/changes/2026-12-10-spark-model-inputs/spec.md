# Spec: a model verifies on Spark when it verifies locally

- Intent: `./intent.md`
- Decision: D128

## Acceptance lines
| # | Kind | Given | When | Then |
|---|---|---|---|---|
| A1 | test | an object with no data on either engine | a model ordering by `load_timestamp` is verified locally | it builds from the synthetic sample, whose rows carry batch id `synthetic` and a load time |
| A2 | test | the same | it is verified on Spark | it builds, with the same row count as locally |
| A3 | test | an object loaded only by the local engine | the model is verified on Spark | the input reads the local datalake ("not loaded on Spark yet") and gives the local engine's rows; once Spark loads it, the Spark datalake |
| A4 | test | an input with a `filter`, and one with `read: history` | verified on Spark | the filter applies and history reads every version, with the local engine's counts |
| A5 | manual | the reported model on the Windows laptop | Verify on the Spark engine | it runs; the log names where each input came from |
