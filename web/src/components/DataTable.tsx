import { useMemo, useState } from "react";
import {
  flexRender,
  getCoreRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ArrowUpDown } from "lucide-react";
import { formatCell } from "@/format";
import { cn } from "@/lib/utils";

type Row = Record<string, unknown>;

/** Sortable preview grid. Landing and audit columns are tinted so business columns stand out. */
export function DataTable({ columns, rows, systemColumns = [] }: { columns: string[]; rows: Row[]; systemColumns?: string[] }) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const defs = useMemo<ColumnDef<Row>[]>(
    () =>
      columns.map((c) => ({
        id: c,
        accessorFn: (r) => r[c] ?? null,
        header: c,
        cell: (info) => formatCell(info.getValue()),
        sortUndefined: "last",
      })),
    [columns],
  );
  const table = useReactTable({
    data: rows,
    columns: defs,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
  });
  const sys = new Set(systemColumns);
  return (
    <div className="max-h-[65vh] max-w-full overflow-auto rounded-lg border">
      <table className="w-full border-separate border-spacing-0 text-[13px]">
        <thead className="sticky top-0 z-10">
          {table.getHeaderGroups().map((hg) => (
            <tr key={hg.id}>
              {hg.headers.map((h) => {
                const dir = h.column.getIsSorted();
                const Icon = dir === "asc" ? ArrowUp : dir === "desc" ? ArrowDown : ArrowUpDown;
                return (
                  <th
                    key={h.id}
                    className={cn(
                      "border-b bg-table-head px-3 py-2 text-left font-mono text-xs font-semibold whitespace-nowrap",
                      sys.has(h.id) ? "text-muted-foreground" : "text-foreground",
                    )}
                  >
                    <button className="inline-flex cursor-pointer items-center gap-1" onClick={h.column.getToggleSortingHandler()}>
                      {flexRender(h.column.columnDef.header, h.getContext())}
                      <Icon className={cn("size-3", dir ? "opacity-100" : "opacity-30")} />
                    </button>
                  </th>
                );
              })}
            </tr>
          ))}
        </thead>
        <tbody>
          {table.getRowModel().rows.map((r) => (
            <tr key={r.id} className="hover:bg-accent/50">
              {r.getVisibleCells().map((cell) => {
                const text = formatCell(cell.getValue());
                return (
                  <td
                    key={cell.id}
                    title={text}
                    className={cn(
                      "max-w-64 truncate border-b px-3 py-1.5 font-mono whitespace-nowrap",
                      sys.has(cell.column.id) && "bg-muted/30 text-muted-foreground",
                    )}
                  >
                    {text}
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
