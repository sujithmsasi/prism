import { useState, type ReactNode } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { Button } from "@/components/ui/button";

/** With more tables than this on a page, each shows only its first line until a person opens it (D178). */
export const MANY_TABLES = 6;

/** The columns of one table, behind a button. `closed` is how it starts; a problem inside keeps it open. */
export function useFold(table: string, columns: number, closed: boolean, problem = false): { open: boolean; toggle: ReactNode } {
  const [folded, setFolded] = useState(closed);
  const open = !folded || problem;
  const count = `${columns.toLocaleString()} column${columns === 1 ? "" : "s"}`;
  return {
    open,
    toggle: (
      <Button variant="ghost" size="sm" aria-expanded={open} aria-label={`${open ? "Hide" : "Show"} columns of ${table}`} disabled={problem} onClick={() => setFolded(open)}>
        {open ? <ChevronDown /> : <ChevronRight />} {open ? "Hide" : "Show"} {count}
      </Button>
    ),
  };
}
