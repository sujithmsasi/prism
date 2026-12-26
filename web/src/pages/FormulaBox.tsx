// A large box to write the formula of a worked-out column (D227). A click puts in a column of an input or a ready
// pattern, so the usual formulas need no SQL from memory. The box only edits text: core checks it at Verify.
import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Input, Textarea } from "@/components/ui/input";

type Span = [number, number];

/** The text, what is marked in it (`sel`), and the places of a pattern that still wait for a value (`open`). */
export interface Formula {
  text: string;
  sel: Span;
  open: Span[];
}

export interface Pattern {
  label: string;
  help: string;
  /** `{name}` is a place to fill. `{*name}` is the one that takes the text a person marked. */
  shape: string;
}

export const PATTERNS: Pattern[] = [
  { label: "If and else", help: "Gives one value when a condition is true, and another value when it is not.", shape: "CASE WHEN {condition} THEN {*value} ELSE {other_value} END" },
  { label: "First value that is not blank", help: "Takes the first value, and the next one when the first is blank.", shape: "COALESCE({*value}, {other_value})" },
  { label: "Round", help: "Rounds a number to two places after the point.", shape: "ROUND({*number}, 2)" },
  { label: "Join text", help: "Puts two texts together, with a space between them.", shape: "{*text} || ' ' || {other_text}" },
];

export const startFormula = (text: string): Formula => ({ text, sel: [text.length, text.length], open: [] });

/** The open places after `piece` took the place of the marked text: the ones it covered are gone, later ones move. */
function moved(f: Formula, piece: string): Span[] {
  const [from, to] = f.sel;
  const by = piece.length - (to - from);
  return f.open.filter(([s, e]) => e <= from || s >= to).map(([s, e]): Span => (s >= to ? [s + by, e + by] : [s, e]));
}

/** The formula after a person typed in the box. The open places that the typing did not touch stay, and move with the
 *  text. A place that was typed in, or next to, is a place no more. */
export function typed(f: Formula, text: string): Formula {
  const most = Math.min(f.text.length, text.length);
  let from = 0;
  while (from < most && f.text[from] === text[from]) from++;
  let same = 0; // letters that are the same at the end
  while (same < most - from && f.text[f.text.length - 1 - same] === text[text.length - 1 - same]) same++;
  const to = f.text.length - same;
  const end = text.length - same;
  const by = end - to;
  const open = f.open.filter(([s, e]) => e < from || s > to).map(([s, e]): Span => (s > to ? [s + by, e + by] : [s, e]));
  return { text, sel: [end, end], open };
}

/** The open place to go to next: the first one after the cursor, and then the first one of all. */
export const nextPlace = (f: Formula): Span | null => f.open.find(([s]) => s >= f.sel[1]) ?? f.open[0] ?? null;

/** A column or a value put in where the cursor is. After it, the next open place of a pattern is marked. */
export function putIn(f: Formula, piece: string): Formula {
  const [from, to] = f.sel;
  const end = from + piece.length;
  const filled = f.open.some(([s, e]) => s === from && e === to);
  const open = moved(f, piece);
  const next = filled ? open.find(([s]) => s >= end) : undefined;
  return { text: f.text.slice(0, from) + piece + f.text.slice(to), sel: next ?? [end, end], open };
}

/** A ready pattern put in where the cursor is. It goes round the marked text, and its first open place is marked. */
export function putPattern(f: Formula, pattern: Pattern): Formula {
  const [from, to] = f.sel;
  const marked = f.text.slice(from, to);
  const places: Span[] = [];
  let piece = "";
  for (const part of pattern.shape.split(/(\{\*?[a-z_]+\})/)) {
    const place = /^\{(\*?)([a-z_]+)\}$/.exec(part);
    if (!place) piece += part;
    else if (place[1] && marked) piece += marked;
    else {
      places.push([from + piece.length, from + piece.length + place[2].length]);
      piece += place[2];
    }
  }
  const end = from + piece.length;
  const open = [...moved(f, piece), ...places].sort((a, b) => a[0] - b[0]);
  return { text: f.text.slice(0, from) + piece + f.text.slice(to), sel: places[0] ?? [end, end], open };
}

export interface FormulaInput {
  alias: string;
  ref: string;
  columns: string[];
  /** Is the input in the mapping? The columns of an input that is not joined cannot be used. */
  joined: boolean;
}

export function FormulaBox({ name, expr, total, inputs, onUse, onClose }: {
  name: string;
  expr: string;
  /** What the total of the column is called on the page, when it has one. */
  total?: string;
  inputs: FormulaInput[];
  onUse: (expr: string) => void;
  onClose: () => void;
}) {
  const [f, setF] = useState(() => startFormula(expr));
  const [placed, setPlaced] = useState(0);
  const [search, setSearch] = useState("");
  const box = useRef<HTMLTextAreaElement>(null);
  useEffect(() => {
    const key = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [onClose]);
  // After a click on a column or a pattern, the cursor goes back into the text, on the next place to fill.
  useLayoutEffect(() => {
    box.current?.focus();
    box.current?.setSelectionRange(f.sel[0], f.sel[1]);
  }, [placed]); // eslint-disable-line react-hooks/exhaustive-deps
  // What is marked is read from the text box at the click: a move of the cursor does not always tell the page.
  const now = (): Formula => ({ ...f, sel: box.current ? [box.current.selectionStart, box.current.selectionEnd] : f.sel });
  const place = (next: Formula) => {
    setF(next);
    setPlaced((n) => n + 1);
  };
  const wanted = search.trim().toLowerCase();
  const title = `Formula of ${name || "the column"}`;
  return (
    <div className="fixed inset-0 z-50 m-0! flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={title}>
      <div className="absolute inset-0 bg-black/50" />
      <div className="relative flex max-h-[90vh] w-full max-w-5xl flex-col rounded-xl border bg-background shadow-2xl">
        <div className="flex items-center justify-between gap-3 border-b px-5 py-3">
          <div className="text-base font-semibold">Formula of <span className="font-mono">{name || "the column"}</span></div>
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close"><X /></Button>
        </div>
        <div className="grid min-h-0 flex-1 gap-5 overflow-auto p-5 md:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
          <div className="space-y-3">
            <Textarea
              ref={box}
              value={f.text}
              onChange={(e) => setF(typed(f, e.target.value))}
              onKeyDown={(e) => {
                // Tab goes to the next open place of a pattern. With none left, it leaves the box as it always does.
                const next = e.key === "Tab" && !e.shiftKey ? nextPlace(now()) : null;
                if (!next) return;
                e.preventDefault();
                place({ ...f, sel: next });
              }}
              rows={9}
              spellCheck={false}
              className="font-mono text-sm"
              aria-label="Formula"
              placeholder="For example: txn.amount - txn.fee"
            />
            {f.open.length > 0 && (
              <p className="text-xs text-warning" role="status">Still to fill: {f.open.map(([s, e]) => f.text.slice(s, e)).join(", ")}. Press Tab to go to the next one.</p>
            )}
            {total && <p className="text-xs text-muted-foreground">The total ({total}) is taken of this formula. Write the formula for one row.</p>}
            <div className="space-y-1.5">
              <div className="text-sm font-medium">Ready patterns</div>
              <p className="text-xs text-muted-foreground">Mark a part of the formula first to put the pattern round it. Then click a column to fill each open place.</p>
              <ul className="space-y-1.5">
                {PATTERNS.map((p) => (
                  <li key={p.label} className="flex flex-wrap items-center gap-x-3 gap-y-1">
                    <Button size="sm" variant="outline" className="w-56 justify-start" onClick={() => place(putPattern(now(), p))}>{p.label}</Button>
                    <span className="text-xs text-muted-foreground">{p.help}</span>
                  </li>
                ))}
              </ul>
            </div>
          </div>
          <div className="min-h-0 space-y-2">
            <div className="text-sm font-medium">Columns of the inputs</div>
            <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search" className="h-8 text-xs" aria-label="Search the columns" />
            <div className="max-h-[52vh] space-y-3 overflow-auto rounded-lg border p-3">
              {inputs.map((i) => {
                const columns = i.columns.filter((c) => !wanted || `${i.alias}.${c}`.toLowerCase().includes(wanted));
                return (
                  <div key={i.alias} className="space-y-1">
                    <div className="text-xs"><span className="font-mono font-medium">{i.alias}</span> <span className="text-muted-foreground">{i.ref}</span></div>
                    {!i.joined && <p className="text-xs text-warning">Join {i.alias} first. Then its columns can be used.</p>}
                    <div className="flex flex-wrap gap-1">
                      {columns.map((c) => (
                        <button key={c} type="button" disabled={!i.joined} aria-label={`Put in ${i.alias}.${c}`} onClick={() => place(putIn(now(), `${i.alias}.${c}`))}
                          className="cursor-pointer rounded border bg-muted/50 px-1.5 py-0.5 font-mono text-xs hover:border-primary hover:bg-primary/10 disabled:cursor-not-allowed disabled:opacity-50">
                          {c}
                        </button>
                      ))}
                      {!columns.length && <span className="text-xs text-muted-foreground">No column with this name.</span>}
                    </div>
                  </div>
                );
              })}
            </div>
          </div>
        </div>
        <div className="flex flex-wrap items-center justify-between gap-3 border-t px-5 py-3">
          <span className="text-xs text-muted-foreground">Verify checks the formula on the data.</span>
          <div className="flex gap-2">
            <Button variant="outline" onClick={onClose}>Cancel</Button>
            <Button disabled={f.open.length > 0} title={f.open.length ? "Fill the open places of the pattern first." : undefined} onClick={() => { onUse(f.text.trim()); onClose(); }}>Use this formula</Button>
          </div>
        </div>
      </div>
    </div>
  );
}
