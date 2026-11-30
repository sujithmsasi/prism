import type { RunBrief } from "../api";

// File -> staging -> datalake -> base for the latest run. A layer the run never reached is greyed out.
export function PipelineStrip({ run }: { run: RunBrief | null }) {
  const rows = run?.rows ?? {};
  const stopped = run && !["succeeded", "skipped_already_loaded"].includes(run.status);
  const steps: { name: string; value: string | null; detail?: string }[] = [
    { name: "Landing file", value: rows.file != null ? `${rows.file} rows` : null },
    { name: "Staging", value: rows.staging != null ? `${rows.staging} rows` : null },
    { name: "Datalake", value: rows.datalake != null ? `${rows.datalake} rows` : null },
    {
      name: "Base",
      value: rows.base_total != null ? `${rows.base_total} rows` : null,
      detail:
        rows.base_inserted != null
          ? `+${rows.base_inserted} new · ${rows.base_updated} updated · ${rows.base_skipped} duplicates skipped`
          : undefined,
    },
  ];
  const reached = steps.filter((s) => s.value !== null).length;
  return (
    <ol className="pipeline" aria-label="Latest run by layer">
      {steps.map((s, i) => {
        const state = s.value !== null ? "done" : stopped && i === reached ? "stopped" : "idle";
        return (
          <li key={s.name} className={`stage stage-${state}`}>
            <div className="stage-name">{s.name}</div>
            <div className="stage-value">{s.value ?? (state === "stopped" ? "stopped before" : "–")}</div>
            {s.detail && <div className="stage-detail">{s.detail}</div>}
          </li>
        );
      })}
    </ol>
  );
}
