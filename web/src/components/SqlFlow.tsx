// How the rows of a model flow through its SQL (D197): its inputs on the left, each part of the SQL, and the result on
// the right. A line goes from each table to the part that reads it. Boxes have a fixed size, so nothing is measured.
import { useMemo } from "react";
import { Database, Filter, GitMerge, Layers, Table2 } from "lucide-react";
import type { ModelInput, SqlBlockView } from "@/api";
import { cn } from "@/lib/utils";

const BOX = { width: 178, height: 52, gapX: 40, gapY: 14, pass: 18, pad: 4 };

export interface FlowNode {
  id: string;
  title: string;
  detail: string;
  reads: { id: string; role: string }[];
  kind: "input" | "stack" | "join" | "pick" | "result";
}

const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;

/** What a part of the SQL does, in a few words. */
export function whatItDoes(block: SqlBlockView): string {
  const out: string[] = [];
  const one = block.parts.length === 1 ? block.parts[0] : null;
  if (!one) {
    const stacks = block.stacked_by.every((s) => s.startsWith("UNION"));
    out.push(`${stacks ? "Stacks" : "Compares"} ${plural(block.parts.length, "part")}`);
    if (stacks && block.stacked_by.some((s) => s === "UNION")) out.push("removes repeated rows");
  } else {
    if (one.joins.length) out.push(`Joins ${plural(one.joins.length + 1, "table")}`);
    if (one.filters.length) out.push(plural(one.filters.length, "filter"));
    const has = (what: string) => one.rest.some((r) => r.what === what);
    if (has("group_by")) out.push("groups rows");
    if (has("distinct")) out.push("removes repeated rows");
    if (has("having") || has("qualify")) out.push("keeps chosen rows");
    const all = one.columns.some((c) => c.kind === "all");
    const named = one.columns.filter((c) => c.kind !== "all").length;
    out.push(all ? (named ? `all columns and ${named} more` : "all columns") : plural(named, "column"));
  }
  const text = out.join(" · ");
  return text[0].toUpperCase() + text.slice(1);
}

export function flowNodes(inputs: ModelInput[], blocks: SqlBlockView[], model: string): FlowNode[] {
  const read = new Set(blocks.flatMap((b) => b.reads.map((r) => r.id)));
  return [
    ...inputs.map((i): FlowNode => ({
      id: `input:${i.alias}`, title: i.alias, detail: read.has(`input:${i.alias}`) ? i.ref : `${i.ref} · not used`, reads: [], kind: "input",
    })),
    ...blocks.map((b): FlowNode => ({
      id: b.id,
      title: b.id === "result" ? model || "Result" : b.name,
      detail: whatItDoes(b),
      reads: b.reads,
      kind: b.id === "result" ? "result" : b.parts.length > 1 ? "stack" : b.parts[0]?.joins.length ? "join" : "pick",
    })),
  ];
}

export interface Spot {
  x: number;
  y: number;
}

export interface FlowLine {
  source: string;
  target: string;
  role: string;
  /** Where the line passes the columns between its two boxes, so that it never runs behind a box. */
  via: Spot[];
}

/** Left to right: a part sits after everything it reads, and an input just before the first part that reads it. */
export function layoutFlow(nodes: FlowNode[]): { spots: Map<string, Spot>; lines: FlowLine[]; width: number; height: number } {
  const level = new Map<string, number>();
  const by = new Map(nodes.map((n) => [n.id, n]));
  const inputs = nodes.filter((n) => n.kind === "input");
  inputs.forEach((n) => level.set(n.id, 0));
  // Core lists each block after the ones it reads, so one pass is enough.
  for (const n of nodes) if (n.kind !== "input") level.set(n.id, 1 + Math.max(0, ...n.reads.map((r) => level.get(r.id) ?? 0)));
  for (const n of inputs) {
    const readers = nodes.filter((o) => o.reads.some((r) => r.id === n.id)).map((o) => level.get(o.id)!);
    if (readers.length) level.set(n.id, Math.min(...readers) - 1);
  }
  type Cell = { id: string; height: number; from: string[] };
  const columns: Cell[][] = Array.from({ length: Math.max(0, ...level.values()) + 1 }, () => []);
  for (const n of nodes) columns[level.get(n.id)!].push({ id: n.id, height: BOX.height, from: [] });
  const cellOf = (id: string) => columns.flat().find((c) => c.id === id)!;
  const links = nodes.flatMap((n) => n.reads.filter((r) => by.has(r.id)).map((r) => {
    const passes: string[] = [];
    let last = r.id;
    for (let l = level.get(r.id)! + 1; l < level.get(n.id)!; l++) {
      const id = `${r.id}>${n.id}@${l}`;
      columns[l].push({ id, height: BOX.pass, from: [last] });
      passes.push(id);
      last = id;
    }
    cellOf(n.id).from.push(last);
    return { source: r.id, target: n.id, role: r.role, passes };
  }));
  const middle = new Map<string, number>();
  const spots = new Map<string, Spot>();
  let height = 0;
  columns.forEach((cells, l) => {
    const wanted = (c: Cell) => (c.from.length ? c.from.reduce((sum, id) => sum + (middle.get(id) ?? 0), 0) / c.from.length : -1);
    let free = BOX.pad;
    for (const { c, at } of cells.map((c) => ({ c, at: wanted(c) })).sort((a, b) => a.at - b.at)) {
      const y = Math.max(free, at - c.height / 2);
      middle.set(c.id, y + c.height / 2);
      if (by.has(c.id)) spots.set(c.id, { x: BOX.pad + l * (BOX.width + BOX.gapX), y });
      free = y + c.height + BOX.gapY;
    }
    height = Math.max(height, free - BOX.gapY + BOX.pad);
  });
  const lines = links.map(({ passes, ...l }) => ({
    ...l, via: passes.map((id, i) => ({ x: BOX.pad + (level.get(l.source)! + 1 + i) * (BOX.width + BOX.gapX), y: middle.get(id)! })),
  }));
  return { spots, lines, width: columns.length * (BOX.width + BOX.gapX) - BOX.gapX + 2 * BOX.pad, height };
}

function path(a: Spot, b: Spot, via: Spot[]): string {
  let at = { x: a.x + BOX.width, y: a.y + BOX.height / 2 };
  let d = `M ${at.x} ${at.y}`;
  for (const [i, next] of [...via, { x: b.x - 2, y: b.y + BOX.height / 2 }].entries()) {
    const bend = (next.x - at.x) / 2;
    d += ` C ${at.x + bend} ${at.y}, ${next.x - bend} ${next.y}, ${next.x} ${next.y}`;
    at = next;
    if (i < via.length) d += ` L ${(at = { x: next.x + BOX.width, y: next.y }).x} ${at.y}`;
  }
  return d;
}

const ICON = { input: Database, stack: Layers, join: GitMerge, pick: Filter, result: Table2 };

export function SqlFlow({ nodes, selected, onSelect }: { nodes: FlowNode[]; selected?: string; onSelect?: (id: string) => void }) {
  const { spots, lines, width, height } = useMemo(() => layoutFlow(nodes), [nodes]);
  return (
    <div className="overflow-x-auto rounded-lg border bg-muted/30 p-3">
      <div className="relative" style={{ width, height }} role="group" aria-label="Flow of the SQL">
        <svg width={width} height={height} className="pointer-events-none absolute inset-0" aria-hidden>
          <defs>
            <marker id="sql-flow-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
              <path d="M0,0 L10,5 L0,10 z" fill="context-stroke" />
            </marker>
          </defs>
          {lines.map((l) => {
            const near = l.source === selected || l.target === selected;
            return (
              <path
                key={`${l.source}-${l.target}`}
                d={path(spots.get(l.source)!, spots.get(l.target)!, l.via)}
                fill="none"
                stroke={near ? "var(--primary)" : "var(--muted-foreground)"}
                strokeOpacity={near ? 1 : 0.5}
                strokeWidth={1.5}
                strokeDasharray={l.role === "check" ? "5 3" : undefined}
                markerEnd="url(#sql-flow-arrow)"
              />
            );
          })}
        </svg>
        {nodes.map((n) => {
          const at = spots.get(n.id)!;
          const Icon = ICON[n.kind];
          const body = (
            <>
              <Icon className="mt-0.5 size-4 shrink-0 text-primary" />
              <span className="min-w-0">
                <span className="block truncate font-mono text-xs font-medium">{n.title}</span>
                <span className="block truncate text-[11px] text-muted-foreground">{n.detail}</span>
              </span>
            </>
          );
          const box = cn(
            "absolute flex items-start gap-2 rounded-lg border px-2.5 py-2 text-left shadow-xs",
            n.kind === "input" ? "bg-muted" : "bg-card",
            n.id === selected && "border-primary ring-1 ring-primary",
          );
          const place = { left: at.x, top: at.y, width: BOX.width, height: BOX.height };
          return onSelect ? (
            <button key={n.id} type="button" onClick={() => onSelect(n.id)} aria-pressed={n.id === selected} title={`${n.title}: ${n.detail}`}
              className={cn(box, "cursor-pointer transition-colors hover:border-primary/60")} style={place}>{body}</button>
          ) : (
            <div key={n.id} title={`${n.title}: ${n.detail}`} className={box} style={place}>{body}</div>
          );
        })}
      </div>
    </div>
  );
}
