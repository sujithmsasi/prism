import { AlertTriangle, Boxes, CheckCircle2, FlaskConical, Plug, Rows3, Upload, User } from "lucide-react";
import type { ObjectSummary } from "@/api";
import { EmptyState, ErrorState, Meta, Mono, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { RunStatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime, humanize } from "@/format";
import { useDomain } from "@/queries";
import { href } from "@/router";

function TestsCell({ t }: { t: ObjectSummary["tests"] }) {
  if (t.total === 0) return <span className="text-muted-foreground">—</span>;
  const pct = Math.round((t.passed / t.total) * 100);
  return (
    <div className="flex min-w-36 items-center gap-2">
      <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
        <div className={t.failed ? "h-full bg-danger" : "h-full bg-success"} style={{ width: `${pct}%` }} />
      </div>
      <span className={`tabular-nums text-xs font-medium ${t.failed ? "text-danger" : "text-success"}`}>
        {t.passed}/{t.total}
      </span>
    </div>
  );
}

export function ObjectsTable({ objects }: { objects: ObjectSummary[] }) {
  return (
    <Table>
      <TableHeader>
        <TableRow className="hover:bg-transparent">
          <TableHead>Object</TableHead>
          <TableHead>Source</TableHead>
          <TableHead>Tier</TableHead>
          <TableHead>Last run</TableHead>
          <TableHead>Tests</TableHead>
          <TableHead>Alerts</TableHead>
          <TableHead className="text-right">Base rows</TableHead>
        </TableRow>
      </TableHeader>
      <TableBody>
        {objects.map((o) => (
          <TableRow
            key={o.object}
            className="cursor-pointer"
            onClick={() => (window.location.hash = href.object(o.domain, o.object))}
          >
            <TableCell>
              <a href={href.object(o.domain, o.object)} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">
                {o.object}
              </a>
              <div className="mt-0.5 font-mono text-xs text-muted-foreground">base.{o.table_name}</div>
            </TableCell>
            <TableCell>
              <div className="font-medium">{o.system}</div>
              <div className="text-xs text-muted-foreground">{o.connector}</div>
            </TableCell>
            <TableCell>
              <Badge tone="outline">{humanize(o.freshness_tier)}</Badge>
            </TableCell>
            <TableCell>
              <RunStatusBadge status={o.last_run?.status} />
              <div className="mt-1 text-xs text-muted-foreground">{formatTime(o.last_run?.finished)}</div>
            </TableCell>
            <TableCell>
              <TestsCell t={o.tests} />
            </TableCell>
            <TableCell>
              {o.open_alerts > 0 ? (
                <Badge tone="warn">
                  <AlertTriangle /> {o.open_alerts} schema change{o.open_alerts > 1 ? "s" : ""}
                </Badge>
              ) : (
                <span className="text-muted-foreground">—</span>
              )}
            </TableCell>
            <TableCell className="text-right tabular-nums">{o.base_rows.toLocaleString()}</TableCell>
          </TableRow>
        ))}
      </TableBody>
    </Table>
  );
}

export function DomainHome({ domain }: { domain: string }) {
  const { data, error, isLoading } = useDomain(domain);
  if (error) return <ErrorState error={error} />;
  if (isLoading || !data) return <PageSkeleton />;

  const objs = data.objects;
  const tests = objs.reduce((a, o) => ({ passed: a.passed + o.tests.passed, total: a.total + o.tests.total }), { passed: 0, total: 0 });
  const healthy = objs.filter((o) => o.last_run && ["succeeded", "skipped_already_loaded"].includes(o.last_run.status)).length;
  const alerts = objs.reduce((a, o) => a + o.open_alerts, 0);
  const rows = objs.reduce((a, o) => a + o.base_rows, 0);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Domain"
        title={<Mono className="text-2xl">{data.domain}</Mono>}
        description={data.description}
        meta={
          <>
            <Meta icon={<User />} label="Owner">{data.owner}</Meta>
            <Meta icon={<Plug />} label="Source systems">{data.source_systems.length}</Meta>
            <Meta icon={<Boxes />} label="Objects">{objs.length}</Meta>
          </>
        }
        actions={
          <Button asChild>
            <a href={href.onboard(data.domain)} className="hover:no-underline">
              <Upload /> Onboard a source object
            </a>
          </Button>
        }
      />

      <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
        <StatCard label="Healthy objects" icon={<CheckCircle2 />} value={`${healthy}/${objs.length}`} hint="Last run loaded or skipped" tone={healthy === objs.length && objs.length ? "good" : undefined} />
        <StatCard
          label="Tests passing"
          icon={<FlaskConical />}
          value={tests.total ? `${Math.round((tests.passed / tests.total) * 100)}%` : "—"}
          hint={tests.total ? `${tests.passed} of ${tests.total} in the latest tested runs` : "No tests run yet"}
          tone={tests.total ? (tests.passed === tests.total ? "good" : "bad") : undefined}
        />
        <StatCard label="Open schema changes" icon={<AlertTriangle />} value={alerts} hint="Waiting for a spec decision" tone={alerts ? "warn" : undefined} />
        <StatCard label="Rows in base" icon={<Rows3 />} value={rows.toLocaleString()} hint="Across all objects" />
      </div>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Objects</CardTitle>
            <CardDescription>Source objects in this domain, each driven by one spec.</CardDescription>
          </div>
        </CardHeader>
        {objs.length === 0 ? (
          <div className="p-5">
            <EmptyState title="No objects yet">Onboard a source object to add the first spec.</EmptyState>
          </div>
        ) : (
          <ObjectsTable objects={objs} />
        )}
      </Card>

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Source systems</CardTitle>
            <CardDescription>Where this domain's files arrive from.</CardDescription>
          </div>
        </CardHeader>
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>System</TableHead>
              <TableHead>Connector</TableHead>
              <TableHead>Landing location</TableHead>
              <TableHead>Description</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {data.source_systems.map((s) => (
              <TableRow key={s.name}>
                <TableCell className="font-medium">{s.name}</TableCell>
                <TableCell>
                  <Badge tone="info">{s.connector}</Badge>
                </TableCell>
                <TableCell className="font-mono text-xs text-muted-foreground">{s.landing_location}</TableCell>
                <TableCell className="text-muted-foreground">{s.description}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </Card>
    </div>
  );
}
