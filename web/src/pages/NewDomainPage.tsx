import { useEffect, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowLeft, ArrowRight, Check, CheckCircle2, FileCode2, FolderPlus, GitBranch, Loader2, Plug, Plus, Trash2, Upload, Users } from "lucide-react";
import { ConnectorIcon, connectorLabel } from "@/components/health";
import { RepoLinksEditor } from "@/components/RepoLinksEditor";
import { Callout, ErrorState, Mono, PageHeader } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { href } from "@/router";
import { useCurrentUser } from "@/components/AuthGate";
import {
  CLASSIFICATIONS,
  domainFormErrors,
  toSnake,
  workspaceApi,
  type DomainPreview,
  type NewDomain,
  type SystemDraft,
} from "@/workspace";

const STEPS = [
  { label: "Details", icon: FolderPlus },
  { label: "Ownership", icon: Users },
  { label: "Source systems", icon: Plug },
  { label: "Repositories", icon: GitBranch },
  { label: "Review and create", icon: FileCode2 },
];

// The same source types as onboarding (D53); CDC is one connector with the tool that writes the changes.
const CONNECTORS: { value: string; connector: string; cdc_tool?: "qlik" | "aws_dms"; hint: string }[] = [
  { value: "file_csv", connector: "file_csv", hint: "Files land in a folder" },
  { value: "file_json", connector: "file_json", hint: "JSON files of any size, with lists inside the records" },
  { value: "jdbc", connector: "jdbc", hint: "Tables read from a database" },
  { value: "cdc_qlik", connector: "cdc", cdc_tool: "qlik", hint: "Change files from Qlik Replicate" },
  { value: "cdc_aws_dms", connector: "cdc", cdc_tool: "aws_dms", hint: "Change files from AWS DMS" },
  { value: "kafka", connector: "kafka", hint: "Messages from Kafka topics" },
  { value: "salesforce", connector: "salesforce", hint: "Objects read through the Bulk API, AppFlow or the Pub/Sub API" },
  { value: "rest_api", connector: "rest_api", hint: "Records read from a web API that returns JSON" },
];

const kindOf = (s: SystemDraft) => (s.connector === "cdc" ? `cdc_${s.cdc_tool ?? "qlik"}` : s.connector);
const NEEDS_CONNECTION = ["jdbc", "kafka", "salesforce", "rest_api"];

function Steps({ at, onPick }: { at: number; onPick: (i: number) => void }) {
  return (
    <ol className="flex flex-wrap items-center gap-2" aria-label="Domain steps">
      {STEPS.map((s, i) => {
        const Icon = i < at ? Check : s.icon;
        return (
          <li key={s.label} className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => i < at && onPick(i)}
              className={cn(
                "flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium [&_svg]:size-3.5",
                i < at && "cursor-pointer border-success/40 bg-success-soft text-success",
                i === at && "border-primary/50 bg-info-soft text-primary",
                i > at && "cursor-default text-muted-foreground",
              )}
              aria-current={i === at ? "step" : undefined}
            >
              <Icon /> {i + 1}. {s.label}
            </button>
            {i < STEPS.length - 1 && <span className="h-px w-4 bg-border" />}
          </li>
        );
      })}
    </ol>
  );
}

function Field({ label, error, hint, children, htmlFor }: { label: string; error?: string; hint?: string; children: React.ReactNode; htmlFor?: string }) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
      {error ? <p className="text-xs text-danger">{error}</p> : hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

const emptySystem = (): SystemDraft => ({ name: "", connector: "file_csv", description: "" });

export function NewDomainPage() {
  const qc = useQueryClient();
  const user = useCurrentUser();
  const [step, setStep] = useState(0);
  const [title, setTitle] = useState("");
  const [nameTouched, setNameTouched] = useState(false);
  const [tagText, setTagText] = useState("");
  const [d, setD] = useState<NewDomain>({
    domain: "",
    owner: user?.name ?? "",
    description: "",
    steward: "",
    classification: "internal",
    tags: [],
    source_systems: [emptySystem()],
    repositories: [],
  });
  const [preview, setPreview] = useState<DomainPreview | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [created, setCreated] = useState<string | null>(null);

  const spec: NewDomain = {
    ...d,
    tags: tagText.split(",").map((t) => t.trim()).filter(Boolean),
    source_systems: d.source_systems.filter((s) => s.name.trim()), // blank rows are ignored
    repositories: (d.repositories ?? []).filter((r) => (r.repo ?? "").trim()),
  };
  const errors = domainFormErrors({ ...d, source_systems: spec.source_systems });

  // Server preview: the YAML that will be saved, and anything only the server can check (name clashes).
  const specKey = JSON.stringify(spec);
  useEffect(() => {
    if (!spec.domain) {
      setPreview(null);
      return;
    }
    const t = setTimeout(() => {
      workspaceApi.previewDomain(spec).then(setPreview).catch(() => setPreview(null));
    }, 250);
    return () => clearTimeout(t);
  }, [specKey]);

  const set = (patch: Partial<NewDomain>) => setD((cur) => ({ ...cur, ...patch }));
  const setSystem = (i: number, patch: Partial<SystemDraft>) =>
    setD((cur) => ({ ...cur, source_systems: cur.source_systems.map((s, j) => (j === i ? { ...s, ...patch } : s)) }));
  const serverError = (loc: string) => preview?.errors.find((e) => e.loc[0] === loc)?.msg;

  const stepValid = [
    !errors.domain && !serverError("domain"),
    !errors.owner,
    !Object.keys(errors).some((k) => k.startsWith("system.")),
    !preview?.errors.some((e) => e.loc[0] === "repositories"),
    !!preview?.valid,
  ];

  const create = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await workspaceApi.createDomain(spec);
      await qc.invalidateQueries();
      setCreated(res.domain);
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(false);
    }
  };

  if (created) {
    return (
      <div className="mx-auto max-w-2xl space-y-6 py-6">
        <Card>
          <CardContent className="flex flex-col items-center px-8 py-10 text-center">
            <div className="mb-4 rounded-full bg-success-soft p-3 text-success">
              <CheckCircle2 className="size-7" />
            </div>
            <h1 className="text-xl font-semibold">
              Domain <Mono className="text-xl">{created}</Mono> is ready
            </h1>
            <p className="mt-1.5 max-w-md text-sm text-muted-foreground">
              It has {spec.source_systems.length} source system{spec.source_systems.length === 1 ? "" : "s"} and appears in the domain switcher and search. Next, onboard
              its first source object from a sample file.
            </p>
            <div className="mt-6 flex flex-wrap justify-center gap-2">
              <Button asChild>
                <a href={href.onboard(created)} className="hover:no-underline">
                  <Upload /> Onboard a source object
                </a>
              </Button>
              <Button variant="outline" asChild>
                <a href={href.domain(created)} className="hover:no-underline">
                  Open the domain <ArrowRight />
                </a>
              </Button>
            </div>
          </CardContent>
        </Card>
      </div>
    );
  }

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace"
        title="New domain"
        description="A domain groups the source systems and objects that one accountable owner is responsible for. It is saved as a domain spec, validated like every other spec."
      />
      <Steps at={step} onPick={setStep} />
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_420px]">
        <Card>
          <CardHeader>
            <CardTitle>{STEPS[step].label}</CardTitle>
            <CardDescription>
              {
                [
                  "Name the domain and say what data it holds.",
                  "Who is accountable for the data, and how sensitive is it?",
                  "Where the domain's data comes from. You can onboard objects for each system next.",
                  "The GitHub repositories that hold the domain's AWS jobs. Optional: you can link them later with Edit domain.",
                  "Check the domain spec, then create it.",
                ][step]
              }
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            {step === 0 && (
              <>
                <Field label="Display name" htmlFor="title" hint="Used to suggest the domain name">
                  <Input
                    id="title"
                    className="h-9"
                    placeholder="Treasury and cash management"
                    value={title}
                    onChange={(e) => {
                      setTitle(e.target.value);
                      if (!nameTouched) set({ domain: toSnake(e.target.value) });
                    }}
                    autoFocus
                  />
                </Field>
                <Field label="Domain name" htmlFor="domain" error={d.domain ? errors.domain ?? serverError("domain") : undefined} hint="snake_case; used in table names and spec paths, so it cannot change later">
                  <Input
                    id="domain"
                    className="h-9 font-mono"
                    placeholder="treasury"
                    value={d.domain}
                    aria-invalid={!!d.domain && !!(errors.domain || serverError("domain"))}
                    onChange={(e) => {
                      setNameTouched(true);
                      set({ domain: e.target.value });
                    }}
                  />
                </Field>
                <Field label="Description" htmlFor="description">
                  <Textarea id="description" rows={3} placeholder="Cash positions, bank balances and forecasts." value={d.description} onChange={(e) => set({ description: e.target.value })} />
                </Field>
                <Field label="Tags" htmlFor="tags" hint="Comma separated, for search and grouping">
                  <Input id="tags" className="h-9" placeholder="cash, liquidity" value={tagText} onChange={(e) => setTagText(e.target.value)} />
                </Field>
              </>
            )}
            {step === 1 && (
              <>
                <div className="grid gap-5 md:grid-cols-2">
                  <Field label="Domain owner" htmlFor="owner" error={errors.owner} hint="Accountable for the domain's data">
                    <Input id="owner" className="h-9" value={d.owner} onChange={(e) => set({ owner: e.target.value })} />
                  </Field>
                  <Field label="Data steward" htmlFor="steward" hint="Optional: answers questions about meaning and quality">
                    <Input id="steward" className="h-9" value={d.steward} onChange={(e) => set({ steward: e.target.value })} />
                  </Field>
                </div>
                <div className="space-y-1.5">
                  <Label>Data classification</Label>
                  <div className="grid gap-2 sm:grid-cols-2">
                    {CLASSIFICATIONS.map((c) => (
                      <button
                        type="button"
                        key={c.value}
                        onClick={() => set({ classification: c.value })}
                        aria-pressed={d.classification === c.value}
                        className={cn(
                          "rounded-lg border bg-card px-3 py-2.5 text-left text-sm hover:bg-accent/60",
                          d.classification === c.value && "border-primary ring-2 ring-primary/20",
                        )}
                      >
                        <span className="block font-medium">{c.label}</span>
                        <span className="block text-xs text-muted-foreground">{c.hint}</span>
                      </button>
                    ))}
                  </div>
                </div>
              </>
            )}
            {step === 2 && (
              <div className="space-y-3">
                {d.source_systems.map((s, i) => (
                  <div key={i} className="rounded-lg border p-4">
                    <div className="grid gap-4 md:grid-cols-[minmax(0,1fr)_180px_auto]">
                      <Field label="Source system name" hint="The business system, for example erp_core or payments_platform" error={s.name ? errors[`system.${i}`] : undefined}>
                        <Input className="h-9 font-mono" placeholder="erp_core" value={s.name} aria-label={`System ${i + 1} name`} onChange={(e) => setSystem(i, { name: e.target.value })} />
                      </Field>
                      <Field label="Ingestion method" hint={CONNECTORS.find((c) => c.value === kindOf(s))?.hint}>
                        <NativeSelect
                          className="h-9"
                          value={kindOf(s)}
                          aria-label={`System ${i + 1} connector`}
                          onChange={(e) => {
                            const c = CONNECTORS.find((x) => x.value === e.target.value)!;
                            setSystem(i, { connector: c.connector, cdc_tool: c.cdc_tool ?? null, connection_ref: null, landing_location: null });
                          }}
                        >
                          {CONNECTORS.map((c) => (
                            <option key={c.value} value={c.value}>
                              {connectorLabel(c.connector, c.cdc_tool)}
                            </option>
                          ))}
                        </NativeSelect>
                      </Field>
                      <div className="flex items-end pb-0.5">
                        <Button
                          variant="ghost"
                          size="icon"
                          aria-label={`Remove system ${i + 1}`}
                          disabled={d.source_systems.length === 1}
                          onClick={() => set({ source_systems: d.source_systems.filter((_, j) => j !== i) })}
                        >
                          <Trash2 />
                        </Button>
                      </div>
                    </div>
                    <div className="mt-3 grid gap-4 md:grid-cols-2">
                      {NEEDS_CONNECTION.includes(s.connector) ? (
                        <Field label="Connection secret" hint="Name of the env var or secret that holds the connection, never the URL or password itself">
                          <Input
                            className="h-9 font-mono"
                            placeholder={`PRISM_${(s.name || "system").toUpperCase()}_URL`}
                            value={s.connection_ref ?? ""}
                            onChange={(e) => setSystem(i, { connection_ref: e.target.value })}
                          />
                        </Field>
                      ) : (
                        <Field label="Landing folder" hint="Where files arrive; leave blank for the default">
                          <Input
                            className="h-9 font-mono"
                            placeholder={`landing/${d.domain || "domain"}/${s.name || "system"}/`}
                            value={s.landing_location ?? ""}
                            onChange={(e) => setSystem(i, { landing_location: e.target.value })}
                          />
                        </Field>
                      )}
                      <Field label="Description">
                        <Input className="h-9" value={s.description ?? ""} onChange={(e) => setSystem(i, { description: e.target.value })} />
                      </Field>
                    </div>
                  </div>
                ))}
                <Button variant="outline" size="sm" onClick={() => set({ source_systems: [...d.source_systems, emptySystem()] })}>
                  <Plus /> Add a source system
                </Button>
              </div>
            )}
            {step === 3 && (
              <div className="space-y-3">
                <RepoLinksEditor
                  links={d.repositories ?? []}
                  systems={spec.source_systems.map((s) => s.name)}
                  databaseSystems={spec.source_systems.filter((s) => s.connector === "jdbc").map((s) => s.name)}
                  salesforceSystems={spec.source_systems.filter((s) => s.connector === "salesforce").map((s) => s.name)}
                  onChange={(repositories) => set({ repositories })}
                />
                {preview?.errors
                  .filter((e) => e.loc[0] === "repositories")
                  .map((e) => (
                    <ErrorState key={e.loc.join(".")} error={`${e.loc.slice(1).join(".") || "repositories"}: ${e.msg}`} />
                  ))}
              </div>
            )}
            {step === 4 && (
              <div className="space-y-4">
                <dl className="grid gap-x-6 gap-y-3 text-sm sm:grid-cols-2">
                  {[
                    ["Domain", <Mono key="d">{spec.domain}</Mono>],
                    ["Owner", spec.owner],
                    ["Steward", spec.steward || "—"],
                    ["Classification", spec.classification || "—"],
                    ["Tags", spec.tags.length ? spec.tags.join(", ") : "—"],
                    ["Repositories", spec.repositories?.length ? spec.repositories.map((r) => r.repo).join(", ") : "—"],
                    ["Created by", user?.name ?? "local user"],
                  ].map(([k, v]) => (
                    <div key={k as string}>
                      <dt className="text-xs text-muted-foreground">{k}</dt>
                      <dd className="font-medium">{v}</dd>
                    </div>
                  ))}
                </dl>
                <div>
                  <div className="mb-1.5 text-xs text-muted-foreground">Source systems</div>
                  <div className="flex flex-wrap gap-2">
                    {spec.source_systems.map((s) => (
                      <Badge key={s.name} tone="info">
                        <ConnectorIcon connector={s.connector} /> {s.name}
                      </Badge>
                    ))}
                    {spec.source_systems.length === 0 && <span className="text-sm text-muted-foreground">None yet; you can add them later in the spec.</span>}
                  </div>
                </div>
                {preview && !preview.valid && (
                  <ErrorState error={preview.errors.map((e) => `${e.loc.join(".")}: ${e.msg}`).join("; ")} />
                )}
                <Callout tone="info" title="Saved in the local store">
                  The domain is saved on this machine next to spec drafts. To make it permanent for everyone, commit the spec under specs/{spec.domain || "<domain>"}/ with a pull request.
                </Callout>
              </div>
            )}
            {error && <ErrorState error={error} />}
            <div className="flex items-center justify-between border-t pt-4">
              <Button variant="ghost" onClick={() => (step ? setStep(step - 1) : (window.location.hash = href.home()))}>
                <ArrowLeft /> {step ? "Back" : "Cancel"}
              </Button>
              {step < STEPS.length - 1 ? (
                <Button onClick={() => setStep(step + 1)} disabled={!stepValid[step]}>
                  Continue <ArrowRight />
                </Button>
              ) : (
                <Button onClick={create} disabled={busy || !preview?.valid}>
                  {busy ? <Loader2 className="animate-spin" /> : <FolderPlus />} Create domain
                </Button>
              )}
            </div>
          </CardContent>
        </Card>

        <Card className="h-fit xl:sticky xl:top-20">
          <CardHeader>
            <CardTitle className="flex items-center gap-2">
              <FileCode2 className="size-4 text-primary" /> Domain spec
              {preview && <Badge tone={preview.valid ? "good" : "bad"}>{preview.valid ? "Valid" : `${preview.errors.length} issue(s)`}</Badge>}
            </CardTitle>
            <CardDescription>The YAML that will be saved, checked by the same model as repo specs.</CardDescription>
          </CardHeader>
          <CardContent>
            <pre className="max-h-[480px] overflow-auto rounded-lg border bg-muted/40 p-3 font-mono text-xs leading-relaxed" aria-label="Domain spec preview">
              {preview?.yaml ??
                (!spec.domain ? "Start with a name to see the spec." : preview ? "Fill in the required fields to see the spec." : "Checking…")}
            </pre>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
