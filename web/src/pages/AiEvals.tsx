// AI evals (D166): runs of the golden set, scored, so a change of model or prompt that makes the AI worse shows up.
// Runs start from the command line (make eval, make eval-live); this card only reads what they recorded.
import * as React from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type EvalCase, type EvalRun } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { cost } from "./AiUsePage";

/** 0.875 -> "88%". */
export function percent(score: number): string {
  return `${Math.round(score * 100)}%`;
}

/** "+5", "-12" or "" for the change against the earlier run, in points. */
export function changeText(change: number | null | undefined): string {
  if (change === null || change === undefined || Math.round(change * 100) === 0) return "";
  const points = Math.round(change * 100);
  return points > 0 ? `+${points}` : `${points}`;
}

function ResultBadge({ run }: { run: EvalRun }) {
  if (run.result === "FAIL") {
    return <Badge tone="bad" title={`Below the floor: ${run.below_floor.join(", ")}`}>Below floor</Badge>;
  }
  if (run.result === "WORSE") {
    return <Badge tone="warn" title={`Worse than the earlier run: ${run.worse.join(", ")}`}>Worse</Badge>;
  }
  return <Badge tone="good">Pass</Badge>;
}

function CaseRows({ run, features }: { run: EvalRun; features: Record<string, string> }) {
  return (
    <TableRow>
      <TableCell colSpan={7} className="bg-muted/40">
        <ul className="flex flex-col gap-2 py-1 text-sm">
          {run.cases.map((c: EvalCase) => (
            <li key={c.id} data-case={c.id}>
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-medium">{c.title}</span>
                <span className="text-muted-foreground">({features[c.feature] ?? c.feature})</span>
                <Badge tone={c.status !== "pass" ? "bad" : c.worse ? "warn" : "good"}>
                  {percent(c.score)}
                  {changeText(c.change) && ` (${changeText(c.change)})`}
                </Badge>
                <span className="text-xs text-muted-foreground">lowest allowed {percent(c.min_score)}</span>
              </div>
              {c.checks.some((k) => k.score < 1) && (
                <ul className="ml-4 list-disc text-xs text-muted-foreground">
                  {c.checks
                    .filter((k) => k.score < 1)
                    .map((k) => (
                      <li key={k.name}>
                        {k.name}: {percent(k.score)}. {k.detail}
                      </li>
                    ))}
                </ul>
              )}
            </li>
          ))}
        </ul>
      </TableCell>
    </TableRow>
  );
}

export function EvalRunsCard() {
  const q = useQuery({ queryKey: ["ai-evals"], queryFn: api.aiEvals, refetchInterval: 30_000 });
  const [open, setOpen] = React.useState<string | null>(null);
  const runs = Array.isArray(q.data?.runs) ? q.data!.runs : [];
  const features = q.data?.features ?? {};
  return (
    <Card>
      <CardHeader>
        <CardTitle>AI test runs</CardTitle>
        <CardDescription>
          PRISM asks the AI a fixed set of questions with known good answers, and scores each answer. A drop after a
          change of model or prompt shows here. Run <code>make eval-live</code> to test the real AI, or{" "}
          <code>make eval</code> to test with a stand-in AI at no cost. Click a run to see each question.
        </CardDescription>
      </CardHeader>
      <CardContent className="overflow-x-auto">
        {q.error ? (
          <p className="text-sm text-muted-foreground">Could not read the test runs.</p>
        ) : runs.length === 0 ? (
          <p className="text-sm text-muted-foreground">No test runs yet. Run make eval-live (or python -m prism eval --live) on this computer.</p>
        ) : (
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>When</TableHead>
                <TableHead>AI</TableHead>
                <TableHead className="text-right">Score</TableHead>
                <TableHead className="text-right">Questions</TableHead>
                <TableHead>Prompts changed</TableHead>
                <TableHead className="text-right">Cost</TableHead>
                <TableHead>Result</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {runs.map((r) => (
                <React.Fragment key={r.id}>
                  <TableRow className="cursor-pointer" data-run={r.id} onClick={() => setOpen(open === r.id ? null : r.id)}>
                    <TableCell className="whitespace-nowrap" title={r.time}>
                      {formatTime(r.time)}
                    </TableCell>
                    <TableCell className="whitespace-nowrap">
                      {r.mode === "stub" ? (
                        <span className="text-muted-foreground">Stand-in AI</span>
                      ) : (
                        <span className="font-mono text-xs">{r.model}</span>
                      )}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{percent(r.score)}</TableCell>
                    <TableCell className="text-right tabular-nums">
                      {r.cases.filter((c) => c.status === "pass").length} of {r.cases.length} passed
                    </TableCell>
                    <TableCell>
                      {r.prompts_changed.length ? r.prompts_changed.map((f) => features[f] ?? f).join(", ") : "-"}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {r.mode === "stub" ? "-" : cost(r.usage?.cost_usd ?? null)}
                    </TableCell>
                    <TableCell>
                      <ResultBadge run={r} />
                    </TableCell>
                  </TableRow>
                  {open === r.id && <CaseRows run={r} features={features} />}
                </React.Fragment>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}
