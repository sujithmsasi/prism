import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { ArrowLeft, Check, CloudDownload, Copy, ExternalLink, FileSpreadsheet, KeyRound, Plug, Rocket, ScanSearch, Shapes, ShieldCheck, Sparkles, Upload, Wand2 } from "lucide-react";
import { api, type AiStatus, type AppFlowOptions, type LoadedBefore, type Profile, type SourceSystem, type SourceType } from "@/api";
import { METHOD_NAME_HINT, methodOnlyName } from "@/workspace";
import { ConnectorIcon, connectorLabel, methodLabel, methodsLabel } from "@/components/health";
import { SfObjectCombobox } from "@/components/SfObjectCombobox";
import { AddDatabaseSource } from "./DatabaseSource";
import { JsonOnboarding } from "./JsonOnboarding";
import { sfKey, sfObjectName } from "./SalesforceSource";
import { ActionBar } from "@/components/ActionBar";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, NativeSelect, Textarea } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { queryClient, useDomain } from "@/queries";
import { href } from "@/router";

const STEPS = [
  { label: "Ingestion method", icon: Shapes },
  { label: "Source details", icon: Upload },
  { label: "Profile", icon: ScanSearch },
  { label: "Draft and review", icon: Wand2 },
  { label: "Approve and publish", icon: ShieldCheck },
  { label: "Run", icon: Rocket },
];

export function Stepper({ at }: { at: number }) {
  return (
    <ol className="flex flex-wrap items-center gap-2" aria-label="Onboarding steps">
      {STEPS.map((s, i) => {
        const Icon = i < at ? Check : s.icon;
        return (
          <li key={s.label} className="flex items-center gap-2">
            <span
              className={cn(
                "flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium [&_svg]:size-3.5",
                i < at && "border-success/40 bg-success-soft text-success",
                i === at && "border-primary/50 bg-info-soft text-primary",
                i > at && "text-muted-foreground",
              )}
            >
              <Icon /> {i + 1}. {s.label}
            </span>
            {i < STEPS.length - 1 && <span className="h-px w-4 bg-border" />}
          </li>
        );
      })}
    </ol>
  );
}

export const SNAKE = /^[a-z][a-z0-9_]*$/;

/** The system's method for a connector, if it has one (D104). */
export const methodOf = (s: SourceSystem | undefined, connector: string) => s?.methods.find((m) => m.connector === connector);

/** Add the method to the system when it does not have it yet, so the object can use it (D104). */
export async function ensureMethod(domain: string, s: SourceSystem | undefined, connector: string, cdcTool?: string | null) {
  if (!s || methodOf(s, connector)) return;
  await api.addSystemMethod(domain, s.name, { connector, cdc_tool: cdcTool ?? null });
}

export function FileOnboarding({ domain, system: initialSystem = null }: { domain: string; system?: string | null }) {
  const dom = useDomain(domain);
  const [system, setSystem] = useState<string | null>(initialSystem);
  const [newSystem, setNewSystem] = useState("");
  const [profile, setProfile] = useState<Profile | null>(null);
  const [loadedBefore, setLoadedBefore] = useState<LoadedBefore[]>([]);
  const [objectName, setObjectName] = useState("");
  const [pattern, setPattern] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draftError, setDraftError] = useState<unknown>(null);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const ai = useQuery({ queryKey: ["ai-status"], queryFn: api.aiStatus });

  if (dom.error) return <ErrorState error={dom.error} />;
  if (!dom.data) return <PageSkeleton />;
  // Any source system can take files: one without a CSV files method gets it when the draft is created (D104).
  // Systems that already have it come first.
  const systems = [...dom.data.source_systems].sort(
    (a, b) => Number(!methodOf(a, "file_csv")) - Number(!methodOf(b, "file_csv")) || a.name.localeCompare(b.name),
  );
  const sys = system ?? systems[0]?.name ?? "__new";
  const chosen = systems.find((s) => s.name === sys);
  const fileMethod = methodOf(chosen, "file_csv");
  const newOk = SNAKE.test(newSystem) && !methodOnlyName(newSystem);
  const createSystem = async () => {
    setBusy("system");
    setError(null);
    try {
      const s = await api.addSourceSystem(domain, { name: newSystem, connector: "file_csv" });
      await queryClient.invalidateQueries();
      setSystem(s.name);
      setNewSystem("");
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(null);
    }
  };

  const loadSample = async (get: () => Promise<{ id: string }>) => {
    if (sys === "__new") {
      setError("Add the source system first, then upload its sample file.");
      return;
    }
    setBusy("upload");
    setError(null);
    setDraftError(null);
    try {
      const sample = await get();
      const [p, s] = await Promise.all([api.profile(sample.id), api.suggest(domain, sys, sample.id)]);
      setProfile(p);
      setLoadedBefore(s.loaded_before ?? []);
      setObjectName(s.object);
      setPattern(s.file_pattern);
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(null);
    }
  };
  const onFile = (file: File | undefined) => file && loadSample(() => api.uploadSample(file));

  // Drafting runs in the background (up to a minute with AI). Its progress and any failure show in the action bar,
  // which sticks to the bottom of the window until the editor opens, so scrolling up loses nothing.
  const createDraft = async (useAi: boolean) => {
    if (!profile) return;
    setBusy(useAi ? "ai" : "draft");
    setDraftError(null);
    try {
      await ensureMethod(domain, chosen, "file_csv");
      await api.onboard({ domain, system: sys, object: objectName, sample_id: profile.sample.id, use_ai: useAi });
      await queryClient.invalidateQueries();
      window.location.hash = href.edit(domain, objectName);
    } catch (e) {
      setDraftError(e);
      setBusy(null);
    }
  };

  const nameOk = SNAKE.test(objectName);
  const taken = dom.data.objects.some((o) => o.object === objectName);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Onboard a source object · {domain}{initialSystem ? ` · ${initialSystem}` : ""}</>}
        title="Onboard a source object"
        description="Upload a sample file. PRISM reads it and writes a draft spec for you. Check the draft in the spec editor, approve and publish it, then run it."
      />
      <Stepper at={profile ? 2 : 1} />
      <ChangeType domain={domain} label="File based" system={initialSystem} />
      <ErrorState error={error} />

      <Card>
        <CardHeader>
          <div>
            <CardTitle>2. Source and sample</CardTitle>
            <CardDescription>Pick the source system and give PRISM a sample file of the new object.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="grid gap-6 lg:grid-cols-[260px_minmax(0,1fr)]">
          <div className="flex flex-col gap-1.5">
            <span className="text-xs font-medium text-muted-foreground">Source system</span>
            <NativeSelect aria-label="Source system" value={sys} onChange={(e) => setSystem(e.target.value)} disabled={!!profile}>
              {systems.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name} · {methodsLabel(s.methods)}
                </option>
              ))}
              <option value="__new">New source system…</option>
            </NativeSelect>
            {sys === "__new" ? (
              <div className="flex flex-col gap-1.5">
                <Input
                  className="font-mono text-xs"
                  aria-label="New system name"
                  placeholder="bank_gateway"
                  value={newSystem}
                  onChange={(e) => setNewSystem(e.target.value)}
                  onKeyDown={(e) => e.key === "Enter" && newOk && !busy && createSystem()}
                />
                <span className={methodOnlyName(newSystem) ? "text-xs text-danger" : "text-xs text-muted-foreground"}>
                  {methodOnlyName(newSystem) ? METHOD_NAME_HINT : `Files land in landing/${domain}/${newSystem || "system"}/`}
                </span>
                <Button size="sm" variant="outline" disabled={!newOk || !!busy} onClick={createSystem}>
                  {busy === "system" ? "Adding…" : "Add source system"}
                </Button>
              </div>
            ) : (
              <span className="text-xs text-muted-foreground">
                {fileMethod
                  ? fileMethod.landing_location
                  : `${sys} has no CSV files method yet. It is added when the draft is created, with its own landing folder.`}
              </span>
            )}
          </div>
          <div>
            <div
              onDragOver={(e) => {
                e.preventDefault();
                setDragging(true);
              }}
              onDragLeave={() => setDragging(false)}
              onDrop={(e) => {
                e.preventDefault();
                setDragging(false);
                onFile(e.dataTransfer.files[0]);
              }}
              className={cn(
                "flex flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed px-6 py-8 text-center transition-colors",
                dragging ? "border-primary bg-info-soft" : "border-border",
              )}
            >
              <span className="grid size-10 place-items-center rounded-full bg-muted text-muted-foreground">
                <FileSpreadsheet className="size-5" />
              </span>
              {profile ? (
                <div className="text-sm">
                  <Mono>{profile.sample.name}</Mono>{" "}
                  <span className="text-muted-foreground">· {(profile.sample.size / 1024).toFixed(1)} KB</span>
                </div>
              ) : (
                <div className="text-sm">
                  <span className="font-medium">Drop a CSV here</span>
                  <span className="text-muted-foreground"> or choose a file</span>
                </div>
              )}
              <div className="flex flex-wrap justify-center gap-2">
                <input ref={fileInput} type="file" accept=".csv,text/csv" className="hidden" onChange={(e) => onFile(e.target.files?.[0])} />
                <Button variant="outline" onClick={() => fileInput.current?.click()} disabled={busy !== null}>
                  <Upload /> {profile ? "Choose another file" : "Choose file"}
                </Button>
                <Button variant="secondary" onClick={() => loadSample(() => api.createSynthetic("payout_summary"))} disabled={busy !== null}>
                  <Sparkles /> {busy === "upload" ? "Profiling…" : "Use the synthetic payout sample"}
                </Button>
              </div>
              <p className="text-xs text-muted-foreground">CSV with a header row, up to 20 MB. Synthetic data only: never upload real payment files.</p>
            </div>
          </div>
        </CardContent>
      </Card>

      {profile && (
        <>
          <LoadedBeforeNote hits={loadedBefore} />
          <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
            <StatCard label="Rows profiled" value={profile.rows.toLocaleString()} icon={<ScanSearch />} />
            <StatCard label="Columns" value={profile.columns.length} icon={<FileSpreadsheet />} />
            <StatCard label="Candidate key" value={profile.candidate_key.length} hint={profile.candidate_key.join(", ")} icon={<KeyRound />} />
            <StatCard
              label="Columns with blanks"
              value={profile.columns.filter((c) => c.nulls > 0).length}
              hint="Become optional columns"
            />
          </div>

          <Card>
            <CardHeader>
              <div>
                <CardTitle>3. Profile</CardTitle>
                <CardDescription>PRISM guessed each column's type (text, number, date) from the sample. The draft starts from these.</CardDescription>
              </div>
            </CardHeader>
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead>Header</TableHead>
                  <TableHead>Column name</TableHead>
                  <TableHead>Inferred type</TableHead>
                  <TableHead className="text-right">Blanks</TableHead>
                  <TableHead className="text-right">Distinct</TableHead>
                  <TableHead>Examples</TableHead>
                  <TableHead>Key</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {profile.columns.map((c) => (
                  <TableRow key={c.header}>
                    <TableCell className="font-medium">{c.header}</TableCell>
                    <TableCell className="font-mono text-xs">{c.name}</TableCell>
                    <TableCell>
                      <Badge tone="outline" className="font-mono">{c.type}</Badge>
                      {c.pattern && <Badge tone="info" className="ml-1 font-mono">{c.pattern}</Badge>}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {c.nulls === 0 ? <span className="text-muted-foreground">0</span> : `${c.nulls} (${Math.round(c.null_rate * 100)}%)`}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{c.distinct}</TableCell>
                    <TableCell className="max-w-72 truncate font-mono text-xs text-muted-foreground">{c.examples.join(" · ")}</TableCell>
                    <TableCell>
                      {profile.candidate_key.includes(c.header) && (
                        <Badge tone="good">
                          <KeyRound /> Key
                        </Badge>
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </Card>

          <Card className="mb-0 rounded-b-none">
            <CardHeader>
              <div>
                <CardTitle>4. Draft the spec</CardTitle>
                <CardDescription>Name the object; PRISM writes a draft spec you review in the editor before anything is published.</CardDescription>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <div className="grid gap-4 md:grid-cols-2">
                <label className="flex flex-col gap-1.5">
                  <span className="text-xs font-medium text-muted-foreground">Object name</span>
                  <Input className="font-mono text-xs" aria-invalid={!nameOk || taken} value={objectName} onChange={(e) => setObjectName(e.target.value)} />
                  {!nameOk && <span className="text-xs text-danger">Use snake_case: lowercase letters, digits and underscores.</span>}
                  {taken && <span className="text-xs text-danger">This object already exists. Pick another name, or edit its spec.</span>}
                </label>
                <div className="flex flex-col gap-1.5">
                  <span className="text-xs font-medium text-muted-foreground">File pattern (suggested)</span>
                  <Input className="font-mono text-xs" value={pattern} readOnly />
                  <span className="text-xs text-muted-foreground">You can change it in the editor.</span>
                </div>
              </div>
              <AiDraftChoice status={ai.data} />
            </CardContent>
          </Card>
          <ActionBar
            attached
            label="Draft the spec"
            working={busy === "ai" ? "Drafting with AI" : busy === "draft" ? "Writing the rule-based draft" : null}
            workingNote={
              busy === "ai"
                ? "This can take up to a minute. The editor opens when the draft is ready."
                : "The editor opens when the draft is ready."
            }
            error={draftError}
            status={!nameOk || taken ? "Give the object a free snake_case name first." : "Pick how to write the draft."}
          >
            <Button variant="outline" onClick={() => createDraft(false)} disabled={busy !== null || !nameOk || taken}>
              <Wand2 /> {busy === "draft" ? "Drafting…" : "Rule-based draft"}
            </Button>
            <Button onClick={() => createDraft(true)} disabled={busy !== null || !nameOk || taken}>
              <Sparkles /> {busy === "ai" ? "Drafting with AI…" : "Draft with AI and open the editor"}
            </Button>
          </ActionBar>
        </>
      )}
    </div>
  );
}

/** Explains what Draft with AI sends and what happens when the AI cannot be reached. */
export function AiDraftChoice({ status }: { status: AiStatus | undefined }) {
  if (status && !status.available) {
    return (
      <Callout
        tone="warn"
        icon={<Sparkles />}
        title="AI drafting is not set up"
        action={
          <a href="#/settings/llm" className="text-sm font-medium">
            Open Settings
          </a>
        }
      >
        {status.reason} Draft with AI still works: it falls back to the rule-based draft and says so in the editor.
      </Callout>
    );
  }
  return (
    <Callout tone="info" icon={<Sparkles />} title="Draft with AI">
      {status ? <Mono>{status.model}</Mono> : "The configured model"} reads the profile and the first 15 sample rows
      (nothing else leaves this machine) and proposes business names, descriptions, types, the key, required columns,
      patterns and tests, with a short rationale. PRISM validates the draft and checks it against the whole sample
      before the editor opens. If the call fails you get the rule-based draft (names from headers, types from the
      profile, key from the candidate key) with a notice.
    </Callout>
  );
}

// Source type first (D53) ------------------------------------------------------------------------------

const errText = (e: unknown) => (e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));

/** The wizard asks for the source type (the ingestion method) first; file and JDBC go to the flows that run, the rest
 * to a form. Opened from a source system page, the system is filled in (D104). */
export function OnboardWizard({ domain, type = null, system = null }: { domain: string; type?: string | null; system?: string | null }) {
  const types = useQuery({ queryKey: ["source-types"], queryFn: api.sourceTypes });
  const dom = useDomain(domain);
  const sys = system ? dom.data?.source_systems.find((s) => s.name === system) : undefined;
  if (!type) return <SourceTypeStep domain={domain} types={types.data} error={types.error} system={system} sourceSystem={sys} />;
  if (type === "file") return <FileOnboarding domain={domain} system={system} />;
  if (type === "json") return <JsonOnboarding domain={domain} system={system} />;
  if (types.error) return <ErrorState error={types.error} />;
  if (!types.data) return <PageSkeleton />;
  if (type === "jdbc") return <JdbcOnboarding domain={domain} system={system} />;
  const [id, option] = type.split(":");
  const t = types.data.find((x) => x.id === id);
  if (!t) {
    return <SourceTypeStep domain={domain} types={types.data} system={system} sourceSystem={sys} error={new Error(`unknown source type ${type}`)} />;
  }
  return <ConnectorOnboarding domain={domain} type={t} option={option ?? t.options?.[0]?.id ?? null} system={system} />;
}

export function ChangeType({ domain, label, system = null }: { domain: string; label: string; system?: string | null }) {
  return (
    <div className="flex items-center gap-2 text-sm text-muted-foreground">
      Ingestion method: <span className="font-medium text-foreground">{label}</span>
      <a href={href.onboard(domain, null, system)} className="inline-flex items-center gap-1 font-medium">
        <ArrowLeft className="size-3.5" /> Change
      </a>
    </div>
  );
}

export function SourceTypeStep({
  domain,
  types,
  error,
  system = null,
  sourceSystem: sys,
}: {
  domain: string;
  types: SourceType[] | undefined;
  error?: unknown;
  system?: string | null;
  /** The system the object is for, to mark the methods it already has (D104). */
  sourceSystem?: SourceSystem;
}) {
  const [salesforce, setSalesforce] = useState(false);
  // Methods the system already has; a CDC system has one tool, so the other CDC tool is not offered.
  const has = (t: SourceType) => !!sys?.methods.some((m) => m.connector === t.connector && (t.connector !== "cdc" || (m.cdc_tool ?? "qlik") === t.cdc_tool));
  const blocked = (t: SourceType) => !!sys && t.connector === "cdc" && !has(t) && sys.methods.some((m) => m.connector === "cdc");
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Onboard a source object · {domain}{system ? ` · ${system}` : ""}</>}
        title={system ? <>New object in <Mono className="text-2xl">{system}</Mono></> : "Onboard a source object"}
        description={
          system
            ? `Pick how this object's data arrives. A method ${system} does not have yet is added to it with its own settings; files, database tables and REST APIs run end to end today.`
            : "Pick how the data arrives. Files, database tables and REST APIs fully work today. You can set up, review and publish the other types now. They run once PRISM supports them."
        }
      />
      <Stepper at={0} />
      <ErrorState error={error ?? null} />
      <Card>
        <CardHeader>
          <div>
            <CardTitle>1. Ingestion method</CardTitle>
            <CardDescription>
              {sys ? `${system} delivers data by ${methodsLabel(sys.methods)}. Which method does the new object use?` : "What kind of source is the new object read from?"}
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          {!types ? (
            <PageSkeleton />
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3 3xl:grid-cols-4" role="list" aria-label="Source types">
              {types.map((t) => {
                const open = t.options && salesforce;
                const body = (
                  <>
                    <div className="flex flex-wrap items-center gap-2">
                      <ConnectorIcon connector={t.connector} className="text-primary" />
                      <span className="font-medium">{t.label}</span>
                      {sys && has(t) && <Badge tone="info">On {system}</Badge>}
                      <Badge tone={t.runs ? "good" : "muted"} className="ml-auto">
                        {t.runs ? "Runs" : "Spec only"}
                      </Badge>
                    </div>
                    <p className="mt-1.5 text-left text-xs text-muted-foreground">
                      {blocked(t) ? `${system} already has CDC by another tool; a system has one CDC tool.` : t.hint}
                    </p>
                  </>
                );
                return (
                  <div key={t.id} role="listitem" className={cn("rounded-lg border p-3 transition-colors", open && "border-primary/50 bg-info-soft")}>
                    {t.options ? (
                      <>
                        <button type="button" className="block w-full" onClick={() => setSalesforce((v) => !v)} aria-expanded={!!open}>
                          {body}
                        </button>
                        {open && (
                          <div className="mt-3 grid gap-2">
                            {t.options.map((o) => (
                              <a key={o.id} href={href.onboard(domain, `${t.id}:${o.id}`, system)} className="rounded-md border bg-card px-3 py-2 text-sm hover:border-primary/50">
                                <span className="font-medium text-foreground">{o.label}</span>
                                <span className="block text-xs text-muted-foreground">{o.hint}</span>
                              </a>
                            ))}
                          </div>
                        )}
                      </>
                    ) : blocked(t) ? (
                      <div className="cursor-not-allowed opacity-60" aria-disabled="true">
                        {body}
                      </div>
                    ) : (
                      <a href={href.onboard(domain, t.id, system)} className="block text-foreground no-underline">
                        {body}
                      </a>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

export function JdbcOnboarding({ domain, system = null }: { domain: string; system?: string | null }) {
  const dom = useDomain(domain);
  const [adding, setAdding] = useState<boolean | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  if (dom.error) return <ErrorState error={dom.error} />;
  if (!dom.data) return <PageSkeleton />;
  const target = system ? dom.data.source_systems.find((s) => s.name === system) : undefined;
  // From a system page: that system only. A system without JDBC gets the method, then its Connection tab (D104).
  if (target && !methodOf(target, "jdbc")) {
    const addJdbc = async () => {
      setBusy(true);
      setError(null);
      try {
        await ensureMethod(domain, target, "jdbc");
        await queryClient.invalidateQueries();
        window.location.hash = href.system(domain, target.name, "database");
      } catch (e) {
        setError(errText(e));
        setBusy(false);
      }
    };
    return (
      <div className="space-y-6">
        <PageHeader
          eyebrow={<>Onboard a source object · {domain} · {target.name}</>}
          title="Onboard database tables"
          description="Connect to the database (type, server and sign-in) and list its tables. Pick the tables you want, and PRISM writes a draft spec for each one."
        />
        <Stepper at={1} />
        <ChangeType domain={domain} label="JDBC" system={system} />
        <ErrorState error={error} />
        <Card>
          <CardHeader>
            <div>
              <CardTitle>2. Add JDBC to {target.name}</CardTitle>
              <CardDescription>
                {target.name} delivers data by {methodsLabel(target.methods)} today. Adding JDBC gives it a connection of its own, kept
                in .env under its own secret name, beside its other methods.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent>
            <Button onClick={addJdbc} disabled={busy}>
              <Plug /> {busy ? "Adding…" : `Add JDBC to ${target.name} and connect`}
            </Button>
          </CardContent>
        </Card>
      </div>
    );
  }
  const systems = dom.data.source_systems.filter((s) => methodOf(s, "jdbc") && (!target || s.name === target.name));
  const showForm = !target && (adding ?? systems.length === 0);
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Onboard a source object · {domain}</>}
        title="Onboard database tables"
        description="Connect to the database (type, server and sign-in) and list its tables. Pick the tables you want, and PRISM writes a draft spec for each one."
      />
      <Stepper at={1} />
      <ChangeType domain={domain} label="JDBC" system={system} />
      <Card>
        <CardHeader>
          <div>
            <CardTitle>2. Pick the database</CardTitle>
            <CardDescription>Open an existing database source to import its tables, or add a new one below.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-2">
          {systems.map((s) => (
            <a key={s.name} href={href.system(domain, s.name, "database")} className="flex items-center gap-3 rounded-lg border px-3 py-2.5 text-foreground hover:border-primary/50">
              <ConnectorIcon connector="jdbc" />
              <span className="font-mono text-sm">{s.name}</span>
              <span className="truncate text-xs text-muted-foreground">{s.description}</span>
              <span className="ml-auto inline-flex items-center gap-1 text-sm font-medium text-primary">
                Import tables <ExternalLink className="size-3.5" />
              </span>
            </a>
          ))}
          {systems.length === 0 && <p className="text-sm text-muted-foreground">This domain has no database source yet.</p>}
          {!showForm && !target && (
            <Button variant="outline" size="sm" onClick={() => setAdding(true)}>
              <Plug /> Add a new database source
            </Button>
          )}
        </CardContent>
      </Card>
      {/* The same form as "Add database source" on the domain page: type, server, sign-in, test (D55). */}
      {showForm && <AddDatabaseSource domain={domain} onClose={() => setAdding(false)} />}
    </div>
  );
}

const CDC_HINT: Record<string, string> = {
  qlik: "header__change_oper (I, U, D) and header__change_seq are added as columns.",
  aws_dms:
    "Column order: first Op (I insert, U update, D delete), then the time column if any. Then your columns, then transact_seq ($AR_H_CHANGE_SEQ). Files without a header row are read in this order.",
};

const splitList = (text: string) =>
  text
    .split(/[\n,]/)
    .map((x) => x.trim())
    .filter(Boolean);

/** Connection details for CDC, Kafka and Salesforce objects: saved in the spec; Run is not available yet. */
export function ConnectorOnboarding({
  domain,
  type,
  option,
  system: initialSystem = null,
}: {
  domain: string;
  type: SourceType;
  option: string | null;
  system?: string | null;
}) {
  const dom = useDomain(domain);
  const [system, setSystem] = useState<string | null>(initialSystem);
  const [newSystem, setNewSystem] = useState("");
  const [objectName, setObjectName] = useState("");
  const [fields, setFields] = useState<Record<string, string>>({});
  const [columns, setColumns] = useState("");
  const [key, setKey] = useState("");
  const [sample, setSample] = useState<{ id: string; name: string } | null>(null);
  const [sampleProfile, setSampleProfile] = useState<Profile | null>(null);
  const [loadedBefore, setLoadedBefore] = useState<LoadedBefore[]>([]);
  const [profiling, setProfiling] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const fileInput = useRef<HTMLInputElement>(null);
  // Salesforce objects are picked from the org and drafted from their describe (D124), unless typed by hand.
  const [sfPick, setSfPick] = useState("");
  const [sfExtract, setSfExtract] = useState<"incremental" | "full">("incremental");
  const [sfKnown, setSfKnown] = useState(false);
  const [manual, setManual] = useState(false);
  const [sfConn, setSfConn] = useState("default");

  if (dom.error) return <ErrorState error={dom.error} />;
  if (!dom.data) return <PageSkeleton />;
  // Any system can take this method (D104); systems that already have it come first. A system with CDC by the other
  // tool cannot: a system has one CDC tool.
  const method = (s: SourceSystem | undefined) => methodOf(s, type.connector);
  const conflict = (s: SourceSystem | undefined) => type.connector === "cdc" && !!method(s) && (method(s)?.cdc_tool ?? "qlik") !== type.cdc_tool;
  const systems = [...dom.data.source_systems].sort(
    (a, b) => Number(!method(a)) - Number(!method(b)) || a.name.localeCompare(b.name),
  );
  const sys = system ?? systems.find((s) => method(s) && !conflict(s))?.name ?? "__new";
  const chosen = systems.find((s) => s.name === sys);
  const chosenMethod = method(chosen);
  const label = option ? `${type.label} · ${type.options?.find((o) => o.id === option)?.label ?? option}` : type.label;
  const set = (k: string, v: string) => setFields((f) => ({ ...f, [k]: v }));
  const f = (k: string) => fields[k] ?? "";
  const sobject = f("sobject");

  const required: Record<string, string[]> = {
    kafka: ["topic"],
    salesforce: option === "appflow" && fields.af_flow === "existing" ? ["sobject", "flow_name", "af_landing_prefix"] : ["sobject"],
    cdc: [],
  };
  const missing = (required[type.connector] ?? []).filter((k) => !f(k).trim());
  const nameTaken = dom.data.objects.some((o) => o.object === objectName);
  const nameOk = SNAKE.test(objectName) && !nameTaken;
  const systemOk = sys !== "__new" ? !conflict(chosen) : SNAKE.test(newSystem) && !methodOnlyName(newSystem);
  const columnsOk = !!sample || splitList(columns).length > 0;
  const fromOrg = type.connector === "salesforce" && DESCRIBE_APIS.includes(option ?? "") && !!chosenMethod && !manual;
  const ready = fromOrg ? nameOk && systemOk && !!sfPick.trim() && sfKnown : nameOk && systemOk && columnsOk && missing.length === 0;
  // Why Create draft is greyed out, so a blank field is not mistaken for a file that did not parse (D130)
  const notReady = !systemOk
    ? "Pick or name the source system first."
    : !objectName.trim()
      ? "Name the object to create the draft."
      : !nameOk
        ? nameTaken ? `${objectName} already exists: pick another object name.` : "Use a snake_case object name."
        : !columnsOk
          ? "List the columns, or profile a sample file."
          : missing.length
            ? "Fill in the connection details above."
            : null;
  // A sample is profiled as soon as it is chosen: its columns are shown, and the object name is suggested from the
  // file name when none is typed yet (D130). The draft is made from the same profile.
  const onSample = async (file: File) => {
    setError(null);
    setProfiling(true);
    try {
      const s = await api.uploadSample(file);
      const target = sys !== "__new" ? sys : SNAKE.test(newSystem) ? newSystem : null;
      const [p, suggestion] = await Promise.all([
        api.profile(s.id),
        target ? api.suggest(domain, target, s.id).catch(() => null) : Promise.resolve(null),
      ]);
      setSample({ id: s.id, name: file.name });
      setSampleProfile(p);
      setLoadedBefore(suggestion?.loaded_before ?? []);
      if (suggestion && !objectName.trim()) setObjectName(suggestion.object);
    } catch (err) {
      setError(errText(err));
    } finally {
      setProfiling(false);
      if (fileInput.current) fileInput.current.value = "";
    }
  };
  const clearSample = () => {
    setSample(null);
    setSampleProfile(null);
    setLoadedBefore([]);
  };
  const pickSf = (name: string, known: boolean) => {
    setSfKnown(known);
    if (!objectName || objectName === sfObjectName(sfPick)) setObjectName(name ? sfObjectName(name) : "");
    setSfPick(name);
  };

  const submitFromOrg = async () => {
    setBusy(true);
    setError(null);
    try {
      const { results } = await api.importSalesforceObjects(
        domain,
        sys,
        [{ name: sfPick.trim(), api: option!, object: objectName, ...(option === "pubsub_api" ? {} : { extract: sfExtract }) }],
        { connection: sfConn },
      );
      const r = results[0];
      if (r?.status !== "drafted" || !r.object) throw new Error(r?.status === "exists" ? `${r.name} is already in PRISM as ${r.object}` : (r?.message ?? "nothing was drafted"));
      await queryClient.invalidateQueries();
      window.location.hash = href.edit(domain, r.object);
    } catch (e) {
      setError(errText(e));
      setBusy(false);
    }
  };

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      let target = sys;
      if (sys === "__new") {
        await api.addSourceSystem(domain, { name: newSystem, connector: type.connector, cdc_tool: type.cdc_tool ?? null });
        target = newSystem;
      } else {
        await ensureMethod(domain, chosen, type.connector, type.cdc_tool);
      }
      const source: Record<string, string | AppFlowOptions> = Object.fromEntries(Object.entries(fields).filter(([k, v]) => v.trim() && !k.startsWith("af_")));
      source.connector = type.connector;
      if (type.connector === "salesforce" && option) source.api = option;
      if (type.connector === "salesforce" && option === "appflow") source.appflow = appflowFromFields(fields);
      await api.onboardConnector({
        domain,
        system: target,
        object: objectName,
        source,
        columns: sample ? undefined : splitList(columns),
        key: sample ? undefined : splitList(key),
        sample_id: sample?.id ?? null,
      });
      await queryClient.invalidateQueries();
      window.location.hash = href.edit(domain, objectName);
    } catch (e) {
      setError(errText(e));
      setBusy(false);
    }
  };

  const text = (k: string, title: string, hint?: string, placeholder?: string) => (
    <label className="flex flex-col gap-1.5">
      <span className="text-xs font-medium text-muted-foreground">{title}</span>
      <Input className="font-mono text-xs" aria-label={title} placeholder={placeholder} value={f(k)} onChange={(e) => set(k, e.target.value)} />
      {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
    </label>
  );
  const select = (k: string, title: string, options: [string, string][]) => (
    <label className="flex flex-col gap-1.5">
      <span className="text-xs font-medium text-muted-foreground">{title}</span>
      <NativeSelect aria-label={title} value={f(k) || options[0][0]} onChange={(e) => set(k, e.target.value)}>
        {options.map(([v, l]) => (
          <option key={v} value={v}>{l}</option>
        ))}
      </NativeSelect>
    </label>
  );

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Onboard a source object · {domain}{initialSystem ? ` · ${initialSystem}` : ""}</>}
        title={`Onboard a ${label} source`}
        description="Give the connection details and the columns. PRISM saves them in a draft spec. You review, approve and publish it like any other spec."
      />
      <Stepper at={1} />
      <ChangeType domain={domain} label={label} system={initialSystem} />
      <ErrorState error={error} />
      {type.connector === "salesforce" && option === "appflow" ? (
        <Callout tone="info" icon={<Plug />} title="PRISM generates the flow, then loads what it writes">
          When you publish, PRISM adds an Amazon AppFlow flow next to the object's load. Each finished flow run is loaded as one batch. On your computer,
          Run now makes sample AppFlow output. So you can try the load before AWS is set up.
        </Callout>
      ) : type.connector === "salesforce" && (option === "bulk_api" || option === "rest_api") ? (
        <Callout tone="info" icon={<Plug />} title="Run now pulls the records from the org">
          Run now signs in to Salesforce and reads the object with the {option === "bulk_api" ? "Bulk API 2.0" : "REST API"}. The first run reads every record.
          Later runs read only records that changed since the last run, deletes included. Set up the connection on the source system's Connection and
          objects tab. You can also import objects from there, and PRISM fills in their columns for you.
        </Callout>
      ) : type.connector === "salesforce" && option === "pubsub_api" ? (
        <Callout tone="info" icon={<Plug />} title="Run now listens to the change event channel">
          Run now reads the whole object once. Then it listens for changes for a few minutes. Edit records in Salesforce while it listens, and the
          changes load. First, select the object in Salesforce Setup under Change Data Capture. Listening needs an extra install:
          <code className="mx-1">pip install -e ".[salesforce-pubsub]"</code>.
        </Callout>
      ) : type.runs ? (
        <Callout tone="info" icon={<Plug />} title="Runs from change files">
          {connectorLabel(type.connector, type.cdc_tool)} change files in the object's landing folder run like other files. Inserts, updates and
          deletes apply to the datalake in order, and the datalake keeps every old version of a row
          {type.cdc_tool === "aws_dms" ? ". The full-load files load first, as inserts." : ". The \"before\" copy of each updated row is skipped."}
        </Callout>
      ) : (
        <Callout tone="info" icon={<Plug />} title="Run not available yet">
          You can set up, review and publish {connectorLabel(type.connector, type.cdc_tool)} objects now. PRISM cannot run them yet, so the object
          page will not show Run now.
        </Callout>
      )}

      <Card>
        <CardHeader>
          <div>
            <CardTitle>2. Connection details</CardTitle>
            <CardDescription>The connection itself stays on the source system as a secret name; no URLs or passwords go in the spec.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <label className="flex flex-col gap-1.5">
              <span className="text-xs font-medium text-muted-foreground">Source system</span>
              <NativeSelect aria-label="Source system" value={sys} onChange={(e) => setSystem(e.target.value)}>
                {systems.map((s) => (
                  <option key={s.name} value={s.name}>
                    {s.name} · {methodsLabel(s.methods)}
                  </option>
                ))}
                <option value="__new">New source system…</option>
              </NativeSelect>
              <span className={cn("text-xs", conflict(chosen) ? "text-danger" : "text-muted-foreground")}>
                {conflict(chosen)
                  ? `${sys} has ${methodLabel(chosenMethod!)}; a system has one CDC tool. Pick another system.`
                  : chosenMethod?.connection_ref
                    ? `Connection secret: ${chosenMethod.connection_ref} (set it in .env)`
                    : chosenMethod?.landing_location
                      ? `Change files land in ${chosenMethod.landing_location}`
                      : chosen
                        ? `${sys} has no ${label} method yet. It is added when the draft is created, with its own settings.`
                        : "Created in this domain's local store, like other UI changes."}
              </span>
            </label>
            {sys === "__new" ? (
              <label className="flex flex-col gap-1.5">
                <span className="text-xs font-medium text-muted-foreground">New source system name</span>
                <Input className="font-mono text-xs" aria-label="New system name" placeholder="erp_core" value={newSystem} onChange={(e) => setNewSystem(e.target.value)} />
                <span className={methodOnlyName(newSystem) ? "text-xs text-danger" : "text-xs text-muted-foreground"}>
                  {methodOnlyName(newSystem)
                    ? METHOD_NAME_HINT
                    : type.connector === "cdc"
                    ? `Change files land in landing/${domain}/${newSystem || "system"}/`
                    : `Connection secret: PRISM_${(newSystem || "system").toUpperCase()}_URL`}
                </span>
              </label>
            ) : (
              <div />
            )}
            <label className="flex flex-col gap-1.5">
              <span className="text-xs font-medium text-muted-foreground">Object name</span>
              <Input className="font-mono text-xs" aria-label="Object name" aria-invalid={!!objectName && !nameOk} value={objectName} onChange={(e) => setObjectName(e.target.value)} />
              {objectName && !nameOk && (
                <span className="text-xs text-danger">
                  {nameTaken ? "This object already exists. Pick another name, or edit its spec." : "Use a new snake_case name."}
                </span>
              )}
            </label>
            <div />
            {type.connector === "kafka" && (
              <>
                {text("topic", "Topic", "The Kafka topic this object reads", "payments.settlements.v1")}
                {select("value_format", "Message format", [["json", "JSON"], ["avro", "Avro"], ["csv", "CSV"]])}
                {select("start_from", "Start from", [["earliest", "Earliest offset"], ["latest", "Latest offset"]])}
              </>
            )}
            {fromOrg && !!chosenMethod?.connections?.length && (
              <label className="flex flex-col gap-1.5 md:col-span-2">
                <span className="text-xs font-medium text-muted-foreground">Salesforce connection</span>
                <NativeSelect
                  aria-label="Salesforce connection"
                  className="md:w-1/2"
                  value={sfConn}
                  onChange={(e) => {
                    setSfConn(e.target.value);
                    pickSf("", false);
                  }}
                >
                  <option value="default">default ({chosenMethod.connection_ref})</option>
                  {chosenMethod.connections.map((c) => (
                    <option key={c.name} value={c.name}>
                      {c.name} ({c.connection_ref})
                    </option>
                  ))}
                </NativeSelect>
              </label>
            )}
            {fromOrg && (
              <SalesforceObjectPicker
                key={sfConn}
                connection={sfConn}
                domain={domain}
                system={sys}
                api={option!}
                value={sfPick}
                onPick={pickSf}
                extract={sfExtract}
                setExtract={setSfExtract}
                onManual={() => setManual(true)}
              />
            )}
            {type.connector === "salesforce" && chosenMethod && !fromOrg && option === "appflow" && (
              <div className="md:col-span-2">
                <Callout tone="info" icon={<Plug />} title={`Import from the org instead of typing the object`}>
                  Save {chosen?.name}'s Salesforce connection once, then pick objects from the list. PRISM fills in each one's columns, types and key
                  for you.{" "}
                  <a href={href.system(domain, sys, "salesforce")} className="font-medium">
                    Open Connection and objects
                  </a>
                </Callout>
              </div>
            )}
            {type.connector === "salesforce" && !fromOrg && (
              <>
                {text("sobject", "Salesforce object", "API name, for example Account or Invoice__c", "Account")}
                {(option === "bulk_api" || option === "rest_api") &&
                  select("extract", "Extract", [["full", "Full every run"], ["incremental", "Full first pull, then only changes (needs a SystemModstamp column)"]])}
                {option === "appflow" && (
                  <>
                    {select("extract", "Extract", [["full", "Full: a complete transfer each run"], ["incremental", "Incremental (SystemModstamp, scheduled only)"]])}
                    {select("af_flow", "Flow", [["generated", "PRISM generates it"], ["existing", "An existing flow writes to landing"]])}
                    {f("af_flow") === "existing" ? (
                      <>
                        {text("flow_name", "AppFlow flow name", "The flow that already copies this object", "salesforce-account-to-landing")}
                        {text("af_landing_prefix", "Landing prefix", "Where in the landing bucket that flow writes", "salesforce/account")}
                      </>
                    ) : (
                      <>
                        {select("af_trigger", "Runs", [["scheduled", "On an AppFlow schedule"], ["on_demand", "On demand (Control-M starts it)"]])}
                        {f("af_trigger") !== "on_demand" && text("af_schedule", "Schedule", "AppFlow's expression; once a minute at most", "rate(1days)")}
                      </>
                    )}
                  </>
                )}
                {option === "pubsub_api" &&
                  text("channel", "Event channel", "Leave blank for the object's change event channel", `/data/${sobject || "Account"}ChangeEvent`)}
              </>
            )}
            {type.connector === "cdc" && (
              <>
                {text("location", "Landing location", "Leave blank for the method's landing folder plus the object name", "landing/…/")}
                {text("file_pattern", "File pattern", undefined, f("file_format") === "parquet" ? "*.parquet" : "*.csv")}
                {type.cdc_tool === "aws_dms" && (
                  <>
                    {select("file_format", "File format", [["csv", "CSV (DMS default)"], ["parquet", "Parquet"]])}
                    {f("file_format") !== "parquet" && !sample &&
                      select("csv_header", "Header row", [
                        ["false", "No header row (DMS default)"],
                        ["true", "First row is the header (AddColumnName)"],
                      ])}
                    {text("full_load_pattern", "Full-load files", "Rows without Op load as inserts, before the change files", "LOAD*")}
                    {text("timestamp_column", "Timestamp column", "The endpoint's TimestampColumnName, if it sets one", "dms_commit_ts")}
                  </>
                )}
                <p className="text-xs text-muted-foreground md:col-span-2">{CDC_HINT[type.cdc_tool ?? "qlik"]}</p>
              </>
            )}
          </div>
        </CardContent>
      </Card>

      {fromOrg ? (
        <Card>
          <CardHeader>
            <div>
              <CardTitle>3. Columns from the org</CardTitle>
              <CardDescription>
                Salesforce tells PRISM the object's columns and types. The key is <Mono>Id</Mono>, and <Mono>SystemModstamp</Mono> shows which records
                changed. You can adjust them in the spec editor.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="flex flex-wrap items-center justify-between gap-3">
            <Button variant="ghost" size="sm" onClick={() => setManual(true)}>
              Type the columns instead
            </Button>
            <Button onClick={submitFromOrg} disabled={busy || !ready}>
              <Wand2 /> {busy ? "Drafting…" : "Create draft from the org"}
            </Button>
          </CardContent>
        </Card>
      ) : (
      <Card>
        <CardHeader>
          <div>
            <CardTitle>3. Columns</CardTitle>
            <CardDescription>List the columns, or profile a sample file. Types and descriptions are refined in the spec editor.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          {type.connector === "salesforce" && manual && (
            <Button variant="ghost" size="sm" onClick={() => setManual(false)}>
              Pick the object from the org instead
            </Button>
          )}
          {sample ? (
            <div className="space-y-3">
              <div className="flex flex-wrap items-center gap-3 text-sm">
                <FileSpreadsheet className="size-4" /> <Mono>{sample.name}</Mono>
                {sampleProfile && (
                  <span className="text-xs text-muted-foreground">
                    {sampleProfile.rows.toLocaleString()} rows profiled · {sampleProfile.columns.length} columns
                  </span>
                )}
                <Button variant="ghost" size="sm" onClick={clearSample}>
                  Type the columns instead
                </Button>
              </div>
              <LoadedBeforeNote hits={loadedBefore} />
              {sampleProfile && <SampleColumns profile={sampleProfile} qlik={type.connector === "cdc" && (type.cdc_tool ?? "qlik") === "qlik"} />}
            </div>
          ) : (
            <div className="grid gap-4 md:grid-cols-2">
              <label className="flex flex-col gap-1.5">
                <span className="text-xs font-medium text-muted-foreground">Columns</span>
                <Textarea aria-label="Columns" className="min-h-28 font-mono text-xs" placeholder={"Id\nName\nAmount"} value={columns} onChange={(e) => setColumns(e.target.value)} />
                <span className="text-xs text-muted-foreground">One per line, or comma separated, as the source names them.</span>
              </label>
              <label className="flex flex-col gap-1.5">
                <span className="text-xs font-medium text-muted-foreground">Key columns</span>
                <Input aria-label="Key columns" className="font-mono text-xs" placeholder="first column" value={key} onChange={(e) => setKey(e.target.value)} />
                <span className="text-xs text-muted-foreground">Blank uses the first column.</span>
                <input
                  ref={fileInput}
                  type="file"
                  accept={type.cdc_tool === "aws_dms" ? ".csv,.parquet,text/csv" : ".csv,text/csv"}
                  className="hidden"
                  onChange={(e) => {
                    const file = e.target.files?.[0];
                    if (file) void onSample(file);
                  }}
                />
                <Button variant="outline" size="sm" className="mt-2 self-start" onClick={() => fileInput.current?.click()} disabled={profiling}>
                  <Upload /> {profiling ? "Profiling…" : "Profile a sample file instead"}
                </Button>
              </label>
            </div>
          )}
          <div className="flex flex-wrap items-center justify-end gap-3">
            {!busy && notReady && <span className="text-xs text-muted-foreground">{notReady}</span>}
            <Button onClick={submit} disabled={busy || !ready}>
              <Wand2 /> {busy ? "Drafting…" : "Create draft and open the editor"}
            </Button>
          </div>
        </CardContent>
      </Card>
      )}
    </div>
  );
}

/** Objects that already loaded a file with this content (D130): a second object over the same file is usually a
 * mistake, so onboarding names them before a draft is made. */
export function LoadedBeforeNote({ hits }: { hits: LoadedBefore[] }) {
  if (!hits.length) return null;
  const when = (t: string | null) => (t ? new Date(t).toLocaleString() : null);
  return (
    <Callout tone="warn" icon={<Copy />} title="This file was loaded before">
      <ul className="space-y-1">
        {hits.map((h) => (
          <li key={`${h.domain}.${h.object}`}>
            <a href={href.object(h.domain, h.object, "runs")} className="font-medium">
              {h.domain}.{h.object}
            </a>{" "}
            loaded the same content{h.file ? <> as <Mono>{h.file}</Mono></> : null}
            {when(h.time) ? `, ${when(h.time)}` : ""}
            {h.batch_id ? <> (batch <Mono>{h.batch_id}</Mono>)</> : null}.
          </li>
        ))}
      </ul>
      <p className="mt-1">Open that object to load more files into it, or carry on to onboard this one as a new object.</p>
    </Callout>
  );
}

/** The profiled columns of a sample at the source details step (D130). Qlik header__ columns are marked: they keep
 * their names in the draft and the key comes from the table's own columns. */
export function SampleColumns({ profile, qlik }: { profile: Profile; qlik: boolean }) {
  const isHeader = (h: string) => qlik && h.toLowerCase().startsWith("header__");
  return (
    <div className="space-y-2">
      {qlik && profile.columns.some((c) => isHeader(c.header)) && (
        <p className="text-xs text-muted-foreground">
          Qlik change columns keep their <Mono>header__</Mono> names and stay out of the record hash; the key is taken from the table's own columns.
          Check both in the spec editor.
        </p>
      )}
      <div className="max-h-80 overflow-auto rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Header</TableHead>
              <TableHead>Inferred type</TableHead>
              <TableHead className="text-right">Blanks</TableHead>
              <TableHead>Examples</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {profile.columns.map((c) => (
              <TableRow key={c.header}>
                <TableCell className="font-mono text-xs">
                  {c.header} {isHeader(c.header) && <Badge tone="info" className="ml-1">Qlik change column</Badge>}
                </TableCell>
                <TableCell>
                  <Badge tone="outline" className="font-mono">{isHeader(c.header) && c.type !== "timestamp" ? "string" : c.type}</Badge>
                </TableCell>
                <TableCell className="text-right tabular-nums">{c.nulls}</TableCell>
                <TableCell className="max-w-72 truncate font-mono text-xs text-muted-foreground">{c.examples.join(" · ")}</TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      </div>
    </div>
  );
}

/** Salesforce APIs whose New object page drafts from the object's describe (D124); AppFlow keeps its flow form. */
export const DESCRIBE_APIS = ["bulk_api", "rest_api", "pubsub_api"];

/** Pick a Salesforce object from the system's org: a searchable list filled by Fetch objects (D124). */
function SalesforceObjectPicker({
  connection,
  domain,
  system,
  api: apiName,
  value,
  onPick,
  extract,
  setExtract,
  onManual,
}: {
  connection: string;
  domain: string;
  system: string;
  api: string;
  value: string;
  onPick: (name: string, known: boolean) => void;
  extract: "incremental" | "full";
  setExtract: (v: "incremental" | "full") => void;
  onManual: () => void;
}) {
  const base = sfKey(domain, system, connection);
  const conn = useQuery({ queryKey: [...base, "connection"], queryFn: () => api.salesforceConnection(domain, system, connection), retry: false });
  const [wanted, setWanted] = useState(false);
  const objects = useQuery({
    queryKey: [...base, "objects"],
    queryFn: () => api.salesforceObjects(domain, system, connection),
    enabled: wanted && !!conn.data?.configured,
    retry: false,
    staleTime: Infinity,
  });
  if (conn.isLoading) return <div className="text-xs text-muted-foreground md:col-span-2">Checking {system}'s Salesforce connection…</div>;
  if (!conn.data?.configured) {
    return (
      <div className="md:col-span-2">
        <Callout tone="warn" icon={<Plug />} title={`Sign in to ${system}'s org first${connection !== "default" ? ` (${connection})` : ""}`}>
          The object list and its columns come from the org. Set up the connection on{" "}
          <a href={href.system(domain, system, "salesforce")} className="font-medium">
            Connection and objects
          </a>
          , then come back, or{" "}
          <button type="button" className="font-medium underline" onClick={onManual}>
            type the columns instead
          </button>
          .
        </Callout>
      </div>
    );
  }
  const list = (objects.data?.objects ?? []).filter((o) => apiName !== "pubsub_api" || o.cdc);
  const match = list.find((o) => o.name.toLowerCase() === value.trim().toLowerCase());
  const loaded = !!objects.data;
  const hint = !loaded
    ? objects.isFetching
      ? "Fetching the org's objects…"
      : "Fetch the org's objects, then type to search by API name or label."
    : !value.trim()
      ? `${list.length.toLocaleString()} objects${apiName === "pubsub_api" ? " with a change event channel" : ""}. Type to search.`
      : !match
        ? `Not ${apiName === "pubsub_api" ? "an object with a change event channel" : "a queryable object"} in this org.`
        : match.object || match.draft_object
          ? `Already in PRISM as ${match.object ?? match.draft_object}.`
          : `${match.label}${match.custom ? " · custom" : ""}${match.cdc ? " · CDC channel" : ""}`;
  const bad = loaded && !!value.trim() && (!match || !!match.object || !!match.draft_object);
  return (
    <>
      <div className="flex flex-col gap-1.5">
        <label htmlFor="sf-object-input" className="text-xs font-medium text-muted-foreground">
          Salesforce object
        </label>
        <div className="flex gap-2">
          <SfObjectCombobox
            inputId="sf-object-input"
            objects={list}
            value={value}
            invalid={bad}
            disabled={!loaded}
            placeholder={loaded ? "Search by API name or label" : "Fetch objects first"}
            describedBy="sf-object-hint"
            onChange={(v) => {
              const m = list.find((o) => o.name.toLowerCase() === v.trim().toLowerCase());
              onPick(m ? m.name : v, !!m && !m.object && !m.draft_object);
            }}
          />
          <Button
            variant="outline"
            size="sm"
            onClick={() => (wanted ? objects.refetch() : setWanted(true))}
            disabled={objects.isFetching}
            aria-label="Fetch objects"
          >
            <CloudDownload className={objects.isFetching ? "animate-pulse" : ""} /> {loaded ? "Refresh" : "Fetch objects"}
          </Button>
        </div>
        <span id="sf-object-hint" className={cn("text-xs", bad ? "text-danger" : "text-muted-foreground")}>{objects.error ? errText(objects.error) : hint}</span>
      </div>
      {apiName === "pubsub_api" ? (
        <div className="flex flex-col gap-1.5 text-xs text-muted-foreground">
          <span className="font-medium">Extract</span>
          <span>The whole object once with the REST API, then the change events heard while Run now listens.</span>
        </div>
      ) : (
        <label className="flex flex-col gap-1.5">
          <span className="text-xs font-medium text-muted-foreground">Extract</span>
          <NativeSelect aria-label="Extract" value={extract} onChange={(e) => setExtract(e.target.value as "incremental" | "full")}>
            <option value="incremental">Full first pull, then only changes since the last pull</option>
            <option value="full">Full every run</option>
          </NativeSelect>
          <span className="text-xs text-muted-foreground">
            {extract === "incremental"
              ? "PRISM finds changed records by SystemModstamp, looking 10 minutes back to be safe. Deleted records are found too."
              : "Every run reads the whole object. Records that are no longer there are marked as ended in the datalake."}
          </span>
        </label>
      )}
    </>
  );
}

/** The spec's appflow block from the wizard's flat fields (D112); blanks keep the defaults. */
export function appflowFromFields(fields: Record<string, string>): AppFlowOptions {
  const out: AppFlowOptions = {};
  if (fields.af_flow === "existing") {
    out.flow = "existing";
    if (fields.af_landing_prefix?.trim()) out.landing_prefix = fields.af_landing_prefix.trim();
    return out;
  }
  if (fields.af_trigger === "on_demand") out.trigger = "on_demand";
  else out.schedule = fields.af_schedule?.trim() || "rate(1days)";
  return out;
}
