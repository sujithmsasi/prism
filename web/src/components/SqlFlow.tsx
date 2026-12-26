// How the rows of a model flow through its SQL (D197): its inputs on the left, each part of the SQL, and the result on
// the right. A line goes from each table to the part that reads it. The size of a box is worked out from its text, so
// nothing is measured on the page. A box names the columns its table is joined on, can be moved, and in a visual
// mapping a line pulled from one input to another makes a join (D226).
import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent, type MouseEvent as ReactMouseEvent } from "react";
import { Database, Filter, GitMerge, Layers, Table2, Undo2 } from "lucide-react";
import type { ModelInput, SqlBlockView } from "@/api";
import { cn } from "@/lib/utils";

const BOX = { width: 178, maxWidth: 340, height: 52, note: 15, gapX: 40, gapY: 14, pass: 18, pad: 4 };
const NOTES = 3; // lines of join columns in a box; the rest is counted in the last line
const LETTER = { title: 7.3, small: 5.8, around: 50 }; // widths in px of the two letter sizes, and of the icon and the edges

export interface FlowNode {
  id: string;
  title: string;
  detail: string;
  reads: { id: string; role: string }[];
  kind: "input" | "stack" | "join" | "pick" | "result";
  /** The columns this table is joined on, one condition a line. */
  notes?: string[];
}

/** The join conditions as lines of a box: "on" for the first, "and" for the others. */
export const joinNotes = (conditions: string[]): string[] => conditions.map((c, i) => `${i ? "and" : "on"} ${c}`);

const shownNotes = (n: FlowNode): string[] => {
  const notes = n.notes ?? [];
  return notes.length > NOTES ? [...notes.slice(0, NOTES - 1), `and ${notes.length - NOTES + 1} more`] : notes;
};
const heightOf = (n: FlowNode) => BOX.height + shownNotes(n).length * BOX.note;
const widthOf = (nodes: FlowNode[]) => {
  const longest = Math.max(0, ...nodes.flatMap((n) => [n.title.length * LETTER.title, n.detail.length * LETTER.small, ...shownNotes(n).map((t) => t.length * LETTER.small)]));
  return Math.round(Math.min(BOX.maxWidth, Math.max(BOX.width, longest + LETTER.around)));
};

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
  const joined = new Map<string, string[]>(); // a table -> the conditions of each join that brings it in
  for (const j of blocks.flatMap((b) => b.parts.flatMap((p) => p.joins))) {
    const conditions = j.on.length ? j.on.map((c) => c.text) : j.using.length ? [`the same ${j.using.join(", ")}`] : [];
    if (j.id && conditions.length) joined.set(j.id, [...(joined.get(j.id) ?? []), ...joinNotes(conditions)]);
  }
  return [
    ...inputs.map((i): FlowNode => ({
      id: `input:${i.alias}`, title: i.alias, detail: read.has(`input:${i.alias}`) ? i.ref : `${i.ref} · not used`, reads: [], kind: "input",
      notes: joined.get(`input:${i.alias}`) ?? [],
    })),
    ...blocks.map((b): FlowNode => ({
      id: b.id,
      title: b.id === "result" ? model || "Result" : b.name,
      detail: whatItDoes(b),
      reads: b.reads,
      kind: b.id === "result" ? "result" : b.parts.length > 1 ? "stack" : b.parts[0]?.joins.length ? "join" : "pick",
      notes: joined.get(b.id) ?? [],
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
export function layoutFlow(nodes: FlowNode[]): { spots: Map<string, Spot>; lines: FlowLine[]; width: number; height: number; box: { width: number }; heights: Map<string, number> } {
  const level = new Map<string, number>();
  const by = new Map(nodes.map((n) => [n.id, n]));
  const wide = widthOf(nodes);
  const heights = new Map(nodes.map((n) => [n.id, heightOf(n)]));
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
  for (const n of nodes) columns[level.get(n.id)!].push({ id: n.id, height: heights.get(n.id)!, from: [] });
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
      if (by.has(c.id)) spots.set(c.id, { x: BOX.pad + l * (wide + BOX.gapX), y });
      free = y + c.height + BOX.gapY;
    }
    height = Math.max(height, free - BOX.gapY + BOX.pad);
  });
  const lines = links.map(({ passes, ...l }) => ({
    ...l, via: passes.map((id, i) => ({ x: BOX.pad + (level.get(l.source)! + 1 + i) * (wide + BOX.gapX), y: middle.get(id)! })),
  }));
  return { spots, lines, width: columns.length * (wide + BOX.gapX) - BOX.gapX + 2 * BOX.pad, height, box: { width: wide }, heights };
}

/** A line from the right edge of one box to the left edge of another. `a` and `b` are the middles of those edges. */
function path(a: Spot, b: Spot, via: Spot[], wide: number): string {
  let at = a;
  let d = `M ${at.x} ${at.y}`;
  for (const [i, next] of [...via, { x: b.x - 2, y: b.y }].entries()) {
    const bend = (next.x - at.x) / 2;
    d += ` C ${at.x + bend} ${at.y}, ${next.x - bend} ${next.y}, ${next.x} ${next.y}`;
    at = next;
    if (i < via.length) d += ` L ${(at = { x: next.x + wide, y: next.y }).x} ${at.y}`;
  }
  return d;
}

const ICON = { input: Database, stack: Layers, join: GitMerge, pick: Filter, result: Table2 };

type Pull = { from: string; x: number; y: number; moved: boolean; armed: boolean };

/** `onSelect`: a click on a box. `onLink`: a line was drawn from the dot of one input to another input; it gets the
 *  names of the two. Where a person moved a box is kept only while the picture has the same boxes. */
export function SqlFlow({ nodes, selected, onSelect, onLink, label = "Flow of the SQL" }: {
  nodes: FlowNode[];
  selected?: string;
  onSelect?: (id: string) => void;
  onLink?: (from: string, to: string) => void;
  label?: string;
}) {
  const { spots, lines, width, height, box, heights } = useMemo(() => layoutFlow(nodes), [nodes]);
  const [moved, setMoved] = useState<Record<string, Spot>>({});
  const [pull, setPull] = useState<Pull | null>(null);
  const drag = useRef<{ id: string; x: number; y: number; from: Spot; moved: boolean } | null>(null);
  const dragged = useRef(false); // the click that ends a move must not open the box
  const linked = useRef<string | null>(null); // the box a line was just let go on: the click that follows is not a new line
  const canvas = useRef<HTMLDivElement>(null);
  const ids = nodes.map((n) => n.id).join("|");
  useEffect(() => {
    setMoved({});
    setPull(null); // a line from a box that may be gone
  }, [ids]);

  const at = (id: string): Spot => moved[id] ?? spots.get(id)!;
  const tall = (id: string) => heights.get(id) ?? BOX.height;
  const title = (id: string) => nodes.find((n) => n.id === id)?.title ?? id;
  const here = (e: { clientX: number; clientY: number }): Spot => {
    const r = canvas.current?.getBoundingClientRect();
    return { x: e.clientX - (r?.left ?? 0), y: e.clientY - (r?.top ?? 0) };
  };

  useEffect(() => {
    const move = (e: MouseEvent) => {
      const d = drag.current;
      if (d) {
        const dx = e.clientX - d.x;
        const dy = e.clientY - d.y;
        if (!d.moved && Math.hypot(dx, dy) < 4) return;
        d.moved = true;
        setMoved((m) => ({ ...m, [d.id]: { x: Math.max(0, d.from.x + dx), y: Math.max(0, d.from.y + dy) } }));
      } else setPull((p) => (p ? { ...p, ...here(e), moved: true } : p));
    };
    const up = () => {
      dragged.current = !!drag.current?.moved;
      drag.current = null;
      setPull((p) => (p && !p.moved ? { ...p, armed: true } : null)); // let go on no input: the line is dropped
    };
    const key = (e: KeyboardEvent) => e.key === "Escape" && setPull(null);
    const down = () => (linked.current = null);
    window.addEventListener("mousedown", down, true);
    window.addEventListener("mousemove", move);
    window.addEventListener("mouseup", up);
    window.addEventListener("keydown", key);
    return () => {
      window.removeEventListener("mousedown", down, true);
      window.removeEventListener("mousemove", move);
      window.removeEventListener("mouseup", up);
      window.removeEventListener("keydown", key);
    };
  }, []);

  const pulling = pull && spots.has(pull.from) ? pull : null;
  const link = (to: FlowNode) => {
    if (!pulling || !onLink || to.kind !== "input" || to.id === pulling.from) return false;
    onLink(title(pulling.from), to.title);
    setPull(null);
    return true;
  };
  /** Did a line end on this box a moment ago? Then the click that comes with letting go is not a new line. */
  const ended = (id: string) => {
    const was = linked.current;
    linked.current = null;
    return was === id;
  };
  /** The mouse is let go on a box or its dot at the end of a pull. */
  const drop = (to: FlowNode) => {
    if (pulling?.moved && link(to)) linked.current = to.id;
  };
  const far = Object.entries(moved).reduce((m, [id, s]) => ({ x: Math.max(m.x, s.x + box.width + BOX.pad), y: Math.max(m.y, s.y + tall(id) + BOX.pad) }), { x: width, y: height });
  const start = (id: string): Spot => ({ x: at(id).x + box.width, y: at(id).y + tall(id) / 2 });
  return (
    <div className="space-y-1.5">
      <div className="overflow-x-auto rounded-lg border bg-muted/30 p-3">
        <div ref={canvas} className="relative select-none" style={{ width: far.x, height: far.y }} role="group" aria-label={label}>
          <svg width={far.x} height={far.y} className="pointer-events-none absolute inset-0" aria-hidden>
            <defs>
              <marker id="sql-flow-arrow" viewBox="0 0 10 10" refX="8" refY="5" markerWidth="7" markerHeight="7" orient="auto">
                <path d="M0,0 L10,5 L0,10 z" fill="context-stroke" />
              </marker>
            </defs>
            {lines.map((l) => {
              const near = l.source === selected || l.target === selected;
              const end = { x: at(l.target).x, y: at(l.target).y + tall(l.target) / 2 };
              return (
                <path
                  key={`${l.source}-${l.target}`}
                  data-line={`${l.source}>${l.target}`}
                  d={path(start(l.source), end, moved[l.source] || moved[l.target] ? [] : l.via, box.width)}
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
            const spot = at(n.id);
            const Icon = ICON[n.kind];
            const notes = shownNotes(n);
            const body = (
              <>
                <Icon className="mt-0.5 size-4 shrink-0 text-primary" />
                <span className="min-w-0">
                  <span className="block truncate font-mono text-xs font-medium">{n.title}</span>
                  <span className="block truncate text-[11px] text-muted-foreground">{n.detail}</span>
                  {notes.map((t, i) => <span key={i} className="block truncate text-[11px] leading-[15px] text-foreground/80">{t}</span>)}
                </span>
              </>
            );
            const target = !!pulling && !!onLink && n.kind === "input" && n.id !== pulling.from;
            const cls = cn(
              "absolute flex cursor-grab items-start gap-2 rounded-lg border px-2.5 py-2 text-left shadow-xs active:cursor-grabbing",
              n.kind === "input" ? "bg-muted" : "bg-card",
              n.id === selected && "border-primary ring-1 ring-primary",
              target && "border-primary border-dashed",
            );
            const place = { left: spot.x, top: spot.y, width: box.width, height: tall(n.id) };
            const hover = [`${n.title}: ${n.detail}`, ...(n.notes ?? [])].join("\n");
            const down = (e: ReactMouseEvent) => {
              dragged.current = false;
              if (e.button === 0 && !pulling) drag.current = { id: n.id, x: e.clientX, y: e.clientY, from: spot, moved: false };
            };
            const click = () => {
              if (dragged.current) return void (dragged.current = false);
              if (ended(n.id)) return;
              if (!link(n)) onSelect?.(n.id);
            };
            return (
              <div key={n.id}>
                {onSelect ? (
                  <button type="button" onMouseDown={down} onMouseUp={() => drop(n)} onClick={click} aria-pressed={n.id === selected} title={hover}
                    className={cn(cls, "transition-colors hover:border-primary/60")} style={place}>{body}</button>
                ) : (
                  // While a line is drawn, a box it can end on is a button, so the join can be made from the keyboard too.
                  <div onMouseDown={down} onMouseUp={() => drop(n)} onClick={click} title={hover} className={cls} style={place}
                    {...(target ? { role: "button", tabIndex: 0, "aria-label": `Join ${n.title} with ${title(pulling!.from)}`,
                      onKeyDown: (e: ReactKeyboardEvent) => (e.key === "Enter" || e.key === " ") && (e.preventDefault(), void link(n)) } : {})}>{body}</div>
                )}
                {onLink && n.kind === "input" && (
                  <button type="button" aria-label={`Draw a line from ${n.title}`} title="Pull a line from here to another input to join the two."
                    onMouseDown={(e) => { if (e.button === 0 && !target) setPull({ from: n.id, ...here(e), moved: false, armed: false }); }}
                    onMouseUp={() => drop(n)}
                    onClick={() => {
                      if (ended(n.id)) return;
                      if (!link(n)) setPull((p) => (p && p.from === n.id && p.armed ? p : { from: n.id, x: 0, y: 0, moved: false, armed: true }));
                    }}
                    className={cn("absolute size-3.5 cursor-crosshair rounded-full border-2 border-primary bg-card hover:bg-primary", pulling?.from === n.id && "bg-primary")}
                    style={{ left: spot.x + box.width - 7, top: spot.y + tall(n.id) / 2 - 7 }} />
                )}
              </div>
            );
          })}
          {pulling?.moved && (
            // The line that is being pulled. It is drawn after the boxes, so a box does not hide it.
            <svg width={far.x} height={far.y} className="pointer-events-none absolute inset-0" aria-hidden>
              <path data-line="pull" d={`M ${start(pulling.from).x} ${start(pulling.from).y} L ${pulling.x} ${pulling.y}`} fill="none" stroke="var(--primary)" strokeWidth={2} strokeDasharray="5 4" strokeLinecap="round" />
            </svg>
          )}
        </div>
      </div>
      {(pulling || Object.keys(moved).length > 0) && (
        <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
          {pulling && <span>Now click the input to join with {title(pulling.from)}, or let go of the line on it. Esc stops.</span>}
          {Object.keys(moved).length > 0 && (
            <button type="button" className="inline-flex cursor-pointer items-center gap-1 font-medium text-primary hover:underline" onClick={() => setMoved({})}>
              <Undo2 className="size-3.5" /> Put the boxes back
            </button>
          )}
        </div>
      )}
    </div>
  );
}
