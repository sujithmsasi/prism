import { Braces, Cloud, Database, FileSpreadsheet, GitCommitHorizontal, Layers, RadioTower, Server, Webhook } from "lucide-react";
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
  file_json: "JSON files",
  jdbc: "JDBC",
  cdc: "CDC",
  kafka: "Kafka",
  salesforce: "Salesforce",
  rest_api: "REST API",
};

/** Connectors that Run now supports in the prototype; the others are specs only (D53). */
export const RUNNABLE_CONNECTORS: string[] = ["file_csv", "file_json", "jdbc", "cdc", "rest_api"];

export const CDC_TOOL_LABEL: Record<string, string> = { qlik: "Qlik", aws_dms: "AWS DMS" };

/** "CDC (Qlik)" for a cdc system with its tool, otherwise the connector's label (D53). */
export function connectorLabel(connector: string, cdcTool?: string | null): string {
  if (connector === "cdc" && cdcTool) return `CDC (${CDC_TOOL_LABEL[cdcTool] ?? cdcTool})`;
  return CONNECTOR_LABEL[connector] ?? connector;
}

const CONNECTOR_ICON: Record<string, typeof Database> = {
  file_json: Braces,
  jdbc: Database,
  cdc: GitCommitHorizontal,
  kafka: RadioTower,
  salesforce: Cloud,
  rest_api: Webhook,
  model: Layers,
};

export function ConnectorIcon({ connector, className }: { connector: string; className?: string }) {
  const Icon = CONNECTOR_ICON[connector] ?? FileSpreadsheet;
  return <Icon className={cn("size-4 shrink-0", className)} aria-label={CONNECTOR_LABEL[connector] ?? connector} />;
}

// Ingestion methods of a source system (D104) -----------------------------------------------------------

export interface MethodLike {
  connector: string;
  cdc_tool?: string | null;
}

/** One word per method, as the system page filters on it: file_csv, jdbc, cdc_qlik, cdc_aws_dms, kafka... */
export const methodKey = (m: MethodLike) => (m.connector === "cdc" ? `cdc_${m.cdc_tool ?? "qlik"}` : m.connector);

export function methodKeyLabel(key: string): string {
  if (key.startsWith("cdc_")) return connectorLabel("cdc", key.slice(4));
  return connectorLabel(key);
}

export const methodLabel = (m: MethodLike) => connectorLabel(m.connector, m.cdc_tool);

/** "CSV files · CDC (Qlik)" for a system's methods. */
export function methodsLabel(methods: MethodLike[]): string {
  return methods.length ? methods.map(methodLabel).join(" · ") : "No method yet";
}

/** Whether Run now works for at least one of the methods. */
export const anyRunnable = (methods: MethodLike[]) => methods.some((m) => RUNNABLE_CONNECTORS.includes(m.connector));

/** The method's icon when a system has one method, a server when it has several. */
export function SystemIcon({ methods, className }: { methods: MethodLike[]; className?: string }) {
  if (methods.length === 1) return <ConnectorIcon connector={methods[0].connector} className={className} />;
  return <Server className={cn("size-4 shrink-0", className)} aria-label={methodsLabel(methods)} />;
}
