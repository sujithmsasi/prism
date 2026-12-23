// The Iceberg format of a table (D197). Format 3 cannot be undone, so it is set only after the person ticks the warning.
import { useQuery } from "@tanstack/react-query";
import { AlertTriangle } from "lucide-react";
import { useState } from "react";
import { api } from "@/api";
import { Callout } from "@/components/page";
import { Checkbox, NativeSelect } from "@/components/ui/input";
import { plainError } from "@/format";

export function TableFormatField({ domain, kind, name, value, onChange }: {
  domain: string;
  kind: "object" | "model";
  name: string;
  value: 2 | 3;
  onChange: (next: 2 | 3) => void;
}) {
  const [asking, setAsking] = useState(false);
  const { data, error } = useQuery({ queryKey: ["table-format", domain, kind, name], queryFn: () => api.tableFormat(domain, kind, name), enabled: name !== "" });
  const three = value === 3 || asking;
  const pick = (next: string) => {
    setAsking(next === "3" && value !== 3);
    if (next === "2" && value === 3) onChange(2);
  };
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-end gap-4">
        <div className="min-w-64 flex-1">
          <div className="text-sm font-medium">Table format</div>
          <p className="text-xs text-muted-foreground">
            Format 2 works with every tool. Format 3 keeps reads quick on a table that merges many times a day, but fewer tools can read it.
          </p>
        </div>
        <NativeSelect value={three ? "3" : "2"} onChange={(e) => pick(e.target.value)} aria-label="Table format" className="w-60">
          <option value="2">Format 2</option>
          <option value="3">Format 3</option>
        </NativeSelect>
      </div>
      {three && (
        <Callout tone="warn" icon={<AlertTriangle />} title="Format 3 cannot be undone">
          <ul className="list-disc space-y-1 pl-4">
            {data?.warning.map((line) => <li key={line}>{line}</li>)}
            {!!data?.athena_models.length && (
              <li>These models read it in an Athena step, so it cannot be published before you change them: {data.athena_models.join(", ")}.</li>
            )}
          </ul>
          {error && <p className="text-danger">PRISM could not read the full warning, so format 3 cannot be chosen now. {plainError(error)}</p>}
          {asking && !error && (
            <label className="mt-2 flex cursor-pointer items-center gap-2 text-sm">
              <Checkbox
                checked={false}
                disabled={!data}
                onChange={() => {
                  setAsking(false);
                  onChange(3);
                }}
              />
              I asked the people who read this table. Use format 3
            </label>
          )}
        </Callout>
      )}
      {!three && data?.now === 3 && (
        <Callout tone="warn" icon={<AlertTriangle />} title="This table is already in format 3">
          It stays in format 3, because a table cannot go back. To have it in format 2, delete the table and load it again.
        </Callout>
      )}
    </div>
  );
}
