// Settings > LUMEN releases (D186): where LUMEN is published, the releases found there with what each one brings, and
// the domains on an older one. PRISM looks by itself every few hours; nothing here changes the release a domain uses.
import { useState } from "react";
import { ArrowUpCircle, Loader2, PackageSearch, RefreshCw, Save } from "lucide-react";
import { api, type LumenReleases } from "@/api";
import { sourceText } from "@/components/LumenRelease";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { formatTime } from "@/format";
import { queryClient, useLumenReleases } from "@/queries";
import { href } from "@/router";

export function LumenReleasesPage() {
  const view = useLumenReleases();
  const [typed, setTyped] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (view.error) return <ErrorState error={view.error} />;
  if (!view.data) return <PageSkeleton />;
  const v = view.data;
  const place = typed ?? v.location;
  const looking = busy || v.looking;

  const run = async (call: () => Promise<LumenReleases>) => {
    setBusy(true);
    setError(null);
    try {
      queryClient.setQueryData(["settings", "lumen-releases"], await call());
      setTyped(null);
      void queryClient.invalidateQueries({ queryKey: ["lumen-pin"] });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="max-w-5xl space-y-6">
      <PageHeader
        eyebrow="Settings"
        title="LUMEN releases"
        description="LUMEN is the library that runs your jobs on AWS. PRISM looks for new releases every few hours and shows them here. It never changes the release a domain or a job uses."
      />
      {v.behind.length > 0 && (
        <Callout tone="info" icon={<ArrowUpCircle />} title={`LUMEN ${v.latest} is the latest release`}>
          <p>These domains use an older one. To move a domain, press Edit domain, change its LUMEN release, and publish.</p>
          <ul className="mt-2 list-disc space-y-0.5 pl-4" aria-label="Domains on an older release">
            {v.behind.map((b) => (
              <li key={`${b.domain}/${b.link}`}>
                <a href={`${href.domain(b.domain)}?edit=1`}>{b.domain}</a> uses {b.version} (repository link {b.link})
              </li>
            ))}
          </ul>
        </Callout>
      )}
      <Card>
        <CardHeader>
          <div>
            <CardTitle>Where LUMEN is published</CardTitle>
            <CardDescription>
              A GitHub repository, an S3 location, or a folder that holds a copy of the S3 files. PRISM reads GitHub with the token in{" "}
              <a href={href.settings("domain-repos")}>Domain repositories</a>, and S3 with your AWS profile.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <form
            className="flex max-w-3xl flex-wrap gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              void run(() => api.saveLumenLocation(place.trim()));
            }}
          >
            <Input
              aria-label="Where LUMEN is published"
              className="min-w-72 flex-1 font-mono"
              placeholder="owner/name or s3://bucket/lumen"
              value={place}
              onChange={(e) => setTyped(e.target.value)}
              disabled={!v.editable || busy}
            />
            <Button type="submit" disabled={!v.editable || busy || place.trim() === v.location}>
              <Save /> Save
            </Button>
            <Button type="button" variant="outline" disabled={!v.editable || looking || !v.location} onClick={() => run(api.lookForLumenReleases)}>
              {looking ? <Loader2 className="animate-spin" /> : <RefreshCw />} Look now
            </Button>
          </form>
          <div className="text-xs text-muted-foreground">
            {sourceText(v)}
            {v.checked_at ? `, ${formatTime(v.checked_at)}.` : ". Enter the place above to see newer releases."}
          </div>
          <ErrorState error={error} stripStatus />
          {v.error && !error && (
            <Callout tone="warn" title="PRISM could not read everything">
              {v.error.replace(/\.$/, "")}. The list below is the last one PRISM has.
            </Callout>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <PackageSearch className="size-4 text-primary" /> Releases
          </CardTitle>
        </CardHeader>
        <CardContent className="p-0">
          <ul className="divide-y" aria-label="LUMEN releases">
            {v.releases.map((r) => (
              <li key={r.version} className="space-y-1.5 px-5 py-3 text-sm">
                <div className="flex flex-wrap items-center gap-2">
                  <Mono className="font-medium">{r.version}</Mono>
                  {r.version === v.latest && <Badge tone="good">Latest</Badge>}
                  {r.status === "yanked" && <Badge tone="bad">Withdrawn</Badge>}
                  {r.status === "deprecated" && <Badge tone="warn">Support ends soon</Badge>}
                  {r.breaking && <Badge tone="warn">Needs changes in your jobs</Badge>}
                  {r.released_at && <span className="text-xs text-muted-foreground">{new Date(r.released_at).toLocaleDateString()}</span>}
                </div>
                {r.summary && <p className="text-muted-foreground">{r.summary}</p>}
                {r.changes.length > 0 && (
                  <details>
                    <summary className="cursor-pointer text-xs font-medium text-muted-foreground">What changed</summary>
                    <ul className="mt-1.5 list-disc space-y-1 pl-4 text-xs text-muted-foreground">
                      {r.changes.map((c, i) => (
                        <li key={i}>{c.text}</li>
                      ))}
                    </ul>
                  </details>
                )}
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </div>
  );
}
