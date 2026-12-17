# prism-contracts change log

The version is what LUMEN (and PRISM's checks) pin. Rules (D157):

- **Patch** (1.0.x): wording, descriptions, new golden samples. No schema accepts or refuses anything new.
- **Minor** (1.x.0): additive. A new optional field, a new enum value, a new contract. Readers on an older minor keep
  working, because readers ignore fields they do not know.
- **Major** (x.0.0): a field removed, renamed or made required, or a type changed. The contract name gets a new
  version (`prism-job/v2`) and PRISM writes both for a stated period.

Each entry names the decision that changed it.

## 1.0.0 - 2026-12-17

First release (D157). Contracts and what they hold at PRISM decision D156:

- `prism-spec/v1`, `prism-model-spec/v1`, `prism-run-group-spec/v1`: the spec files, generated from PRISM's models.
  Includes the optional column `classification` (D154).
- `prism-job/v1`: object job configs, with `connection` (jdbc, D99), `salesforce` (D110), `split` (D97, D113) and
  `appflow` (D112) blocks.
- `prism-run-group/v1`: run group job configs (D91).
- `prism-model/v1`: model job configs (D129) with `spec.contract` (D155), the `compiled` block, parameter place
  markers (D155) and `stages` (D156).
- `prism-lock/v1`: prism.lock with per-job pins (D96).
- `lumen-release/v1`: LUMEN's capability manifest (D90), as designed; LUMEN owns it.
- `iris-evidence/v1`: check result events from PRISM's pull request checks.

Golden samples: a file object over two deliveries, two models with inputs and expected output (run), and job
configs for Qlik and DMS CDC, jdbc, Salesforce AppFlow, a run group, a model on EMR Serverless, a lock, a
manifest and check evidence (shape).
