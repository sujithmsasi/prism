import { ArrowRight, Database, FileText, Layers, Table2 } from "lucide-react";
import type { RunBrief } from "@/api";
import { cn } from "@/lib/utils";

// Landing file -> staging -> datalake (-> base, when the object keeps a 1:1 base table) for the latest run.
export function PipelineStrip({ run, withBase = true }: { run: RunBrief | null; withBase?: boolean }) {
  const rows = run?.rows ?? {};
  const stopped = run && !["succeeded", "skipped_already_loaded", "waiting_in_staging"].includes(run.status);
  const steps = [
    {
      name: "Landing file",
      icon: FileText,
      value: rows.file,
      // A JSON file is split first: only new and changed records go on (D178)
      detail: rows.unchanged_records ? `${rows.unchanged_records.toLocaleString()} unchanged, not loaded again` : undefined,
    },
    { name: "Staging", icon: Layers, value: rows.staging },
    {
      name: "Datalake",
      icon: Database,
      value: rows.datalake,
      // SCD2 datalake (the standard): versions written for this batch, and rows equal to the current version
      detail:
        rows.datalake_inserted != null
          ? `+${rows.datalake_inserted} new · ${rows.datalake_updated} changed · ${rows.datalake_skipped} unchanged${rows.datalake_deleted ? ` · ${rows.datalake_deleted} removed` : ""}`
          : undefined,
    },
    ...(withBase ? [{
      name: "Base",
      icon: Table2,
      value: rows.base_total,
      detail:
        rows.base_inserted != null
          ? `+${rows.base_inserted} new · ${rows.base_updated} updated · ${rows.base_skipped} skipped`
          : undefined,
    }] : []),
  ];
  const reached = steps.filter((s) => s.value != null).length;
  return (
    <ol data-tour="pipeline" className={cn("grid grid-cols-2 gap-3", withBase ? "md:grid-cols-4" : "md:grid-cols-3")} aria-label="Latest run by layer">
      {steps.map((s, i) => {
        const state = s.value != null ? "done" : stopped && i === reached ? "stopped" : "idle";
        const Icon = s.icon;
        return (
          <li
            key={s.name}
            className={cn(
              "stage relative rounded-xl border bg-card p-4 shadow-xs",
              state === "done" && "stage-done",
              state === "stopped" && "stage-stopped border-danger/40",
              state === "idle" && "stage-idle opacity-60",
            )}
          >
            <div className="flex items-center justify-between">
              <span className="text-xs font-medium text-muted-foreground">{s.name}</span>
              <span
                className={cn(
                  "grid size-7 place-items-center rounded-md [&_svg]:size-3.5",
                  state === "done" ? "bg-success-soft text-success" : state === "stopped" ? "bg-danger-soft text-danger" : "bg-muted text-muted-foreground",
                )}
              >
                <Icon />
              </span>
            </div>
            <div className={cn("mt-1 text-xl font-semibold tabular-nums", state === "stopped" && "text-base text-danger")}>
              {s.value != null ? `${s.value.toLocaleString()} ${s.value === 1 ? "row" : "rows"}` : state === "stopped" ? "Stopped before" : "—"}
            </div>
            <div className="mt-0.5 min-h-4 text-xs text-muted-foreground">{s.detail}</div>
            {i < steps.length - 1 && (
              <ArrowRight className="absolute -right-3 top-1/2 z-10 hidden size-4 -translate-y-1/2 rounded-full bg-background text-muted-foreground md:block" />
            )}
          </li>
        );
      })}
    </ol>
  );
}
