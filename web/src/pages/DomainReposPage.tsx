// Settings > Domain repositories (D86): the GitHub token PRISM uses to open pull requests, and an overview of the
// repositories every domain links. Links are edited on the domain itself (New domain, Edit domain); the token is
// write-only, like the Anthropic API key (D40).
import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, ExternalLink, GitBranch, KeyRound, Loader2, Lock, Pencil, Save } from "lucide-react";
import { api, type DomainReposView, type DomainRepository } from "@/api";
import { Callout, EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { NewerRelease, useLatestLumen } from "@/components/LumenRelease";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { useDomainRepos } from "@/queries";
import { href } from "@/router";

/** One row per link, domains without links included (with a null link), for the overview table. */
export function overviewRows(view: DomainReposView): { domain: string; link: DomainRepository | null }[] {
  return view.domains.flatMap((d) =>
    d.repositories.length
      ? d.repositories.map((r) => ({ domain: d.domain, link: r as DomainRepository | null }))
      : [{ domain: d.domain, link: null }],
  );
}

export function DomainReposPage() {
  const qc = useQueryClient();
  const view = useDomainRepos();
  const latest = useLatestLumen();
  const [token, setToken] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState<string | null>(null);

  if (view.error) return <ErrorState error={view.error} />;
  if (!view.data) return <PageSkeleton />;
  const v = view.data;
  const rows = overviewRows(v);
  const linked = v.domains.filter((d) => d.repositories.length).length;

  const saveToken = async (value: string | null) => {
    setBusy(true);
    setError(null);
    setSaved(null);
    try {
      qc.setQueryData(["settings", "domain-repos"], await api.saveGithubToken(value));
      setToken("");
      setSaved(value ? "Saved the GitHub token." : "Cleared the GitHub token.");
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="max-w-6xl space-y-6">
      <PageHeader
        eyebrow="Settings"
        title="Domain repositories"
        description="Each domain owns GitHub repositories with its AWS assets. Publish to domain repo opens a pull request there. It carries the spec, a job config tied to a LUMEN release, and a CloudFormation template. The repository deploys it after merge. Link repositories on the domain itself with Edit domain."
      />
      {!v.editable && (
        <Callout tone="info" icon={<Lock />} title="Read-only here">
          settings.ui_editable is false in config.yaml, so the token is managed elsewhere.
        </Callout>
      )}
      <ErrorState error={error} />
      {saved && !error && <Callout tone="good" icon={<CheckCircle2 />} title={saved} />}

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="flex items-center gap-2">
              <KeyRound className="size-4 text-primary" /> GitHub access
              {v.token.set ? <Badge tone="good">Token set</Badge> : <Badge tone="warn">No token</Badge>}
            </CardTitle>
            <CardDescription>
              A fine-grained token with Contents and Pull requests (read and write) on the domain repositories. Add Workflows too, to
              add the deploy workflow. Stored in .env as <Mono className="text-xs">{v.token.env_var}</Mono> and never shown again. API:{" "}
              <Mono className="text-xs">{v.api_url}</Mono>
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          {v.token.set && (
            <div className="text-sm text-muted-foreground">
              Set{v.token.last4 ? `, ends in …${v.token.last4}` : ""} ({v.token.source ?? "environment"}).
            </div>
          )}
          <div className="flex max-w-xl gap-2">
            <Input
              type="password"
              aria-label="GitHub token"
              placeholder={v.token.set ? "Paste a new token to replace it" : "Paste a GitHub token"}
              value={token}
              onChange={(e) => setToken(e.target.value)}
              disabled={!v.editable}
              autoComplete="off"
            />
            <Button onClick={() => saveToken(token)} disabled={!v.editable || !token || busy}>
              {busy ? <Loader2 className="animate-spin" /> : <Save />} Save token
            </Button>
            {v.token.set && v.token.source === ".env" && (
              <Button variant="outline" onClick={() => saveToken(null)} disabled={!v.editable || busy}>
                Clear
              </Button>
            )}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="flex items-center gap-2">
              <GitBranch className="size-4 text-primary" /> Linked repositories
            </CardTitle>
            <CardDescription>
              {linked} of {v.domains.length} domains link a repository. A link that lists source systems takes their objects; the default
              takes the rest.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="p-0">
          {rows.length === 0 ? (
            <div className="p-5">
              <EmptyState title="No domains yet" icon={<GitBranch />} />
            </div>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Domain</TableHead>
                  <TableHead>Link</TableHead>
                  <TableHead>Repository</TableHead>
                  <TableHead>Base branch</TableHead>
                  <TableHead>LUMEN</TableHead>
                  <TableHead>Deploys with</TableHead>
                  <TableHead>Source systems</TableHead>
                  <TableHead className="w-12" />
                </TableRow>
              </TableHeader>
              <TableBody>
                {rows.map(({ domain, link }) => (
                  <TableRow key={`${domain}/${link?.name ?? "-"}`}>
                    <TableCell className="font-mono text-[13px]">{domain}</TableCell>
                    {link ? (
                      <>
                        <TableCell className="font-mono text-xs">
                          {link.name} {link.default && <Badge tone="info">Default</Badge>}
                        </TableCell>
                        <TableCell>
                          <a href={`https://github.com/${link.repo}`} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1 font-mono text-xs">
                            {link.repo} <ExternalLink className="size-3" />
                          </a>
                        </TableCell>
                        <TableCell className="font-mono text-xs">{link.base_branch}</TableCell>
                        <TableCell className="font-mono text-xs">{link.lumen_version} <NewerRelease version={link.lumen_version} latest={latest} /></TableCell>
                        <TableCell className="text-xs">{(link.deploy ?? "codepipeline") === "codepipeline" ? "CodePipeline" : "GitHub Actions"}</TableCell>
                        <TableCell className="text-xs text-muted-foreground">
                          {link.systems.length ? link.systems.join(", ") : link.default ? "All others" : "None"}
                        </TableCell>
                      </>
                    ) : (
                      <TableCell colSpan={6} className="text-xs text-muted-foreground">
                        No repository linked
                      </TableCell>
                    )}
                    <TableCell>
                      <Button size="icon" variant="ghost" asChild aria-label={`Edit ${domain}`}>
                        <a href={`${href.domain(domain)}?edit=1`} className="hover:no-underline">
                          <Pencil />
                        </a>
                      </Button>
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
