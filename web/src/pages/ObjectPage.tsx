import { useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Boxes,
  Clock,
  Database,
  FileCode2,
  FlaskConical,
  BookA,
  GitBranch,
  GitCompare,
  History,
  KeyRound,
  Layers,
  ListChecks,
  MoreHorizontal,
  Pencil,
  PencilLine,
  ScrollText,
  Play,
  Plug,
  RefreshCw,
  RotateCcw,
  Table2,
  Timer,
  Trash2,
  Upload,
  SquareTerminal,
} from "lucide-react";
import { api, type ChildTableSummary, type JsonRun, type ChildTable, type ObjectSpec, type Run, type SchemaEvent, type SpecVersion } from "@/api";
import { ChecksTable } from "@/components/ChecksTable";
import { DataTable } from "@/components/DataTable";
import { DomainRepoPanel } from "@/components/DomainRepoPublish";
import { PipelineStrip } from "@/components/PipelineStrip";
import { RenameObject } from "@/components/RenameObject";
import { LiveRunLog, SavedRunLog } from "@/components/RunLog";
import { LiveMartRuns } from "@/components/LiveMart";
import { Callout, EmptyState, ErrorState, Meta, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { RunStatusBadge } from "@/components/status";
import { MANY_TABLES, useFold } from "@/components/Fold";
import { LongList } from "@/components/LongList";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ChangeListCard } from "@/components/ChangeList";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { changeKind, changeLines, formatTime, humanize, runStatus, speedLabel } from "@/format";
import { cn } from "@/lib/utils";
import { pushRecent } from "@/lib/recent";
import { Input, NativeSelect } from "@/components/ui/input";
import { afterObjectDeleted, queryClient, useData, useEngines, useObject, useReset, useRowCounts, useRunNow, useRunOptions, useRuns, useSchemaEvents, useStandardNames, useWaiting } from "@/queries";
import { stagingOnlyNote } from "@/editor/Datalake";
import { AssetLock } from "@/components/AssetLock";
import { href } from "@/router";

const TABS = ["spec", "runs", "tests", "alerts", "data"] as const;

export function ObjectPage({ domain, object, tab }: { domain: string; object: string; tab: string }) {
  const detail = useObject(domain, object);
  const runs = useRuns(domain, object);
  const events = useSchemaEvents(domain, object);
  const options = useRunOptions(domain, object);
  const runNow = useRunNow(domain, object);
  const reset = useReset();
  const [picked, setPicked] = useState<string | null>(null);
  const [selectedRun, setSelectedRun] = useState<string | null>(null);
  const [confirmReset, setConfirmReset] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [deleting, setDeleting] = useState(false);
  const [deleteError, setDeleteError] = useState<string | null>(null);
  const [lastRun, setLastRun] = useState<string | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const [uploading, setUploading] = useState(false);
  const [businessDate, setBusinessDate] = useState("");
  const [range, setRange] = useState({ from: "", to: "" }); // Pull a date range again (D177)
  const engines = useEngines();
  const [engine, setEngine] = useState<string | null>(null);
  // Live log of the run in progress (D65): opens by itself for Spark runs, on demand for local ones.
  const [liveLog, setLiveLog] = useState<{ id: string; engine: string; open: boolean } | null>(null);
  const [savedLog, setSavedLog] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  const [toStaging, setToStaging] = useState(false); // the last run stopped at staging (D212)
  const chosenEngine = engine ?? engines.data?.find((e) => e.default)?.value ?? "local";
  const waiting = useWaiting(domain, object, chosenEngine).data;
  const system = detail.data?.summary.system;

  useEffect(() => {
    if (system) pushRecent({ domain, object, system });
  }, [domain, object, system]);

  if (detail.error) return <ErrorState error={detail.error} />;
  if (!detail.data) return <PageSkeleton />;
  const { summary, spec, yaml, versions, open_draft: openDraft } = detail.data;
  const runList = runs.data ?? [];
  const pending = (events.data ?? []).filter((e) => e.decision === "pending");
  const stripRun = runList.find((r) => r.rows && r.rows.file != null) ?? null;
  const active = (TABS as readonly string[]).includes(tab) ? tab : "spec";
  const results = runNow.data?.results;
  const optionList = options.data ?? [];
  const fallback = optionList.find((o) => o.value !== "landed")?.value ?? "landed";
  const sample = picked && optionList.some((o) => o.value === picked) ? picked : fallback;
  const asksDates = !!optionList.find((o) => o.value === sample)?.range;
  const datesOk = !asksDates || (!!range.from && !!range.to && range.from <= range.to);
  const engineList = engines.data ?? [];

  const start = (what: Omit<Parameters<typeof runNow.mutate>[0], "engine" | "logId">) => {
    const logId = `run-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    setLiveLog({ id: logId, engine: chosenEngine, open: chosenEngine === "spark" });
    setToStaging(what.to === "staging");
    runNow.mutate(
      { ...what, engine: chosenEngine, logId },
      {
        onSuccess: (res) => {
          if (res.results.length) setSelectedRun(res.results[res.results.length - 1].batch_id);
        },
      },
    );
  };
  const runWith = (value: string, force = false, to: "staging" | null = null) => {
    setLastRun(value);
    start({ sample: value === "landed" ? null : value, force, businessDate: businessDate || null, to });
  };
  const run = () => runWith(asksDates ? `${sample}:${range.from}..${range.to}` : sample);
  // Run again even when the file is already loaded, for example after editing the spec or its tests (D44).
  const reprocess = () => runWith(lastRun ?? sample, true);

  // Upload a new delivery of this object and run it straight away.
  const uploadAndRun = async (file: File | undefined) => {
    if (!file) return;
    setUploading(true);
    setUploadError(null);
    try {
      const uploaded = await api.uploadSample(file);
      setPicked(`upload:${uploaded.id}`);
      runWith(`upload:${uploaded.id}`);
    } catch (e) {
      setUploadError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setUploading(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Object · spec version {summary.spec_version}</>}
        title={
          <>
            <Mono className="text-2xl">{object}</Mono>
            <RunStatusBadge status={summary.last_run?.status} />
          </>
        }
        description={summary.description}
        meta={
          <>
            <Meta icon={<Plug />} label="Source">{summary.system} · {summary.connector}</Meta>
            <Meta icon={<Timer />} label="Latency">
              {speedLabel(summary.freshness_tier)}{summary.refresh?.every && `, every ${summary.refresh.every}`}
            </Meta>
            <Meta icon={<Layers />} label="Load">{humanize(summary.load_mode)}</Meta>
            {summary.base_enabled === true && <Meta icon={<History />} label="Base history">{summary.history.toUpperCase()}</Meta>}
            <Meta icon={<Table2 />} label="Table">
              <Mono className="text-xs">{summary.base_enabled === true ? "base" : "datalake"}.{summary.table_name}</Mono>
            </Meta>
            {detail.data.run_group && (
              <Meta icon={<Boxes />} label="Run group">
                <a href={href.runGroup(domain, detail.data.run_group)} className="font-mono text-xs">
                  {detail.data.run_group}
                </a>
              </Meta>
            )}
          </>
        }
        actions={
          <>
            <Button variant="outline" asChild>
              <a href={href.edit(domain, object)} className="hover:no-underline">
                <Pencil /> {openDraft ? "Continue draft" : "Edit spec"}
              </a>
            </Button>
            <Button variant="outline" asChild>
              <a href={href.query(domain, { object })} className="hover:no-underline" title="Query this object's local test data (read-only SQL)">
                <SquareTerminal /> Query data
              </a>
            </Button>
            <Button variant="outline" asChild>
              <a href={href.lineage(domain, `${domain}.${object}@datalake`)} className="hover:no-underline" title="Where its columns come from, and what uses them">
                <GitBranch /> Lineage
              </a>
            </Button>
            <Button variant="outline" asChild>
              <a href={href.glossary(domain, `${domain}.${object}@datalake`)} className="hover:no-underline" title="What its columns mean, how sensitive they are, and which are critical">
                <BookA /> Glossary
              </a>
            </Button>
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button variant="outline" size="icon" aria-label="More actions" className="h-9 w-9">
                  <MoreHorizontal />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                {summary.runnable !== false && !asksDates && (
                  <>
                    <DropdownMenuLabel>Run</DropdownMenuLabel>
                    <DropdownMenuItem onSelect={() => runWith(sample, true)} disabled={runNow.isPending}>
                      <RefreshCw /> {summary.connector === "rest_api" ? "Pull everything again" : "Reprocess the selected file"}
                    </DropdownMenuItem>
                  </>
                )}
                <DropdownMenuLabel>Object</DropdownMenuLabel>
                <DropdownMenuItem onSelect={() => setRenaming(true)}>
                  <PencilLine /> Rename object…
                </DropdownMenuItem>
                <DropdownMenuItem className="text-danger" onSelect={() => setConfirmDelete(true)}>
                  <Trash2 /> Delete object…
                </DropdownMenuItem>
                <DropdownMenuLabel>Local environment</DropdownMenuLabel>
                <DropdownMenuItem className="text-danger" onSelect={() => setConfirmReset(true)}>
                  <RotateCcw /> Reset local data…
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          </>
        }
      />
      {/* All a run needs, on one line of its own, so the links beside the title never wrap with it (D199). */}
      <div role="group" aria-label="Run this object" className="flex flex-wrap items-center gap-2 rounded-xl border bg-card p-3 shadow-card">
        {summary.runnable === false ? (
          <Badge tone="outline" className="h-9 px-3 text-sm" title="Running this source type needs engine support the prototype does not have yet">
            Run not available yet for {summary.connector}
          </Badge>
        ) : (
          <>
          <Select value={sample} onValueChange={setPicked} disabled={runNow.isPending}>
            <SelectTrigger className="w-72" aria-label="Run with">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {optionList.map((o) => (
                <SelectItem key={o.value} value={o.value} hint={o.hint}>
                  {o.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          {asksDates && (
            <span className="inline-flex flex-wrap items-center gap-1.5 text-xs text-muted-foreground">
              <Input type="date" className="h-9 w-40" aria-label="Pull from" value={range.from} onChange={(e) => setRange((r) => ({ ...r, from: e.target.value }))} disabled={runNow.isPending} />
              to
              <Input type="date" className="h-9 w-40" aria-label="Pull to" value={range.to} onChange={(e) => setRange((r) => ({ ...r, to: e.target.value }))} disabled={runNow.isPending} />
            </span>
          )}
          <Input
            type="date"
            className="h-9 w-40"
            aria-label="Business date"
            title="etl_business_date of the run; empty means today (UTC). An earlier date is a backfill."
            value={businessDate}
            onChange={(e) => setBusinessDate(e.target.value)}
            disabled={runNow.isPending}
          />
          {engineList.length > 1 && (
            <Select value={chosenEngine} onValueChange={setEngine} disabled={runNow.isPending}>
              <SelectTrigger className="w-36" aria-label="Engine" title="Engine for this run (D64)">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {engineList.map((e) => (
                  <SelectItem
                    key={e.value}
                    value={e.value}
                    disabled={!e.available}
                    hint={e.available ? e.detail || e.label : e.reason}
                  >
                    Engine: {e.value === "local" ? "Local" : "Spark"}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          )}
          <Button onClick={run} disabled={runNow.isPending || !datesOk} title={datesOk ? undefined : "Pick a from date and a to date first"}>
            <Play className={runNow.isPending ? "animate-pulse" : ""} /> {runNow.isPending ? (chosenEngine === "spark" ? "Running on Spark…" : "Running…") : "Run now"}
          </Button>
          {waiting?.can_wait && sample !== "extract_full" && (
            <Button variant="outline" onClick={() => runWith(sample, false, "staging")} disabled={runNow.isPending} title="Test the new rows and keep them in staging. A live mart can read them, and the next load takes them to the datalake.">
              <Layers /> Load to staging only
            </Button>
          )}
          <input
            ref={fileInput}
            type="file"
            accept={summary.connector === "file_json" ? ".json,.jsonl,.ndjson,.gz,.zip" : ".csv,text/csv"}
            className="hidden"
            aria-label="Upload a file and run"
            onChange={(e) => uploadAndRun(e.target.files?.[0])}
          />
          {(summary.connector === "file_csv" || summary.connector === "file_json") && (
            <Button variant="outline" onClick={() => fileInput.current?.click()} disabled={runNow.isPending || uploading}>
              <Upload /> {uploading ? "Uploading…" : "Upload file and run"}
            </Button>
          )}
          </>
        )}
      </div>
      <AssetLock domain={domain} kind="object" name={object} />
      {waiting && waiting.rows > 0 && (
        <Callout
          tone="info"
          icon={<Layers />}
          title={`${waiting.rows.toLocaleString()} ${waiting.rows === 1 ? "row waits" : "rows wait"} in staging`}
          action={
            <Button size="sm" onClick={() => start({ waiting: true })} disabled={runNow.isPending}>
              <Play /> Load the waiting rows
            </Button>
          }
        >
          {waiting.batches.length === 1 ? "One batch waits. It came" : `${waiting.batches.length} batches wait. The first one came`} {formatTime(waiting.since!)}. A live mart can read {waiting.rows === 1 ? "this row" : "these rows"} now. The next load takes {waiting.rows === 1 ? "it" : "them"} to the datalake first.
        </Callout>
      )}

      {confirmReset && (
        <Callout
          tone="bad"
          icon={<RotateCcw />}
          title="Delete local landing and warehouse data?"
          action={
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={() => setConfirmReset(false)}>
                Cancel
              </Button>
              <Button
                variant="destructive"
                size="sm"
                disabled={reset.isPending}
                onClick={() =>
                  reset.mutate(undefined, {
                    onSuccess: () => {
                      setConfirmReset(false);
                      setSelectedRun(null);
                      runNow.reset();
                    },
                  })
                }
              >
                Delete and reset
              </Button>
            </div>
          }
        >
          Removes every landed file, Iceberg table and run record in this checkout. Specs are kept.
        </Callout>
      )}
      {confirmDelete && (
        <Callout
          tone="bad"
          icon={<Trash2 />}
          title={detail.data.delete?.allowed === false ? "This object cannot be deleted here" : `Delete ${object}?`}
          action={
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={() => { setConfirmDelete(false); setDeleteError(null); }}>
                Cancel
              </Button>
              {detail.data.delete?.allowed !== false && (
                <Button
                  variant="destructive"
                  size="sm"
                  disabled={deleting}
                  onClick={async () => {
                    setDeleting(true);
                    setDeleteError(null);
                    try {
                      await api.deleteObject(domain, object);
                      await afterObjectDeleted(queryClient, domain, object, href.system(domain, summary.system));
                    } catch (e) {
                      setDeleteError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
                    } finally {
                      setDeleting(false);
                    }
                  }}
                >
                  {deleting ? "Deleting…" : "Delete object"}
                </Button>
              )}
            </div>
          }
        >
          {detail.data.delete?.allowed === false
            ? detail.data.delete.reason
            : "Removes the spec and its drafts, its tables on the local and Spark engines, its run records and load state. Landed files are kept."}
          {detail.data.delete?.allowed !== false && detail.data.delete?.seeded && (
            <div className="mt-1">
              This object comes from the repo (specs/). It is removed from this workspace only; Reset local data brings it back.
            </div>
          )}
          {deleteError && <div className="mt-1 text-danger">{deleteError}</div>}
        </Callout>
      )}
      {renaming && (
        <RenameObject
          domain={domain}
          object={object}
          check={detail.data.rename}
          onCancel={() => setRenaming(false)}
          onRenamed={(name) => {
            setRenaming(false);
            window.location.hash = href.object(domain, name, active);
          }}
        />
      )}
      <ErrorState error={uploadError ?? runNow.error ?? reset.error} />
      {liveLog && !liveLog.open && (runNow.isPending || results || runNow.error) && (
        <div className="flex justify-end">
          <Button variant="outline" size="sm" onClick={() => setLiveLog({ ...liveLog, open: true })}>
            <ScrollText /> {runNow.isPending ? "Show live log" : "Show run log"}
          </Button>
        </div>
      )}
      {liveLog?.open && (
        <LiveRunLog logId={liveLog.id} engine={liveLog.engine} onClose={() => setLiveLog({ ...liveLog, open: false })} />
      )}
      {savedLog && <SavedRunLog domain={domain} object={object} batchId={savedLog} onClose={() => setSavedLog(null)} />}
      {results && <RunResults domain={domain} results={results} onReprocess={summary.connector === "rest_api" || toStaging ? undefined : reprocess} busy={runNow.isPending} />}

      {openDraft && (
        <Callout
          tone="info"
          icon={<Pencil />}
          title={openDraft.status === "approved" ? "An approved draft is waiting to be published" : "A draft is in progress"}
          action={
            <Button size="sm" variant="outline" asChild>
              <a href={href.edit(domain, object)} className="hover:no-underline">
                <Pencil /> Open draft
              </a>
            </Button>
          }
        >
          Started {formatTime(openDraft.created)} by {openDraft.author}
          {openDraft.change ? ` · ${openDraft.change.kind} change` : ""}. The live spec stays at version {summary.spec_version} until it is published.
        </Callout>
      )}

      {pending.length > 0 && (
        <Callout
          tone="warn"
          icon={<AlertTriangle />}
          title="Schema change flagged"
          action={<EventActions event={pending[0]} domain={domain} object={object} reviewLabel="Review in spec editor" />}
        >
          {describeEvent(pending[0])}{" "}
          {pending[0].loaded
            ? "The records are loaded without it. Review to add a column."
            : pending[0].policy === "load_and_flag"
              ? "The other columns loaded. Review this to add the new ones."
              : "The load stopped before staging."}
          {pending[0].actions_note ? ` Load with blanks is not offered: ${pending[0].actions_note}.` : ""}
          {pending.length > 1 && <span className="text-muted-foreground"> {pending.length} files flagged in total.</span>}
        </Callout>
      )}

      <PipelineStrip run={stripRun} withBase={summary.base_enabled === true} />

      <DomainRepoPanel domain={domain} object={object} />

      <Tabs value={active} onValueChange={(t) => (window.location.hash = href.object(domain, object, t))}>
        <TabsList>
          <TabsTrigger value="spec">
            <FileCode2 /> Spec
          </TabsTrigger>
          <TabsTrigger value="runs">
            <Clock /> Runs <Count>{runList.length || null}</Count>
          </TabsTrigger>
          <TabsTrigger value="tests">
            <FlaskConical /> Tests
            {summary.tests.total > 0 && (
              <Count tone={summary.tests.failed ? "bad" : "good"}>
                {summary.tests.passed}/{summary.tests.total}
              </Count>
            )}
          </TabsTrigger>
          <TabsTrigger value="alerts">
            <AlertTriangle /> Schema changes <Count tone="warn">{pending.length || null}</Count>
          </TabsTrigger>
          <TabsTrigger value="data">
            <Database /> Data
          </TabsTrigger>
        </TabsList>
        <TabsContent value="spec">
          <SpecTab spec={spec} yaml={yaml} versions={versions} />
        </TabsContent>
        <TabsContent value="runs" className="space-y-6">
          {runList.length > 0 && <ChangeListCard domain={domain} object={object} engine={runList[0].engine?.startsWith("spark") ? "spark" : "local"} runs={runList} />}
          <RunsTab
            domain={domain}
            objectName={object}
            runs={runList}
            onLog={setSavedLog}
            onPick={(id) => {
              setSelectedRun(id);
              window.location.hash = href.object(domain, object, "tests");
            }}
          />
        </TabsContent>
        <TabsContent value="tests">
          <TestsTab runs={runList} selected={selectedRun} onSelect={setSelectedRun} />
        </TabsContent>
        <TabsContent value="alerts">
          <AlertsTab events={events.data ?? []} domain={domain} object={object} />
        </TabsContent>
        <TabsContent value="data">
          <DataTab domain={domain} object={object} childTables={summary.child_tables} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

function Count({ children, tone }: { children: React.ReactNode; tone?: "good" | "bad" | "warn" }) {
  if (children === null || children === undefined) return null;
  const cls = tone === "good" ? "bg-success-soft text-success" : tone === "bad" ? "bg-danger-soft text-danger" : tone === "warn" ? "bg-warning-soft text-warning" : "bg-muted text-muted-foreground";
  return <span className={cn("rounded-full px-1.5 py-px text-[11px] font-semibold tabular-nums", cls)}>{children}</span>;
}

/** The first few names in quotes; a wide JSON file can bring dozens of new ones. */
const MANY = 12; // names shown for one flag; the editor lists them all

export function quotedNames(names: string[], most = 6): string {
  const shown = names.length > most + 1 ? names.slice(0, most) : names;
  const more = names.length - shown.length;
  return shown.map((n) => `"${n}"`).join(", ") + (more ? ` and ${more} more` : "");
}

function describeEvent(e: SchemaEvent): string {
  const parts = [];
  if (e.added.length) parts.push(`new column${e.added.length > 1 ? "s" : ""} ${quotedNames(e.added)}`);
  if (e.missing.length) parts.push(`missing ${quotedNames(e.missing)}`);
  return `${e.file} has ${parts.join(" and ")}.`;
}

export function RunResults({
  domain,
  results,
  onReprocess,
  busy = false,
}: {
  domain?: string;
  results: Run[];
  onReprocess?: () => void;
  busy?: boolean;
}) {
  if (results.length === 0) {
    return (
      <Callout tone="info" icon={<Play />} title="No files found in landing">
        Pick a sample file to land and run one.
      </Callout>
    );
  }
  const liveMarts = results.flatMap((r) => r.live_marts ?? []);
  const worst = results.map((r) => runStatus(r.status).tone);
  const tone = worst.includes("bad") ? "bad" : worst.includes("warn") ? "warn" : "good";
  const skipped = results.filter((r) => r.status === "skipped_already_loaded").length;
  return (
    <Callout
      tone={tone}
      icon={<Play />}
      title={`Run finished · ${results.length} file${results.length > 1 ? "s" : ""}`}
      action={
        skipped > 0 && onReprocess ? (
          <Button size="sm" variant="outline" onClick={onReprocess} disabled={busy}>
            <RefreshCw /> {skipped > 1 ? `Reprocess ${skipped} files` : "Reprocess"}
          </Button>
        ) : undefined
      }
    >
      <div className="mt-1 space-y-1">
        {results.map((r) => (
          <div key={r.batch_id} className="flex flex-wrap items-center gap-2">
            <RunStatusBadge status={r.status} /> <Mono className="text-xs">{r.file}</Mono>
            <span className="text-muted-foreground">{r.message}</span>
            {r.json && r.json.records > 0 && <JsonRunDetails run={r.json} />}
            {r.rest_api?.tables && <TableChanges tables={r.rest_api.tables} />}
          </div>
        ))}
        {domain && liveMarts.length > 0 && <LiveMartRuns domain={domain} runs={liveMarts} />}
      </div>
    </Callout>
  );
}

/** How a JSON file was split, and what changed in each of the object's tables (D178). */
export function JsonRunDetails({ run }: { run: JsonRun }) {
  const n = (v: number) => v.toLocaleString();
  return (
    <div className="mt-1 w-full space-y-2 text-sm">
      <p className="text-muted-foreground">
        Read {n(run.records)} records ({n(run.megabytes)} MB) in {run.split_seconds < 1 ? "under a second" : run.split_seconds < 2 ? "1 second" : `${n(Math.floor(run.split_seconds))} seconds`}. {n(run.changed)} new or changed records went into{" "}
        {n(run.parts)} {run.parts === 1 ? "part" : "parts"}. {n(run.unchanged)} were unchanged.
        {run.left_out > 0 && ` ${n(run.left_out)} ${run.left_out === 1 ? "was" : "were"} left out. ${run.left_out_why || "The spec does not load their kind."}`}
      </p>
      <TableChanges tables={run.tables} />
    </div>
  );
}

/** What one run changed in each of the object's tables. */
export function TableChanges({ tables }: { tables: JsonRun["tables"] }) {
  const n = (v: number) => v.toLocaleString();
  return (
    <table className="text-xs" aria-label="Changes by table">
      <thead>
        <tr className="text-left text-muted-foreground">
          <th className="py-1 pr-6 font-medium">Table</th>
          {["New", "Changed", "Unchanged", "Closed"].map((h) => (
            <th key={h} className="py-1 pr-6 text-right font-medium">{h}</th>
          ))}
        </tr>
      </thead>
      <tbody>
        {tables.map((t) => (
          <tr key={t.ref} className="border-t">
            <td className="py-1 pr-6 font-mono">{t.ref}</td>
            {[t.new, t.changed, t.unchanged, t.closed].map((v, i) => (
              <td key={i} className="py-1 pr-6 text-right tabular-nums">{n(v)}</td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

function ChildTableCard({ spec, table: t, closed }: { spec: ObjectSpec; table: ChildTable; closed: boolean }) {
  const { open, toggle } = useFold(t.name, t.columns.length, closed);
  const leftOut = stagingOnlyNote(t.columns);
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>
            Table <Mono>{spec.object}_{t.name}</Mono>
          </CardTitle>
          <CardDescription>
            {t.description ? `${t.description}. ` : ""}One row for each item of {t.path}. Every row also carries {spec.key.join(", ")}.
            {leftOut && ` ${leftOut}.`}
          </CardDescription>
        </div>
        {closed && <div className="ml-auto">{toggle}</div>}
      </CardHeader>
      {open && <LongList items={t.columns} text={(c) => `${c.name} ${c.source}`} what={`columns of ${t.name}`}>
        {(rows) => (
          <Table>
            <TableBody>
              {rows.map(({ item: c }) => (
                <TableRow key={c.name}>
                  <TableCell className="py-2 font-mono text-[13px]">{c.name}</TableCell>
                  <TableCell className="py-2 text-muted-foreground">{c.source === "@index" ? "Place in the list" : c.source === "@parent_index" ? "Place of the outer item" : c.source}</TableCell>
                  <TableCell className="py-2">
                    <Badge tone="outline" className="font-mono">{c.type}</Badge>
                  </TableCell>
                  <TableCell className="py-2">
                    {t.key.includes(c.name) && (
                      <Badge tone="muted">
                        <KeyRound /> Key
                      </Badge>
                    )}
                    {c.staging_only && <Badge tone="warn">Staging only</Badge>}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </LongList>}
    </Card>
  );
}

function SpecTab({ spec, yaml, versions }: { spec: ObjectSpec; yaml: string; versions: SpecVersion[] }) {
  const leftOut = stagingOnlyNote(spec.columns);
  return (
    <div className="grid gap-6 2xl:grid-cols-5">
      <div className="space-y-6 2xl:col-span-3">
        <Card data-tour="spec">
          <CardHeader>
            <div>
              <CardTitle>Columns</CardTitle>
              <CardDescription>
                {spec.columns.length} columns · key of {spec.key.length}
                {leftOut && ` · ${leftOut}`}
              </CardDescription>
            </div>
          </CardHeader>
          <LongList items={spec.columns} text={(c) => `${c.name} ${c.source}`} what="columns">
            {(rows) => (
              <Table>
                <TableHeader>
                  <TableRow className="hover:bg-transparent">
                    <TableHead>Name</TableHead>
                    <TableHead>{["file_json", "rest_api"].includes(spec.source.connector) ? "Path in the record" : "Source header"}</TableHead>
                    <TableHead>Type</TableHead>
                    <TableHead>Rules</TableHead>
                    <TableHead>Key</TableHead>
                    <TableHead>Pattern</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {rows.map(({ item: c }) => {
                    const k = spec.key.indexOf(c.name);
                    return (
                      <TableRow key={c.name}>
                        <TableCell className="py-2 font-mono text-[13px]">{c.name}</TableCell>
                        <TableCell className="py-2 text-muted-foreground">{c.source}</TableCell>
                        <TableCell className="py-2">
                          <Badge tone="outline" className="font-mono">{c.type}</Badge>
                        </TableCell>
                        <TableCell className="py-2">
                          <span className="inline-flex flex-wrap gap-1">
                            {c.required && <Badge tone="info">Required</Badge>}
                            {c.staging_only && <Badge tone="warn">Staging only</Badge>}
                          </span>
                        </TableCell>
                        <TableCell className="py-2">
                          {k >= 0 ? (
                            <Badge tone="muted">
                              <KeyRound /> {k + 1}
                            </Badge>
                          ) : null}
                        </TableCell>
                        <TableCell className="py-2 font-mono text-xs text-muted-foreground">{c.pattern}</TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            )}
          </LongList>
        </Card>
        {(spec.child_tables ?? []).map((t) => (
          <ChildTableCard key={t.name} spec={spec} table={t} closed={(spec.child_tables ?? []).length > MANY_TABLES} />
        ))}
        <div className="grid gap-6 md:grid-cols-2">
          <Card>
            <CardHeader>
              <CardTitle>Key and base</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3 text-sm">
              <div className="flex flex-wrap gap-1.5">
                {spec.key.map((k, i) => (
                  <Badge key={k} tone="muted" className="font-mono">
                    {i + 1}. {k}
                  </Badge>
                ))}
              </div>
              {spec.key_description && <p className="text-xs text-muted-foreground">{spec.key_description}</p>}
              <KeyAndBaseBadges spec={spec} />
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Tests</CardTitle>
            </CardHeader>
            <CardContent className="space-y-3">
              <div className="flex flex-wrap gap-1.5">
                {spec.tests.generated.map((t) => (
                  <Badge key={t} tone="good" className="font-mono">
                    <ListChecks /> {t}
                  </Badge>
                ))}
              </div>
              {spec.tests.business.map((b) => (
                <div key={b.name} className="rounded-lg border bg-muted/30 p-3 text-sm">
                  <div className="flex flex-wrap items-center gap-2">
                    <Mono className="break-all">{b.name}</Mono>
                    {b.status === "to_confirm" && <Badge tone="warn">To confirm</Badge>}
                  </div>
                  <div className="mt-1">{b.rule}</div>
                  {b.description && <div className="mt-1 text-xs text-muted-foreground">{b.description}</div>}
                </div>
              ))}
            </CardContent>
          </Card>
        </div>
      </div>
      <div className="space-y-6 self-start 2xl:col-span-2">
        <Card>
          <CardHeader>
            <div>
              <CardTitle>Versions</CardTitle>
              <CardDescription>Version {spec.spec_version} is live</CardDescription>
            </div>
          </CardHeader>
          <ol className="divide-y">
            {versions.map((v) => (
              <li key={v.version} className="flex items-center gap-3 px-5 py-2.5 text-sm">
                <Badge tone={v.version === spec.spec_version ? "good" : "muted"}>v{v.version}</Badge>
                <span className="flex-1">
                  {v.source === "repo" ? "Committed in the repo" : `Published from the UI by ${v.approved_by ?? "unknown"}`}
                  <VersionChange change={v.change} />
                </span>
                <span className="text-xs text-muted-foreground">{v.published_at ? formatTime(v.published_at) : ""}</span>
              </li>
            ))}
          </ol>
        </Card>
        <Card>
          <CardHeader>
            <div>
              <CardTitle>YAML</CardTitle>
              <CardDescription>Generated by core · read-only</CardDescription>
            </div>
          </CardHeader>
          <pre className="max-h-[70vh] overflow-auto bg-muted/30 p-4 font-mono text-xs leading-relaxed">{yaml}</pre>
        </Card>
      </div>
    </div>
  );
}

function RunsTab({
  domain,
  objectName,
  runs,
  onPick,
  onLog,
}: {
  domain: string;
  objectName: string;
  runs: Run[];
  onPick: (id: string) => void;
  onLog?: (id: string) => void;
}) {
  if (runs.length === 0) {
    return <EmptyState title="No runs yet" icon={<Clock />}>Pick a sample file and press Run now.</EmptyState>;
  }
  const n = (v: number | undefined) => (v == null ? "—" : v.toLocaleString());
  return (
    <Card>
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Started</TableHead>
            <TableHead>File</TableHead>
            <TableHead>Status</TableHead>
            <TableHead>Engine</TableHead>
            <TableHead className="text-right">File rows</TableHead>
            <TableHead className="text-right">Staging</TableHead>
            <TableHead className="text-right">Datalake</TableHead>
            <TableHead className="text-right">Base new / upd / skip</TableHead>
            <TableHead>Tests</TableHead>
            <TableHead className="w-0" />
          </TableRow>
        </TableHeader>
        <TableBody>
          {runs.map((r) => {
            const failed = r.checks.filter((c) => c.status === "FAIL").length;
            return (
              <TableRow key={r.batch_id} className="cursor-pointer" onClick={() => onPick(r.batch_id)} title="Show this run's tests">
                <TableCell className="whitespace-nowrap text-muted-foreground">{formatTime(r.started)}</TableCell>
                <TableCell className="min-w-32 font-mono text-xs break-all">{r.file}</TableCell>
                <TableCell>
                  <RunStatusBadge status={r.status} />
                  {r.staged && r.rows.datalake != null && <div className="mt-1 text-[11px] text-muted-foreground">Reached the datalake {formatTime(r.finished)}</div>}
                  {r.run_group && (
                    <a
                      href={href.runGroup(domain, r.run_group.group, "runs", r.run_group.group_run_id)}
                      onClick={(e) => e.stopPropagation()}
                      className="mt-1 flex items-center gap-1 text-[11px]"
                      title={`Ran in group run ${r.run_group.group_run_id}`}
                    >
                      <Boxes className="size-3" /> {r.run_group.group}
                    </a>
                  )}
                </TableCell>
                <TableCell>
                  <EngineBadge engine={r.engine} />
                </TableCell>
                <TableCell className="text-right tabular-nums">{n(r.rows.file)}</TableCell>
                <TableCell className="text-right tabular-nums">{n(r.rows.staging)}</TableCell>
                <TableCell className="text-right tabular-nums">{n(r.rows.datalake)}</TableCell>
                <TableCell className="text-right tabular-nums">
                  {r.rows.base_inserted == null ? "—" : `${r.rows.base_inserted} / ${r.rows.base_updated} / ${r.rows.base_skipped}`}
                </TableCell>
                <TableCell>
                  {r.checks.length === 0 ? (
                    <span className="text-muted-foreground">—</span>
                  ) : failed ? (
                    <Badge tone="bad">{failed} failed</Badge>
                  ) : (
                    <Badge tone="good">{r.checks.length} passed</Badge>
                  )}
                </TableCell>
                <TableCell className="whitespace-nowrap">
                  {r.rows.staging != null && (
                    <Button variant="ghost" size="icon" asChild title="Query this run's rows in staging" className="size-8">
                      <a
                        href={href.query(domain, { object: objectName, batch: r.batch_id, layer: "staging" })}
                        onClick={(e) => e.stopPropagation()}
                        aria-label="Query this run's rows"
                        className="hover:no-underline"
                      >
                        <SquareTerminal />
                      </a>
                    </Button>
                  )}
                  {onLog && (
                    <Button
                      variant="ghost"
                      size="sm"
                      onClick={(e) => {
                        e.stopPropagation();
                        onLog(r.batch_id);
                      }}
                      title="View this run's log"
                    >
                      <ScrollText /> Log
                    </Button>
                  )}
                </TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </Card>
  );
}

function TestsTab({ runs, selected, onSelect }: { runs: Run[]; selected: string | null; onSelect: (id: string) => void }) {
  const tested = runs.filter((r) => r.checks.length > 0);
  if (tested.length === 0) {
    return <EmptyState title="No test results yet" icon={<FlaskConical />}>Tests run once a file reaches staging.</EmptyState>;
  }
  const run = tested.find((r) => r.batch_id === selected) ?? tested[0];
  const counts = { pass: 0, FAIL: 0, warn: 0 };
  run.checks.forEach((c) => (counts[c.status] += 1));
  return (
    <Card>
      <CardHeader className="flex-wrap items-center">
        <div className="flex flex-wrap items-center gap-3">
          <Select value={run.batch_id} onValueChange={onSelect}>
            <SelectTrigger className="w-[28rem] max-w-full" aria-label="Run">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {tested.map((r) => (
                <SelectItem key={r.batch_id} value={r.batch_id} hint={`${runStatus(r.status).label} · ${formatTime(r.started)}`}>
                  {r.file}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
          <span className="text-xs text-muted-foreground">{run.message}</span>
        </div>
        <div className="flex gap-2">
          <Badge tone="good">{counts.pass} passed</Badge>
          {counts.FAIL > 0 && <Badge tone="bad">{counts.FAIL} failed</Badge>}
          {counts.warn > 0 && <Badge tone="warn">{counts.warn} warning</Badge>}
        </div>
      </CardHeader>
      <ChecksTable checks={run.checks} />
    </Card>
  );
}

function AlertsTab({ events, domain, object }: { events: SchemaEvent[]; domain: string; object: string }) {
  if (events.length === 0) {
    return <EmptyState title="No schema changes" icon={<AlertTriangle />}>Every file matched the spec's columns.</EmptyState>;
  }
  return (
    <Card>
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead>Flagged</TableHead>
            <TableHead>File</TableHead>
            <TableHead>New columns</TableHead>
            <TableHead>Missing columns</TableHead>
            <TableHead>Policy</TableHead>
            <TableHead>Decision</TableHead>
            <TableHead />
          </TableRow>
        </TableHeader>
        <TableBody>
          {events.map((e) => (
            <TableRow key={e.batch_id}>
              <TableCell className="whitespace-nowrap text-muted-foreground">{formatTime(e.time)}</TableCell>
              <TableCell className="font-mono text-xs [overflow-wrap:anywhere]">
                {e.file}
                {e.loaded && <div className="mt-1 max-w-xs font-sans text-muted-foreground">The records are loaded without {e.added.length === 1 ? "this field" : "these fields"}. The raw pages keep {e.added.length === 1 ? "it" : "them"}. Review adds {e.added.length === 1 ? "a column" : "columns"}.</div>}
                {e.actions_note && <div className="mt-1 max-w-xs font-sans text-muted-foreground">{e.actions_note}</div>}
              </TableCell>
              <TableCell>
                  {e.added.length ? e.added.slice(0, MANY).map((a) => <Badge key={a} tone="good" className="mr-1">+ {a}{e.counts?.[a] ? ` · ${e.counts[a].toLocaleString()} records` : ""}</Badge>) : "—"}
                  {e.added.length > MANY && <span className="text-xs text-muted-foreground">and {e.added.length - MANY} more</span>}
              </TableCell>
              <TableCell>
                {e.missing.length ? e.missing.map((a) => <Badge key={a} tone="bad" className="mr-1">− {a}</Badge>) : "—"}
              </TableCell>
              <TableCell className="font-mono text-xs">{e.policy}</TableCell>
              <TableCell>
                <Badge tone={e.decision === "pending" ? "warn" : "muted"} dot>
                  {humanize(e.decision)}
                </Badge>
              </TableCell>
              <TableCell className="text-right">
                <EventActions event={e} domain={domain} object={object} />
              </TableCell>
            </TableRow>
          ))}
        </TableBody>
      </Table>
    </Card>
  );
}

/** The choices a pending schema change flag offers (D106): Review (new columns go in a draft), Load with blanks
 * (the file only lacks optional columns; loads that file once) and Dismiss (close it, load nothing). */
export function EventActions({
  event,
  domain,
  object,
  reviewLabel = "Review",
}: {
  event: SchemaEvent;
  domain: string;
  object: string;
  reviewLabel?: string;
}) {
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const pending = event.decision === "pending";
  const actions = event.actions ?? { review: pending && event.added.length > 0, load_with_blanks: false, dismiss: pending };
  const act = async (name: string, fn: () => Promise<unknown>) => {
    setBusy(name);
    setError(null);
    try {
      const out = (await fn()) as { status?: string; message?: string };
      if (out.status && out.status !== "succeeded") setError(out.message || humanize(out.status));
      await queryClient.invalidateQueries();
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(null);
    }
  };
  return (
    <div className="inline-flex flex-col items-end gap-1">
      <div className="inline-flex flex-wrap items-center justify-end gap-2">
        {actions.review && (
          <Button size="sm" variant="outline" asChild>
            <a href={href.edit(domain, object, event.batch_id)} className="hover:no-underline">
              <GitCompare /> {reviewLabel}
            </a>
          </Button>
        )}
        {actions.load_with_blanks && (
          <Button
            size="sm"
            variant="outline"
            disabled={busy !== null}
            title={`Load ${event.file} with ${event.missing.join(", ")} blank. Only this file; the spec does not change.`}
            onClick={() => act("load", () => api.loadWithBlanks(domain, object, event.batch_id))}
          >
            <Play /> {busy === "load" ? "Loading…" : "Load with blanks"}
          </Button>
        )}
        {actions.dismiss && (
          <Button
            size="sm"
            variant="ghost"
            disabled={busy !== null}
            title="Close this flag without loading the file or changing the spec"
            onClick={() => act("dismiss", () => api.dismissSchemaEvent(domain, object, event.batch_id))}
          >
            {busy === "dismiss" ? "Dismissing…" : "Dismiss"}
          </Button>
        )}
      </div>
      {/* Its own line, wrapped: a long message (batch ids, file names) must not widen the table or the banner. */}
      {error && (
        <p role="alert" className="max-w-60 whitespace-normal text-left text-xs text-danger [overflow-wrap:anywhere]">
          {error}
        </p>
      )}
    </div>
  );
}

export function EngineBadge({ engine }: { engine?: string }) {
  if (!engine) return <span className="text-muted-foreground">—</span>;
  const spark = engine.startsWith("spark");
  return <Badge tone={spark ? "info" : "muted"}>{spark ? "Spark" : "Local"}</Badge>;
}

export function DataTab({ domain, object: parent, childTables = [] }: { domain: string; object: string; childTables?: ChildTableSummary[] }) {
  const [object, setObject] = useState(parent); // the object's own table, or one of its child tables (D178)
  // Objects show staging and the datalake; base and master are built as models (D50, D62).
  // Each engine writes its own tables (D64): show the ones the chosen engine wrote.
  const [layer, setLayer] = useState("datalake");
  const [engine, setEngine] = useState("local");
  const standard = useStandardNames();
  const engines = useEngines();
  const showEngines = (engines.data ?? []).some((e) => e.value === "spark" && e.available);
  const data = useData(domain, object, layer, engine);
  const counts = useRowCounts(domain, parent, layer, engine, childTables.length > 0);
  const withRows = (table: string) => {
    const rows = counts.data?.rows[table];
    return rows == null ? table : `${table} (${rows.toLocaleString()} rows)`; // no count beats a wrong one
  };
  return (
    <Card>
      <CardHeader className="items-center">
        <div className="inline-flex rounded-lg border bg-muted/40 p-0.5" role="group" aria-label="Layer">
          {["staging", "datalake"].map((l) => (
            <button
              key={l}
              onClick={() => setLayer(l)}
              className={cn(
                "cursor-pointer rounded-md px-3 py-1 text-sm font-medium transition-colors",
                layer === l ? "bg-card text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
              )}
            >
              {humanize(l)}
            </button>
          ))}
        </div>
        {childTables.length > 0 && (
          <NativeSelect aria-label="Table" className="w-auto font-mono text-xs" value={object} onChange={(e) => setObject(e.target.value)}>
            <option value={parent}>{withRows(parent)}</option>
            {childTables.map((t) => (
              <option key={t.object} value={t.object}>{withRows(t.object)}</option>
            ))}
          </NativeSelect>
        )}
        {showEngines && (
          <div className="inline-flex rounded-lg border bg-muted/40 p-0.5" role="group" aria-label="Engine tables">
            {["local", "spark"].map((e) => (
              <button
                key={e}
                onClick={() => setEngine(e)}
                className={cn(
                  "cursor-pointer rounded-md px-3 py-1 text-sm font-medium transition-colors",
                  engine === e ? "bg-card text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
                )}
              >
                {e === "local" ? "Local tables" : "Spark tables"}
              </button>
            ))}
          </div>
        )}
        {data.data && (
          <span className="text-xs text-muted-foreground">
            <Mono className="text-xs text-foreground">{data.data.table}</Mono> · showing {data.data.rows.length} of{" "}
            {data.data.total.toLocaleString()} rows
          </span>
        )}
        <Button variant="outline" size="sm" asChild className="ml-auto">
          <a href={href.query(domain, { object, layer })} className="hover:no-underline">
            <SquareTerminal /> Open in query
          </a>
        </Button>
      </CardHeader>
      <CardContent>
        <ErrorState error={data.error} />
        {data.data && data.data.rows.length === 0 && <EmptyState title="This table is empty" icon={<Database />} />}
        {data.data && data.data.rows.length > 0 && (
          <DataTable columns={data.data.columns} rows={data.data.rows} systemColumns={standard} />
        )}
      </CardContent>
    </Card>
  );
}

/** The datalake, base and schema change settings under the key. They wrap, so long values stay inside the card. */
/** What a published version changed, in one line; nothing when it changed nothing or says nothing (D131). */
export function VersionChange({ change }: { change: unknown }) {
  const lines = changeLines(change);
  if (changeKind(change) === "none" || lines.length === 0) return null;
  return <span className="block text-xs text-muted-foreground">{lines.join("; ")}</span>;
}

export function KeyAndBaseBadges({ spec }: { spec: ObjectSpec }) {
  return (
    <div className="flex flex-wrap gap-1.5" data-testid="key-base-badges">
      <Badge tone="outline">Datalake {(spec.datalake?.history ?? "scd2") === "scd2" ? "SCD2" : "append only"}</Badge>
      {spec.datalake?.change_list && <Badge tone="outline">Change list</Badge>}
      {spec.datalake?.table_format === 3 && <Badge tone="outline">Table format 3</Badge>}
      {spec.base.enabled === true ? (
        <>
          <Badge tone="outline">Base {spec.base.history.toUpperCase()}</Badge>
          <Badge tone="outline">Dedupe {humanize(spec.base.dedupe)}</Badge>
        </>
      ) : (
        <Badge tone="outline">No 1:1 base table</Badge>
      )}
      <Badge tone="outline">
        {spec.source.connector === "file_json" ? "New attributes are flagged" : `Schema change ${humanize(spec.schema_change)}`}
      </Badge>
    </div>
  );
}
