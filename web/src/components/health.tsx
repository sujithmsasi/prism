import { Cloud, Database, FileSpreadsheet, GitCommitHorizontal, Layers, RadioTower } from "lucide-react";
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

export const CONNECTOR_LABEL: Record<string, string> = {
  file_csv: "CSV files",
  jdbc: "JDBC",
  cdc: "CDC",
  kafka: "Kafka",
  salesforce: "Salesforce",
};

/** Connectors that Run now supports in the prototype; the others are specs only (D53). */
export const RUNNABLE_CONNECTORS: string[] = ["file_csv", "jdbc", "cdc"];

export const CDC_TOOL_LABEL: Record<string, string> = { qlik: "Qlik", aws_dms: "AWS DMS" };

/** "CDC (Qlik)" for a cdc system with its tool, otherwise the connector's label (D53). */
export function connectorLabel(connector: string, cdcTool?: string | null): string {
  if (connector === "cdc" && cdcTool) return `CDC (${CDC_TOOL_LABEL[cdcTool] ?? cdcTool})`;
  return CONNECTOR_LABEL[connector] ?? connector;
}

const CONNECTOR_ICON: Record<string, typeof Database> = {
  jdbc: Database,
  cdc: GitCommitHorizontal,
  kafka: RadioTower,
  salesforce: Cloud,
  model: Layers,
};

export function ConnectorIcon({ connector, className }: { connector: string; className?: string }) {
  const Icon = CONNECTOR_ICON[connector] ?? FileSpreadsheet;
  return <Icon className={cn("size-4 shrink-0", className)} aria-label={CONNECTOR_LABEL[connector] ?? connector} />;
}
