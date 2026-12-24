// A failed worked example: each expected row with the row the model gave below it, and the wrong values marked (D203).
// Core pairs the rows and finds what differs. Only the columns that the example tests show, until a person asks for all.
import { useState } from "react";
import type { ExampleCompare } from "@/api";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const MOST = 8;
const said = (v: unknown) => (v === null || v === undefined ? "blank" : v === "" ? "empty text" : typeof v === "object" ? JSON.stringify(v) : String(v));
const names = (rows: (Record<string, unknown> | null)[]) => [...new Set(rows.flatMap((r) => Object.keys(r ?? {})))];

export function ExampleDiff({ name, compare, tested = names(compare.map((c) => c.expected)), total = compare.length, about }: { name: string; compare: ExampleCompare[]; tested?: string[]; total?: number; about?: string | null }) {
  const [all, setAll] = useState(false);
  const every = [...new Set([...tested, ...names(compare.map((c) => c.closest))])];
  const wrong = tested.filter((c) => compare.some((x) => x.differs.some((d) => d.column === c)));
  const few = tested.length <= MOST ? tested : [...wrong, ...tested.filter((c) => !wrong.includes(c))].slice(0, Math.max(MOST, wrong.length));
  const columns = all ? every : few;
  const [missing, extra] = [compare.some((c) => !c.closest), compare.some((c) => !c.expected)];
  return (
    <div className="space-y-1.5 text-xs" aria-label={`What differs for ${name}`}>
      <div className="space-y-0.5 text-foreground/80">
        {about && <p><b className="font-medium">What it tests:</b> {about}</p>}
        <p>This test runs your SQL on a few input rows written for the test, not on your data. Then it compares the rows that come out with the rows it expects.</p>
        {missing && <p><b className="font-medium">Missing row:</b> the test expects it, and the SQL did not give it.</p>}
        {extra && <p><b className="font-medium">Extra row:</b> the SQL gave it, and the test does not expect it.</p>}
        <p>If the test is right, correct the SQL. If the SQL is right, the test is out of date.</p>
      </div>
      <div className="max-h-96 overflow-auto rounded-md border bg-card">
        <table className="w-full">
          <thead className="sticky top-0 bg-table-head text-left">
            <tr>
              <th className="px-3 py-1.5 font-medium text-muted-foreground">Row</th>
              {columns.map((c) => <th key={c} className={cn("px-3 py-1.5 font-mono font-medium", !tested.includes(c) && "text-muted-foreground")}>{c}</th>)}
            </tr>
          </thead>
          {compare.map((c, i) => (
            <tbody key={i} className="border-t-2">
              {c.expected && <Line label={c.closest ? "Test expects" : "Missing row"} row={c.expected} columns={columns} bad={!c.closest} />}
              {c.closest && <Line label={c.expected ? "SQL gave" : "Extra row"} row={c.closest} columns={columns} bad={!c.expected} wrong={c.differs.map((d) => d.column)} />}
            </tbody>
          ))}
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-2 text-muted-foreground">
        {total > compare.length && <span>{compare.length} of the {total} rows with a problem are shown.</span>}
        {!all && few.length < tested.length && <span>{few.length} of the {tested.length} tested columns are shown, the wrong ones first.</span>}
        {every.length > few.length && <Button size="sm" variant="ghost" onClick={() => setAll(!all)}>{all ? "Show only the tested columns" : `Show all ${every.length} columns`}</Button>}
      </div>
    </div>
  );
}

function Line({ label, row, columns, bad, wrong = [] }: { label: string; row: Record<string, unknown>; columns: string[]; bad: boolean; wrong?: string[] }) {
  return (
    <tr className={cn(bad && "bg-danger-soft/40")}>
      <th scope="row" className={cn("whitespace-nowrap px-3 py-1.5 text-left font-medium", bad ? "text-danger" : "text-muted-foreground")}>{label}</th>
      {columns.map((c) => {
        const off = wrong.includes(c);
        const quiet = row[c] === null || row[c] === undefined || row[c] === "";
        return (
          <td key={c} className={cn("whitespace-nowrap px-3 py-1.5 font-mono", off ? "bg-danger-soft font-semibold text-danger" : quiet && "text-muted-foreground")}>
            {c in row ? said(row[c]) : "not tested"}{off && " (wrong)"}
          </td>
        );
      })}
    </tr>
  );
}
