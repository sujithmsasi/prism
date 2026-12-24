import { useState } from "react";
import {
  AlertTriangle,
  Boxes,
  CheckCircle2,
  FilePenLine,
  Inbox,
  PackageSearch,
  PencilLine,
  Plug,
  Rows3,
  Search,
  Upload,
  User,
  XCircle,
} from "lucide-react";
import type { AttentionItem, DomainPage } from "@/api";
import { hitToItem } from "@/components/CommandPalette";
import { HEALTH, HealthDot, SystemIcon, anyRunnable, methodLabel } from "@/components/health";
import { ErrorState, Meta, Mono, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { RunStatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { useDomainPage, useSearch } from "@/queries";
import { href } from "@/router";
import { AddSourceSystem } from "@/components/AddSourceSystem";
import { EditDomain } from "@/components/EditDomain";
import { NewerRelease, useLatestLumen } from "@/components/LumenRelease";

export function SystemsTable({ domain, systems }: { domain: string; systems: DomainPage["systems"] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead>Source system</TableHead>
          <TableHead>Methods</TableHead>
          <TableHead className="text-right">Objects</TableHead>
          <TableHead>Last run</TableHead>
          <TableHead>Health</TableHead>
          <TableHead className="text-right">Drafts</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {systems.map((s) => (
          <TableRow key={s.name} className="cursor-pointer" onClick={() => (window.location.hash = href.system(domain, s.name))}>
            <TableCell className="max-w-64">
              <a href={href.system(domain, s.name)} className="flex items-center gap-2 font-mono text-[13px] font-medium text-foreground hover:text-primary">
                <SystemIcon methods={s.methods} className="text-muted-foreground" />
                {s.name}
              </a>
              {s.description && <div className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">{s.description}</div>}
            </TableCell>
            <TableCell>
              <div className="flex flex-wrap gap-1">
                {s.methods.map((m) => (
                  <Badge key={m.method} tone={m.configured ? "info" : "warn"}>{methodLabel(m)}</Badge>
                ))}
              </div>
            </TableCell>
            <TableCell className="text-right tabular-nums">{s.object_count}</TableCell>
            <TableCell>
              {s.last_run ? (
                <>
                  <RunStatusBadge status={s.last_run.status} />
                  <div className="mt-1 text-xs text-muted-foreground">{formatTime(s.last_run.finished)}</div>
                </>
              ) : (
                <span className="whitespace-nowrap text-xs text-muted-foreground">{anyRunnable(s.methods) ? "Never" : "Run not available yet"}</span>
              )}
            </TableCell>
            <TableCell>
              <span className="inline-flex items-center gap-2 whitespace-nowrap text-xs">
                <HealthDot health={s.health} />
                {HEALTH[s.health].label}
              </span>
            </TableCell>
            <TableCell className="text-right tabular-nums">{s.open_drafts || <span className="text-muted-foreground">—</span>}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

const ATTENTION_ICON = { run_failed: XCircle, tests_failed: XCircle, schema_change: AlertTriangle, draft: FilePenLine };
const ATTENTION_TONE = { bad: "text-danger", warn: "text-warning", info: "text-primary" };

export function attentionLink(domain: string, item: AttentionItem): string {
  if (item.kind === "schema_change") return href.object(domain, item.object, "alerts");
  if (item.kind === "tests_failed") return href.object(domain, item.object, "tests");
  if (item.kind === "run_failed") return href.object(domain, item.object, "runs");
  // Every draft opens in the spec editor, a new object too (imported tables, onboarded files): the onboarding
  // wizard starts a new object and would lose the draft (D70).
  return href.edit(domain, item.object);
}

export function NeedsAttention({ domain, items, limit = 8 }: { domain: string; items: AttentionItem[]; limit?: number }) {
  if (items.length === 0) {
    return (
      <div className="flex flex-col items-center px-5 py-10 text-center">
        <div className="mb-2 rounded-full bg-success-soft p-2.5 text-success">
          <CheckCircle2 className="size-5" />
        </div>
        <div className="text-sm font-medium">Nothing needs attention</div>
        <div className="mt-0.5 text-xs text-muted-foreground">No failed runs, waiting schema changes or drafts to review.</div>
      </div>
    );
  }
  return (
    <ul className="divide-y">
      {items.slice(0, limit).map((item, i) => {
        const Icon = ATTENTION_ICON[item.kind];
        return (
          <li key={`${item.kind}-${item.object}-${i}`}>
            <a href={attentionLink(domain, item)} className="flex items-start gap-3 px-5 py-3 hover:bg-accent/50 hover:no-underline">
              <Icon className={`mt-0.5 size-4 shrink-0 ${ATTENTION_TONE[item.severity]}`} />
              <div className="min-w-0 flex-1">
                <div className="flex items-center gap-2">
                  <Mono className="truncate font-medium text-foreground">{item.object}</Mono>
                  {item.system && <span className="truncate text-xs text-muted-foreground">{item.system}</span>}
                </div>
                <div className="mt-0.5 text-xs text-muted-foreground">{item.message}</div>
              </div>
              <span className="shrink-0 text-xs text-muted-foreground">{formatTime(item.time)}</span>
            </a>
          </li>
        );
      })}
      {items.length > limit && <li className="px-5 py-2.5 text-xs text-muted-foreground">and {items.length - limit} more</li>}
    </ul>
  );
}

function DomainSearch() {
  const [q, setQ] = useState("");
  const results = useSearch(q);
  const items = (results.data ?? []).slice(0, 8).map(hitToItem);
  return (
    <div className="relative w-full max-w-md">
      <Search className="pointer-events-none absolute left-2.5 top-2 size-4 text-muted-foreground" />
      <Input
        className="h-8 pl-8"
        value={q}
        onChange={(e) => setQ(e.target.value)}
        placeholder="Find an object, column or source system"
        aria-label="Search this domain"
      />
      {q.trim() && (
        <div className="absolute inset-x-0 top-9 z-10 overflow-hidden rounded-lg border bg-popover shadow-lg">
          {items.length === 0 ? (
            <div className="flex items-center gap-2 px-3 py-3 text-sm text-muted-foreground">
              <Inbox className="size-4" /> {results.isFetching ? "Searching…" : "No matches"}
            </div>
          ) : (
            <ul>
              {items.map((it) => (
                <li key={it.id}>
                  <a href={it.to} className="flex items-center gap-2.5 px-3 py-2 text-sm hover:bg-accent hover:no-underline [&_svg]:size-4">
                    <span className="text-muted-foreground">{it.icon}</span>
                    <Mono className="truncate text-foreground">{it.label}</Mono>
                    <span className="ml-auto truncate text-xs text-muted-foreground">{it.detail}</span>
                  </a>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
    </div>
  );
}

export function DomainHome({ domain }: { domain: string }) {
  const { data, error, isLoading } = useDomainPage(domain);
  const latest = useLatestLumen();
  const [adding, setAdding] = useState(false);
  const [editing, setEditing] = useState(() => new URLSearchParams(window.location.hash.split("?")[1] ?? "").get("edit") === "1");
  if (error) return <ErrorState error={error} />;
  if (isLoading || !data) return <PageSkeleton />;
  const k = data.kpis;
  const attention = data.needs_attention.length;

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Domain"
        title={<Mono className="text-2xl">{data.domain}</Mono>}
        description={data.description}
        meta={
          <>
            <Meta icon={<User />} label="Owner">{data.owner}</Meta>
            <Meta icon={<Plug />} label="Source systems">{data.systems.length}</Meta>
            <Meta icon={<Boxes />} label="Objects">{k.objects}</Meta>
            {(data.repositories ?? []).map((r) => (
              <Meta key={r.name} icon={<PackageSearch />} label={(data.repositories ?? []).length > 1 ? `LUMEN (${r.name})` : "LUMEN"}>
                {r.lumen_version} <NewerRelease version={r.lumen_version} latest={latest} />
              </Meta>
            ))}
          </>
        }
        actions={
          <>
            <Button variant="outline" onClick={() => { setAdding(false); setEditing(true); }} disabled={editing}>
              <PencilLine /> Edit domain
            </Button>
            <Button variant="outline" onClick={() => { setEditing(false); setAdding(true); }} disabled={adding}>
              <Plug /> Add source system
            </Button>
            <Button asChild>
              <a href={href.onboard(data.domain)} className="hover:no-underline">
                <Upload /> Onboard a source object
              </a>
            </Button>
          </>
        }
      />

      {editing && <EditDomain domain={data} onClose={() => setEditing(false)} />}
      {adding && <AddSourceSystem domain={data.domain} onClose={() => setAdding(false)} />}

      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
        <StatCard label="Objects" icon={<Boxes />} value={k.objects} hint={`Across ${data.systems.length} source systems; ${k.never_run} never run`} />
        <StatCard label="Healthy" icon={<CheckCircle2 />} value={k.healthy} hint="Last run loaded or skipped" tone={k.healthy ? "good" : undefined} />
        <StatCard
          label="Needs attention"
          icon={<AlertTriangle />}
          value={attention}
          hint={`${k.failed} failed · ${k.schema_changes} schema changes · ${k.open_drafts} drafts`}
          tone={k.failed ? "bad" : attention ? "warn" : "good"}
        />
        <StatCard label="Rows in datalake" icon={<Rows3 />} value={(k.datalake_rows ?? 0).toLocaleString()} hint="Current rows across all objects" />
      </div>

      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_360px] 3xl:grid-cols-[minmax(0,1fr)_440px]">
        <Card className="min-w-0" data-tour="sources">
          <CardHeader className="flex flex-col gap-3 2xl:flex-row 2xl:items-center 2xl:justify-between">
            <div>
              <CardTitle>Source systems</CardTitle>
              <CardDescription>Open a system to see and filter its objects.</CardDescription>
            </div>
            <DomainSearch />
          </CardHeader>
          <SystemsTable domain={data.domain} systems={data.systems} />
        </Card>
        <Card>
          <CardHeader>
            <div>
              <CardTitle className="flex items-center gap-2">
                Needs attention
                {attention > 0 && <Badge tone={k.failed ? "bad" : "warn"}>{attention}</Badge>}
              </CardTitle>
              <CardDescription>Failed runs, schema changes and drafts across every system.</CardDescription>
            </div>
          </CardHeader>
          <NeedsAttention domain={data.domain} items={data.needs_attention} />
        </Card>
      </div>
    </div>
  );
}
