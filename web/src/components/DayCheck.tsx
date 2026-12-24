// The end of day check of one object (D202): the totals its spec names, and the words the check gives.
import { X } from "lucide-react";
import type { DayWord, ObjectSpec } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { NativeSelect } from "@/components/ui/input";

export const DAY_WORDS: Record<DayWord, { label: string; tone: "good" | "bad" | "warn" | "muted"; meaning: string }> = {
  different: { label: "Different", tone: "bad", meaning: "The numbers do not agree" },
  behind: { label: "Behind", tone: "warn", meaning: "An input has newer data than this table" },
  source_moved: { label: "Source moved", tone: "warn", meaning: "The source changed after the last load" },
  not_checked: { label: "Not checked", tone: "muted", meaning: "The reason is next to the table" },
  same: { label: "Same", tone: "good", meaning: "Rows and totals agree" },
};

export function DayWordBadge({ word }: { word: DayWord | null }) {
  if (!word) return <span className="text-xs text-muted-foreground">No check yet</span>;
  return <Badge tone={DAY_WORDS[word].tone} title={DAY_WORDS[word].meaning}>{DAY_WORDS[word].label}</Badge>;
}

/** The kinds of source PRISM can compare with the datalake. The server says so too, for each table. */
const COMPARED = ["jdbc", "file_csv", "cdc"];
const NUMBER = /^(decimal|int|bigint)\b/;

export function DayCheckField({ spec, onChange }: { spec: ObjectSpec; onChange: (next: ObjectSpec) => void }) {
  if (!COMPARED.includes(spec.source.connector)) return null;
  const totals = spec.day_check?.totals ?? [];
  const by = spec.day_check?.by ?? null;
  const set = (next: string[], split: string | null) => onChange({ ...spec, day_check: next.length ? { totals: next, by: split } : null });
  const kept = spec.columns.filter((c) => !c.staging_only);
  const free = kept.filter((c) => NUMBER.test(c.type) && !totals.includes(c.name));
  return (
    <div className="mt-4 space-y-2">
      <div>
        <div className="text-sm font-medium">End of day check</div>
        <p className="text-xs text-muted-foreground">
          The check always compares the number of rows with the source. Name the amounts whose total must be the same too.
        </p>
      </div>
      <div className="flex flex-wrap items-center gap-2">
        {totals.map((name) => (
          <Badge key={name} tone="info" className="font-mono">
            {name}
            <Button variant="ghost" size="icon" className="size-4" aria-label={`Remove total ${name}`} onClick={() => set(totals.filter((t) => t !== name), by)}>
              <X />
            </Button>
          </Badge>
        ))}
        <NativeSelect aria-label="Add a total" value="" disabled={!free.length} onChange={(e) => e.target.value && set([...totals, e.target.value], by)} className="h-8 w-56 text-xs">
          <option value="">{free.length ? "Add a total" : "No more number columns"}</option>
          {free.map((c) => <option key={c.name} value={c.name}>{c.name}</option>)}
        </NativeSelect>
        {totals.length > 0 && (
          <NativeSelect aria-label="One total for each" value={by ?? ""} onChange={(e) => set(totals, e.target.value || null)} className="h-8 w-64 text-xs">
            <option value="">One total for all rows</option>
            {kept.map((c) => <option key={c.name} value={c.name}>One total for each {c.name}</option>)}
          </NativeSelect>
        )}
      </div>
    </div>
  );
}
