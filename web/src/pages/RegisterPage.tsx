// Table register (D183): every published table of a domain with its owner, speed, expected refresh and users, and
// the speeds that look wrong. Core works everything out; this page filters and links to where a value is changed.
import { useMemo, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { BookOpenCheck, Download, Gauge, Search, Table2, UserRoundX } from "lucide-react";
import { api, type RegisterTable } from "@/api";
import { DayWordBadge } from "@/components/DayCheck";
import { Callout, EmptyState, ErrorState, Mono, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, NativeSelect } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { SPEEDS, speedLabel } from "@/format";
import { href } from "@/router";

const LAYERS = ["datalake", "base", "master", "mart"];

const KIND_NOTE: Record<string, string> = {
  child_table: "Child table: its speed is set on the main object",
  base_copy: "Base copy of the datalake table: its speed is set on the object",
};

export interface RegisterFilters {
  search: string;
  layer: string;
  speed: string;
  check: string;
}

export const NO_FILTERS: RegisterFilters = { search: "", layer: "", speed: "", check: "" };

export function filterTables(tables: RegisterTable[], f: RegisterFilters): RegisterTable[] {
  const q = f.search.trim().toLowerCase();
  return tables.filter(
    (t) =>
      (!f.layer || t.layer === f.layer) &&
      (!f.speed || (t.speed ?? "not_set") === f.speed) &&
      (!f.check || t.flags.some((x) => x.kind === f.check)) &&
      (!q || [t.name, t.table, t.owner, t.system, t.description].some((v) => v?.toLowerCase().includes(q))),
  );
}

/** Where the owner and speed of a row are changed: the object's page, or the model. */
export function tableHref(domain: string, t: RegisterTable): string {
  return t.kind === "model" ? href.model(domain, t.name) : href.object(domain, t.parent ?? t.name);
}

function Users({ domain, table }: { domain: string; table: RegisterTable }) {
  if (table.kind === "base_copy") return <span className="text-xs text-muted-foreground">Not known</span>;
  if (!table.feeds.length && !table.used_by.length) return <span className="text-xs text-muted-foreground">None</span>;
  const others = table.used_by.filter((u) => !table.feeds.some((f) => f.model === u.model));
  return (
    <div className="flex flex-wrap gap-1">
      {[...table.feeds, ...others].map((u) => (
        <a key={u.model} href={href.model(domain, u.model)} className="inline-flex items-center gap-1 rounded bg-muted px-1.5 py-0.5 text-xs text-foreground" title={`A ${u.layer} model that uses this table`}>
          <span className="text-muted-foreground">{u.layer}</span>
          <Mono className="text-xs">{u.model}</Mono>
        </a>
      ))}
    </div>
  );
}

function Interval({ value, from }: { value: string | null; from: string | null }) {
  if (!value) return <span className="text-xs text-muted-foreground">Not set</span>;
  return (
    <>
      <div className="whitespace-nowrap text-sm">{value}</div>
      {from === "standard" && <div className="text-xs text-muted-foreground">Standard</div>}
    </>
  );
}

export function RegisterPage({ domain }: { domain: string }) {
  const q = useQuery({ queryKey: ["domain", domain, "register"], queryFn: () => api.register(domain) });
  const [filters, setFilters] = useState<RegisterFilters>(NO_FILTERS);
  const set = (patch: Partial<RegisterFilters>) => setFilters((f) => ({ ...f, ...patch }));
  const tables = q.data?.tables;
  const shown = useMemo(() => filterTables(tables ?? [], filters), [tables, filters]);
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <PageSkeleton />;
  const { summary, draft_models: drafts } = q.data;
  const speedLine = SPEEDS.map((s) => `${summary.speeds[s.value] ?? 0} ${s.label.toLowerCase()}`).join(", ") + (summary.speeds.not_set ? `, ${summary.speeds.not_set} not set` : "");

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Run and check"
        title="Table register"
        description="Every published table in this domain, with its owner and how often it should be refreshed. You also see which masters and marts use it. These settings do not start any run yet."
        actions={(["csv", "json"] as const).map((format) => (
          <Button key={format} variant="outline" asChild>
            <a href={api.registerExportUrl(domain, format)} download className="hover:no-underline">
              <Download /> Export {format.toUpperCase()}
            </a>
          </Button>
        ))}
      />

      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,15rem),1fr))] gap-3">
        <StatCard label="Tables" icon={<Table2 />} value={summary.tables} hint={speedLine} />
        <StatCard label="Speed to check" icon={<Gauge />} value={summary.to_check_speed} hint="Too fast, or slower than it should be" tone={summary.to_check_speed ? "warn" : "good"} />
        <StatCard label="Owner or speed missing" icon={<UserRoundX />} value={summary.to_check_details} hint="Name an owner, or choose a speed" tone={summary.to_check_details ? "warn" : "good"} />
      </div>

      {!q.data.domain_owner && summary.to_check_details > 0 && (
        <Callout tone="info" icon={<UserRoundX />} title="This domain has no named owner">
          Name an owner under Edit domain on the <a href={href.domain(domain)}>domain page</a>. It then covers every table that has no owner of its own.
        </Callout>
      )}

      <div className="flex flex-wrap items-center gap-2">
        <NativeSelect aria-label="What to check" value={filters.check} onChange={(e) => set({ check: e.target.value })} className="h-8 w-52 text-xs">
          <option value="">All tables</option>
          <option value="speed">Speed to check</option>
          <option value="details">Owner or speed missing</option>
        </NativeSelect>
        <NativeSelect aria-label="Layer" value={filters.layer} onChange={(e) => set({ layer: e.target.value })} className="h-8 w-36 text-xs">
          <option value="">Any layer</option>
          {LAYERS.map((l) => <option key={l} value={l}>{l}</option>)}
        </NativeSelect>
        <NativeSelect aria-label="Speed" value={filters.speed} onChange={(e) => set({ speed: e.target.value })} className="h-8 w-40 text-xs">
          <option value="">Any speed</option>
          {SPEEDS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
          <option value="not_set">Not set</option>
        </NativeSelect>
        <div className="relative">
          <Search className="pointer-events-none absolute left-2 top-2 size-4 text-muted-foreground" />
          <Input value={filters.search} onChange={(e) => set({ search: e.target.value })} placeholder="Search table, owner or system" className="h-8 w-72 pl-8 text-xs" aria-label="Search tables" />
        </div>
        <span className="text-xs text-muted-foreground">{shown.length} of {summary.tables} tables</span>
      </div>

      {shown.length === 0 ? (
        <EmptyState title={summary.tables ? "No tables match" : "No published tables yet"} icon={<BookOpenCheck />}>
          {summary.tables ? "Clear the filters to see every table." : "Publish an object or a model, and its tables appear here."}
        </EmptyState>
      ) : (
        <Card className="overflow-x-auto p-0">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Table</TableHead>
                <TableHead>Layer</TableHead>
                <TableHead>Owner</TableHead>
                <TableHead>Speed</TableHead>
                <TableHead>Refresh every</TableHead>
                <TableHead>Allowed delay</TableHead>
                <TableHead>End of day check</TableHead>
                <TableHead>Used by</TableHead>
                <TableHead>To check</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.map((t) => (
                <TableRow key={`${t.kind}-${t.name}`} className="align-top">
                  <TableCell className="max-w-72">
                    <a href={tableHref(domain, t)} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">{t.name}</a>
                    <div className="mt-0.5 text-xs text-muted-foreground">{KIND_NOTE[t.kind] ?? (t.system ? `From ${t.system}` : "Model")}</div>
                  </TableCell>
                  <TableCell><Badge tone="outline">{t.layer}</Badge></TableCell>
                  <TableCell className="max-w-48 text-sm">
                    {t.owner ?? <span className="whitespace-nowrap text-xs text-muted-foreground">Not named</span>}
                    {t.owner_from === "domain" && <div className="text-xs text-muted-foreground">Domain owner</div>}
                  </TableCell>
                  <TableCell><Badge tone={t.speed && t.speed !== "end_of_day" ? "info" : "muted"}>{speedLabel(t.speed)}</Badge></TableCell>
                  <TableCell><Interval value={t.every} from={t.every_from} /></TableCell>
                  <TableCell><Interval value={t.allowed_delay} from={t.allowed_delay_from} /></TableCell>
                  <TableCell>
                    {t.day_check ? (
                      <a href={href.dayCheck(domain)} className="hover:no-underline">
                        <DayWordBadge word={t.day_check.word} />
                        <div className="mt-0.5 whitespace-nowrap text-xs text-muted-foreground">{t.day_check.date}</div>
                      </a>
                    ) : <span className="text-xs text-muted-foreground">No check yet</span>}
                  </TableCell>
                  <TableCell className="max-w-72"><Users domain={domain} table={t} /></TableCell>
                  <TableCell className="min-w-72 max-w-96">
                    <ul className="space-y-1 text-xs">
                      {t.flags.map((f) => (
                        <li key={f.code} className={f.kind === "speed" ? "text-warning" : "text-muted-foreground"}>{f.message}</li>
                      ))}
                    </ul>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      )}
      {drafts.length > 0 && (
        <p className="text-xs text-muted-foreground">
          Not listed, because {drafts.length === 1 ? "it is" : "they are"} not published yet: {drafts.join(", ")}.
        </p>
      )}
    </div>
  );
}
