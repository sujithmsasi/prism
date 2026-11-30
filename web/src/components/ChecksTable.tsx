import type { Check } from "@/api";
import { CheckStatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";

export function ChecksTable({ checks }: { checks: Check[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead className="w-24">Result</TableHead>
          <TableHead className="w-28">Layer</TableHead>
          <TableHead className="w-64">Test</TableHead>
          <TableHead>Detail</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {checks.map((c) => (
          <TableRow
            key={`${c.layer}-${c.name}`}
            className={cn(c.status === "FAIL" && "bg-danger-soft/50", c.status === "warn" && "bg-warning-soft/50")}
          >
            <TableCell className="align-top">
              <CheckStatusBadge status={c.status} />
            </TableCell>
            <TableCell className="align-top">
              <Badge tone="outline" className="capitalize">
                {c.layer}
              </Badge>
            </TableCell>
            <TableCell className="align-top font-mono text-[13px]">{c.name}</TableCell>
            <TableCell className="align-top">
              <div>{c.detail}</div>
              {!c.passed && c.samples.length > 0 && (
                <ul className="mt-1.5 space-y-0.5 rounded-md border bg-card px-2.5 py-1.5 font-mono text-xs text-danger">
                  {c.samples.map((s) => (
                    <li key={s}>{s}</li>
                  ))}
                </ul>
              )}
            </TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}
