// The repositories a domain links (D84, D86), edited in New domain and Edit domain. One link is the default; a link
// that lists source systems takes those systems' objects. PRISM only opens pull requests in them. Each link says how
// its repository deploys after merge (D87): an AWS CodePipeline on the base branch, or GitHub Actions. A link may
// name where LUMEN archives loaded landing files (D93); the value lands in the repository's parameter file. For each
// database (jdbc) source system a link may name the AWS Glue connection its Glue jobs attach (D99), and for each
// Salesforce system the AppFlow connection (connector profile) its generated AppFlow flows read through (D112).
import { useState } from "react";
import { CheckCircle2, CircleDashed, GitBranch, Loader2, PlugZap, Plus, Trash2, XCircle } from "lucide-react";
import { api, type DomainRepository, type RepoTestResult } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox, Input, Label } from "@/components/ui/input";
import { newerRelease } from "@/components/LumenRelease";
import { cn } from "@/lib/utils";
import { useLumenReleases } from "@/queries";

export type RepoLink = Partial<DomainRepository>;

export const LINK_DEFAULTS: Omit<DomainRepository, "repo"> = {
  name: "default",
  default: false,
  systems: [],
  base_branch: "main",
  root: "prism",
  spec_path: "specs/{system}/{object}.yaml",
  job_path: "generated/jobs/{system}/{object}.json",
  infra_path: "generated/cloudformation/{system}/{object}.yaml",
  iac: "cloudformation",
  lumen_version: "0.1.0",
  glue_version: "6.1",
  glue_workers: "graviton",
  branch_prefix: "prism/",
  deploy: "codepipeline",
  include_workflow: true,
  include_checks: true,
  archive_uri: "",
  glue_connections: {},
  appflow_connections: {},
};

/** Set or clear one database system's Glue connection on a link (D99); an empty name removes the entry. */
export function setGlueConnection(link: RepoLink, system: string, name: string): RepoLink {
  const next = { ...(link.glue_connections ?? {}) };
  if (name.trim()) next[system] = name;
  else delete next[system];
  return { ...link, glue_connections: next };
}

/** Set or clear one Salesforce system's AppFlow connection on a link (D112); an empty name removes the entry. */
export function setAppflowConnection(link: RepoLink, system: string, name: string): RepoLink {
  const next = { ...(link.appflow_connections ?? {}) };
  if (name.trim()) next[system] = name;
  else delete next[system];
  return { ...link, appflow_connections: next };
}

/** The first LUMEN release that moves loaded landing files to the archive location (D93). */
export const ARCHIVE_SINCE = "0.1.1";

function release(version: string | undefined): number[] {
  const m = /^(\d+)\.(\d+)\.(\d+)/.exec((version ?? "").trim());
  return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : [0, 0, 0];
}

/** True when the link's pinned LUMEN release archives landing files. */
export function lumenArchives(version: string | undefined): boolean {
  const [a, b, c] = release(version);
  const [x, y, z] = release(ARCHIVE_SINCE);
  return a !== x ? a > x : b !== y ? b > y : c >= z;
}

/** The hint under the archive location: what the value does, and whether the pinned LUMEN uses it yet. */
export function archiveHint(link: RepoLink): string {
  if ((link.deploy ?? "codepipeline") === "github_actions")
    return "GitHub Actions takes it from the repository variable ARCHIVE_URI; set it there per environment";
  const base = "Fills ArchiveUri in the repository's parameter file, where each environment keeps its own value. Empty = files stay in landing";
  return lumenArchives(link.lumen_version)
    ? base
    : `${base}. LUMEN moves files from ${ARCHIVE_SINCE}; this link pins ${link.lumen_version || "no release"}`;
}

/** Glue worker architectures (D135): Graviton needs Glue 6.0 or later. */
export const GLUE_WORKERS: { value: DomainRepository["glue_workers"]; label: string }[] = [
  { value: "graviton", label: "Graviton (arm64)" },
  { value: "x86", label: "x86" },
];

/** True when a Glue version such as 6.1 can run Graviton workers (6.0 or later). */
function glueRunsGraviton(version: string | undefined): boolean {
  const m = /^(\d+)\.(\d+)/.exec(version ?? "");
  return m ? Number(m[1]) >= 6 : false;
}

/** The hint under Glue workers: what the choice does on this link's Glue version (D135). */
export function glueWorkerHint(link: RepoLink): string {
  if (!glueRunsGraviton(link.glue_version))
    return `Glue ${link.glue_version || "?"} runs x86 workers; Graviton needs Glue 6.0 or later`;
  return (link.glue_workers ?? "graviton") === "graviton"
    ? "Cheaper per DPU-hour; native libraries need arm64 builds"
    : "x86 workers, for jobs with native libraries that have no arm64 build";
}

export const DEPLOY_MODES: { value: DomainRepository["deploy"]; label: string; hint: string }[] = [
  { value: "codepipeline", label: "AWS CodePipeline", hint: "A pipeline on the base branch runs PRISM's buildspec" },
  { value: "github_actions", label: "GitHub Actions", hint: "A workflow deploys through OIDC" },
];

/** A new link: the first one is the default and named "default"; later ones get their own name. It starts on the latest
 * LUMEN release (D186). */
export function newLink(existing: RepoLink[], latestLumen?: string | null): RepoLink {
  const names = new Set(existing.map((l) => l.name));
  let name = existing.length ? "repo" : "default";
  for (let i = 2; names.has(name); i++) name = `repo${i}`;
  return { ...LINK_DEFAULTS, name, repo: "", default: existing.length === 0, lumen_version: latestLumen || LINK_DEFAULTS.lumen_version };
}

/** Remove a link; if it was the default, the first remaining link becomes the default. */
export function removeLink(links: RepoLink[], index: number): RepoLink[] {
  const wasDefault = links[index]?.default;
  const rest = links.filter((_, i) => i !== index);
  if (wasDefault && rest.length) rest[0] = { ...rest[0], default: true };
  return rest;
}

/** Make one link the default and clear the flag on the others. */
export function makeDefault(links: RepoLink[], index: number): RepoLink[] {
  return links.map((l, i) => ({ ...l, default: i === index }));
}

/** Give a source system to one link, taking it from any other link (a system goes to one repository). */
export function toggleSystem(links: RepoLink[], index: number, system: string): RepoLink[] {
  const has = (links[index].systems ?? []).includes(system);
  return links.map((l, i) => {
    const systems = (l.systems ?? []).filter((s) => s !== system);
    if (i === index && !has) systems.push(system);
    return { ...l, systems: systems.sort() };
  });
}

export function RepoTestSteps({ result }: { result: RepoTestResult }) {
  const names: Record<string, string> = {
    config: "Settings valid",
    token: "GitHub token set",
    repository: "Repository reachable with write access",
    branch: "Base branch exists",
  };
  const order = ["token", "repository", "branch"];
  const all = result.steps.some((s) => s.name === "config") ? ["config", ...order] : order;
  return (
    <ol className="space-y-1.5">
      {all.map((n) => {
        const step = result.steps.find((s) => s.name === n);
        const Icon = !step ? CircleDashed : step.ok ? CheckCircle2 : XCircle;
        return (
          <li key={n} className="flex items-start gap-2 text-xs">
            <Icon className={cn("mt-0.5 size-3.5 shrink-0", !step ? "text-muted-foreground" : step.ok ? "text-success" : "text-danger")} />
            <div>
              <span className="font-medium">{names[n]}</span>
              {step && <span className="text-muted-foreground"> · {step.detail}</span>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function Field({ label, hint, children, className }: { label: string; hint?: string; children: React.ReactNode; className?: string }) {
  return (
    <div className={cn("space-y-1", className)}>
      <Label>{label}</Label>
      {children}
      {hint && <div className="text-[11px] text-muted-foreground">{hint}</div>}
    </div>
  );
}

export function RepoLinksEditor({
  links,
  systems,
  databaseSystems = [],
  salesforceSystems = [],
  onChange,
}: {
  links: RepoLink[];
  systems: string[];
  /** The domain's database (jdbc) source systems, which get a Glue connection field each (D99). */
  databaseSystems?: string[];
  /** The domain's Salesforce source systems, which get an AppFlow connection field each (D112). */
  salesforceSystems?: string[];
  onChange: (links: RepoLink[]) => void;
}) {
  const releases = useLumenReleases().data;
  const latest = releases?.latest ?? null;
  const [tests, setTests] = useState<Record<number, RepoTestResult | "running">>({});
  const set = (i: number, patch: RepoLink) => onChange(links.map((l, j) => (j === i ? { ...l, ...patch } : l)));
  const test = async (i: number) => {
    setTests((t) => ({ ...t, [i]: "running" }));
    try {
      const result = await api.testDomainRepo(links[i]);
      setTests((t) => ({ ...t, [i]: result }));
    } catch (e) {
      const detail = e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e);
      setTests((t) => ({ ...t, [i]: { ok: false, steps: [{ name: "config", ok: false, detail }], message: detail } }));
    }
  };

  return (
    <div className="space-y-3">
      {links.length === 0 && (
        <div className="rounded-lg border border-dashed px-4 py-5 text-center text-sm text-muted-foreground">
          No repository linked. Link the domain's GitHub repository to publish its jobs to AWS through pull requests.
        </div>
      )}
      {links.map((l, i) => {
        const t = tests[i];
        return (
          <div key={i} className={cn("rounded-lg border p-4", l.default && "border-primary/40")}>
            <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-2 text-sm font-medium">
                <GitBranch className="size-4 text-primary" /> {l.repo || "New repository"}
                {l.default ? <Badge tone="info">Default</Badge> : null}
              </div>
              <div className="flex items-center gap-1">
                {!l.default && (
                  <Button size="sm" variant="ghost" onClick={() => onChange(makeDefault(links, i))}>
                    Make default
                  </Button>
                )}
                <Button size="sm" variant="outline" onClick={() => test(i)} disabled={!l.repo || t === "running"}>
                  {t === "running" ? <Loader2 className="animate-spin" /> : <PlugZap />} Test
                </Button>
                <Button size="icon" variant="ghost" aria-label={`Remove repository ${i + 1}`} onClick={() => onChange(removeLink(links, i))}>
                  <Trash2 />
                </Button>
              </div>
            </div>
            <div className="grid gap-3 md:grid-cols-4">
              <Field label="Link name" hint="Unique in the domain">
                <Input aria-label={`Repository ${i + 1} link name`} className="font-mono" value={l.name ?? ""} onChange={(e) => set(i, { name: e.target.value })} />
              </Field>
              <Field label="Repository" hint="owner/name on GitHub" className="md:col-span-2">
                <Input aria-label={`Repository ${i + 1}`} className="font-mono" placeholder="owner/name" value={l.repo ?? ""} onChange={(e) => set(i, { repo: e.target.value })} />
              </Field>
              <Field label="Base branch">
                <Input aria-label={`Repository ${i + 1} base branch`} className="font-mono" value={l.base_branch ?? ""} onChange={(e) => set(i, { base_branch: e.target.value })} />
              </Field>
              <Field label="LUMEN release" hint="Jobs published here are pinned to it">
                <Input aria-label={`Repository ${i + 1} LUMEN release`} className="font-mono" list={`lumen-releases-${i}`} value={l.lumen_version ?? ""} onChange={(e) => set(i, { lumen_version: e.target.value })} />
                <datalist id={`lumen-releases-${i}`}>
                  {(releases?.releases ?? []).filter((r) => r.status !== "yanked").map((r) => <option key={r.version} value={r.version} />)}
                </datalist>
                {newerRelease(l.lumen_version, latest) && (
                  <button type="button" className="text-xs font-medium text-primary hover:underline" onClick={() => set(i, { lumen_version: latest as string })}>
                    Use {latest}, the latest
                  </button>
                )}
              </Field>
              <Field label="Infrastructure" hint="Buckets and roles come in as parameters">
                <Input value="CloudFormation" disabled aria-label={`Repository ${i + 1} infrastructure`} />
              </Field>
              <Field label="Deploys with" hint={DEPLOY_MODES.find((m) => m.value === (l.deploy ?? "codepipeline"))?.hint} className="md:col-span-2">
                <div className="flex flex-wrap gap-1.5 pt-1" role="group" aria-label={`Repository ${i + 1} deploys with`}>
                  {DEPLOY_MODES.map((m) => {
                    const on = (l.deploy ?? "codepipeline") === m.value;
                    return (
                      <button
                        key={m.value}
                        type="button"
                        aria-pressed={on}
                        onClick={() => set(i, { deploy: m.value })}
                        className={cn(
                          "rounded-md border px-2.5 py-1 text-xs transition-colors",
                          on ? "border-primary bg-info-soft text-primary" : "text-muted-foreground hover:bg-accent",
                        )}
                      >
                        {m.label}
                      </button>
                    );
                  })}
                </div>
              </Field>
              <Field label="Landing archive" hint={archiveHint(l)} className="md:col-span-2">
                {(l.deploy ?? "codepipeline") === "codepipeline" ? (
                  <Input
                    aria-label={`Repository ${i + 1} landing archive`}
                    className="font-mono"
                    placeholder="s3://bucket/archive (optional)"
                    value={l.archive_uri ?? ""}
                    onChange={(e) => set(i, { archive_uri: e.target.value })}
                  />
                ) : (
                  <Input value="Repository variable ARCHIVE_URI" disabled aria-label={`Repository ${i + 1} landing archive`} />
                )}
              </Field>
              {databaseSystems.length > 0 && (
                <Field
                  label="Glue connections"
                  hint="The AWS Glue connection each database system's Glue jobs attach in this repository's account: the network path into the VPC. ${Environment} becomes the environment name. Credentials stay in the Secrets Manager secret named by the system's connection. Empty = no connection, so only a database open to the internet can be reached"
                  className="md:col-span-4"
                >
                  <div className="grid gap-2 md:grid-cols-2">
                    {databaseSystems.map((sys) => (
                      <div key={sys} className="flex items-center gap-2">
                        <span className="w-32 shrink-0 truncate font-mono text-xs text-muted-foreground">{sys}</span>
                        <Input
                          aria-label={`Repository ${i + 1} Glue connection for ${sys}`}
                          className="font-mono"
                          placeholder="${Environment}-connection (optional)"
                          value={l.glue_connections?.[sys] ?? ""}
                          onChange={(e) => onChange(links.map((x, j) => (j === i ? setGlueConnection(x, sys, e.target.value) : x)))}
                        />
                      </div>
                    ))}
                  </div>
                </Field>
              )}
              {salesforceSystems.length > 0 && (
                <Field
                  label="AppFlow connections"
                  hint="The Amazon AppFlow Salesforce connection each Salesforce system's generated flows read through, created once in this repository's account. ${Environment} becomes the environment name. Templates name it only; the Salesforce sign-in stays in AppFlow. Needed to publish objects that use AppFlow"
                  className="md:col-span-4"
                >
                  <div className="grid gap-2 md:grid-cols-2">
                    {salesforceSystems.map((sys) => (
                      <div key={sys} className="flex items-center gap-2">
                        <span className="w-32 shrink-0 truncate font-mono text-xs text-muted-foreground">{sys}</span>
                        <Input
                          aria-label={`Repository ${i + 1} AppFlow connection for ${sys}`}
                          className="font-mono"
                          placeholder="${Environment}-salesforce"
                          value={l.appflow_connections?.[sys] ?? ""}
                          onChange={(e) => onChange(links.map((x, j) => (j === i ? setAppflowConnection(x, sys, e.target.value) : x)))}
                        />
                      </div>
                    ))}
                  </div>
                </Field>
              )}
              <Field label="Source systems" hint={l.default ? "The default also takes every system no other link lists" : "Objects of these systems publish here"} className="md:col-span-4">
                <div className="flex flex-wrap gap-1.5 pt-1">
                  {systems.length === 0 && <span className="text-xs text-muted-foreground">No source systems yet</span>}
                  {systems.map((s) => {
                    const on = (l.systems ?? []).includes(s);
                    return (
                      <button
                        key={s}
                        type="button"
                        aria-pressed={on}
                        onClick={() => onChange(toggleSystem(links, i, s))}
                        className={cn(
                          "rounded-full border px-2.5 py-0.5 font-mono text-xs transition-colors",
                          on ? "border-primary bg-info-soft text-primary" : "text-muted-foreground hover:bg-accent",
                        )}
                      >
                        {s}
                      </button>
                    );
                  })}
                </div>
              </Field>
            </div>
            <details className="mt-3">
              <summary className="cursor-pointer text-xs font-medium text-muted-foreground">Repository layout</summary>
              <div className="mt-3 grid gap-3 md:grid-cols-3">
                <Field label="Folder PRISM owns" hint="Paths below are inside it; empty = top of the repository">
                  <Input aria-label={`Repository ${i + 1} folder`} className="font-mono" value={l.root ?? ""} onChange={(e) => set(i, { root: e.target.value })} />
                </Field>
                <Field label="Branch prefix">
                  <Input aria-label={`Repository ${i + 1} branch prefix`} className="font-mono" value={l.branch_prefix ?? ""} onChange={(e) => set(i, { branch_prefix: e.target.value })} />
                </Field>
                <Field label="AWS Glue version">
                  <Input aria-label={`Repository ${i + 1} Glue version`} className="font-mono" value={l.glue_version ?? ""} onChange={(e) => set(i, { glue_version: e.target.value })} />
                </Field>
                <Field label="Glue workers" hint={glueWorkerHint(l)}>
                  <div className="flex flex-wrap gap-1.5 pt-1" role="group" aria-label={`Repository ${i + 1} Glue workers`}>
                    {GLUE_WORKERS.map((w) => {
                      const on = (l.glue_workers ?? "graviton") === w.value;
                      return (
                        <button
                          key={w.value}
                          type="button"
                          aria-pressed={on}
                          onClick={() => set(i, { glue_workers: w.value })}
                          className={cn(
                            "rounded-md border px-2.5 py-1 text-xs transition-colors",
                            on ? "border-primary bg-info-soft text-primary" : "text-muted-foreground hover:bg-accent",
                          )}
                        >
                          {w.label}
                        </button>
                      );
                    })}
                  </div>
                </Field>
                <Field label="Spec path" hint="{domain}, {system}, {object} are filled in">
                  <Input aria-label={`Repository ${i + 1} spec path`} className="font-mono" value={l.spec_path ?? ""} onChange={(e) => set(i, { spec_path: e.target.value })} />
                </Field>
                <Field label="Job config path">
                  <Input aria-label={`Repository ${i + 1} job path`} className="font-mono" value={l.job_path ?? ""} onChange={(e) => set(i, { job_path: e.target.value })} />
                </Field>
                <Field label="Template path">
                  <Input aria-label={`Repository ${i + 1} template path`} className="font-mono" value={l.infra_path ?? ""} onChange={(e) => set(i, { infra_path: e.target.value })} />
                </Field>
                <label className="flex items-center gap-2 text-xs md:col-span-3">
                  <Checkbox checked={l.include_workflow ?? true} onChange={(e) => set(i, { include_workflow: e.target.checked })} />
                  {(l.deploy ?? "codepipeline") === "codepipeline"
                    ? "Add the CodeBuild buildspec and stack parameter file when the repository has none"
                    : "Add the deploy workflow (GitHub Actions with OIDC) when the repository has none"}
                </label>
                <label className="flex items-center gap-2 text-xs md:col-span-3">
                  <Checkbox
                    aria-label={`Repository ${i + 1} pull request checks`}
                    checked={l.include_checks ?? true}
                    onChange={(e) => set(i, { include_checks: e.target.checked })}
                  />
                  Add pull request checks (GitHub Actions, no AWS access): spec digest, cfn-lint, LUMEN data tests, IRIS evidence
                </label>
              </div>
            </details>
            {t && t !== "running" && (
              <div className="mt-3 rounded-md border bg-muted/30 p-3">
                <RepoTestSteps result={t} />
              </div>
            )}
          </div>
        );
      })}
      <Button variant="outline" size="sm" onClick={() => onChange([...links, newLink(links, latest)])}>
        <Plus /> Link a repository
      </Button>
    </div>
  );
}
