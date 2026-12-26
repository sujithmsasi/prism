// Import an existing job (D116): paste or upload a PySpark or SQL script; core drafts a multi-step model, maps
// physical tables to the catalog, lists the boilerplate it replaced with declarations and the questions it
// could not decide. The person maps the rest, sets the key and creates the draft, which opens in the designer.
import { useMemo, useState, type ChangeEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { CheckCircle2, CircleHelp, FileCode2, FileInput, ListChecks, Replace, Upload, Wand2, XCircle } from "lucide-react";
import { api, type FetchedScript, type ImportAnalysis, type ImportRequest, type ImportSource, type JobArgument } from "@/api";
import { Callout, ErrorState, Mono, PageHeader } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { useModelInputs } from "@/queries";
import { href } from "@/router";
import { GlueSource, JobArguments, RepoSource, SourceBadge, SourceTabs, type SourceTab } from "./ImportSources";
import { splitList, stepLabel } from "./modelEdit";

const KIND_LABEL: Record<string, string> = {
  session_setup: "Session setup", anti_join: "Hash anti-join", audit_column: "Audit or hash column", hash: "Row hash",
  row_count_gate: "Row-count gate", table_exists: "Table-exists check", merge: "MERGE", create_table: "Create table",
  processed_flag_write: "Processed flag write", processed_flag_read: "Processed flag read", audit_table: "Audit table write",
  local_time: "Local time zone", environment_value: "Environment value", duplicates: "Duplicate removal",
  commented_out: "Commented-out condition", cast_join_key: "Casted join key", trimmed_key: "Trimmed key",
  placeholder: "Placeholder in SQL", key: "Key", no_write: "No write", unparsed: "Does not parse", unhandled: "Not handled",
  update: "Update in place", dialect: "Dialect", job_argument: "Job argument",
};

function Stat({ label, value, tone }: { label: string; value: number | string; tone?: "good" | "warn" | "bad" }) {
  const color = tone === "good" ? "text-success" : tone === "warn" ? "text-warning" : tone === "bad" ? "text-danger" : "";
  return (
    <div className="rounded-lg border p-3">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className={`text-xl font-semibold ${color}`}>{value}</div>
    </div>
  );
}

export function ImportJobPage({ domain }: { domain: string }) {
  const inputs = useModelInputs(domain);
  const [script, setScript] = useState("");
  const [fileName, setFileName] = useState<string | null>(null);
  const [model, setModel] = useState("");
  const [layer, setLayer] = useState("master");
  const [mapping, setMapping] = useState<Record<string, string>>({});
  const [keyText, setKeyText] = useState("");
  const [result, setResult] = useState<ImportAnalysis | null>(null);
  const [tab, setTab] = useState<SourceTab>("paste");
  const [source, setSource] = useState<ImportSource | null>(null);
  const [jobArgs, setJobArgs] = useState<JobArgument[]>([]);
  const picks = useMemo(() => [...(inputs.data?.objects ?? []), ...(inputs.data?.models ?? [])], [inputs.data]);

  const body = (): ImportRequest => ({
    script, model: model || null, layer, mapping, key: keyText ? splitList(keyText) : undefined, source, arguments: jobArgs,
  });
  const loaded = (s: FetchedScript) => {
    setScript(s.script);
    setFileName(s.filename);
    setSource(s.source);
    setJobArgs(s.arguments);
    setResult(null);
    setTab("paste");
  };
  const analyse = useMutation({
    mutationFn: () => api.analyseImport(domain, body()),
    onSuccess: (r) => {
      setResult(r);
      if (!model) setModel(r.spec.model);
      if (!keyText && r.key.length) setKeyText(r.key.join(", "));
    },
  });
  const create = useMutation({
    mutationFn: () => api.importDraft(domain, body()),
    onSuccess: (d) => { window.location.hash = href.model(domain, d.spec.model); },
  });
  const onFile = async (e: ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    setScript(await file.text());
    setFileName(file.name);
    setSource(null);
    setJobArgs([]);
    setResult(null);
  };
  const unmapped = result ? result.tables.filter((t) => !t.ref && !mapping[t.table]) : [];
  const canCreate = !!result && unmapped.length === 0 && splitList(keyText).length > 0 && /^[a-z][a-z0-9_]*$/.test(model);

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Models"
        title="Import an existing job"
        description="Bring a hand-written PySpark or SQL job into PRISM as a draft multi-step model. Each temporary view becomes a step, and each table is matched to the catalog. Set-up code is replaced by settings. Anything that needs your decision is listed. Nothing in the script runs."
        actions={<Button variant="outline" asChild><a href={href.models(domain)} className="hover:no-underline">Back to models</a></Button>}
      />

      <Card className="space-y-4 p-5">
        <SourceTabs value={tab} onChange={setTab} />
        {tab === "glue" && <GlueSource domain={domain} onLoaded={loaded} />}
        {tab === "repo" && <RepoSource domain={domain} onLoaded={loaded} />}
      </Card>

      <Card className="space-y-4 p-5">
        <div className="flex flex-wrap items-center gap-3">
          <FileCode2 className="size-5 text-muted-foreground" />
          <div className="font-medium">Script</div>
          {fileName && <Badge tone="info">{fileName}</Badge>}
          {source && <SourceBadge source={source} />}
          <label className="ml-auto inline-flex cursor-pointer items-center gap-2 rounded-md border px-3 py-1.5 text-sm hover:bg-accent">
            <Upload className="size-4" /> Upload .py or .sql
            <input type="file" accept=".py,.sql,.txt" className="hidden" onChange={onFile} aria-label="Upload script" />
          </label>
        </div>
        <Textarea
          value={script}
          onChange={(e) => { setScript(e.target.value); setSource(null); setJobArgs([]); setResult(null); }}
          placeholder={'latest = spark.sql("""SELECT ... FROM db.table""")\nlatest.createOrReplaceTempView("latest")\n...'}
          className="min-h-64 font-mono text-xs leading-5"
          spellCheck={false}
          aria-label="Script"
        />
        <JobArguments args={jobArgs} />
        <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_10rem_auto] md:items-end">
          <div>
            <Label>Model name</Label>
            <Input value={model} onChange={(e) => setModel(e.target.value)} placeholder="named after the job's target when left empty" className="mt-1 font-mono" aria-label="Model name" />
          </div>
          <div>
            <Label>Layer</Label>
            <NativeSelect value={layer} onChange={(e) => setLayer(e.target.value)} className="mt-1" aria-label="Layer">
              <option value="master">master</option>
              <option value="base">base</option>
              <option value="mart">mart</option>
            </NativeSelect>
          </div>
          <Button onClick={() => analyse.mutate()} disabled={!script.trim() || analyse.isPending}>
            <Wand2 /> {analyse.isPending ? "Reading the script…" : result ? "Analyse again" : "Analyse script"}
          </Button>
        </div>
        <ErrorState error={analyse.error} />
      </Card>

      {result && (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
            <Stat label="Steps" value={result.steps.length} />
            <Stat label="Tables matched" value={`${result.tables.length - unmapped.length} of ${result.tables.length}`} tone={unmapped.length ? "warn" : "good"} />
            <Stat label="Replaced by declarations" value={result.replaced.length} />
            <Stat label="Questions for you" value={result.questions.length} tone={result.questions.length ? "warn" : "good"} />
            <Stat label="Load" value={`${result.load.pattern}${result.load.publish === "wap" ? " · audited" : ""}`} />
          </div>

          <Card className="space-y-3 p-5">
            <div className="flex items-center gap-2 font-medium"><ListChecks className="size-5 text-muted-foreground" /> Tables the job reads</div>
            <p className="text-xs text-muted-foreground">Each physical table becomes an input of the model. Pick the catalog object or model it is; environment-specific names never go into the spec.</p>
            <div className="overflow-hidden rounded-lg border">
              <table className="w-full text-sm">
                <thead className="bg-muted text-left text-xs text-muted-foreground">
                  <tr><th className="px-3 py-2">In the script</th><th className="px-3 py-2">Alias in steps</th><th className="px-3 py-2">Catalog object or model</th></tr>
                </thead>
                <tbody className="divide-y">
                  {result.tables.map((t) => (
                    <tr key={t.table}>
                      <td className="px-3 py-2"><Mono className="text-xs">{t.table}</Mono></td>
                      <td className="px-3 py-2"><Mono className="text-xs">{t.alias}</Mono></td>
                      <td className="px-3 py-2">
                        {t.ref && !mapping[t.table] ? (
                          <span className="inline-flex items-center gap-1.5"><CheckCircle2 className="size-4 text-success" /><Mono className="text-xs">{t.ref}</Mono><span className="text-xs text-muted-foreground">({t.kind}, matched by name)</span></span>
                        ) : (
                          <NativeSelect value={mapping[t.table] ?? ""} onChange={(e) => setMapping({ ...mapping, [t.table]: e.target.value })} aria-label={`Map ${t.table}`} className="h-8 w-72 text-xs">
                            <option value="">Choose…</option>
                            {picks.map((p) => <option key={p.ref} value={p.ref}>{p.ref} ({p.system})</option>)}
                          </NativeSelect>
                        )}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </Card>

          <Card className="space-y-3 p-5">
            <div className="flex items-center gap-2 font-medium"><FileInput className="size-5 text-muted-foreground" /> Steps</div>
            <ol className="space-y-2">
              {result.steps.map((s, i) => (
                <li key={s.name} className="rounded-lg border p-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-xs text-muted-foreground">{i + 1}</span>
                    <Mono className="font-medium">{s.name}</Mono>
                    <Badge tone={s.type === "sql" ? "muted" : "info"}>{stepLabel(s.type)}</Badge>
                    {result.output === s.name && <Badge tone="good">output</Badge>}
                    {s.keep && s.keep !== "none" && <Badge tone="info" title="Keeps its rows; a new Spark stage starts here">keep: {s.keep}{s.storage ? ` (${s.storage.replace(/_/g, " ")})` : ""}</Badge>}
                    {s.hints?.broadcast?.length ? <Badge tone="muted">broadcast {s.hints.broadcast.join(", ")}</Badge> : null}
                    {s.hints?.repartition && <Badge tone="muted">repartition{s.hints.repartition.partitions ? ` ${s.hints.repartition.partitions}` : ""}{s.hints.repartition.by?.length ? ` by ${s.hints.repartition.by.join(", ")}` : ""}</Badge>}
                    {s.hints?.coalesce ? <Badge tone="muted">coalesce {s.hints.coalesce}</Badge> : null}
                    <span className="ml-auto text-xs text-muted-foreground">{s.description}</span>
                  </div>
                  {s.type === "sql" && <pre className="mt-2 max-h-40 overflow-auto rounded bg-muted p-2 text-xs">{s.sql}</pre>}
                  {s.type === "latest_per_key" && (
                    <p className="mt-1 text-xs text-muted-foreground">One row per <Mono className="text-xs">{s.partition_by?.join(", ")}</Mono> from <Mono className="text-xs">{s.from}</Mono>, first by <Mono className="text-xs">{s.order_by?.join(", ")}</Mono>{s.filter ? <> where <Mono className="text-xs">{s.filter}</Mono></> : null}</p>
                  )}
                  {s.type === "aggregate" && (
                    <p className="mt-1 text-xs text-muted-foreground">Group <Mono className="text-xs">{s.from}</Mono> by <Mono className="text-xs">{s.group_by?.join(", ")}</Mono>: {s.measures?.map((m) => m.name).join(", ")}</p>
                  )}
                </li>
              ))}
            </ol>
          </Card>

          <div className="grid gap-5 lg:grid-cols-2">
            <Card className="space-y-3 p-5">
              <div className="flex items-center gap-2 font-medium"><Replace className="size-5 text-muted-foreground" /> Replaced by declarations ({result.replaced.length})</div>
              <ul className="space-y-2 text-sm">
                {result.replaced.map((r, i) => (
                  <li key={i} className="rounded-md border p-2">
                    <div className="flex items-center gap-2"><Badge tone="info">{KIND_LABEL[r.kind] ?? r.kind}</Badge>{r.line && <span className="text-xs text-muted-foreground">line {r.line}</span>}</div>
                    <div className="mt-1 truncate font-mono text-xs text-muted-foreground" title={r.found}>{r.found}</div>
                    <div className="mt-1 text-xs">→ {r.replaced_by}</div>
                  </li>
                ))}
              </ul>
            </Card>
            <Card className="space-y-3 p-5">
              <div className="flex items-center gap-2 font-medium"><CircleHelp className="size-5 text-muted-foreground" /> Questions for you ({result.questions.length})</div>
              <p className="text-xs text-muted-foreground">Kept on the draft for the reviewer; answer them in the designer before publishing.</p>
              <ul className="space-y-2 text-sm">
                {result.questions.map((q, i) => (
                  <li key={i} className="rounded-md border border-warning/40 bg-warning-soft/40 p-2">
                    <div className="flex items-center gap-2"><Badge tone="warn">{KIND_LABEL[q.kind] ?? q.kind}</Badge>{q.line && <span className="text-xs text-muted-foreground">line {q.line}</span>}</div>
                    {q.found && <div className="mt-1 truncate font-mono text-xs text-muted-foreground" title={q.found}>{q.found}</div>}
                    <div className="mt-1 text-xs">{q.question}</div>
                  </li>
                ))}
              </ul>
            </Card>
          </div>

          <Card className="space-y-3 p-5">
            <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_auto] md:items-end">
              <div>
                <Label>Key (columns that identify a row of the output)</Label>
                <Input value={keyText} onChange={(e) => setKeyText(e.target.value)} className="mt-1 font-mono text-xs" placeholder="account_id" aria-label="Key columns" />
              </div>
              <Button onClick={() => create.mutate()} disabled={!canCreate || create.isPending}>
                <CheckCircle2 /> {create.isPending ? "Creating…" : "Create draft model"}
              </Button>
            </div>
            {unmapped.length > 0 && <Callout tone="warn" icon={<XCircle />} title={`Map ${unmapped.length} table${unmapped.length > 1 ? "s" : ""} to the catalog first`}>{unmapped.map((t) => t.table).join(", ")}</Callout>}
            <ErrorState error={create.error} />
            <p className="text-xs text-muted-foreground">The draft opens in the model designer. You can preview every step on the input data before you publish.</p>
          </Card>
        </>
      )}
    </div>
  );
}
