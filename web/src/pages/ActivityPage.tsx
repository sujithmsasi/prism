import { FilePenLine, FolderPlus, FolderX, History, LogIn, LogOut, Play, Sparkles, Trash2 } from "lucide-react";
import { EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { RunStatusBadge } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Card } from "@/components/ui/card";
import { formatTime, humanize } from "@/format";
import { cn } from "@/lib/utils";
import { href } from "@/router";
import { initials, useActivity, type ActivityItem } from "@/workspace";

const FILTERS = [
  { value: null, label: "All" },
  { value: "run", label: "Pipeline runs" },
  { value: "draft", label: "Spec changes" },
  { value: "domain", label: "Domains" },
  { value: "sign", label: "Sign-ins" },
];

export function activityIcon(kind: string) {
  if (kind === "run") return Play;
  if (kind.startsWith("draft")) return FilePenLine;
  if (kind === "domain_created") return FolderPlus;
  if (kind === "domain_deleted") return FolderX;
  if (kind === "sign_out") return LogOut;
  if (kind === "sign_in") return LogIn;
  if (kind === "assistant_draft") return Sparkles;
  if (kind === "model_deleted") return Trash2;
  return History;
}

function Target({ item }: { item: ActivityItem }) {
  if (item.domain && item.object) {
    return (
      <a href={href.object(item.domain, item.object)} className="font-mono text-xs">
        {item.domain}.{item.object}
      </a>
    );
  }
  if (item.domain && (item.kind === "domain_created" || item.kind === "domain_updated")) {
    return (
      <a href={href.domain(item.domain)} className="font-mono text-xs">
        {item.domain}
      </a>
    );
  }
  if (item.table) return <Mono className="text-xs text-muted-foreground">{item.table}</Mono>;
  return null;
}

export function ActivityPage({ kind }: { kind: string | null }) {
  const feed = useActivity(kind ?? undefined);
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Workspace"
        title="Activity log"
        description="Who did what, newest first: sign-ins, new domains, spec drafts and pipeline runs. Kept on this machine with the local data."
      />
      <div className="flex flex-wrap gap-2" role="tablist" aria-label="Filter activity">
        {FILTERS.map((f) => (
          <a
            key={f.label}
            role="tab"
            aria-selected={kind === f.value}
            href={href.activity(f.value ?? undefined)}
            className={cn(
              "rounded-full border px-3 py-1 text-xs font-medium hover:no-underline",
              kind === f.value ? "border-primary/50 bg-info-soft text-primary" : "text-muted-foreground hover:bg-accent",
            )}
          >
            {f.label}
          </a>
        ))}
      </div>
      {feed.isPending ? (
        <PageSkeleton />
      ) : feed.error ? (
        <ErrorState error={feed.error} />
      ) : feed.data.length === 0 ? (
        <EmptyState title="No activity yet" icon={<History />}>
          Sign-ins, new domains, spec drafts and runs show here.
        </EmptyState>
      ) : (
        <Card className="overflow-hidden">
          <ul className="divide-y">
            {feed.data.map((item, i) => {
              const Icon = activityIcon(item.kind);
              return (
                <li key={`${item.time}-${i}`} className="flex items-start gap-3 px-5 py-3">
                  <span className="mt-0.5 grid size-8 shrink-0 place-items-center rounded-full bg-muted text-muted-foreground">
                    <Icon className="size-4" />
                  </span>
                  <div className="min-w-0 flex-1">
                    <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-sm">
                      <span className="font-medium">{item.message}</span>
                      {item.kind === "run" && item.status ? (
                        <RunStatusBadge status={item.status} />
                      ) : item.kind.startsWith("draft_") ? (
                        <Badge tone={item.kind === "draft_published" ? "good" : item.kind === "draft_discarded" ? "muted" : "warn"}>
                          {humanize(item.kind.replace("draft_", ""))}
                        </Badge>
                      ) : null}
                    </div>
                    <div className="mt-0.5 flex flex-wrap items-center gap-x-3 text-xs text-muted-foreground">
                      <span className="inline-flex items-center gap-1.5">
                        <span className="grid size-4 place-items-center rounded-full bg-primary/15 text-[8px] font-semibold text-primary">
                          {initials(item.actor)}
                        </span>
                        {item.actor}
                        {item.role && <span>({item.role})</span>}
                      </span>
                      <Target item={item} />
                    </div>
                  </div>
                  <time className="shrink-0 text-xs text-muted-foreground" dateTime={item.time ?? undefined} title={item.time ?? undefined}>
                    {formatTime(item.time)}
                  </time>
                </li>
              );
            })}
          </ul>
        </Card>
      )}
    </div>
  );
}
