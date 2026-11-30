import { useState } from "react";
import { AlertTriangle, Boxes, FolderTree, Lock, Plug, Plus, Search, User, UserCheck } from "lucide-react";
import { useCurrentUser } from "@/components/AuthGate";
import { ConnectorIcon, HEALTH, HealthDot, connectorLabel } from "@/components/health";
import { EmptyState, ErrorState, Mono, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { href } from "@/router";
import { usePortfolio, type DomainCard } from "@/workspace";

const CLASS_TONE = { public: "good", internal: "info", confidential: "warn", restricted: "bad" } as const;

export function matchesDomain(card: DomainCard, q: string): boolean {
  const needle = q.trim().toLowerCase();
  if (!needle) return true;
  return [card.domain, card.owner, card.description, card.steward, ...card.tags, ...card.systems.map((s) => s.name)]
    .filter(Boolean)
    .some((v) => String(v).toLowerCase().includes(needle));
}

function DomainTile({ card }: { card: DomainCard }) {
  const k = card.kpis;
  return (
    <a href={href.domain(card.domain)} className="group block hover:no-underline">
      <Card className="flex h-full flex-col p-5 transition-shadow group-hover:shadow-md group-hover:ring-1 group-hover:ring-primary/30">
        <div className="flex items-start justify-between gap-3">
          <div className="flex min-w-0 items-center gap-2.5">
            <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-info-soft text-primary">
              <FolderTree className="size-4" />
            </span>
            <div className="min-w-0">
              <Mono className="block truncate text-sm font-semibold text-foreground">{card.domain}</Mono>
              <span className="flex items-center gap-1.5 text-xs text-muted-foreground">
                <HealthDot health={card.health} /> {HEALTH[card.health].label}
              </span>
            </div>
          </div>
          <div className="flex shrink-0 flex-wrap justify-end gap-1.5">
            {card.classification && (
              <Badge tone={CLASS_TONE[card.classification]}>
                <Lock /> {card.classification}
              </Badge>
            )}
            <Badge tone="outline">{card.origin === "repo" ? "Repo" : "Created in UI"}</Badge>
          </div>
        </div>
        <p className="mt-3 line-clamp-2 min-h-10 text-sm text-muted-foreground">{card.description || "No description yet."}</p>
        <div className="mt-3 space-y-1 text-xs text-muted-foreground">
          <div className="flex items-center gap-1.5">
            <User className="size-3.5" /> Owner <span className="truncate font-medium text-foreground">{card.owner}</span>
          </div>
          {card.steward && (
            <div className="flex items-center gap-1.5">
              <UserCheck className="size-3.5" /> Steward <span className="truncate font-medium text-foreground">{card.steward}</span>
            </div>
          )}
        </div>
        <div className="mt-4 grid grid-cols-4 gap-2 rounded-lg border bg-muted/30 p-2.5 text-center">
          {[
            ["Objects", k.objects, ""],
            ["Healthy", k.healthy, k.healthy ? "text-success" : ""],
            ["Failed", k.failed, k.failed ? "text-danger" : ""],
            ["Drafts", k.open_drafts, k.open_drafts ? "text-warning" : ""],
          ].map(([label, value, tone]) => (
            <div key={label as string}>
              <div className={`text-base font-semibold tabular-nums ${tone}`}>{value}</div>
              <div className="text-[11px] text-muted-foreground">{label}</div>
            </div>
          ))}
        </div>
        <div className="mt-4 flex flex-wrap items-center gap-1.5">
          {card.systems.length === 0 && <span className="text-xs text-muted-foreground">No source systems yet</span>}
          {card.systems.map((s) => (
            <span key={s.name} className="inline-flex items-center gap-1 rounded-md border px-1.5 py-0.5 text-[11px] text-muted-foreground" title={connectorLabel(s.connector, s.cdc_tool)}>
              <ConnectorIcon connector={s.connector} className="size-3" />
              <span className="font-mono">{s.name}</span>
              <span className="tabular-nums">{s.object_count}</span>
            </span>
          ))}
        </div>
        {card.tags.length > 0 && (
          <div className="mt-3 flex flex-wrap gap-1">
            {card.tags.map((t) => (
              <Badge key={t} tone="muted">#{t}</Badge>
            ))}
          </div>
        )}
      </Card>
    </a>
  );
}

export function DomainsPage() {
  const portfolio = usePortfolio();
  const user = useCurrentUser();
  const [q, setQ] = useState("");
  if (portfolio.isPending) return <PageSkeleton />;
  if (portfolio.error) return <ErrorState error={portfolio.error} />;
  const cards = portfolio.data;
  const shown = cards.filter((c) => matchesDomain(c, q));
  const total = (f: (c: DomainCard) => number) => cards.reduce((n, c) => n + f(c), 0);
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={user ? `Welcome, ${user.name}` : "Workspace"}
        title="Domains"
        description="Each domain owns its source systems and objects, with an accountable owner. Open a domain to see its pipelines, or create a new one."
        actions={
          <Button asChild>
            <a href={href.newDomain()} className="hover:no-underline">
              <Plus /> New domain
            </a>
          </Button>
        }
      />
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        <StatCard label="Domains" value={cards.length} icon={<FolderTree />} />
        <StatCard label="Source systems" value={total((c) => c.systems.length)} icon={<Plug />} />
        <StatCard label="Objects" value={total((c) => c.kpis.objects)} icon={<Boxes />} hint={`${total((c) => c.kpis.healthy)} healthy`} />
        <StatCard
          label="Needs attention"
          value={total((c) => c.needs_attention)}
          icon={<AlertTriangle />}
          tone={total((c) => c.needs_attention) ? "warn" : "good"}
        />
      </div>
      <div className="relative max-w-sm">
        <Search className="absolute left-2.5 top-2 size-4 text-muted-foreground" />
        <Input className="pl-8" placeholder="Filter by name, owner, tag or system" value={q} onChange={(e) => setQ(e.target.value)} aria-label="Filter domains" />
      </div>
      {shown.length === 0 ? (
        <EmptyState title={cards.length ? "No domain matches the filter" : "No domains yet"}>
          {cards.length ? "Try another word." : "Create the first domain to start onboarding sources."}
        </EmptyState>
      ) : (
        <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-3">
          {shown.map((c) => (
            <DomainTile key={c.domain} card={c} />
          ))}
        </div>
      )}
    </div>
  );
}
