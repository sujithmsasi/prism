// Publish to domain repo (D86): the object page's panel with the latest pull request and its deploy, and the
// dialog that previews the files PRISM writes into the domain's repository before opening the pull request.
import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  CheckCircle2,
  CircleDashed,
  CloudUpload,
  ExternalLink,
  FileCode2,
  GitCommitHorizontal,
  GitPullRequest,
  GitPullRequestArrow,
  Loader2,
  Pin,
  Rocket,
  Settings,
  X,
  XCircle,
} from "lucide-react";
import {
  api,
  type BundleFile,
  type BundleFileStatus,
  type CheckSummary,
  type DomainPublishStatus,
  type JobStart,
  type JobStartMode,
  type LumenPin,
} from "@/api";
import { NewerRelease } from "@/components/LumenRelease";
import { Callout, ErrorState, Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, NativeSelect } from "@/components/ui/input";
import { formatTime } from "@/format";
import { cn } from "@/lib/utils";
import { useDomainRepoStatus, useGroupDomainRepoStatus, useModelDomainRepoStatus } from "@/queries";
import { href } from "@/router";

const KIND_LABEL: Record<BundleFile["kind"], string> = {
  spec: "Spec",
  group_spec: "Run group spec",
  model_spec: "Model spec",
  job: "Job config",
  group_job: "Run group job config",
  model_job: "Model job config",
  infra: "CloudFormation",
  lock: "prism.lock (LUMEN pin)",
  workflow: "Deploy workflow (starter)",
  buildspec: "CodeBuild buildspec (starter)",
  parameters: "Stack parameters (starter)",
  checks: "PR checks workflow (starter)",
  check_script: "PR check script",
};

const STATUS_TONE: Record<BundleFileStatus, "good" | "info" | "muted" | "warn" | "outline"> = {
  new: "good",
  changed: "info",
  unchanged: "muted",
  kept: "outline",
  unknown: "warn",
};

export function fileStatusLabel(status: BundleFileStatus): string {
  return {
    new: "New",
    changed: "Changed",
    unchanged: "Unchanged",
    kept: "Repo keeps its own",
    unknown: "Not compared",
  }[status];
}

/** The pull request's state in a few words, for the badge. */
export function prState(latest: DomainPublishStatus["latest"]): { text: string; tone: "good" | "bad" | "warn" | "info" | "muted" } {
  if (!latest) return { text: "Not published", tone: "muted" };
  if (latest.state === "merged") {
    if (latest.deploy?.state === "passed") return { text: "Merged · deployed", tone: "good" };
    if (latest.deploy?.state === "failed") return { text: "Merged · deploy failed", tone: "bad" };
    if (latest.deploy?.state === "running") return { text: "Merged · deploying", tone: "info" };
    if (latest.deploy?.state === "external") return { text: "Merged · deploys in CodePipeline", tone: "good" };
    return { text: "Merged · waiting for deploy", tone: "info" };
  }
  if (latest.state === "open") {
    if (latest.checks?.state === "failed") return { text: "Open · checks failed", tone: "bad" };
    return { text: "Open · in review", tone: "warn" };
  }
  if (latest.state === "closed") return { text: "Closed without merge", tone: "muted" };
  return { text: "State unknown", tone: "muted" };
}

function Checks({ label, summary }: { label: string; summary: CheckSummary | null | undefined }) {
  if (!summary) return null;
  const Icon = summary.state === "passed" ? CheckCircle2 : summary.state === "failed" ? XCircle : summary.state === "running" ? Loader2 : CircleDashed;
  const words = {
    none: "no checks reported",
    running: "running",
    passed: "passed",
    failed: "failed",
    external: "in the repository's AWS CodePipeline (not reported to GitHub)",
  }[summary.state];
  return (
    <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
      <Icon
        className={cn(
          "size-3.5",
          summary.state === "passed" && "text-success",
          summary.state === "failed" && "text-danger",
          summary.state === "running" && "animate-spin text-primary",
        )}
      />
      {label}: {words}
      {summary.runs.length > 0 && <span>({summary.runs.map((r) => r.name).join(", ")})</span>}
    </div>
  );
}

export function DomainRepoPanel({ domain, object }: { domain: string; object: string }) {
  const status = useDomainRepoStatus(domain, object);
  return <RepoPanelView domain={domain} object={object} data={status.data} />;
}

/** The same panel for a run group (D91): one pull request with the group, its Glue job and its members' specs. */
export function GroupDomainRepoPanel({ domain, group, publishable }: { domain: string; group: string; publishable: boolean }) {
  const status = useGroupDomainRepoStatus(domain, group);
  return <RepoPanelView domain={domain} group={group} data={status.data} publishable={publishable} />;
}

/** The same panel for a model (D129): its spec, a model job config and a Glue job, or an EMR Serverless job run. */
export function ModelDomainRepoPanel({ domain, model, publishable, blocked }: { domain: string; model: string; publishable: boolean; blocked?: string | null }) {
  const status = useModelDomainRepoStatus(domain, model);
  return <RepoPanelView domain={domain} model={model} data={status.data} publishable={publishable && !blocked} blocked={blocked} />;
}

function RepoPanelView({
  domain,
  object,
  group,
  model,
  data,
  publishable = true,
  blocked,
}: {
  domain: string;
  object?: string;
  group?: string;
  model?: string;
  data: DomainPublishStatus | undefined;
  publishable?: boolean;
  /** Why publishing waits (a request is changing the model). */
  blocked?: string | null;
}) {
  const [open, setOpen] = useState(false);
  if (!data) return null;
  const latest = data.latest;
  const state = prState(latest);
  return (
    <>
      <Card data-tour="publish">
        <CardHeader className="flex flex-row items-start justify-between gap-4">
          <div className="min-w-0">
            <CardTitle className="flex flex-wrap items-center gap-2">
              <GitPullRequestArrow className="size-4 text-primary" /> Domain repository
              {data.configured && <Badge tone={state.tone}>{state.text}</Badge>}
            </CardTitle>
            <CardDescription>
              {data.configured ? (
                model ? (
                  <>
                    Publishing opens a pull request in <Mono className="text-xs">{data.repo}</Mono> with the model spec, a model job
                    config pinned to a LUMEN release and, on Glue, its CloudFormation template. Pick the runner (Glue or EMR
                    Serverless) when you publish.
                    {blocked ? ` ${blocked}` : !publishable && " Publish the model first: the domain repository gets the published version."}
                  </>
                ) : group ? (
                  <>
                    Publishing opens one pull request in <Mono className="text-xs">{data.repo}</Mono> with the group spec, a run group
                    job config pinned to a LUMEN release, one Glue job template for the whole group and every member's spec.
                    {!publishable && " Publish the group first: the domain repository gets the published version."}
                  </>
                ) : (
                  <>
                    Publishing opens a pull request in <Mono className="text-xs">{data.repo}</Mono> with the spec, a job config
                    pinned to a LUMEN release and its CloudFormation template. The domain repository deploys it after merge.
                  </>
                )
              ) : (
                <>
                  {domain} links no GitHub repository yet.{" "}
                  <a href={`${href.domain(domain)}?edit=1`}>Link one with Edit domain</a> to publish this {group ? "group's" : model ? "model's" : "object's"} job to
                  AWS through a pull request.
                </>
              )}
            </CardDescription>
          </div>
          {data.configured ? (
            <Button onClick={() => setOpen(true)} disabled={!publishable}>
              <CloudUpload /> Publish to domain repo
            </Button>
          ) : (
            <Button variant="outline" asChild>
              <a href={`${href.domain(domain)}?edit=1`} className="hover:no-underline">
                <Settings /> Link a repository
              </a>
            </Button>
          )}
        </CardHeader>
        {data.configured && (
          <CardContent className={cn("text-sm", latest ? "pb-0" : "")}>
            <LumenPinRow domain={domain} object={object} group={group} model={model} />
            {object && <JobStartRow domain={domain} object={object} />}
          </CardContent>
        )}
        {latest && (
          <CardContent className="space-y-2 text-sm">
            <div className="flex flex-wrap items-center gap-x-4 gap-y-1">
              {latest.url ? (
                <a href={latest.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-medium">
                  <GitPullRequest className="size-3.5" /> #{latest.number} · version {latest.version}
                  <ExternalLink className="size-3" />
                </a>
              ) : (
                <span className="font-medium">#{latest.number} · version {latest.version}</span>
              )}
              <span className="text-muted-foreground">
                opened by {latest.opened_by} {formatTime(latest.opened_at)}
              </span>
              <span className="text-muted-foreground">
                LUMEN <Mono className="text-xs">{latest.lumen_version}</Mono> · <Mono className="text-xs">{latest.adapter}</Mono>
              </span>
              {latest.merged_at && (
                <span className="text-muted-foreground">
                  merged {formatTime(latest.merged_at)}
                  {latest.merged_by ? ` by ${latest.merged_by}` : ""}
                </span>
              )}
            </div>
            <Checks label="Pull request checks" summary={latest.checks} />
            <Checks label="Deploy" summary={latest.deploy} />
            {latest.behind && (
              <div className="text-xs text-warning">
                The live spec is version {latest.current_version}; the domain repository has version {latest.version}. Publish again
                to send the new version.
              </div>
            )}
            {!latest.behind && !!latest.changed_lists?.length && (
              <div className="text-xs text-warning">
                The domain repository has older values of the code {latest.changed_lists.length > 1 ? "lists" : "list"} {latest.changed_lists.join(", ")}.
                Publish again to send the new values.
              </div>
            )}
            {!latest.behind && !!latest.changed_links?.length && (
              <div className="text-xs text-warning">
                The key of a linked model has changed, so {latest.changed_links.join(", ")} finds no rows with the job in the domain repository. Publish again.
              </div>
            )}
            {data.error && <div className="text-xs text-danger">Could not read the pull request: {data.error}</div>}
          </CardContent>
        )}
      </Card>
      {open && <PublishDialog domain={domain} object={object} group={group} model={model} onClose={() => setOpen(false)} />}
    </>
  );
}

export function PublishDialog({
  domain,
  object,
  group,
  model,
  onClose,
}: {
  domain: string;
  object?: string;
  group?: string;
  model?: string;
  onClose: () => void;
}) {
  const qc = useQueryClient();
  const [adapter, setAdapter] = useState<string>("");
  const [link, setLink] = useState<string>("");
  const [shown, setShown] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [initialized, setInitialized] = useState<string | null>(null);
  const [opened, setOpened] = useState<{ number: number; url: string | null } | null>(null);
  const preview = useQuery({
    queryKey: ["domain-repo-preview", domain, model ? `model:${model}` : (object ?? `group:${group}`), adapter, link],
    queryFn: () =>
      model
        ? api.modelPublishPreview(domain, model, adapter || null, link || null)
        : group
          ? api.groupPublishPreview(domain, group, link || null)
          : api.publishPreview(domain, object as string, adapter || null, link || null),
    staleTime: 0,
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  const p = preview.data;
  const file = p?.files.find((f) => f.path === shown) ?? p?.files.find((f) => f.status !== "kept") ?? p?.files[0];

  const publish = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = model
        ? await api.modelPublishToDomainRepo(domain, model, adapter || null, link || null)
        : group
          ? await api.groupPublishToDomainRepo(domain, group, link || null)
          : await api.publishToDomainRepo(domain, object as string, adapter || null, link || null);
      qc.setQueryData(
        model ? ["model-domain-repo-status", domain, model] : group ? ["group-domain-repo-status", domain, group] : ["domain-repo-status", domain, object],
        res.status,
      );
      setOpened({ number: res.publish.number, url: res.publish.url });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  // An empty repository has no base branch to open a pull request into: give it a README.md first (D89).
  const initialize = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = model
        ? await api.initializeModelDomainRepo(domain, model, link || null)
        : group
          ? await api.initializeGroupDomainRepo(domain, group, link || null)
          : await api.initializeDomainRepo(domain, object as string, link || null);
      setInitialized(`${res.repo} now has a first commit on ${res.branch}.`);
      await preview.refetch();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label="Publish to domain repo">
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative flex max-h-[90vh] w-full max-w-5xl flex-col rounded-xl border bg-background shadow-2xl">
        <div className="flex items-center justify-between gap-3 border-b px-5 py-3">
          <div className="flex items-center gap-2 text-base font-semibold">
            <CloudUpload className="size-4 text-primary" /> Publish to domain repo · {group ? "run group " : model ? "model " : ""}
            <Mono>{model ?? group ?? object}</Mono>
          </div>
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close">
            <X />
          </Button>
        </div>
        <div className="min-h-0 flex-1 space-y-4 overflow-auto p-5">
          {preview.error && <ErrorState error={preview.error} />}
          {!p && !preview.error && (
            <div className="flex items-center gap-2 text-sm text-muted-foreground">
              <Loader2 className="size-4 animate-spin" /> Rendering the job and comparing with the repository…
            </div>
          )}
          {p && (
            <>
              <dl className="grid grid-cols-1 gap-x-6 gap-y-2 text-sm sm:grid-cols-2">
                <Fact label="Repository">
                  {p.links.length > 1 ? (
                    <NativeSelect
                      aria-label="Repository"
                      className="w-full max-w-md"
                      value={link}
                      onChange={(e) => setLink(e.target.value)}
                      disabled={busy || !!opened}
                    >
                      <option value="">
                        {p.system
                          ? `For ${p.system}: ${p.links.find((l) => l.systems.includes(p.system as string))?.repo ?? `${p.links.find((l) => l.default)?.repo} (default)`}`
                          : model
                            ? `The domain's link: ${p.repo.repo}`
                            : `For the members: ${p.repo.repo}`}
                      </option>
                      {p.links.map((l) => (
                        <option key={l.name} value={l.name}>
                          {l.name}: {l.repo}
                        </option>
                      ))}
                    </NativeSelect>
                  ) : (
                    <Mono className="text-xs">{p.repo.repo}</Mono>
                  )}
                  <div className="mt-1 text-xs text-muted-foreground">
                    into <Mono className="text-xs">{p.repo.base_branch}</Mono>
                  </div>
                </Fact>
                <Fact label="New branch">
                  <Mono className="text-xs">{p.branch}</Mono>
                </Fact>
                <Fact label={group ? "Run group spec" : model ? `Model spec (${p.layer})` : "Spec"}>
                  version {p.version} · <Mono className="text-xs">{p.digest.slice(0, 19)}…</Mono>
                </Fact>
                <Fact label="LUMEN release">
                  <Mono className="text-xs">{p.lumen_version}</Mono>{" "}
                  {p.lumen_source === "job"
                    ? `(this ${group ? "group's" : model ? "model's" : "job's"} own pin; the domain's default is ${p.lumen_default})`
                    : "(the domain's default, set on the repository link)"}
                  {group && <div className="mt-1 text-xs text-muted-foreground">Every member runs on it inside the group's job.</div>}
                </Fact>
                {p.members && (
                  <Fact label={`Members (${p.members.length})`}>
                    <div className="flex flex-wrap gap-1">
                      {p.members.map((m) => (
                        <Mono key={m.object} className="rounded bg-muted px-1.5 py-0.5 text-xs">
                          {m.object} v{m.version}
                        </Mono>
                      ))}
                    </div>
                  </Fact>
                )}
                {p.inputs && (
                  <Fact label={`Inputs (${p.inputs.length})`}>
                    <div className="flex flex-wrap gap-1">
                      {p.inputs.map((i) => (
                        <span key={i.alias} title={`${i.kind} ${i.ref}, read ${i.read}`}>
                          <Mono className="rounded bg-muted px-1.5 py-0.5 text-xs">
                            {i.alias}: {i.table}
                          </Mono>
                        </span>
                      ))}
                    </div>
                  </Fact>
                )}
                {p.phases && p.phases.length > 1 && (
                  <Fact label="Phases">
                    Athena: <Mono className="text-xs">{p.phases[0].steps.join(", ")}</Mono>, then Spark:{" "}
                    <Mono className="text-xs">{p.phases[1].steps.join(", ") || "none"}</Mono>
                  </Fact>
                )}
                <Fact label={model ? "Runner" : "Engine"}>
                  <NativeSelect
                    aria-label={model ? "Runner" : "Engine"}
                    className={model ? "w-full max-w-md" : "w-64"}
                    value={adapter}
                    onChange={(e) => setAdapter(e.target.value)}
                    disabled={busy || !!opened}
                  >
                    <option value="">{model ? "Default (Glue, or the runner in the repository)" : "Auto (routing rules)"}</option>
                    {p.adapters.map((a) => (
                      <option key={a.value} value={a.value}>
                        {a.label}
                        {a.publishable ? "" : " (no template yet)"}
                      </option>
                    ))}
                  </NativeSelect>
                  <div className="mt-1 text-xs text-muted-foreground">{p.reason}</div>
                </Fact>
                <Fact label="Infrastructure">
                  {p.adapter === "emr_serverless_spark" && model
                    ? "No stack: lumen-launch starts a job run on the domain's EMR Serverless application"
                    : "CloudFormation, buckets and roles passed in as parameters"}
                </Fact>
              </dl>

              {p.warnings.map((w) => (
                <Callout
                  key={w}
                  tone="warn"
                  icon={w === p.refusal ? <XCircle /> : <AlertTriangle />}
                  title={w === p.refusal ? "This cannot be published" : "Check before publishing"}
                >
                  {w}
                </Callout>
              ))}
              {p.token_warning && (
                <Callout tone="warn" icon={<XCircle />} title="GitHub will refuse this commit">
                  {p.token_warning}.
                </Callout>
              )}
              {p.repo_error && p.repo_empty && (
                <Callout
                  tone="warn"
                  icon={<XCircle />}
                  title="The repository is empty"
                  action={
                    <Button size="sm" onClick={initialize} disabled={busy}>
                      {busy ? <Loader2 className="animate-spin" /> : <GitCommitHorizontal />} Create first commit
                    </Button>
                  }
                >
                  {p.repo_error}.
                </Callout>
              )}
              {p.repo_error && !p.repo_empty && (
                <Callout tone="warn" icon={<XCircle />} title="Could not compare with the repository">
                  {p.repo_error}. The files below are what PRISM would write.
                </Callout>
              )}
              {initialized && !p.repo_empty && (
                <Callout tone="good" icon={<CheckCircle2 />} title="First commit created">
                  {initialized} Open the pull request when ready.
                </Callout>
              )}
              {p.up_to_date && (
                <Callout tone="good" icon={<CheckCircle2 />} title="Already up to date">
                  {p.repo.repo} already has version {p.version} of this {group ? "run group" : model ? "model" : "object"} with the same job config and template.
                </Callout>
              )}
              {opened && (
                <Callout
                  tone="good"
                  icon={<GitPullRequest />}
                  title={`Pull request #${opened.number} opened`}
                  action={
                    opened.url ? (
                      <Button size="sm" variant="outline" asChild>
                        <a href={opened.url} target="_blank" rel="noreferrer" className="hover:no-underline">
                          <ExternalLink /> Open on GitHub
                        </a>
                      </Button>
                    ) : undefined
                  }
                >
                  The domain team reviews and merges it; the repository's pipeline then deploys the job. This page follows its state.
                </Callout>
              )}
              <ErrorState error={error} stripStatus />

              <div className="grid min-h-[22rem] grid-cols-1 gap-4 md:grid-cols-[18rem_minmax(0,1fr)]">
                <ul className="space-y-1" aria-label="Files">
                  {p.files.map((f) => (
                    <li key={f.path}>
                      <button
                        type="button"
                        onClick={() => setShown(f.path)}
                        className={cn(
                          "w-full rounded-md border px-3 py-2 text-left transition-colors hover:bg-accent",
                          file?.path === f.path ? "border-primary/40 bg-accent" : "border-transparent",
                        )}
                      >
                        <div className="flex items-center justify-between gap-2">
                          <span className="flex items-center gap-1.5 text-sm font-medium">
                            <FileCode2 className="size-3.5 text-muted-foreground" /> {KIND_LABEL[f.kind]}
                          </span>
                          <Badge tone={STATUS_TONE[f.status]}>{fileStatusLabel(f.status)}</Badge>
                        </div>
                        <div className="mt-0.5 truncate font-mono text-[11px] text-muted-foreground" title={f.path}>
                          {f.path}
                        </div>
                        {f.note && <div className="mt-0.5 text-[11px] text-muted-foreground">{f.note}</div>}
                      </button>
                    </li>
                  ))}
                </ul>
                <pre className="max-h-[50vh] overflow-auto rounded-lg border bg-muted/40 p-3 font-mono text-[11.5px] leading-relaxed">
                  {file?.content}
                </pre>
              </div>
            </>
          )}
        </div>
        <div className="flex items-center justify-between gap-3 border-t px-5 py-3">
          <div className="text-xs text-muted-foreground">PRISM opens the pull request; it never deploys or runs anything in AWS itself.</div>
          <div className="flex gap-2">
            <Button variant="outline" onClick={onClose}>
              {opened ? "Close" : "Cancel"}
            </Button>
            {!opened && (
              <Button onClick={publish} disabled={!p || !p.publishable || busy}>
                {busy ? <Loader2 className="animate-spin" /> : <Rocket />} Open pull request
              </Button>
            )}
          </div>
        </div>
      </div>
    </div>
  );
}

function Fact({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div>
      <dt className="text-xs font-medium text-muted-foreground">{label}</dt>
      <dd className="mt-0.5">{children}</dd>
    </div>
  );
}

/** What a start mode means for the job (D113), shown beside the Starts row. */
export function jobStartText(start: JobStartMode): string {
  if (start === "file_arrival")
    return "EventBridge starts the Lambda when a file lands. No Control-M job watches it, so failures go to the AlertTopicArn SNS topic.";
  return "Control-M starts the Lambda through lumen-launch. The Lambda loads any waiting files, or stops if there are none. If it fails, Control-M raises the incident.";
}

const EVERY = [15, 30, 60, 120, 240];

/** When the datalake step of a Lambda job runs (D213), for example "Every 30 minutes". */
export function datalakeStepText(every: number | null): string {
  return every === null ? "Right after staging" : `Every ${every} minutes`;
}

/** How an object's Lambda staging job starts (D113): the orchestrator by default, or when a file lands. */
export function JobStartRow({ domain, object }: { domain: string; object: string }) {
  const qc = useQueryClient();
  const key = ["job-start", domain, object];
  const q = useQuery({ queryKey: key, queryFn: () => api.objectJobStart(domain, object) });
  const [editing, setEditing] = useState(false);
  const [choice, setChoice] = useState<JobStartMode>("orchestrator");
  const [every, setEvery] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const s: JobStart | undefined = q.data;
  if (!s || !s.applies) return null;
  const label = (m: JobStartMode) => s.options.find((o) => o.value === m)?.label ?? m;

  const save = async () => {
    setBusy(true);
    setError(null);
    try {
      const changes = s.datalake_waits ? { start: choice } : { start: choice, datalake_every: every };
      qc.setQueryData(key, await api.saveObjectJobStart(domain, object, changes));
      await qc.invalidateQueries({ queryKey: ["domain-repo-preview", domain] });
      setEditing(false);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mt-2 space-y-2 rounded-md border bg-muted/30 px-3 py-2" aria-label="Lambda start">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Rocket className="size-3.5 text-muted-foreground" />
          <span className="font-medium">Starts</span>
          <span>{label(s.start)}</span>
          <Badge tone={s.start === s.default ? "muted" : "info"}>{s.start === s.default ? "Default" : "Own setting"}</Badge>
          {!s.datalake_waits && (
            <div className="flex flex-wrap items-center gap-2 sm:border-l sm:pl-2">
              <span className="font-medium">Datalake step</span>
              <span>{datalakeStepText(s.datalake_every)}</span>
              <Badge tone={s.datalake_every === null ? "muted" : "info"}>{s.datalake_every === null ? "Default" : "Own setting"}</Badge>
            </div>
          )}
        </div>
        {!editing && (
          <Button
            size="sm"
            variant="outline"
            onClick={() => {
              setChoice(s.start);
              setEvery(s.datalake_every);
              setError(null);
              setEditing(true);
            }}
          >
            Change start
          </Button>
        )}
      </div>
      <div className="text-xs text-muted-foreground">{jobStartText(editing ? choice : s.start)}</div>
      {(editing ? every : s.datalake_every) !== null && (
        <div className="text-xs text-muted-foreground">
          New rows wait in staging until the datalake step runs. A live mart shows them before that.
        </div>
      )}
      {s.live_marts.length > 0 && (
        <div className="text-xs text-muted-foreground">
          These live marts read this object: {s.live_marts.join(", ")}. After a change of the datalake step, publish them again too.
        </div>
      )}
      {editing && (
        <div className="flex flex-wrap items-end gap-2">
          <NativeSelect aria-label="How this job starts" className="w-80" value={choice} onChange={(e) => setChoice(e.target.value as JobStartMode)} disabled={busy}>
            {s.options.map((o) => (
              <option key={o.value} value={o.value}>
                {o.label}
              </option>
            ))}
          </NativeSelect>
          {!s.datalake_waits && (
            <NativeSelect
              aria-label="When the datalake step runs"
              className="w-56"
              value={every ?? ""}
              onChange={(e) => setEvery(e.target.value ? Number(e.target.value) : null)}
              disabled={busy}
            >
              {[null, ...EVERY, ...(s.datalake_every && !EVERY.includes(s.datalake_every) ? [s.datalake_every] : [])].map((m) => (
                <option key={m ?? ""} value={m ?? ""}>
                  {datalakeStepText(m)}
                </option>
              ))}
            </NativeSelect>
          )}
          <Button size="sm" onClick={save} disabled={busy}>
            {busy ? <Loader2 className="animate-spin" /> : null} Save
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setEditing(false)} disabled={busy}>
            Cancel
          </Button>
        </div>
      )}
      {editing && (
        <div className="text-xs text-muted-foreground">
          Applies to Lambda jobs (Lambda staging, then Glue). The change reaches the domain repository with the next publish.
        </div>
      )}
      <ErrorState error={error} stripStatus />
    </div>
  );
}

/** The text beside a job's LUMEN release (D96): where the release comes from. */
export function lumenPinText(pin: LumenPin, group: boolean): string {
  if (pin.source === "job") return `pinned for this ${group ? "run group" : "job"}; the domain's default is ${pin.default ?? "not set"}`;
  return "the domain's default, from the repository link";
}

/** The release one job runs on, and a picker to pin it to another release or follow the domain's default (D96). */
export function LumenPinRow({ domain, object, group, model }: { domain: string; object?: string; group?: string; model?: string }) {
  const qc = useQueryClient();
  const key = ["lumen-pin", domain, model ? `model:${model}` : (object ?? `group:${group}`)];
  const pin = useQuery({
    queryKey: key,
    queryFn: () =>
      model ? api.modelLumenPin(domain, model) : group ? api.groupLumenPin(domain, group) : api.objectLumenPin(domain, object as string),
  });
  const [editing, setEditing] = useState(false);
  const [choice, setChoice] = useState("");
  const [other, setOther] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const p = pin.data;
  if (!p) return null;

  const start = () => {
    setChoice(p.override ?? "");
    setOther("");
    setError(null);
    setEditing(true);
  };
  const save = async () => {
    const version = choice === "other" ? other.trim() : choice || null;
    setBusy(true);
    setError(null);
    try {
      const res = model
        ? await api.saveModelLumenPin(domain, model, version)
        : group
          ? await api.saveGroupLumenPin(domain, group, version)
          : await api.saveObjectLumenPin(domain, object as string, version);
      qc.setQueryData(key, res);
      await qc.invalidateQueries({ queryKey: ["domain-repo-preview", domain] });
      setEditing(false);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-2 rounded-md border bg-muted/30 px-3 py-2" aria-label="LUMEN release">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex flex-wrap items-center gap-2">
          <Pin className="size-3.5 text-muted-foreground" />
          <span className="font-medium">LUMEN release</span>
          <Mono className="text-xs">{p.effective ?? "not set"}</Mono>
          <Badge tone={p.source === "job" ? "info" : "muted"}>{p.source === "job" ? "Own pin" : "Domain default"}</Badge>
          <span className="text-xs text-muted-foreground">{lumenPinText(p, !!group)}</span>
          <NewerRelease version={p.effective} latest={p.latest} />
        </div>
        {!editing && (
          <Button size="sm" variant="outline" onClick={start}>
            Change
          </Button>
        )}
      </div>
      {editing && (
        <div className="flex flex-wrap items-end gap-2">
          <NativeSelect aria-label="LUMEN release for this job" className="w-72" value={choice} onChange={(e) => setChoice(e.target.value)} disabled={busy}>
            <option value="">Follow the domain's default ({p.default ?? "not set"})</option>
            {[...(p.known ?? [])].reverse().map((v) => (
              <option key={v} value={v}>
                Pin to {v}
                {v === p.latest ? " (latest)" : ""}
              </option>
            ))}
            <option value="other">Pin to another release…</option>
          </NativeSelect>
          {choice === "other" && (
            <Input aria-label="Other LUMEN release" className="w-32 font-mono" placeholder="0.2.0" value={other} onChange={(e) => setOther(e.target.value)} disabled={busy} />
          )}
          <Button size="sm" onClick={save} disabled={busy || (choice === "other" && !other.trim())}>
            {busy ? <Loader2 className="animate-spin" /> : null} Save
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setEditing(false)} disabled={busy}>
            Cancel
          </Button>
        </div>
      )}
      {editing && (
        <div className="text-xs text-muted-foreground">
          {group
            ? "Every member runs on the group's release inside the group's job; a member's own job keeps its own. "
            : "A job pinned to its own release stays on it when the domain's default moves. "}
          The change reaches the domain repository with the next publish, which records it in prism.lock.
        </div>
      )}
      <ErrorState error={error} stripStatus />
    </div>
  );
}
