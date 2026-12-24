// End of day check (D204, D208): for each table, its numbers and the numbers of what it is made from, and whether they agree.
// Core compares and keeps the results; this page runs the check, filters and shows them.
import { Fragment, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CalendarCheck2, ChevronDown, ChevronRight, CircleSlash, Clock, Download, Loader2, Play, Scale, TriangleAlert } from "lucide-react";
import { api, type DayCheckLine, type DayCheckTable, type DayWord } from "@/api";
import { DAY_WORDS, DayWordBadge } from "@/components/DayCheck";
import { EmptyState, ErrorState, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, NativeSelect } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { cn } from "@/lib/utils";
import { href } from "@/router";

const NEEDS_A_LOOK: (DayWord | null)[] = ["different", "behind", "source_moved"];
const MARKS: Record<string, string> = { good: "bg-success", bad: "bg-danger", warn: "bg-warning", muted: "bg-muted-foreground/40" };

/** A number as text with commas, without turning a long decimal into a rounded one. */
export function withCommas(value: string): string {
  const [whole, part] = value.split(".");
  return whole.replace(/\B(?=(\d{3})+$)/g, ",") + (part === undefined ? "" : `.${part}`);
}

export function filterChecks(tables: DayCheckTable[], show: string): DayCheckTable[] {
  if (!show) return tables;
  if (show === "look") return tables.filter((t) => NEEDS_A_LOOK.includes(t.word));
  return tables.filter((t) => (t.word ?? "no_check") === show);
}

function History({ days }: { days: DayCheckTable["history"] }) {
  const said = days.filter((d) => d.word).map((d) => `${d.date}: ${DAY_WORDS[d.word!].label}`);
  return (
    <div className="flex items-end gap-0.5" role="img" aria-label={said.length ? `Last 14 days. ${said.join(", ")}` : "No check in the last 14 days"}>
      {days.map((d) => (
        <span key={d.date} title={`${d.date}: ${d.word ? DAY_WORDS[d.word].label : "No check"}`}
          className={cn("w-1.5 rounded-sm", d.word ? MARKS[DAY_WORDS[d.word].tone] : "bg-border", d.word && d.word !== "same" ? "h-4" : "h-2")} />
      ))}
    </div>
  );
}

function Difference({ line }: { line: DayCheckLine }) {
  if (line.word === "same") return <span className="text-muted-foreground">{withCommas(line.difference)}</span>;
  return <span className="font-medium text-danger">{line.difference.startsWith("-") ? "" : "+"}{withCommas(line.difference)}</span>;
}

function Keys({ title, keys, more }: { title: string; keys: string[]; more: number }) {
  if (!keys.length) return null;
  return (
    <div className="text-xs">
      <span className="text-muted-foreground">{title}: </span>
      <span className="font-mono">{keys.join(", ")}</span>
      {more > 0 && ` and ${more.toLocaleString()} more`}
    </div>
  );
}

/** Both numbers of a line of a model are SQL that a person accepted, so both are shown with it. */
function Sql({ line }: { line: DayCheckLine }) {
  if (!line.source_sql) return null;
  return (
    <div className="mt-1 max-w-xl space-y-0.5 whitespace-pre-wrap break-words text-xs text-muted-foreground">
      <div>{line.input}: <span className="font-mono">{line.source_sql}</span></div>
      <div>This table: <span className="font-mono">{line.target_sql}</span></div>
      {!!line.tolerance && <div>Up to {line.tolerance} apart is still the same.</div>}
    </div>
  );
}

const idOf = (t: DayCheckTable) => `${t.layer}.${t.name}`;

function lineName(table: DayCheckTable, ln: DayCheckLine) {
  if (ln.line === "rows") return <>Rows{ln.group && ` for ${ln.group}`}</>;
  return <>{table.kind === "object" && "Total of "}<span className="font-mono">{ln.line}</span>{ln.group && ` for ${ln.group}`}</>;
}

/** The line above this one: the SQL is shown once for all values of a line. */
const before = (table: DayCheckTable, ln: DayCheckLine) => table.lines[table.lines.indexOf(ln) - 1];

function Details({ table }: { table: DayCheckTable }) {
  const model = table.kind === "model";
  return (
    <div className="space-y-3 bg-muted/40 px-4 py-3">
      {table.lines.length > 0 && (
        <Table className="w-auto min-w-[36rem] bg-card">
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>What is compared</TableHead>
              <TableHead className="text-right">{model ? "Input" : "Source"}</TableHead>
              <TableHead className="text-right">{model ? "This table" : "Datalake"}</TableHead>
              <TableHead className="text-right">Difference</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {table.lines.map((ln) => (
              <TableRow key={`${ln.line}-${ln.group}`} className="align-top">
                <TableCell className="text-sm">{lineName(table, ln)}{ln.line !== before(table, ln)?.line && <Sql line={ln} />}</TableCell>
                <TableCell className="text-right tabular-nums">{withCommas(ln.source)}</TableCell>
                <TableCell className="text-right tabular-nums">{withCommas(ln.target)}</TableCell>
                <TableCell className="text-right tabular-nums"><Difference line={ln} /></TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
      {table.keys && (
        <>
          <Keys title="Keys only in the source" keys={table.keys.only_source} more={table.keys.more_source} />
          <Keys title="Keys only in the datalake" keys={table.keys.only_target} more={table.keys.more_target} />
        </>
      )}
      <div className="text-xs text-muted-foreground">Checked {formatTime(table.checked_at)} on the {table.engine === "spark" ? "Spark" : "local"} engine</div>
    </div>
  );
}

export function DayCheckPage({ domain }: { domain: string }) {
  const client = useQueryClient();
  const [date, setDate] = useState<string | null>(null);
  const [show, setShow] = useState("");
  const [open, setOpen] = useState<string | null>(null);
  const q = useQuery({ queryKey: ["domain", domain, "day-check", date], queryFn: () => api.dayCheck(domain, date), placeholderData: (old) => old });
  const day = date ?? q.data?.business_date ?? "";
  const run = useMutation({
    mutationFn: (tables?: string[]) => api.runDayCheck(domain, day, tables),
    onSuccess: (data) => {
      // The answer belongs to the day that was checked, not to the day the page shows when it arrives
      client.setQueryData(["domain", domain, "day-check", data.business_date], data);
      if (!date) setDate(data.business_date);
      void client.invalidateQueries({ queryKey: ["domain", domain, "register"] });
    },
  });
  const tables = q.data?.tables;
  const shown = useMemo(() => filterChecks(tables ?? [], show), [tables, show]);
  if (q.error) return <ErrorState error={q.error} />;
  if (!q.data) return <PageSkeleton />;
  const { summary } = q.data;
  const look = summary.different + summary.behind + summary.source_moved;
  const checking = (id: string) => run.isPending && (!run.variables || run.variables.includes(id));

  return (
    <div className="space-y-5">
      <PageHeader
        eyebrow="Run and check"
        title="End of day check"
        description="PRISM compares each table with what it is made from: the datalake with the source, and each model with its inputs. It only reads, so a check never changes a table."
        actions={
          <>
            {(["csv", "json"] as const).map((format) => (
              <Button key={format} variant="outline" asChild>
                <a href={api.dayCheckExportUrl(domain, format, day)} download className="hover:no-underline"><Download /> Export {format.toUpperCase()}</a>
              </Button>
            ))}
            <Button onClick={() => run.mutate(undefined)} disabled={run.isPending || !q.data.tables.length}>
              {run.isPending && !run.variables ? <Loader2 className="animate-spin" /> : <Play />} Check now
            </Button>
          </>
        }
      />
      {run.error && <ErrorState error={run.error} />}

      <div className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,13rem),1fr))] gap-3">
        <StatCard label="Same" icon={<Scale />} value={summary.same} hint="Rows and totals agree" tone={summary.same ? "good" : undefined} />
        <StatCard label="Different" icon={<TriangleAlert />} value={summary.different} hint="The numbers do not agree" tone={summary.different ? "bad" : undefined} />
        <StatCard label="Behind" icon={<Clock />} value={summary.behind} hint="Run the model, then check" tone={summary.behind ? "warn" : undefined} />
        <StatCard label="Source moved" icon={<CalendarCheck2 />} value={summary.source_moved} hint="Load again, then check" tone={summary.source_moved ? "warn" : undefined} />
        <StatCard label="Not checked" icon={<CircleSlash />} value={summary.not_checked + summary.no_check} hint={summary.no_check ? `${summary.no_check} of them had no check for this day` : "The reason is next to each table"} />
      </div>

      <div className="flex flex-wrap items-center gap-2">
        <Input type="date" aria-label="Business date" value={day} disabled={run.isPending} onChange={(e) => e.target.value && setDate(e.target.value)} className="h-8 w-40 text-xs" />
        <NativeSelect aria-label="Which tables" value={show} onChange={(e) => setShow(e.target.value)} className="h-8 w-52 text-xs">
          <option value="">All tables</option>
          <option value="look">Need a look ({look})</option>
          {Object.entries(DAY_WORDS).map(([word, w]) => <option key={word} value={word}>{w.label}</option>)}
          <option value="no_check">No check yet</option>
        </NativeSelect>
        <span className="text-xs text-muted-foreground">
          {shown.length} of {q.data.tables.length} tables{q.data.checked_at && `, last checked ${formatTime(q.data.checked_at)}`}
        </span>
      </div>

      {shown.length === 0 ? (
        <EmptyState title={q.data.tables.length ? "No tables match" : "No published tables yet"} icon={<Scale />}>
          {q.data.tables.length ? "Choose All tables to see every table." : "Publish an object or a model, and its table appears here."}
        </EmptyState>
      ) : (
        <Card className="overflow-x-auto p-0">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="w-8" />
                <TableHead>Table</TableHead>
                <TableHead>Result</TableHead>
                <TableHead className="text-right">Rows in source or input</TableHead>
                <TableHead className="text-right">Rows in this table</TableHead>
                <TableHead>What to know</TableHead>
                <TableHead>Last 14 days</TableHead>
                <TableHead />
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.map((t) => {
                const id = idOf(t);
                const rows = t.lines.find((ln) => ln.line === "rows" && !ln.group);
                const more = t.lines.length > 0 || !!t.keys;
                const isOpen = open === id && more;
                return (
                  <Fragment key={id}>
                    <TableRow className="align-top">
                      <TableCell>
                        {more && (
                          <Button variant="ghost" size="icon" className="size-6" aria-expanded={isOpen} aria-label={`Numbers of ${t.name}`} onClick={() => setOpen(isOpen ? null : id)}>
                            {isOpen ? <ChevronDown /> : <ChevronRight />}
                          </Button>
                        )}
                      </TableCell>
                      <TableCell>
                        <a href={t.kind === "model" ? href.model(domain, t.name) : href.object(domain, t.name)} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">{t.name}</a>
                        <div className="mt-0.5 text-xs text-muted-foreground">{t.kind === "model" ? <><span className="capitalize">{t.layer}</span> model</> : `From ${t.system}`}</div>
                      </TableCell>
                      <TableCell><DayWordBadge word={t.word} /></TableCell>
                      <TableCell className="text-right tabular-nums">{rows ? withCommas(rows.source) : "—"}</TableCell>
                      <TableCell className="text-right tabular-nums">{rows ? withCommas(rows.target) : "—"}</TableCell>
                      <TableCell className="min-w-64 max-w-md text-xs text-muted-foreground">{t.reason}</TableCell>
                      <TableCell><History days={t.history} /></TableCell>
                      <TableCell className="text-right">
                        <Button variant="outline" size="sm" aria-label={`Check ${t.name}`} disabled={run.isPending} onClick={() => run.mutate([id])}>
                          {checking(id) ? <Loader2 className="animate-spin" /> : null} Check
                        </Button>
                      </TableCell>
                    </TableRow>
                    {isOpen && (
                      <TableRow className="hover:bg-transparent"><TableCell colSpan={8} className="p-0"><Details table={t} /></TableCell></TableRow>
                    )}
                  </Fragment>
                );
              })}
            </TableBody>
          </Table>
        </Card>
      )}
    </div>
  );
}
