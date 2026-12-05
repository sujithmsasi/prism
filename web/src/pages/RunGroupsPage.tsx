import { Boxes, CalendarClock, Hand, Plus, Timer, Workflow } from "lucide-react";
import { EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { GROUP_SPEC_STATUS, GroupRunBadge, POLICY, triggerText } from "@/components/RunGroupBits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { useRunGroups } from "@/queries";
import { href } from "@/router";

const TRIGGER_ICON = { schedule: CalendarClock, on_inputs: Workflow, manual: Hand };

/** Run groups of a domain (D80, D91): small objects a person picked to run together in one execution. */
export function RunGroupsPage({ domain }: { domain: string }) {
  const groups = useRunGroups(domain);
  if (groups.isLoading) return <PageSkeleton />;
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Run groups"
        title="Run groups"
        description="Club small objects into one execution: one Glue job run in AWS instead of one per object, so the per-run minimum and start-up time are paid once. Every member keeps its own run, counts, checks and log."
        actions={
          <Button asChild>
            <a href={href.editRunGroup(domain, "new")} className="hover:no-underline">
              <Plus /> New run group
            </a>
          </Button>
        }
      />
      <ErrorState error={groups.error} />
      {groups.data && groups.data.length === 0 && (
        <EmptyState title="No run groups yet" icon={<Boxes />}>
          Pick small objects of this domain that can run together, for example the reference tables of one source system. You can also
          select objects on a source system's page and choose Add to run group.
        </EmptyState>
      )}
      {groups.data && groups.data.length > 0 && (
        <Card className="overflow-hidden p-0">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Run group</TableHead>
                <TableHead>Trigger</TableHead>
                <TableHead>Members</TableHead>
                <TableHead>Execution</TableHead>
                <TableHead>Spec</TableHead>
                <TableHead>Last run</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {groups.data.map((g) => {
                const Icon = TRIGGER_ICON[g.trigger];
                return (
                  <TableRow key={g.name} className="cursor-pointer" onClick={() => (window.location.hash = href.runGroup(domain, g.name))}>
                    <TableCell className="max-w-72">
                      <a href={href.runGroup(domain, g.name)} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">
                        {g.name}
                      </a>
                      {!g.enabled && (
                        <Badge tone="outline" className="ml-2">
                          Disabled
                        </Badge>
                      )}
                      {g.description && <div className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">{g.description}</div>}
                    </TableCell>
                    <TableCell className="max-w-64 text-sm">
                      <span className="inline-flex items-start gap-1.5">
                        <Icon className="mt-0.5 size-3.5 shrink-0 text-muted-foreground" />
                        <span className="line-clamp-2">{triggerText(g)}</span>
                      </span>
                    </TableCell>
                    <TableCell className="max-w-80">
                      <div className="text-sm font-medium tabular-nums">{g.members.length}</div>
                      <div className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">
                        {g.members.slice(0, 4).map((m, i) => (
                          <Mono key={m} className="text-xs">
                            {i ? ", " : ""}
                            {m}
                          </Mono>
                        ))}
                        {g.members.length > 4 ? ` and ${g.members.length - 4} more` : ""}
                      </div>
                    </TableCell>
                    <TableCell className="text-sm">
                      <div className="inline-flex items-center gap-1.5">
                        <Timer className="size-3.5 text-muted-foreground" /> {g.max_parallel} at once
                      </div>
                      <div className="text-xs text-muted-foreground">On failure: {POLICY[g.failure_policy].label.toLowerCase()}</div>
                    </TableCell>
                    <TableCell>
                      <Badge tone={GROUP_SPEC_STATUS[g.status].tone}>{GROUP_SPEC_STATUS[g.status].label}</Badge>
                      <div className="mt-1 text-xs text-muted-foreground">version {g.version}</div>
                    </TableCell>
                    <TableCell>
                      <GroupRunBadge status={g.last_run?.status} />
                      {g.last_run && (
                        <div className="mt-1 text-xs text-muted-foreground">
                          {g.last_run.counts.ok} of {g.last_run.counts.total} ok · {formatTime(g.last_run.started)}
                        </div>
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </Card>
      )}
    </div>
  );
}
