import { Database, FileSpreadsheet, GitCommitHorizontal, Layers } from "lucide-react";
import type { Health } from "@/api";
import { cn } from "@/lib/utils";

export const HEALTH: Record<Health, { label: string; dot: string; tone: "bad" | "warn" | "info" | "good" | "muted" }> = {
  failed: { label: "Failed", dot: "bg-danger", tone: "bad" },
  schema_change: { label: "Schema change", dot: "bg-warning", tone: "warn" },
  draft: { label: "Draft open", dot: "bg-warning", tone: "warn" },
  healthy: { label: "Healthy", dot: "bg-success", tone: "good" },
  never_run: { label: "Never run", dot: "bg-muted-foreground/40", tone: "muted" },
};

export function HealthDot({ health, className }: { health: Health | undefined; className?: string }) {
  const h = HEALTH[health ?? "never_run"];
  return (
    <span
      role="img"
      aria-label={h.label}
      title={h.label}
      className={cn("inline-block size-2 shrink-0 rounded-full", h.dot, className)}
      data-health={health ?? "never_run"}
    />
  );
}

export const CONNECTOR_LABEL: Record<string, string> = { file_csv: "CSV files", jdbc: "JDBC", cdc: "CDC" };

export function ConnectorIcon({ connector, className }: { connector: string; className?: string }) {
  const Icon = connector === "jdbc" ? Database : connector === "cdc" ? GitCommitHorizontal : connector === "model" ? Layers : FileSpreadsheet;
  return <Icon className={cn("size-4 shrink-0", className)} aria-label={CONNECTOR_LABEL[connector] ?? connector} />;
}
