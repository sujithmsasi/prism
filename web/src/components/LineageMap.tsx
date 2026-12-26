// The lineage drawn as a map (D193): one column of boxes for each layer, left to right, and a line from each table to
// the ones that read it. Every box has a fixed height, so the lines need no measuring.
import { useMemo } from "react";
import type { LineageLayer, LineageTable, ValueKind } from "@/api";
import { cn } from "@/lib/utils";

export const LAYER_LABEL: Record<LineageLayer, string> = {
  source: "Source",
  staging: "Staging",
  datalake: "Datalake",
  base_copy: "Base copy",
  base: "Base",
  master: "Master",
  mart: "Mart",
};
const LAYERS = Object.keys(LAYER_LABEL) as LineageLayer[];

const BOX = { width: 220, head: 46, row: 24, gapX: 60, gapY: 14, top: 30, pad: 2 };

export interface MapTable extends LineageTable {
  columns?: { name: string }[];
}

export interface MapLine {
  source: string;
  target: string;
  /** With columns shown, the line goes from column to column. */
  sourceColumn?: string;
  targetColumn?: string;
  kind?: ValueKind;
}

interface Placed {
  table: MapTable;
  x: number;
  y: number;
  height: number;
}

/** Where each box goes. A table sits near the ones it reads, so that fewer lines cross. */
export function layoutMap(tables: MapTable[], lines: MapLine[]): { boxes: Map<string, Placed>; layers: LineageLayer[]; width: number; height: number } {
  const layers = LAYERS.filter((l) => tables.some((t) => t.layer === l));
  const boxes = new Map<string, Placed>();
  let height = 0;
  layers.forEach((layer, i) => {
    const wanted = (t: MapTable) => {
      const ys = lines.filter((l) => l.target === t.id && boxes.has(l.source)).map((l) => boxes.get(l.source)!.y);
      return ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : Number.MAX_SAFE_INTEGER;
    };
    let y = BOX.top;
    const here = tables.filter((t) => t.layer === layer).map((t) => ({ t, at: wanted(t) }));
    for (const { t } of here.sort((a, b) => a.at - b.at)) {
      const h = BOX.head + (t.columns?.length ? t.columns.length * BOX.row + 6 : 0);
      boxes.set(t.id, { table: t, x: BOX.pad + i * (BOX.width + BOX.gapX), y, height: h });
      y += h + BOX.gapY;
    }
    height = Math.max(height, y);
  });
  return { boxes, layers, width: layers.length * (BOX.width + BOX.gapX) - BOX.gapX + 2 * BOX.pad, height };
}

function endY(box: Placed, column?: string): number {
  const i = column ? (box.table.columns ?? []).findIndex((c) => c.name === column) : -1;
  return i < 0 ? box.y + BOX.head / 2 : box.y + BOX.head + i * BOX.row + BOX.row / 2;
}

export function LineageMap({ tables, lines, selected, selectedColumn, hrefFor }: {
  tables: MapTable[];
  lines: MapLine[];
  selected?: string | null;
  selectedColumn?: string | null;
  hrefFor: (table: string, column?: string) => string;
}) {
  const { boxes, layers, width, height } = useMemo(() => layoutMap(tables, lines), [tables, lines]);
  return (
    <div className="overflow-x-auto p-4">
      <div className="relative" style={{ width, height }} role="group" aria-label="Lineage map">
        {layers.map((l, i) => (
          <div key={l} className="absolute top-0 text-xs font-medium uppercase tracking-wider text-muted-foreground" style={{ left: BOX.pad + i * (BOX.width + BOX.gapX) }}>
            {LAYER_LABEL[l]}
          </div>
        ))}
        <svg width={width} height={height} className="pointer-events-none absolute inset-0" aria-hidden>
          {lines.map((l, i) => {
            const a = boxes.get(l.source);
            const b = boxes.get(l.target);
            if (!a || !b || a === b) return null;
            const x1 = a.x + BOX.width;
            const x2 = b.x;
            const y1 = endY(a, l.sourceColumn);
            const y2 = endY(b, l.targetColumn);
            const bend = Math.max(30, (x2 - x1) / 2);
            const near = selected && (l.source === selected || l.target === selected);
            return (
              <path
                key={i}
                d={`M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`}
                fill="none"
                stroke={near || selectedColumn ? "var(--primary)" : "var(--input)"}
                strokeWidth={1.5}
                strokeDasharray={l.kind && !["copy", "rename"].includes(l.kind) ? "5 3" : undefined}
              />
            );
          })}
        </svg>
        {[...boxes.values()].map(({ table: t, x, y, height: h }) => (
          <div
            key={t.id}
            className={cn("absolute overflow-hidden rounded-lg border bg-card shadow-xs", t.id === selected ? "border-primary ring-1 ring-primary" : "border-input", t.problem && "border-warning")}
            style={{ left: x, top: y, width: BOX.width, height: h }}
          >
            <a href={hrefFor(t.id)} className="block px-2.5 text-foreground hover:bg-accent hover:no-underline" style={{ height: BOX.head, paddingTop: 6 }} title={t.problem ?? t.description ?? t.name}>
              <div className="truncate font-mono text-xs font-medium">{t.name}</div>
              <div className="truncate text-[11px] text-muted-foreground">
                {t.system ?? (t.status === "draft" ? "Draft model" : "Model")}
                {t.problem ? " · not followed" : ` · ${t.column_count} column${t.column_count === 1 ? "" : "s"}`}
              </div>
            </a>
            {t.columns?.map((c) => (
              <a
                key={c.name}
                href={hrefFor(t.id, c.name)}
                title={c.name}
                className={cn("block truncate border-t px-2.5 font-mono text-[11px] leading-6 text-foreground hover:bg-accent hover:no-underline", t.id === selected && c.name === selectedColumn && "bg-info-soft font-medium text-primary")}
                style={{ height: BOX.row }}
              >
                {c.name}
              </a>
            ))}
          </div>
        ))}
      </div>
    </div>
  );
}
