// Where Import existing job reads a script from (D118): pasted or uploaded, an AWS Glue job read with the person's
// own AWS profile, or a .py/.sql file in a repository linked on the domain. Reading only; nothing runs or changes.
import { useEffect, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { Cloud, FileCode2, GitBranch, Loader2, Search } from "lucide-react";
import { api, type FetchedScript, type ImportSource, type JobArgument } from "@/api";
import { ErrorState, Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect } from "@/components/ui/input";
import { formatTime } from "@/format";
import { cn } from "@/lib/utils";
import { useAwsProfiles, useDomain } from "@/queries";

export type SourceTab = "paste" | "glue" | "repo";

export const SOURCE_TABS: { value: SourceTab; label: string; icon: typeof Cloud }[] = [
  { value: "paste", label: "Paste or upload", icon: FileCode2 },
  { value: "glue", label: "From AWS Glue", icon: Cloud },
  { value: "repo", label: "From domain repository", icon: GitBranch },
];

export function SourceTabs({ value, onChange }: { value: SourceTab; onChange: (t: SourceTab) => void }) {
  return (
    <div className="flex flex-wrap gap-1 rounded-lg border bg-muted/40 p-1" role="tablist" aria-label="Where the script comes from">
      {SOURCE_TABS.map((t) => (
        <button
          key={t.value}
          role="tab"
          aria-selected={value === t.value}
          onClick={() => onChange(t.value)}
          className={cn(
            "inline-flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm",
            value === t.value ? "bg-card font-medium shadow-xs" : "text-muted-foreground hover:text-foreground",
          )}
        >
          <t.icon className="size-4" /> {t.label}
        </button>
      ))}
    </div>
  );
}

/** One line naming where the loaded script came from. */
export function SourceBadge({ source }: { source: ImportSource }) {
  if (source.kind === "glue_job")
    return (
      <Badge tone="info" title={source.script_location}>
        <Cloud /> Glue job {source.name} · {source.region}
      </Badge>
    );
  return (
    <Badge tone="info" title={`commit ${source.commit}`}>
      <GitBranch /> {source.repo}:{source.path}
    </Badge>
  );
}

export function JobArguments({ args }: { args: JobArgument[] }) {
  if (!args.length) return null;
  return (
    <div className="rounded-md border p-3">
      <div className="mb-1 text-xs font-medium">The job's own arguments</div>
      <p className="mb-2 text-xs text-muted-foreground">
        Read from the job's default arguments. Locations become stack parameters; the analysis asks about the rest.
      </p>
      <div className="grid gap-x-4 gap-y-1 text-xs sm:grid-cols-[auto_minmax(0,1fr)]">
        {args.map((a) => (
          <div key={a.name} className="contents">
            <Mono className="text-xs">--{a.name}</Mono>
            <Mono className="truncate text-xs text-muted-foreground">{a.value}</Mono>
          </div>
        ))}
      </div>
    </div>
  );
}

export function GlueSource({ domain, onLoaded }: { domain: string; onLoaded: (s: FetchedScript) => void }) {
  const profiles = useAwsProfiles(true);
  const [profile, setProfile] = useState("");
  const [region, setRegion] = useState("");
  const [search, setSearch] = useState("");
  const [asked, setAsked] = useState(false);
  useEffect(() => {
    const first = profiles.data?.profiles[0];
    if (!profile && first) {
      setProfile(first.name);
      if (!region && first.region) setRegion(first.region);
    }
  }, [profiles.data, profile, region]);
  const jobs = useQuery({
    queryKey: ["import", domain, "glue-jobs", profile, region, search],
    queryFn: () => api.glueJobs(domain, profile, region, search),
    enabled: asked,
    retry: false,
  });
  const pick = useMutation({
    mutationFn: (name: string) => api.glueJob(domain, { profile: profile || null, region: region || null, name }),
    onSuccess: onLoaded,
  });
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">
        Reads a job's script from its S3 script location and its default arguments, with your AWS profile. PRISM does not start or change the job.
      </p>
      <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_10rem_minmax(0,1fr)_auto] md:items-end">
        <div>
          <Label htmlFor="imp-profile">AWS profile</Label>
          <NativeSelect
            id="imp-profile"
            className="mt-1"
            value={profile}
            onChange={(e) => {
              setProfile(e.target.value);
              const p = profiles.data?.profiles.find((x) => x.name === e.target.value);
              if (p?.region) setRegion(p.region);
              setAsked(false);
            }}
          >
            <option value="">Default credentials</option>
            {(profiles.data?.profiles ?? []).map((p) => (
              <option key={p.name} value={p.name}>
                {p.name}
                {p.region ? ` (${p.region})` : ""}
              </option>
            ))}
          </NativeSelect>
        </div>
        <div>
          <Label htmlFor="imp-region">Region</Label>
          <Input id="imp-region" className="mt-1 font-mono" placeholder="us-east-2" value={region} onChange={(e) => { setRegion(e.target.value); setAsked(false); }} />
        </div>
        <div>
          <Label htmlFor="imp-search">Job name contains</Label>
          <Input id="imp-search" className="mt-1" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
        <Button variant="outline" onClick={() => (asked ? void jobs.refetch() : setAsked(true))} disabled={jobs.isFetching}>
          {jobs.isFetching ? <Loader2 className="animate-spin" /> : <Search />} Find jobs
        </Button>
      </div>
      <ErrorState error={jobs.error ?? pick.error} stripStatus />
      {jobs.data && jobs.data.jobs.length === 0 && <div className="text-sm text-muted-foreground">No Spark or Python shell jobs in {jobs.data.region}.</div>}
      {jobs.data && jobs.data.jobs.length > 0 && (
        <div className="max-h-72 overflow-auto rounded-lg border">
          <table className="w-full text-sm">
            <thead className="sticky top-0 bg-muted text-left text-xs text-muted-foreground">
              <tr>
                <th className="px-3 py-2">Glue job</th>
                <th className="px-3 py-2">Version</th>
                <th className="px-3 py-2">Workers</th>
                <th className="px-3 py-2">Changed</th>
                <th className="px-3 py-2" />
              </tr>
            </thead>
            <tbody className="divide-y">
              {jobs.data.jobs.map((j) => (
                <tr key={j.name}>
                  <td className="px-3 py-2">
                    <Mono className="text-xs font-medium">{j.name}</Mono>
                    <div className="truncate text-xs text-muted-foreground">{j.script_location}</div>
                  </td>
                  <td className="px-3 py-2 text-xs">{j.glue_version ?? "—"}</td>
                  <td className="px-3 py-2 text-xs">{j.workers ? `${j.workers} × ${j.worker_type}` : "—"}</td>
                  <td className="px-3 py-2 text-xs">{formatTime(j.last_modified)}</td>
                  <td className="px-3 py-2 text-right">
                    <Button size="sm" variant="outline" onClick={() => pick.mutate(j.name)} disabled={pick.isPending}>
                      {pick.isPending && pick.variables === j.name ? <Loader2 className="animate-spin" /> : null} Use this job
                    </Button>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}

export function RepoSource({ domain, onLoaded }: { domain: string; onLoaded: (s: FetchedScript) => void }) {
  const dom = useDomain(domain);
  const repos = dom.data?.repositories ?? [];
  const [repo, setRepo] = useState("");
  const [search, setSearch] = useState("");
  useEffect(() => {
    if (!repo && repos.length) setRepo((repos.find((r) => r.default) ?? repos[0]).repo);
  }, [repos, repo]);
  const files = useQuery({
    queryKey: ["import", domain, "repo-files", repo],
    queryFn: () => api.repoScripts(domain, repo),
    enabled: !!repo,
    retry: false,
  });
  const pick = useMutation({ mutationFn: (path: string) => api.repoScript(domain, { repo, path }), onSuccess: onLoaded });
  if (dom.data && !repos.length)
    return <div className="text-sm text-muted-foreground">No repository is linked to this domain yet. Link one with Edit domain, then pick a script here.</div>;
  const shown = (files.data?.files ?? []).filter((f) => !search || f.toLowerCase().includes(search.toLowerCase()));
  return (
    <div className="space-y-3">
      <p className="text-xs text-muted-foreground">Lists the .py and .sql files on the linked repository's base branch, with the GitHub token used for publishing.</p>
      <div className="grid gap-3 md:grid-cols-2">
        <div>
          <Label htmlFor="imp-repo">Repository</Label>
          <NativeSelect id="imp-repo" className="mt-1" value={repo} onChange={(e) => setRepo(e.target.value)}>
            {repos.map((r) => (
              <option key={r.repo} value={r.repo}>
                {r.repo} ({r.base_branch})
              </option>
            ))}
          </NativeSelect>
        </div>
        <div>
          <Label htmlFor="imp-file-search">File name contains</Label>
          <Input id="imp-file-search" className="mt-1" value={search} onChange={(e) => setSearch(e.target.value)} />
        </div>
      </div>
      <ErrorState error={files.error ?? pick.error} stripStatus />
      {files.isLoading && <div className="text-sm text-muted-foreground">Reading the repository…</div>}
      {files.data && (
        <div className="max-h-64 overflow-auto rounded-lg border">
          {shown.length === 0 && <div className="p-3 text-sm text-muted-foreground">No .py or .sql files match.</div>}
          {shown.map((f) => (
            <button
              key={f}
              onClick={() => pick.mutate(f)}
              disabled={pick.isPending}
              className="flex w-full items-center gap-2 border-b px-3 py-2 text-left last:border-b-0 hover:bg-muted"
            >
              <FileCode2 className="size-4 text-muted-foreground" />
              <Mono className="text-xs">{f}</Mono>
              {pick.isPending && pick.variables === f && <Loader2 className="ml-auto size-4 animate-spin" />}
            </button>
          ))}
        </div>
      )}
    </div>
  );
}
