import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, FileSpreadsheet, KeyRound, Rocket, ScanSearch, ShieldCheck, Sparkles, Upload, Wand2 } from "lucide-react";
import { api, type AiStatus, type Profile } from "@/api";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, NativeSelect } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { queryClient, useDomain } from "@/queries";
import { href } from "@/router";

const STEPS = [
  { label: "Source and sample", icon: Upload },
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

const SNAKE = /^[a-z][a-z0-9_]*$/;

export function OnboardWizard({ domain }: { domain: string }) {
  const dom = useDomain(domain);
  const [system, setSystem] = useState<string | null>(null);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [objectName, setObjectName] = useState("");
  const [pattern, setPattern] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [dragging, setDragging] = useState(false);
  const fileInput = useRef<HTMLInputElement>(null);
  const ai = useQuery({ queryKey: ["ai-status"], queryFn: api.aiStatus });

  if (dom.error) return <ErrorState error={dom.error} />;
  if (!dom.data) return <PageSkeleton />;
  // Onboarding from a sample file fits file systems; jdbc and cdc objects come from metadata (bulk onboarding, later).
  const systems = dom.data.source_systems.filter((s) => s.connector === "file_csv");
  const sys = system ?? systems[0]?.name ?? "";

  const loadSample = async (get: () => Promise<{ id: string }>) => {
    setBusy("upload");
    setError(null);
    try {
      const sample = await get();
      const [p, s] = await Promise.all([api.profile(sample.id), api.suggest(domain, sys, sample.id)]);
      setProfile(p);
      setObjectName(s.object);
      setPattern(s.file_pattern);
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(null);
    }
  };
  const onFile = (file: File | undefined) => file && loadSample(() => api.uploadSample(file));

  const createDraft = async (useAi: boolean) => {
    if (!profile) return;
    setBusy(useAi ? "ai" : "draft");
    setError(null);
    try {
      await api.onboard({ domain, system: sys, object: objectName, sample_id: profile.sample.id, use_ai: useAi });
      await queryClient.invalidateQueries();
      window.location.hash = href.edit(domain, objectName);
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
      setBusy(null);
    }
  };

  const nameOk = SNAKE.test(objectName);
  const taken = dom.data.objects.some((o) => o.object === objectName);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Onboard a source object · {domain}</>}
        title="Onboard a source object"
        description="Upload a sample file. PRISM profiles it and drafts a spec with AI (or by rules); you review it in the spec editor, approve and publish, then run it."
      />
      <Stepper at={profile ? 1 : 0} />
      <ErrorState error={error} />

      <Card>
        <CardHeader>
          <div>
            <CardTitle>1. Source and sample</CardTitle>
            <CardDescription>Pick the source system and give PRISM a sample file of the new object.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="grid gap-6 lg:grid-cols-[260px_minmax(0,1fr)]">
          <label className="flex flex-col gap-1.5">
            <span className="text-xs font-medium text-muted-foreground">Source system</span>
            <NativeSelect value={sys} onChange={(e) => setSystem(e.target.value)} disabled={!!profile}>
              {systems.map((s) => (
                <option key={s.name} value={s.name}>
                  {s.name} · {s.connector}
                </option>
              ))}
            </NativeSelect>
            <span className="text-xs text-muted-foreground">{systems.find((s) => s.name === sys)?.landing_location}</span>
          </label>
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
                <CardTitle>2. Profile</CardTitle>
                <CardDescription>Types are inferred with the same parser staging uses. The draft starts from these.</CardDescription>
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

          <Card>
            <CardHeader>
              <div>
                <CardTitle>3. Draft the spec</CardTitle>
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
              <div className="flex flex-wrap justify-end gap-2">
                <Button variant="outline" onClick={() => createDraft(false)} disabled={busy !== null || !nameOk || taken}>
                  <Wand2 /> {busy === "draft" ? "Drafting…" : "Rule-based draft"}
                </Button>
                <Button onClick={() => createDraft(true)} disabled={busy !== null || !nameOk || taken}>
                  <Sparkles /> {busy === "ai" ? "Drafting with AI… (up to a minute)" : "Draft with AI and open the editor"}
                </Button>
              </div>
            </CardContent>
          </Card>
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
