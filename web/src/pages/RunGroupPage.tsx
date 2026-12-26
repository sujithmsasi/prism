// One run group (D80, D91): its members, Run group now with a roll-up per run, the spec, and Publish to domain repo.
import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  Boxes,
  CalendarClock,
  Clock,
  ExternalLink,
  FileCode2,
  Gauge,
  Loader2,
  Pencil,
  Play,
  RotateCcw,
  Rocket,
  ScrollText,
  Trash2,
  Undo2,
  User,
  X,
  XCircle,
} from "lucide-react";
import { api, type GroupMemberOptions, type GroupRun, type RunGroupDetail } from "@/api";
import { GroupDomainRepoPanel } from "@/components/DomainRepoPublish";
import { ConnectorIcon } from "@/components/health";
import { LiveMartRuns } from "@/components/LiveMart";
import { Callout, EmptyState, ErrorState, Meta, Mono, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { LiveRunLog } from "@/components/RunLog";
import { GROUP_SPEC_STATUS, GroupRunBadge, MemberStatusBadge, POLICY, SizeBadge, minutes, triggerText } from "@/components/RunGroupBits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, Label, NativeSelect } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { formatTime } from "@/format";
import { cn } from "@/lib/utils";
import { useEngines, useRunGroup } from "@/queries";
import { AssetLock } from "@/components/AssetLock";
import { href } from "@/router";

const TABS = ["members", "runs", "spec"] as const;

export function groupRunMinutes(r: Pick<GroupRun, "started" | "finished">): number | null {
  if (!r.finished) return null;
  return (new Date(r.finished).getTime() - new Date(r.started).getTime()) / 60000;
}

export function RunGroupPage({ domain, group, tab, run }: { domain: string; group: string; tab: string; run: string | null }) {
  const detail = useRunGroup(domain, group);
  const qc = useQueryClient();
  const [dialog, setDialog] = useState<{ only: string[] | null } | null>(null);
  const [liveLog, setLiveLog] = useState<{ id: string; engine: string } | null>(null);
  const [running, setRunning] = useState(false);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [confirmDelete, setConfirmDelete] = useState(false);

  if (detail.error) return <ErrorState error={detail.error} />;
  if (!detail.data) return <PageSkeleton />;
  const g = detail.data;
  const active = (TABS as readonly string[]).includes(tab) ? tab : "members";
  const status = GROUP_SPEC_STATUS[g.status];
  const selected = g.runs.find((r) => r.group_run_id === run) ?? g.runs[0] ?? null;

  const act = async (what: string, fn: () => Promise<unknown>, after?: () => void) => {
    setBusy(what);
    setError(null);
    try {
      await fn();
      await qc.invalidateQueries({ queryKey: ["run-groups", domain] });
      after?.();
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(null);
    }
  };

  const start = async (body: { engine: string; business_date: string | null; force: boolean; inputs: Record<string, string>; only: string[] | null }) => {
    setDialog(null);
    setError(null);
    setRunning(true);
    const logId = `group-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    setLiveLog({ id: logId, engine: body.engine });
    try {
      const res = await api.runGroupNow(domain, group, { ...body, log_id: logId });
      qc.setQueryData(["run-groups", domain, "detail", group], res.group);
      await qc.invalidateQueries({ queryKey: ["run-groups", domain] });
      await qc.invalidateQueries({ queryKey: ["object"] });
      window.location.replace(href.runGroup(domain, group, "runs", res.run.group_run_id));
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Run group"
        title={
          <>
            <Mono className="text-2xl">{g.name}</Mono>
            <Badge tone={status.tone}>{status.label}</Badge>
            {!g.enabled && <Badge tone="outline">Disabled</Badge>}
          </>
        }
        description={g.description || "Small objects that run together in one execution, each with its own run."}
        meta={
          <>
            <Meta icon={<FileCode2 />} label="Version">
              {g.version}
              {g.status === "draft" && g.live_version ? ` (published: ${g.live_version})` : ""}
            </Meta>
            <Meta icon={<CalendarClock />} label="Trigger">
              {triggerText(g)}
            </Meta>
            <Meta icon={<Gauge />} label="Execution">
              {g.max_parallel} at once · on failure {POLICY[g.failure_policy].label.toLowerCase()}
            </Meta>
            {g.owner && (
              <Meta icon={<User />} label="Owner">
                {g.owner}
              </Meta>
            )}
          </>
        }
        actions={
          <>
            <Button onClick={() => setDialog({ only: null })} disabled={running || g.problems.length > 0}>
              {running ? <Loader2 className="animate-spin" /> : <Play />} Run group now
            </Button>
            <Button variant="outline" asChild>
              <a href={href.editRunGroup(domain, group)} className="hover:no-underline">
                <Pencil /> Edit
              </a>
            </Button>
            {g.status === "draft" && (
              <Button variant="outline" onClick={() => act("publish", () => api.publishRunGroup(domain, group))} disabled={!!busy}>
                {busy === "publish" ? <Loader2 className="animate-spin" /> : <Rocket />} Publish version {g.version}
              </Button>
            )}
            {g.status === "draft" && g.has_published && (
              <Button variant="ghost" onClick={() => act("discard", () => api.discardRunGroupDraft(domain, group))} disabled={!!busy}>
                <Undo2 /> Discard draft
              </Button>
            )}
            {!g.baseline && (
              <Button variant="ghost" className="text-danger hover:text-danger" onClick={() => setConfirmDelete(true)} disabled={!!busy}>
                <Trash2 /> Delete
              </Button>
            )}
          </>
        }
      />
      <AssetLock domain={domain} kind="run_group" name={g.name} />
      {confirmDelete && (
        <Callout
          tone="bad"
          icon={<Trash2 />}
          title={`Delete run group ${g.name}?`}
          action={
            <div className="flex gap-2">
              <Button size="sm" variant="outline" onClick={() => setConfirmDelete(false)}>
                Cancel
              </Button>
              <Button
                size="sm"
                variant="destructive"
                onClick={() => act("delete", () => api.deleteRunGroup(domain, group), () => (window.location.hash = href.runGroups(domain)))}
              >
                Delete
              </Button>
            </div>
          }
        >
          Its versions and group run records go. The members stay, with their own runs, and run on their own again.
        </Callout>
      )}
      <ErrorState error={error} />
      {g.problems.length > 0 && (
        <Callout tone="bad" icon={<XCircle />} title="This group needs an edit before it can run">
          <ul className="list-disc pl-4">
            {g.problems.map((p) => (
              <li key={p}>{p}</li>
            ))}
          </ul>
        </Callout>
      )}
      {g.status === "draft" && (
        <Callout tone="warn" icon={<FileCode2 />} title={`Draft version ${g.version}`}>
          Run group now runs the draft so you can try it. Publish it to make it the version that goes to the domain repository.
        </Callout>
      )}

      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatCard label="Members" value={g.members.length} hint={`budget ${g.spec.budget.max_members}`} icon={<Boxes />} />
        <StatCard
          label="Last group run"
          value={g.runs[0] ? `${g.runs[0].counts.ok}/${g.runs[0].counts.total}` : "—"}
          hint={g.runs[0] ? `members ok · ${formatTime(g.runs[0].started)}` : "never run"}
          tone={g.runs[0]?.status === "succeeded" ? "good" : g.runs[0]?.status === "failed" ? "bad" : g.runs[0]?.status === "partial" ? "warn" : undefined}
          icon={<Play />}
        />
        <StatCard
          label="Estimated in LUMEN"
          value={minutes(g.plan.parallel_minutes)}
          hint={`${g.max_parallel} at once · budget ${g.plan.budget_minutes} min`}
          tone={g.plan.over_budget ? "warn" : undefined}
          icon={<Clock />}
        />
        <StatCard label="Executions saved" value={g.plan.runs_saved_per_trigger} hint="per trigger: one Glue run for all members" icon={<Gauge />} />
      </div>

      <Tabs value={active} onValueChange={(t) => window.location.replace(href.runGroup(domain, group, t))}>
        <TabsList>
          <TabsTrigger value="members">
            Members <Badge tone="muted">{g.members.length}</Badge>
          </TabsTrigger>
          <TabsTrigger value="runs">
            Group runs <Badge tone="muted">{g.runs.length}</Badge>
          </TabsTrigger>
          <TabsTrigger value="spec">Spec and versions</TabsTrigger>
        </TabsList>

        <TabsContent value="members" className="space-y-4 pt-4">
          <MembersTable domain={domain} g={g} />
          {g.plan.warnings.length > 0 && (
            <Callout tone="warn" icon={<Boxes />} title="Worth a look">
              <ul className="list-disc space-y-0.5 pl-4">
                {g.plan.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </Callout>
          )}
          <GroupDomainRepoPanel domain={domain} group={group} publishable={g.has_published} />
        </TabsContent>

        <TabsContent value="runs" className="pt-4">
          {g.runs.length === 0 ? (
            <EmptyState title="No group runs yet" icon={<Play />}>
              Run group now runs every member here, on the Local or Spark engine, in one session.
            </EmptyState>
          ) : (
            <div className="grid gap-4 lg:grid-cols-[18rem_minmax(0,1fr)]">
              <ul className="space-y-1" aria-label="Group runs">
                {g.runs.map((r) => (
                  <li key={r.group_run_id}>
                    <a
                      href={href.runGroup(domain, group, "runs", r.group_run_id)}
                      className={cn(
                        "block rounded-md border px-3 py-2 text-foreground hover:bg-accent hover:no-underline",
                        selected?.group_run_id === r.group_run_id ? "border-primary/40 bg-accent" : "border-transparent",
                      )}
                    >
                      <div className="flex items-center justify-between gap-2">
                        <GroupRunBadge status={r.status} />
                        <span className="text-xs text-muted-foreground">{formatTime(r.started)}</span>
                      </div>
                      <div className="mt-1 text-xs text-muted-foreground">
                        {r.counts.ok} of {r.counts.total} ok · {r.engine} · {r.run_type.replace(/_/g, " ")}
                      </div>
                    </a>
                  </li>
                ))}
              </ul>
              {selected && <GroupRunView domain={domain} run={selected} onRerun={(only) => setDialog({ only })} />}
            </div>
          )}
        </TabsContent>

        <TabsContent value="spec" className="grid gap-4 pt-4 lg:grid-cols-[minmax(0,1fr)_22rem]">
          <Card className="min-w-0">
            <CardHeader className="flex-col gap-1">
              <CardTitle className="flex items-center gap-2">
                <FileCode2 className="size-4 text-primary" /> run_groups/{g.name}.yaml
              </CardTitle>
              <CardDescription>{g.baseline ? "From the repository baseline, with any edits saved here." : "Saved from the form."} Edit it with the form, never by hand.</CardDescription>
            </CardHeader>
            <CardContent>
              <pre className="max-h-[560px] overflow-auto rounded-lg border bg-muted/40 p-3 font-mono text-xs leading-relaxed">{g.yaml}</pre>
            </CardContent>
          </Card>
          <Card className="h-fit">
            <CardHeader>
              <CardTitle>Published versions</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              {g.versions.length === 0 && <p className="text-muted-foreground">{g.baseline ? "Version 1 is the repository baseline." : "Not published yet."}</p>}
              {g.versions.map((v) => (
                <div key={v.version} className="border-b pb-2 last:border-0">
                  <div className="font-medium">Version {v.version}</div>
                  <div className="text-xs text-muted-foreground">
                    {v.members} members · by {v.published_by} {formatTime(v.published_at)}
                  </div>
                  <Mono className="text-[11px] text-muted-foreground">{v.digest.slice(0, 23)}…</Mono>
                </div>
              ))}
            </CardContent>
          </Card>
        </TabsContent>
      </Tabs>

      {dialog && <RunDialog domain={domain} group={group} only={dialog.only} onClose={() => setDialog(null)} onRun={start} />}
      {liveLog && <LiveRunLog logId={liveLog.id} engine={liveLog.engine} onClose={() => setLiveLog(null)} />}
    </div>
  );
}

function MembersTable({ domain, g }: { domain: string; g: RunGroupDetail }) {
  const last = g.runs[0];
  const lastBy = Object.fromEntries((last?.members ?? []).map((m) => [m.object, m]));
  return (
    <Card className="overflow-hidden p-0">
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className="w-10">#</TableHead>
            <TableHead>Member</TableHead>
            <TableHead>Source system</TableHead>
            <TableHead>Waits on</TableHead>
            <TableHead>Size class</TableHead>
            <TableHead>In the last group run</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {g.member_details.map((m, i) => (
            <TableRow key={m.object}>
              <TableCell className="tabular-nums text-muted-foreground">{i + 1}</TableCell>
              <TableCell className="max-w-72">
                {m.missing ? (
                  <span className="text-danger">
                    <Mono>{m.object}</Mono> (missing)
                  </span>
                ) : (
                  <a href={href.object(domain, m.object, "runs")} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">
                    {m.object}
                  </a>
                )}
                {m.description && <div className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">{m.description}</div>}
              </TableCell>
              <TableCell>
                {m.system && (
                  <span className="inline-flex items-center gap-1.5">
                    <ConnectorIcon connector={m.connector} className="size-3.5 text-muted-foreground" />
                    <Mono className="text-xs">{m.system}</Mono>
                  </span>
                )}
              </TableCell>
              <TableCell className="text-xs">{m.after?.length ? m.after.join(", ") : "—"}</TableCell>
              <TableCell>{m.size && <SizeBadge size={m.size} />}</TableCell>
              <TableCell>
                {lastBy[m.object] ? (
                  <MemberStatusBadge status={lastBy[m.object].status} />
                ) : (
                  <span className="text-xs text-muted-foreground">—</span>
                )}
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  );
}

function GroupRunView({ domain, run, onRerun }: { domain: string; run: GroupRun; onRerun: (only: string[]) => void }) {
  const failed = run.members.filter((m) => ["failed", "skipped_dependency", "not_started"].includes(m.status)).map((m) => m.object);
  return (
    <Card className="min-w-0">
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-3">
        <div className="min-w-0 space-y-1">
          <CardTitle className="flex flex-wrap items-center gap-2">
            <GroupRunBadge status={run.status} />
            <Mono className="text-sm">{run.group_run_id}</Mono>
          </CardTitle>
          <CardDescription className="flex flex-wrap gap-x-4 gap-y-1">
            <span>business date {run.etl_business_date}</span>
            <span>{run.engine} engine</span>
            <span>version {run.spec_version}{run.spec_status === "draft" ? " (draft)" : ""}</span>
            <span>{minutes(groupRunMinutes(run))}</span>
            <span>by {run.started_by}</span>
            <span>
              job result{" "}
              <span className={run.job_result === "failed" ? "font-medium text-danger" : "font-medium text-success"}>{run.job_result}</span>
            </span>
          </CardDescription>
        </div>
        {failed.length > 0 && (
          <Button variant="outline" size="sm" onClick={() => onRerun(failed)}>
            <RotateCcw /> Rerun failed members ({failed.length})
          </Button>
        )}
      </CardHeader>
      <CardContent className="space-y-3">
        <TimelineBar run={run} />
        <div className="overflow-x-auto rounded-lg border">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="w-10">#</TableHead>
                <TableHead>Member</TableHead>
                <TableHead>Status</TableHead>
                <TableHead className="text-right">Rows</TableHead>
                <TableHead className="text-right">Time</TableHead>
                <TableHead>Detail</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {run.members.map((m) => (
                <TableRow key={m.object}>
                  <TableCell className="tabular-nums text-muted-foreground">{m.position}</TableCell>
                  <TableCell>
                    <a href={href.object(domain, m.object, "runs")} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">
                      {m.object}
                    </a>
                    {m.input && <div className="mt-0.5 text-xs text-muted-foreground">input: {m.input}</div>}
                  </TableCell>
                  <TableCell>
                    <MemberStatusBadge status={m.status} />
                  </TableCell>
                  <TableCell className="text-right tabular-nums text-sm">{m.rows.datalake != null ? m.rows.datalake.toLocaleString() : "—"}</TableCell>
                  <TableCell className="text-right text-xs text-muted-foreground">{minutes(m.minutes)}</TableCell>
                  <TableCell className="text-xs">
                    <div className="min-w-40 max-w-72">
                      <div className={cn(m.status === "failed" ? "text-danger" : "text-muted-foreground")}>{m.message}</div>
                      {m.batch_ids.length > 0 && (
                        <a href={href.object(domain, m.object, "runs")} className="mt-0.5 inline-flex items-center gap-0.5 whitespace-nowrap">
                          <ScrollText className="size-3" /> runs and log <ExternalLink className="size-3" />
                        </a>
                      )}
                    </div>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
        {!!run.live_marts?.length && <LiveMartRuns domain={domain} runs={run.live_marts} />}
        <p className="text-xs text-muted-foreground">
          Each member's run is its own run in the ledger, with its counts, checks and saved log on the object page. Locally members ran one at a
          time; in LUMEN up to {run.max_parallel} run at once.
        </p>
      </CardContent>
    </Card>
  );
}

/** Where each member's time went in the execution, as one bar. */
function TimelineBar({ run }: { run: GroupRun }) {
  const timed = run.members.filter((m) => m.minutes != null && m.minutes > 0);
  const total = timed.reduce((s, m) => s + (m.minutes ?? 0), 0);
  if (!total) return null;
  const color: Record<string, string> = {
    succeeded: "bg-success",
    skipped: "bg-muted-foreground/40",
    no_input: "bg-muted-foreground/30",
    failed: "bg-danger",
  };
  return (
    <div className="space-y-1">
      <div className="flex h-2.5 w-full overflow-hidden rounded-full bg-muted" aria-label="Member timeline">
        {timed.map((m) => (
          <div
            key={m.object}
            className={cn("h-full border-r border-background last:border-0", color[m.status] ?? "bg-warning")}
            style={{ width: `${((m.minutes ?? 0) / total) * 100}%` }}
            title={`${m.object}: ${minutes(m.minutes)}`}
          />
        ))}
      </div>
      <div className="text-[11px] text-muted-foreground">Share of the execution per member (hover for names)</div>
    </div>
  );
}

function RunDialog({
  domain,
  group,
  only,
  onClose,
  onRun,
}: {
  domain: string;
  group: string;
  only: string[] | null;
  onClose: () => void;
  onRun: (body: { engine: string; business_date: string | null; force: boolean; inputs: Record<string, string>; only: string[] | null }) => void;
}) {
  const engines = useEngines();
  const [options, setOptions] = useState<GroupMemberOptions[] | null>(null);
  const [loadError, setLoadError] = useState<string | null>(null);
  const [inputs, setInputs] = useState<Record<string, string>>({});
  const [engine, setEngine] = useState<string | null>(null);
  const [businessDate, setBusinessDate] = useState("");
  const [force, setForce] = useState(!!only);

  useEffect(() => {
    api
      .runGroupOptions(domain, group)
      .then(setOptions)
      .catch((e) => setLoadError(e instanceof Error ? e.message : String(e)));
  }, [domain, group]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const engineList = engines.data ?? [];
  const chosen = engine ?? engineList.find((e) => e.default)?.value ?? "local";
  const shown = (options ?? []).filter((o) => !only || only.includes(o.object));
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={only ? "Rerun failed members" : "Run group now"}>
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative flex max-h-[90vh] w-full max-w-3xl flex-col rounded-xl border bg-background shadow-2xl">
        <div className="flex items-center justify-between gap-3 border-b px-5 py-3">
          <div className="flex items-center gap-2 text-base font-semibold">
            <Play className="size-4 text-primary" /> {only ? "Rerun failed members" : "Run group now"} · <Mono>{group}</Mono>
          </div>
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close">
            <X />
          </Button>
        </div>
        <div className="min-h-0 flex-1 space-y-4 overflow-auto p-5">
          <div className="grid gap-4 sm:grid-cols-3">
            <div className="space-y-1.5">
              <Label htmlFor="rg-engine">Engine</Label>
              <NativeSelect id="rg-engine" value={chosen} onChange={(e) => setEngine(e.target.value)}>
                {engineList.map((e) => (
                  <option key={e.value} value={e.value} disabled={!e.available}>
                    {e.label}
                    {e.available ? "" : " (not available)"}
                  </option>
                ))}
              </NativeSelect>
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="rg-date">Business date</Label>
              <Input id="rg-date" type="date" value={businessDate} onChange={(e) => setBusinessDate(e.target.value)} title="Empty means today (UTC); earlier is a backfill" />
            </div>
            <label className="flex items-end gap-2 pb-1.5 text-sm">
              <Checkbox checked={force} onChange={(e) => setForce(e.target.checked)} /> Reprocess files already loaded
            </label>
          </div>
          {loadError && <ErrorState error={loadError} />}
          {!options && !loadError && (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" /> Reading each member's inputs…
            </div>
          )}
          {options && (
            <div className="overflow-hidden rounded-lg border">
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Member</TableHead>
                    <TableHead>Input for this run</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {shown.map((o) => (
                    <TableRow key={o.object}>
                      <TableCell>
                        <Mono className="font-medium">{o.object}</Mono>
                        <div className="text-xs text-muted-foreground">{o.system}</div>
                      </TableCell>
                      <TableCell>
                        {o.runnable ? (
                          <NativeSelect
                            aria-label={`Input for ${o.object}`}
                            className="max-w-md"
                            value={inputs[o.object] ?? o.default ?? ""}
                            onChange={(e) => setInputs({ ...inputs, [o.object]: e.target.value })}
                          >
                            {o.default === "extract" && !o.options.some((x) => x.value === "extract") && <option value="extract">Extract (incremental)</option>}
                            {o.options.map((x) => (
                              <option key={x.value} value={x.value}>
                                {x.label}
                              </option>
                            ))}
                          </NativeSelect>
                        ) : (
                          <span className="text-xs text-muted-foreground">{o.reason}</span>
                        )}
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          )}
          <p className="text-xs text-muted-foreground">
            One {chosen === "spark" ? "Spark" : "local"} session runs the members one at a time in their run order. A member's failure is that member's only; the
            failure policy decides what else runs.
          </p>
        </div>
        <div className="flex items-center justify-end gap-2 border-t px-5 py-3">
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            onClick={() => onRun({ engine: chosen, business_date: businessDate || null, force, inputs, only })}
            disabled={!options}
          >
            <Play /> {only ? `Rerun ${only.length} member(s)` : "Run group"}
          </Button>
        </div>
      </div>
    </div>
  );
}
