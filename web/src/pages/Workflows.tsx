// Workflows (D94, D117): a graph of loads, run groups, models, waits, gates, branches and notifications that runs
// in dependency order. The editor is a canvas plus forms, never hand-written YAML; core checks every change through
// the preview call and the YAML tab shows what is saved.
import { useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Bell,
  Boxes,
  CalendarClock,
  Database,
  ExternalLink,
  FileCode2,
  GitBranch,
  Hand,
  History,
  Hourglass,
  Layers,
  Loader2,
  Network,
  Play,
  Plus,
  Rocket,
  Save,
  Settings2,
  ShieldCheck,
  Trash2,
  Upload,
  Workflow as WorkflowIcon,
} from "lucide-react";
import {
  api,
  type ModelParam,
  type WorkflowAnalysis,
  type WorkflowNode,
  type WorkflowNodeRun,
  type WorkflowNodeType,
  type WorkflowPreview,
  type WorkflowRun,
  type WorkflowSpec,
} from "@/api";
import { Callout, EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { cn } from "@/lib/utils";
import { useModel, useModelInputs, useRunGroups, useWorkflow, useWorkflows } from "@/queries";
import { AssetLock } from "@/components/AssetLock";
import { href } from "@/router";

type Tone = "good" | "bad" | "warn" | "info" | "muted" | "outline";

export const NODE_TYPES: { type: WorkflowNodeType; label: string; hint: string; icon: typeof Database }[] = [
  { type: "object", label: "Load object", hint: "Loads one onboarded object into the datalake", icon: Database },
  { type: "run_group", label: "Run group", hint: "Runs a run group's members in one execution", icon: Boxes },
  { type: "model", label: "Build model", hint: "Builds a base or master model, with its declared load and audit", icon: Layers },
  { type: "wait", label: "Wait for data", hint: "Waits until an input has data for the business date", icon: Hourglass },
  { type: "gate", label: "Quality gate", hint: "Stops the rest when a node's checks fail", icon: ShieldCheck },
  { type: "branch", label: "Branch", hint: "Chooses which nodes run, by a condition", icon: GitBranch },
  { type: "notify", label: "Notify", hint: "Sends a message to a channel", icon: Bell },
  { type: "external_job", label: "External job", hint: "Starts an existing job that PRISM does not own", icon: ExternalLink },
  { type: "publish", label: "Publish", hint: "Publishes every audited model built so far", icon: Upload },
];
const TYPE_META = Object.fromEntries(NODE_TYPES.map((t) => [t.type, t])) as Record<WorkflowNodeType, (typeof NODE_TYPES)[number]>;

const TRIGGER_LABEL = { schedule: "On a schedule", on_inputs: "When inputs arrive", manual: "Manually" };
const TRIGGER_ICON = { schedule: CalendarClock, on_inputs: WorkflowIcon, manual: Hand };
const SPEC_STATUS: Record<string, { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "warn" },
  published: { label: "Published", tone: "good" },
  baseline: { label: "In repo", tone: "info" },
};
const RUN_STATUS: Record<string, { label: string; tone: Tone }> = {
  succeeded: { label: "Succeeded", tone: "good" },
  partial: { label: "Partial", tone: "warn" },
  failed: { label: "Failed", tone: "bad" },
  skipped: { label: "Skipped", tone: "muted" },
  no_input: { label: "No input", tone: "warn" },
};
const POLICIES = {
  stop_dependents: { label: "Stop dependents", hint: "A failed node skips only the nodes that depend on it" },
  continue: { label: "Continue", hint: "Dependents run anyway; use for best-effort steps" },
  stop_all: { label: "Stop everything", hint: "The first failure skips every node not yet started" },
};
const SKIP_REASON: Record<string, string> = {
  condition: "condition was false",
  not_chosen: "not chosen by the branch",
  upstream_skipped: "an upstream step did not run",
  upstream_failed: "an upstream step failed",
  stopped: "the workflow stopped after a failure",
  not_rerun: "before the rerun point",
};

export function nodeType(n: WorkflowNode): WorkflowNodeType {
  return NODE_TYPES.find((t) => (t.type === "publish" ? n.publish : n[t.type] != null))?.type ?? "object";
}

export function nodeTarget(n: WorkflowNode): string {
  switch (nodeType(n)) {
    case "object":
      return n.object ?? "";
    case "run_group":
      return n.run_group ?? "";
    case "model":
      return n.model ?? "";
    case "wait":
      return n.wait?.object ?? n.wait?.model ?? "";
    case "gate":
      return `checks ${n.gate?.node ?? ""}`;
    case "branch":
      return `${n.branch?.length ?? 0} case(s)`;
    case "notify":
      return n.notify?.channel ?? "";
    case "external_job":
      return n.external_job?.name ?? "";
    case "publish":
      return "audited models";
  }
}

export const emptyWorkflow = (domain: string): WorkflowSpec => ({
  spec_version: 1,
  workflow: "",
  domain,
  description: "",
  owner: "",
  enabled: true,
  trigger: { type: "schedule", schedule: "cron(0 6 * * ? *)" },
  publish: "per_model",
  params: [],
  defaults: { retries: { max_attempts: 1, backoff_minutes: 5 }, timeout_minutes: 60 },
  failure_policy: "stop_dependents",
  nodes: [],
});

function freshNode(type: WorkflowNodeType, taken: string[], last?: string): WorkflowNode {
  let i = 1;
  while (taken.includes(`${type}_${i}`)) i++;
  const node: WorkflowNode = { name: `${type}_${i}`, after: last ? [last] : [] };
  if (type === "object") node.object = "";
  if (type === "run_group") node.run_group = "";
  if (type === "model") node.model = "";
  if (type === "wait") node.wait = { object: "", for: "business_date" };
  if (type === "gate") node.gate = { node: last ?? "", stop_on: "fail" };
  if (type === "branch") {
    node.branch = [{ when: "calendar.is_month_end", then: [] }, { otherwise: [] }];
  }
  if (type === "notify") node.notify = { channel: "", message: "Workflow step finished for :business_date." };
  if (type === "external_job") node.external_job = { name: "", arguments: {} };
  if (type === "publish") node.publish = true;
  return node;
}

/** Removes a node and every reference to it (after lists, gates, branch cases). */
export function removeNode(spec: WorkflowSpec, name: string): WorkflowSpec {
  const drop = (xs?: string[] | null) => xs?.filter((x) => x !== name);
  return {
    ...spec,
    nodes: spec.nodes
      .filter((n) => n.name !== name)
      .map((n) => ({
        ...n,
        after: drop(n.after) ?? [],
        gate: n.gate && n.gate.node === name ? { ...n.gate, node: "" } : n.gate,
        branch: n.branch?.map((c) => ({ ...c, then: drop(c.then), otherwise: c.otherwise == null ? c.otherwise : drop(c.otherwise) })),
      })),
  };
}

// List ------------------------------------------------------------------------------------------------------------

/** Workflows of a domain: the order loads, models and checks run in, with conditions and notifications. */
export function WorkflowsPage({ domain }: { domain: string }) {
  const flows = useWorkflows(domain);
  if (flows.isLoading) return <PageSkeleton />;
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workflows"
        title="Workflows"
        description="Chain object loads, run groups and base or master models into one graph. PRISM works out the order from what each step reads and writes. It checks every model before it publishes, and records each run step by step."
        actions={
          <Button asChild>
            <a href={href.workflow(domain, "new")} className="hover:no-underline">
              <Plus /> New workflow
            </a>
          </Button>
        }
      />
      <ErrorState error={flows.error} />
      {flows.data && flows.data.length === 0 && (
        <EmptyState title="No workflows yet" icon={<Network />}>
          Start with the loads a master model needs, add the model, then a quality gate and a notification.
        </EmptyState>
      )}
      {flows.data && flows.data.length > 0 && (
        <Card className="overflow-hidden p-0">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Workflow</TableHead>
                <TableHead>Trigger</TableHead>
                <TableHead>Steps</TableHead>
                <TableHead>Spec</TableHead>
                <TableHead>Last run</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {flows.data.map((w) => {
                const Icon = TRIGGER_ICON[w.trigger.type];
                return (
                  <TableRow key={w.workflow} className="cursor-pointer" onClick={() => (window.location.hash = href.workflow(domain, w.workflow))}>
                    <TableCell className="max-w-80">
                      <a href={href.workflow(domain, w.workflow)} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">
                        {w.workflow}
                      </a>
                      {!w.enabled && (
                        <Badge tone="outline" className="ml-2">
                          Disabled
                        </Badge>
                      )}
                      {w.description && <div className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">{w.description}</div>}
                    </TableCell>
                    <TableCell className="text-sm">
                      <span className="inline-flex items-center gap-1.5">
                        <Icon className="size-3.5 text-muted-foreground" />
                        {TRIGGER_LABEL[w.trigger.type]}
                      </span>
                      {w.trigger.schedule && <div className="font-mono text-xs text-muted-foreground">{w.trigger.schedule}</div>}
                    </TableCell>
                    <TableCell>
                      <div className="text-sm font-medium tabular-nums">{w.nodes} steps</div>
                      <div className="mt-1 flex flex-wrap gap-1">
                        {w.types.map((t) => (
                          <Badge key={t} tone="outline">
                            {TYPE_META[t].label}
                          </Badge>
                        ))}
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge tone={SPEC_STATUS[w.status].tone}>{SPEC_STATUS[w.status].label}</Badge>
                    </TableCell>
                    <TableCell>
                      {w.last_run ? (
                        <>
                          <Badge tone={RUN_STATUS[w.last_run.status].tone} dot>
                            {RUN_STATUS[w.last_run.status].label}
                          </Badge>
                          <div className="mt-1 text-xs text-muted-foreground">
                            {w.last_run.business_date} · {formatTime(w.last_run.started)}
                          </div>
                        </>
                      ) : (
                        <span className="text-xs text-muted-foreground">Never run</span>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </Card>
      )}
    </div>
  );
}

// Canvas ----------------------------------------------------------------------------------------------------------

const COL_W = 194;
const ROW_H = 84;
const BOX_W = 166;
const BOX_H = 56;

/** The graph drawn in layers from the analysis: solid edges are declared, dashed ones derived from reads and writes. */
export function WorkflowCanvas({
  spec,
  analysis,
  selected,
  onSelect,
  status,
}: {
  spec: WorkflowSpec;
  analysis: Partial<WorkflowAnalysis> | undefined;
  selected?: string | null;
  onSelect?: (name: string) => void;
  status?: Record<string, WorkflowNodeRun>;
}) {
  const layout = useMemo(() => {
    const levels = analysis?.levels ?? {};
    const byLevel: Record<number, string[]> = {};
    for (const n of spec.nodes) {
      const l = levels[n.name] ?? 0;
      (byLevel[l] ??= []).push(n.name);
    }
    const pos: Record<string, { x: number; y: number }> = {};
    Object.entries(byLevel).forEach(([l, names]) => names.forEach((name, i) => (pos[name] = { x: 16 + Number(l) * COL_W, y: 16 + i * ROW_H })));
    const cols = Math.max(1, ...Object.keys(byLevel).map((l) => Number(l) + 1));
    const rows = Math.max(1, ...Object.values(byLevel).map((v) => v.length));
    return { pos, width: 32 + (cols - 1) * COL_W + BOX_W, height: 32 + (rows - 1) * ROW_H + BOX_H };
  }, [spec.nodes, analysis?.levels]);

  const edges = useMemo(() => {
    const out: { from: string; to: string; kind: "declared" | "derived" | "branch" }[] = [];
    const deps = analysis?.dependencies ?? Object.fromEntries(spec.nodes.map((n) => [n.name, n.after ?? []]));
    const branchOf: Record<string, string> = {};
    for (const n of spec.nodes) for (const c of n.branch ?? []) for (const t of [...(c.then ?? []), ...(c.otherwise ?? [])]) branchOf[t] = n.name;
    for (const n of spec.nodes) {
      for (const d of deps[n.name] ?? []) {
        const derived = (analysis?.derived?.[n.name] ?? []).includes(d) && !(n.after ?? []).includes(d);
        out.push({ from: d, to: n.name, kind: branchOf[n.name] === d ? "branch" : derived ? "derived" : "declared" });
      }
    }
    return out.filter((e) => layout.pos[e.from] && layout.pos[e.to]);
  }, [spec.nodes, analysis?.dependencies, analysis?.derived, layout.pos]);

  if (!spec.nodes.length)
    return (
      <div className="flex h-40 items-center justify-center rounded-md border border-dashed text-sm text-muted-foreground">
        Add a step from the palette to start the graph.
      </div>
    );

  return (
    <div className="overflow-auto rounded-md border bg-muted/30">
      <svg width={layout.width} height={layout.height} role="img" aria-label="Workflow graph" className="block">
        <defs>
          <marker id="wf-arrow" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
            <path d="M0,0 L10,5 L0,10 z" className="fill-muted-foreground" />
          </marker>
        </defs>
        {edges.map((e) => {
          const a = layout.pos[e.from];
          const b = layout.pos[e.to];
          const x1 = a.x + BOX_W;
          const y1 = a.y + BOX_H / 2;
          const x2 = b.x;
          const y2 = b.y + BOX_H / 2;
          const mid = (x1 + x2) / 2;
          return (
            <path
              key={`${e.from}-${e.to}`}
              d={`M${x1},${y1} C${mid},${y1} ${mid},${y2} ${x2},${y2}`}
              fill="none"
              markerEnd="url(#wf-arrow)"
              strokeDasharray={e.kind === "derived" ? "5 4" : e.kind === "branch" ? "2 3" : undefined}
              className={cn("stroke-[1.5]", e.kind === "branch" ? "stroke-warning" : "stroke-muted-foreground/70")}
              data-edge={e.kind}
            />
          );
        })}
        {spec.nodes.map((n) => {
          const p = layout.pos[n.name];
          if (!p) return null;
          const t = nodeType(n);
          const Icon = TYPE_META[t].icon;
          const run = status?.[n.name];
          const tone = run ? RUN_STATUS[run.status]?.tone : undefined;
          return (
            <foreignObject key={n.name} x={p.x} y={p.y} width={BOX_W} height={BOX_H}>
              <button
                type="button"
                onClick={() => onSelect?.(n.name)}
                data-node={n.name}
                className={cn(
                  "flex h-full w-full items-start gap-2 rounded-md border bg-card px-2.5 py-2 text-left shadow-xs transition-colors hover:border-primary/60",
                  selected === n.name && "border-primary ring-2 ring-primary/25",
                  tone === "good" && "border-l-4 border-l-success",
                  tone === "bad" && "border-l-4 border-l-danger",
                  tone === "warn" && "border-l-4 border-l-warning",
                  tone === "muted" && "opacity-60",
                )}
              >
                <Icon className="mt-0.5 size-4 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block truncate font-mono text-xs font-medium">{n.name}</span>
                  <span className="block truncate text-[11px] text-muted-foreground">
                    {n.when ? "if… · " : ""}
                    {nodeTarget(n) || TYPE_META[t].label}
                  </span>
                </span>
              </button>
            </foreignObject>
          );
        })}
      </svg>
    </div>
  );
}

// Node inspector --------------------------------------------------------------------------------------------------

function ListPicker({ label, options, value, onChange }: { label: string; options: string[]; value: string[]; onChange: (v: string[]) => void }) {
  return (
    <div className="space-y-1.5">
      <Label>{label}</Label>
      {options.length === 0 && <div className="text-xs text-muted-foreground">No other steps yet.</div>}
      <div className="flex flex-wrap gap-1.5">
        {options.map((o) => {
          const on = value.includes(o);
          return (
            <button
              key={o}
              type="button"
              aria-pressed={on}
              onClick={() => onChange(on ? value.filter((v) => v !== o) : [...value, o])}
              className={cn(
                "rounded-full border px-2 py-0.5 font-mono text-xs",
                on ? "border-primary bg-info-soft text-primary" : "text-muted-foreground hover:border-primary/50",
              )}
            >
              {o}
            </button>
          );
        })}
      </div>
    </div>
  );
}

function KeyValueEditor({ label, value, onChange }: { label: string; value: Record<string, string>; onChange: (v: Record<string, string>) => void }) {
  const rows = Object.entries(value);
  const write = (next: [string, string][]) => onChange(Object.fromEntries(next.filter(([k]) => k !== "" || next.length === 1)));
  return (
    <div className="space-y-1.5 pt-2">
      <Label>{label}</Label>
      {rows.map(([k, v], i) => (
        <div key={i} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_auto] gap-1.5">
          <Input aria-label="Argument name" className="font-mono text-xs" value={k} onChange={(e) => write(rows.map((r, j) => (j === i ? [e.target.value, r[1]] : r)))} />
          <Input aria-label="Argument value" value={v} onChange={(e) => write(rows.map((r, j) => (j === i ? [r[0], e.target.value] : r)))} />
          <Button variant="ghost" size="icon" aria-label="Remove argument" onClick={() => write(rows.filter((_, j) => j !== i))}>
            <Trash2 />
          </Button>
        </div>
      ))}
      <Button variant="outline" size="sm" onClick={() => onChange({ ...value, [`arg_${rows.length + 1}`]: "" })}>
        <Plus /> Add argument
      </Button>
    </div>
  );
}

function ModelParamsEditor({ domain, model, node, params, onChange }: {
  domain: string;
  model: string;
  node: WorkflowNode;
  params: ModelParam[];
  onChange: (p: Record<string, unknown>) => void;
}) {
  const detail = useModel(domain, model);
  const declared = detail.data?.spec.params ?? [];
  if (!model || !declared.length) return null;
  const values = node.params ?? {};
  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="text-xs font-medium">Model parameters</div>
      {declared.map((p) => (
        <div key={p.name} className="grid grid-cols-[minmax(0,1fr)_minmax(0,1.4fr)] items-center gap-2">
          <Label className="truncate font-mono text-xs">{p.name}</Label>
          <NativeSelect
            aria-label={`Value for ${p.name}`}
            value={typeof values[p.name] === "string" && String(values[p.name]).startsWith(":") ? String(values[p.name]) : values[p.name] == null ? "" : "__value"}
            onChange={(e) => {
              const v = e.target.value;
              const next = { ...values };
              if (v === "") delete next[p.name];
              else if (v === "__value") next[p.name] = p.default ?? "";
              else next[p.name] = v;
              onChange(next);
            }}
          >
            <option value="">Model default ({String(p.default ?? "none")})</option>
            <option value=":business_date">:business_date</option>
            {params.map((wp) => (
              <option key={wp.name} value={`:${wp.name}`}>
                :{wp.name} (workflow)
              </option>
            ))}
            <option value="__value">A fixed value…</option>
          </NativeSelect>
          {values[p.name] != null && !String(values[p.name]).startsWith(":") && (
            <Input
              className="col-span-2"
              aria-label={`Fixed value for ${p.name}`}
              value={String(values[p.name])}
              onChange={(e) => onChange({ ...values, [p.name]: e.target.value })}
            />
          )}
        </div>
      ))}
    </div>
  );
}

function NodeInspector({
  domain,
  spec,
  node,
  objects,
  models,
  groups,
  onChange,
  onRename,
  onRemove,
}: {
  domain: string;
  spec: WorkflowSpec;
  node: WorkflowNode;
  objects: string[];
  models: string[];
  groups: string[];
  onChange: (n: WorkflowNode) => void;
  onRename: (to: string) => void;
  onRemove: () => void;
}) {
  const t = nodeType(node);
  const others = spec.nodes.map((n) => n.name).filter((n) => n !== node.name);
  const [name, setName] = useState(node.name);
  useEffect(() => setName(node.name), [node.name]);
  const set = (patch: Partial<WorkflowNode>) => onChange({ ...node, ...patch });
  const Icon = TYPE_META[t].icon;
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-base">
          <Icon className="size-4 text-primary" /> {TYPE_META[t].label}
        </CardTitle>
        <CardDescription>{TYPE_META[t].hint}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="wf-node-name">Step name</Label>
          <Input id="wf-node-name" value={name} onChange={(e) => setName(e.target.value)} onBlur={() => name !== node.name && onRename(name)} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="wf-node-desc">Description</Label>
          <Input id="wf-node-desc" value={node.description ?? ""} onChange={(e) => set({ description: e.target.value || null })} />
        </div>
        {t === "object" && (
          <div className="space-y-1.5">
            <Label htmlFor="wf-object">Object</Label>
            <NativeSelect id="wf-object" value={node.object ?? ""} onChange={(e) => set({ object: e.target.value })}>
              <option value="">Pick an object…</option>
              {objects.map((o) => (
                <option key={o}>{o}</option>
              ))}
            </NativeSelect>
          </div>
        )}
        {t === "run_group" && (
          <div className="space-y-1.5">
            <Label htmlFor="wf-group">Run group</Label>
            <NativeSelect id="wf-group" value={node.run_group ?? ""} onChange={(e) => set({ run_group: e.target.value })}>
              <option value="">Pick a run group…</option>
              {groups.map((o) => (
                <option key={o}>{o}</option>
              ))}
            </NativeSelect>
          </div>
        )}
        {t === "model" && (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="wf-model">Model</Label>
              <NativeSelect id="wf-model" value={node.model ?? ""} onChange={(e) => set({ model: e.target.value, params: {} })}>
                <option value="">Pick a model…</option>
                {models.map((o) => (
                  <option key={o}>{o}</option>
                ))}
              </NativeSelect>
            </div>
            <ModelParamsEditor domain={domain} model={node.model ?? ""} node={node} params={spec.params} onChange={(p) => set({ params: p })} />
          </>
        )}
        {t === "wait" && node.wait && (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="wf-wait">Wait for</Label>
              <NativeSelect
                id="wf-wait"
                value={node.wait.object ? `object:${node.wait.object}` : node.wait.model ? `model:${node.wait.model}` : ""}
                onChange={(e) => {
                  const [kind, ref] = e.target.value.split(":");
                  set({ wait: { ...node.wait!, object: kind === "object" ? ref : null, model: kind === "model" ? ref : null } });
                }}
              >
                <option value="">Pick an input…</option>
                <optgroup label="Objects">
                  {objects.map((o) => (
                    <option key={o} value={`object:${o}`}>
                      {o}
                    </option>
                  ))}
                </optgroup>
                <optgroup label="Models">
                  {models.map((o) => (
                    <option key={o} value={`model:${o}`}>
                      {o}
                    </option>
                  ))}
                </optgroup>
              </NativeSelect>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="wf-wait-for">Ready when</Label>
              <NativeSelect id="wf-wait-for" value={node.wait.for} onChange={(e) => set({ wait: { ...node.wait!, for: e.target.value as "business_date" | "any_data" } })}>
                <option value="business_date">It has data for the business date</option>
                <option value="any_data">It has any data</option>
              </NativeSelect>
            </div>
          </>
        )}
        {t === "gate" && node.gate && (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="wf-gate">Check the step</Label>
              <NativeSelect id="wf-gate" value={node.gate.node} onChange={(e) => set({ gate: { ...node.gate!, node: e.target.value } })}>
                <option value="">Pick a step…</option>
                {others.map((o) => (
                  <option key={o}>{o}</option>
                ))}
              </NativeSelect>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="wf-gate-stop">Stop the rest when its checks</Label>
              <NativeSelect id="wf-gate-stop" value={node.gate.stop_on} onChange={(e) => set({ gate: { ...node.gate!, stop_on: e.target.value as "fail" | "warn" } })}>
                <option value="fail">Fail</option>
                <option value="warn">Warn or fail</option>
              </NativeSelect>
            </div>
          </>
        )}
        {t === "branch" && (
          <div className="space-y-3">
            {(node.branch ?? []).map((c, i) => (
              <div key={i} className="space-y-2 rounded-md border p-3">
                {c.otherwise != null ? (
                  <div className="text-xs font-medium">Otherwise</div>
                ) : (
                  <div className="space-y-1.5">
                    <Label htmlFor={`wf-case-${i}`}>When</Label>
                    <Input
                      id={`wf-case-${i}`}
                      className="font-mono text-xs"
                      value={c.when ?? ""}
                      onChange={(e) => set({ branch: node.branch!.map((x, j) => (j === i ? { ...x, when: e.target.value } : x)) })}
                    />
                  </div>
                )}
                <ListPicker
                  label="Run these steps"
                  options={others}
                  value={(c.otherwise != null ? c.otherwise : c.then) ?? []}
                  onChange={(v) =>
                    set({ branch: node.branch!.map((x, j) => (j === i ? (x.otherwise != null ? { ...x, otherwise: v } : { ...x, then: v }) : x)) })
                  }
                />
              </div>
            ))}
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                const cases = node.branch ?? [];
                const k = cases.findIndex((c) => c.otherwise != null);
                const next = [...cases];
                next.splice(k < 0 ? next.length : k, 0, { when: "", then: [] });
                set({ branch: next });
              }}
            >
              <Plus /> Add case
            </Button>
          </div>
        )}
        {t === "notify" && node.notify && (
          <>
            <div className="space-y-1.5">
              <Label htmlFor="wf-channel">Channel</Label>
              <Input id="wf-channel" value={node.notify.channel} onChange={(e) => set({ notify: { ...node.notify!, channel: e.target.value } })} />
              <p className="text-xs text-muted-foreground">A channel name from the domain's notification settings.</p>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="wf-message">Message</Label>
              <Textarea id="wf-message" rows={3} value={node.notify.message} onChange={(e) => set({ notify: { ...node.notify!, message: e.target.value } })} />
            </div>
          </>
        )}
        {t === "external_job" && node.external_job && (
          <div className="space-y-1.5">
            <Label htmlFor="wf-job">Job name</Label>
            <Input id="wf-job" value={node.external_job.name} onChange={(e) => set({ external_job: { ...node.external_job!, name: e.target.value } })} />
            <p className="text-xs text-muted-foreground">An existing job in the domain. Locally it is recorded, not started.</p>
            <KeyValueEditor
              label="Arguments"
              value={node.external_job.arguments ?? {}}
              onChange={(v) => set({ external_job: { ...node.external_job!, arguments: v } })}
            />
          </div>
        )}
        <ListPicker label="Runs after" options={others} value={node.after ?? []} onChange={(v) => set({ after: v })} />
        <div className="space-y-1.5">
          <Label htmlFor="wf-when">Only when (optional)</Label>
          <Input
            id="wf-when"
            className="font-mono text-xs"
            placeholder="calendar.is_month_end"
            value={node.when ?? ""}
            onChange={(e) => set({ when: e.target.value || null })}
          />
          <p className="text-xs text-muted-foreground">
            Use <Mono className="text-xs">params.name</Mono>, <Mono className="text-xs">calendar.is_business_day</Mono> or{" "}
            <Mono className="text-xs">nodes.step.status == 'failed'</Mono>.
          </p>
        </div>
        <div className="space-y-1.5">
          <Label>Retries and timeout</Label>
          <label className="flex items-center gap-2 text-sm">
            <Checkbox
              checked={node.retries != null || node.timeout_minutes != null}
              onChange={(e) =>
                set(
                  e.target.checked
                    ? { retries: { ...spec.defaults.retries }, timeout_minutes: spec.defaults.timeout_minutes }
                    : { retries: null, timeout_minutes: null },
                )
              }
            />
            Override the workflow defaults ({spec.defaults.retries.max_attempts} attempts, {spec.defaults.timeout_minutes} minutes)
          </label>
          {(node.retries != null || node.timeout_minutes != null) && (
            <div className="grid grid-cols-3 gap-2">
              <Input
                aria-label="Step attempts"
                type="number"
                min={1}
                value={node.retries?.max_attempts ?? spec.defaults.retries.max_attempts}
                onChange={(e) => set({ retries: { backoff_minutes: node.retries?.backoff_minutes ?? spec.defaults.retries.backoff_minutes, max_attempts: Number(e.target.value) || 1 } })}
              />
              <Input
                aria-label="Step backoff minutes"
                type="number"
                min={0}
                value={node.retries?.backoff_minutes ?? spec.defaults.retries.backoff_minutes}
                onChange={(e) => set({ retries: { max_attempts: node.retries?.max_attempts ?? spec.defaults.retries.max_attempts, backoff_minutes: Number(e.target.value) || 0 } })}
              />
              <Input
                aria-label="Step timeout minutes"
                type="number"
                min={1}
                value={node.timeout_minutes ?? spec.defaults.timeout_minutes}
                onChange={(e) => set({ timeout_minutes: Number(e.target.value) || null })}
              />
            </div>
          )}
          <p className="text-xs text-muted-foreground">Applied by the scheduler (Control-M). A local run tries each step once.</p>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <Checkbox checked={node.run_on === "any_finish"} onChange={(e) => set({ run_on: e.target.checked ? "any_finish" : "success" })} />
          Run even when an upstream step fails
        </label>
        <Button variant="outline" size="sm" className="text-danger" onClick={onRemove}>
          <Trash2 /> Remove step
        </Button>
      </CardContent>
    </Card>
  );
}

// Settings --------------------------------------------------------------------------------------------------------

function WorkflowSettings({ spec, isNew, onChange }: { spec: WorkflowSpec; isNew: boolean; onChange: (s: WorkflowSpec) => void }) {
  const set = (patch: Partial<WorkflowSpec>) => onChange({ ...spec, ...patch });
  return (
    <Card>
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-base">
          <Settings2 className="size-4 text-primary" /> Workflow settings
        </CardTitle>
        <CardDescription>Pick a step on the graph to edit it.</CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="space-y-1.5">
          <Label htmlFor="wf-name">Name</Label>
          <Input id="wf-name" disabled={!isNew} value={spec.workflow} placeholder="card_activity_daily" onChange={(e) => set({ workflow: e.target.value })} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="wf-desc">Description</Label>
          <Textarea id="wf-desc" rows={2} value={spec.description ?? ""} onChange={(e) => set({ description: e.target.value })} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="wf-owner">Owner</Label>
          <Input id="wf-owner" value={spec.owner ?? ""} placeholder="The team or role that answers for this workflow" onChange={(e) => set({ owner: e.target.value })} />
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="wf-trigger">Trigger</Label>
          <NativeSelect
            id="wf-trigger"
            value={spec.trigger.type}
            onChange={(e) => {
              const type = e.target.value as WorkflowSpec["trigger"]["type"];
              set({ trigger: { type, schedule: type === "schedule" ? spec.trigger.schedule || "cron(0 6 * * ? *)" : null, wait_limit_minutes: type === "on_inputs" ? 120 : null } });
            }}
          >
            {Object.entries(TRIGGER_LABEL).map(([v, l]) => (
              <option key={v} value={v}>
                {l}
              </option>
            ))}
          </NativeSelect>
          {spec.trigger.type === "schedule" && (
            <Input
              aria-label="Schedule"
              className="font-mono text-xs"
              value={spec.trigger.schedule ?? ""}
              onChange={(e) => set({ trigger: { ...spec.trigger, schedule: e.target.value } })}
            />
          )}
          {spec.trigger.type === "on_inputs" && (
            <Input
              aria-label="Wait limit in minutes"
              type="number"
              value={spec.trigger.wait_limit_minutes ?? ""}
              onChange={(e) => set({ trigger: { ...spec.trigger, wait_limit_minutes: e.target.value ? Number(e.target.value) : null } })}
            />
          )}
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="wf-policy">When a step fails</Label>
          <NativeSelect id="wf-policy" value={spec.failure_policy} onChange={(e) => set({ failure_policy: e.target.value as WorkflowSpec["failure_policy"] })}>
            {Object.entries(POLICIES).map(([v, p]) => (
              <option key={v} value={v}>
                {p.label}
              </option>
            ))}
          </NativeSelect>
          <p className="text-xs text-muted-foreground">{POLICIES[spec.failure_policy].hint}</p>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="wf-publish">Publish audited models</Label>
          <NativeSelect id="wf-publish" value={spec.publish} onChange={(e) => set({ publish: e.target.value as WorkflowSpec["publish"] })}>
            <option value="per_model">As each model passes its audit</option>
            <option value="at_end">All together at the end</option>
          </NativeSelect>
        </div>
        <div className="grid grid-cols-3 gap-3">
          <div className="space-y-1.5">
            <Label htmlFor="wf-retries">Attempts per step</Label>
            <Input
              id="wf-retries"
              type="number"
              min={1}
              value={spec.defaults.retries.max_attempts}
              onChange={(e) => set({ defaults: { ...spec.defaults, retries: { ...spec.defaults.retries, max_attempts: Number(e.target.value) || 1 } } })}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="wf-backoff">Wait between (min)</Label>
            <Input
              id="wf-backoff"
              type="number"
              min={0}
              value={spec.defaults.retries.backoff_minutes}
              onChange={(e) => set({ defaults: { ...spec.defaults, retries: { ...spec.defaults.retries, backoff_minutes: Number(e.target.value) || 0 } } })}
            />
          </div>
          <div className="space-y-1.5">
            <Label htmlFor="wf-timeout">Timeout (min)</Label>
            <Input
              id="wf-timeout"
              type="number"
              min={1}
              value={spec.defaults.timeout_minutes}
              onChange={(e) => set({ defaults: { ...spec.defaults, timeout_minutes: Number(e.target.value) || 60 } })}
            />
          </div>
        </div>
        <div className="space-y-2">
          <Label>Parameters</Label>
          {spec.params.map((p, i) => (
            <div key={i} className="grid grid-cols-[minmax(0,1fr)_6rem_minmax(0,1fr)_auto] gap-1.5">
              <Input
                aria-label="Parameter name"
                className="font-mono text-xs"
                value={p.name}
                onChange={(e) => set({ params: spec.params.map((x, j) => (j === i ? { ...x, name: e.target.value } : x)) })}
              />
              <NativeSelect
                aria-label="Parameter type"
                value={p.type}
                onChange={(e) => set({ params: spec.params.map((x, j) => (j === i ? { ...x, type: e.target.value as ModelParam["type"] } : x)) })}
              >
                {["string", "integer", "decimal", "date", "boolean"].map((t) => (
                  <option key={t}>{t}</option>
                ))}
              </NativeSelect>
              <Input
                aria-label="Parameter default"
                value={p.default == null ? "" : String(p.default)}
                onChange={(e) => set({ params: spec.params.map((x, j) => (j === i ? { ...x, default: e.target.value } : x)) })}
              />
              <Button variant="ghost" size="icon" aria-label="Remove parameter" onClick={() => set({ params: spec.params.filter((_, j) => j !== i) })}>
                <Trash2 />
              </Button>
            </div>
          ))}
          <Button variant="outline" size="sm" onClick={() => set({ params: [...spec.params, { name: `param_${spec.params.length + 1}`, type: "string", default: "" }] })}>
            <Plus /> Add parameter
          </Button>
        </div>
        <label className="flex items-center gap-2 text-sm">
          <Checkbox checked={spec.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> Enabled
        </label>
      </CardContent>
    </Card>
  );
}

// Runs ------------------------------------------------------------------------------------------------------------

function RunPanel({ run }: { run: WorkflowRun }) {
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <Badge tone={RUN_STATUS[run.status].tone} dot>
          {RUN_STATUS[run.status].label}
        </Badge>
        <span>Business date {run.business_date}</span>
        <span className="text-muted-foreground">· {run.engine} engine · {formatTime(run.started)}</span>
        {run.start_at && <Badge tone="outline">Rerun from {run.start_at}</Badge>}
      </div>
      <p className="text-sm text-muted-foreground">{run.message}</p>
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Step</TableHead>
            <TableHead>Status</TableHead>
            <TableHead className="text-right">Rows read</TableHead>
            <TableHead className="text-right">Rows written</TableHead>
            <TableHead>Detail</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {run.nodes.map((n) => (
            <TableRow key={n.name}>
              <TableCell>
                <Mono className="text-xs font-medium">{n.name}</Mono>
                <div className="text-xs text-muted-foreground">
                  {TYPE_META[n.type]?.label}
                  {n.target ? ` · ${n.target}` : ""}
                </div>
              </TableCell>
              <TableCell>
                <Badge tone={RUN_STATUS[n.status]?.tone ?? "muted"}>{RUN_STATUS[n.status]?.label ?? n.status}</Badge>
              </TableCell>
              <TableCell className="text-right tabular-nums">{n.rows_read ?? "—"}</TableCell>
              <TableCell className="text-right tabular-nums">{n.rows_written ?? "—"}</TableCell>
              <TableCell className="max-w-96 text-xs text-muted-foreground">
                {n.status === "skipped" && n.reason ? `Skipped: ${SKIP_REASON[n.reason] ?? n.reason}` : n.message}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </div>
  );
}

// Page ------------------------------------------------------------------------------------------------------------

type Tab = "graph" | "yaml" | "runs";

/** One workflow: graph, step forms, settings, YAML, Run now and the run history. `workflow === "new"` creates one. */
export function WorkflowPage({ domain, workflow }: { domain: string; workflow: string }) {
  const isNew = workflow === "new";
  const detail = useWorkflow(domain, workflow);
  const inputs = useModelInputs(domain);
  const groups = useRunGroups(domain);
  const qc = useQueryClient();
  const [spec, setSpec] = useState<WorkflowSpec | null>(isNew ? emptyWorkflow(domain) : null);
  const [selected, setSelected] = useState<string | null>(null);
  const [preview, setPreview] = useState<WorkflowPreview | null>(null);
  const [tab, setTab] = useState<Tab>("graph");
  const [busy, setBusy] = useState<"save" | "publish" | "run" | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [dirty, setDirty] = useState(false);
  const [businessDate, setBusinessDate] = useState("");
  const [ignoreWaits, setIgnoreWaits] = useState(true);
  const [startAt, setStartAt] = useState("");
  const [lastRun, setLastRun] = useState<WorkflowRun | null>(null);
  const [shownRun, setShownRun] = useState<string | null>(null);

  useEffect(() => {
    if (detail.data && !dirty) setSpec(detail.data.spec);
  }, [detail.data, dirty]);

  useEffect(() => {
    if (!spec) return;
    const t = setTimeout(() => {
      api
        .previewWorkflow(domain, spec)
        .then(setPreview)
        .catch(() => setPreview(null));
    }, 300);
    return () => clearTimeout(t);
  }, [domain, spec]);

  const objects = useMemo(() => (inputs.data?.objects ?? []).map((o) => o.ref).sort(), [inputs.data]);
  const models = useMemo(() => (inputs.data?.models ?? []).map((o) => o.ref).sort(), [inputs.data]);
  const groupNames = useMemo(() => (groups.data ?? []).map((g) => g.name).sort(), [groups.data]);

  if (!isNew && detail.isLoading) return <PageSkeleton />;
  if (!isNew && detail.error) return <ErrorState error={detail.error} />;
  if (!spec) return <PageSkeleton />;

  const update = (next: WorkflowSpec) => {
    setSpec(next);
    setDirty(true);
  };
  const analysis = preview && preview.levels ? preview : detail.data?.analysis;
  const node = spec.nodes.find((n) => n.name === selected) ?? null;
  const runs = detail.data?.runs ?? [];
  const run = lastRun && (!shownRun || shownRun === lastRun.run_id) ? lastRun : runs.find((r) => r.run_id === shownRun) ?? runs[0] ?? null;
  const runStatus = run ? Object.fromEntries(run.nodes.map((n) => [n.name, n])) : undefined;
  const fieldErrors = preview?.errors ?? [];
  const problems = preview?.problems ?? [];
  const canSave = spec.workflow.trim() !== "" && fieldErrors.length === 0 && problems.length === 0;
  const status = detail.data?.status;

  const save = async () => {
    setBusy("save");
    setError(null);
    try {
      const saved = await api.saveWorkflow(domain, spec.workflow, spec);
      setDirty(false);
      qc.setQueryData(["workflows", domain, "detail", spec.workflow], saved);
      await qc.invalidateQueries({ queryKey: ["workflows", domain] });
      if (isNew) window.location.hash = href.workflow(domain, spec.workflow);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };
  const publish = async () => {
    setBusy("publish");
    setError(null);
    try {
      await api.publishWorkflow(domain, spec.workflow);
      setDirty(false);
      await qc.invalidateQueries({ queryKey: ["workflows", domain] });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };
  const runNow = async () => {
    setBusy("run");
    setError(null);
    try {
      const r = await api.runWorkflow(domain, spec.workflow, {
        business_date: businessDate || null,
        ignore_waits: ignoreWaits,
        start_at: startAt || null,
      });
      setLastRun(r);
      setShownRun(r.run_id);
      setTab("runs");
      await qc.invalidateQueries({ queryKey: ["workflows", domain] });
      await qc.invalidateQueries({ queryKey: ["models", domain] });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={
          <a href={href.workflows(domain)} className="hover:text-primary">
            Workflows
          </a>
        }
        title={isNew ? "New workflow" : spec.workflow}
        description={spec.description || "Steps run in dependency order; models are audited before they publish."}
        actions={
          <div className="flex items-center gap-2">
            {status && <Badge tone={SPEC_STATUS[status].tone}>{SPEC_STATUS[status].label}</Badge>}
            {detail.data?.versions?.length ? (
              <span className="text-xs text-muted-foreground" title={`Published by ${detail.data.versions.at(-1)!.published_by}`}>
                version {detail.data.versions.at(-1)!.version}
              </span>
            ) : null}
            {dirty && <Badge tone="warn">Unsaved changes</Badge>}
            <Button variant="outline" onClick={save} disabled={!canSave || busy !== null || (!dirty && !isNew)}>
              {busy === "save" ? <Loader2 className="animate-spin" /> : <Save />} Save draft
            </Button>
            {!isNew && (
              <Button onClick={publish} disabled={dirty || status !== "draft" || busy !== null}>
                {busy === "publish" ? <Loader2 className="animate-spin" /> : <Rocket />} Publish
              </Button>
            )}
          </div>
        }
      />
      {!isNew && <AssetLock domain={domain} kind="workflow" name={workflow} />}
      <ErrorState error={error} stripStatus />
      {fieldErrors.length > 0 && (
        <Callout tone="bad" title="Fix these fields">
          <ul className="list-disc pl-4">
            {fieldErrors.map((e, i) => (
              <li key={i}>
                <Mono className="text-xs">{e.path}</Mono>: {e.message}
              </li>
            ))}
          </ul>
        </Callout>
      )}
      {problems.length > 0 && (
        <Callout tone="warn" title="The graph has problems">
          <ul className="list-disc pl-4">
            {problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </Callout>
      )}
      {(analysis?.notes ?? []).length > 0 && (
        <Callout tone="info" title="Worked out from the steps">
          <ul className="list-disc pl-4">
            {analysis!.notes!.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </Callout>
      )}

      <div className="flex gap-1 border-b" role="tablist">
        {(
          [
            ["graph", "Graph", Network],
            ["yaml", "YAML", FileCode2],
            ["runs", `Runs${runs.length ? ` (${runs.length})` : ""}`, History],
          ] as const
        ).map(([value, label, Icon]) => (
          <button
            key={value}
            role="tab"
            aria-selected={tab === value}
            onClick={() => setTab(value)}
            className={cn(
              "-mb-px inline-flex items-center gap-1.5 border-b-2 px-3 py-2 text-sm",
              tab === value ? "border-primary font-medium text-foreground" : "border-transparent text-muted-foreground hover:text-foreground",
            )}
          >
            <Icon className="size-4" /> {label}
          </button>
        ))}
      </div>

      {tab === "graph" && (
        <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_380px]">
          <div className="space-y-4">
            <Card>
              <CardHeader className="pb-3">
                <CardTitle className="text-base">Steps</CardTitle>
                <CardDescription>Solid lines are the order you set. Dashed lines come from what each step reads and writes. Dotted lines come from a branch.</CardDescription>
              </CardHeader>
              <CardContent className="space-y-4">
                <div className="flex flex-wrap gap-1.5" aria-label="Add a step">
                  {NODE_TYPES.map((t) => (
                    <Button
                      key={t.type}
                      variant="outline"
                      size="sm"
                      title={t.hint}
                      onClick={() => {
                        const n = freshNode(t.type, spec.nodes.map((x) => x.name), selected ?? spec.nodes.at(-1)?.name);
                        update({ ...spec, nodes: [...spec.nodes, n] });
                        setSelected(n.name);
                      }}
                    >
                      <t.icon /> {t.label}
                    </Button>
                  ))}
                </div>
                <WorkflowCanvas spec={spec} analysis={analysis} selected={selected} onSelect={setSelected} status={tab === "graph" ? runStatus : undefined} />
                {(analysis?.external_inputs ?? []).length > 0 && (
                  <div className="text-xs text-muted-foreground">
                    Inputs read from outside this workflow:{" "}
                    {analysis!.external_inputs!.map((x, i) => (
                      <span key={`${x.node}-${x.ref}`}>
                        {i ? ", " : ""}
                        <Mono className="text-xs">{x.ref}</Mono> ({x.node})
                      </span>
                    ))}
                  </div>
                )}
              </CardContent>
            </Card>
            {!isNew && (
              <Card>
                <CardHeader className="pb-3">
                  <CardTitle className="flex items-center gap-2 text-base">
                    <Play className="size-4 text-primary" /> Run locally
                  </CardTitle>
                  <CardDescription>Runs the saved version on this machine, step by step, and keeps the run record.</CardDescription>
                </CardHeader>
                <CardContent className="flex flex-wrap items-end gap-3">
                  <div className="space-y-1.5">
                    <Label htmlFor="wf-bd">Business date</Label>
                    <Input id="wf-bd" type="date" value={businessDate} onChange={(e) => setBusinessDate(e.target.value)} />
                  </div>
                  <div className="space-y-1.5">
                    <Label htmlFor="wf-start">Start from</Label>
                    <NativeSelect id="wf-start" value={startAt} onChange={(e) => setStartAt(e.target.value)}>
                      <option value="">The first step</option>
                      {(analysis?.order ?? spec.nodes.map((n) => n.name)).map((n) => (
                        <option key={n}>{n}</option>
                      ))}
                    </NativeSelect>
                  </div>
                  <label className="flex items-center gap-2 pb-2 text-sm">
                    <Checkbox checked={ignoreWaits} onChange={(e) => setIgnoreWaits(e.target.checked)} /> Don't wait for inputs
                  </label>
                  <Button onClick={runNow} disabled={dirty || busy !== null}>
                    {busy === "run" ? <Loader2 className="animate-spin" /> : <Play />} Run now
                  </Button>
                  {dirty && <span className="pb-2 text-xs text-muted-foreground">Save the draft first.</span>}
                </CardContent>
              </Card>
            )}
          </div>
          {node ? (
            <NodeInspector
              key={node.name}
              domain={domain}
              spec={spec}
              node={node}
              objects={objects}
              models={models}
              groups={groupNames}
              onChange={(n) => update({ ...spec, nodes: spec.nodes.map((x) => (x.name === node.name ? n : x)) })}
              onRename={(to) => {
                const from = node.name;
                api
                  .renameWorkflowNode(domain, spec, from, to)
                  .then((r) => {
                    update(r.spec);
                    setSelected(to);
                  })
                  .catch(setError);
              }}
              onRemove={() => {
                update(removeNode(spec, node.name));
                setSelected(null);
              }}
            />
          ) : (
            <WorkflowSettings spec={spec} isNew={isNew} onChange={update} />
          )}
          {node && (
            <div className="xl:col-start-2">
              <Button variant="ghost" size="sm" onClick={() => setSelected(null)}>
                <Settings2 /> Workflow settings
              </Button>
            </div>
          )}
        </div>
      )}

      {tab === "yaml" && (
        <Card>
          <CardHeader className="pb-3">
            <CardTitle className="text-base">What is saved</CardTitle>
            <CardDescription>Generated from the forms; edit the graph and settings, not this text.</CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="max-h-[560px] overflow-auto rounded-md bg-muted p-4 font-mono text-xs">{preview?.yaml ?? detail.data?.yaml ?? ""}</pre>
          </CardContent>
        </Card>
      )}

      {tab === "runs" && (
        <div className="grid gap-6 xl:grid-cols-[260px_minmax(0,1fr)]">
          <Card className="p-2">
            {runs.length === 0 && !lastRun && <div className="p-3 text-sm text-muted-foreground">No runs yet.</div>}
            {[...(lastRun && !runs.some((r) => r.run_id === lastRun.run_id) ? [lastRun] : []), ...runs].map((r) => (
              <button
                key={r.run_id}
                onClick={() => setShownRun(r.run_id)}
                className={cn("flex w-full items-center justify-between rounded-md px-3 py-2 text-left text-sm hover:bg-muted", run?.run_id === r.run_id && "bg-muted")}
              >
                <span>
                  <span className="block">{r.business_date}</span>
                  <span className="block text-xs text-muted-foreground">{formatTime(r.started)}</span>
                </span>
                <Badge tone={RUN_STATUS[r.status].tone} dot>
                  {RUN_STATUS[r.status].label}
                </Badge>
              </button>
            ))}
          </Card>
          <Card>
            <CardContent className="pt-6">
              {run ? (
                <div className="space-y-4">
                  <WorkflowCanvas spec={spec} analysis={analysis} status={runStatus} />
                  <RunPanel run={run} />
                </div>
              ) : (
                <div className="text-sm text-muted-foreground">Run the workflow to see each step's result here.</div>
              )}
            </CardContent>
          </Card>
        </div>
      )}
    </div>
  );
}
