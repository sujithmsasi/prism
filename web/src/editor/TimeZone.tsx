// The time zone of a time column (D220): which column of the file says it, or UTC.
import { Clock } from "lucide-react";
import type { Column, ObjectSpec } from "@/api";
import { Callout } from "@/components/page";
import { NativeSelect } from "@/components/ui/input";
import { unusedTimeZones } from "./model";

export function TimeZoneSelect({ column, columns, label, onChange }: { column: Column; columns: Column[]; label: string; onChange: (from: string | null) => void }) {
  if (column.type !== "timestamp") return null;
  return (
    <NativeSelect
      aria-label={label}
      title="PRISM keeps every time in UTC. When the file has local times, pick the column that holds their time zone"
      className="mt-1 min-w-44 text-xs"
      value={column.time_zone_from ?? ""}
      onChange={(e) => onChange(e.target.value || null)}
    >
      <option value="">Times are in UTC</option>
      {columns.filter((c) => (c.type === "string" && c.name !== column.name) || c.name === column.time_zone_from).map((c) => (
        <option key={c.name} value={c.name}>Time zone from {c.name}</option>
      ))}
    </NativeSelect>
  );
}

/** A time zone column that no time uses: local times would then be kept as UTC, and no check would fail. */
export function UnusedTimeZone({ spec }: { spec: ObjectSpec }) {
  const unused = unusedTimeZones(spec);
  if (!unused.length) return null;
  return (
    <Callout tone="warn" icon={<Clock />} title={`No time column uses ${unused.join(", ")}`}>
      PRISM reads a time as UTC when no time zone is chosen. If the times in this file are local, choose the time zone
      column under the type of the time.
    </Callout>
  );
}
