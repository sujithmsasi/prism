import { useMemo, useRef, useState, type ReactNode } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";

const STEP = 50;

export interface Row<T> {
  item: T;
  index: number;
}

interface Props<T> {
  items: T[];
  /** What the find box looks at. */
  text: (item: T) => string;
  /** Names the list for a screen reader, such as "columns of phone". */
  what: string;
  /** Rows to show in any case, such as one with a problem. */
  always?: (index: number) => boolean;
  /** Buttons for the rows found, shown while the find box has text. */
  actions?: (found: number[]) => ReactNode;
  children: (rows: Row<T>[]) => ReactNode;
}

/** A long list of columns, 50 at a time, with a box to find one. A JSON record can have a thousand of them, and drawing
 * every row makes each key press slow (D178). Rows added on this page are shown in any case, and the rows found stay the
 * same while a person edits them. A short list has no box. */
export function LongList<T>({ items, text, what, always, actions, children }: Props<T>) {
  const [find, setFind] = useState("");
  const [most, setMost] = useState(STEP);
  const first = useRef(items.length);
  const found = useMemo(() => {
    const wanted = find.trim().toLowerCase();
    return items.flatMap((item, i) => (!wanted || text(item).toLowerCase().includes(wanted) ? [i] : []));
    // Not on every edit: a row must not vanish while its name is typed.
  }, [find, items.length]);
  const shown = new Set(found.slice(0, most));
  const rows = items
    .map((item, index) => ({ item, index }))
    .filter(({ index }) => shown.has(index) || index >= first.current || !!always?.(index));
  const n = (v: number) => v.toLocaleString();
  return (
    <>
      {items.length > STEP && (
        <div className="flex flex-wrap items-center gap-3 border-b px-4 py-2">
          <Input
            aria-label={`Find in ${what}`}
            className="h-8 w-64 text-xs"
            placeholder="Find by name or path"
            value={find}
            onChange={(e) => {
              setFind(e.target.value);
              setMost(STEP);
            }}
          />
          <span className="text-xs text-muted-foreground" role="status">
            {find.trim() ? `${n(found.length)} found. ` : ""}Showing {n(rows.length)} of {n(items.length)} columns
          </span>
          {most < found.length && (
            <>
              <Button variant="outline" size="sm" onClick={() => setMost(most + STEP)}>Show {STEP} more</Button>
              <Button variant="ghost" size="sm" onClick={() => setMost(Infinity)}>Show all</Button>
            </>
          )}
          {find.trim() !== "" && actions?.(found)}
        </div>
      )}
      {children(rows)}
    </>
  );
}
