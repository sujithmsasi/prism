# Plan: a model verifies on Spark when it verifies locally

- Spec: `./spec.md`

1. Failing tests first (`tests/test_model_inputs_engines.py`, local and `spark` marked).
2. `modelling.sample_input` adds the batch id and load time to the sample; local inputs use it.
3. `_spark_inputs` reads history, falls back to the local datalake, then the sample; applies filters through
   `SparkIcebergEngine.filter_frame`. `history_frame` added to the Spark engine.
4. D128, test record, make verify.
