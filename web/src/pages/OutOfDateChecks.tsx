// The checks of a model that use columns that do not exist: remove them (D201), or let the agent rewrite them (D202).
// Core finds them and judges each rewrite. This page shows them, and the person picks.
import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, ArrowRight, Bot, Sparkles, Trash2 } from "lucide-react";
import { api, type CheckRewrite, type CheckRewrites, type ModelSpec, type ModelTestResult } from "@/api";
import { ConfidenceNote } from "@/components/AiReview";
import { Callout, ErrorState, Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/input";
import { href } from "@/router";
import { applyRewrites, type CheckChange, goneColumns, stillOld } from "./modelEdit";

const RESULT: Record<string, { tone: "good" | "warn" | "bad"; said: string }> = {
  passed: { tone: "good", said: "passes on the test data" },
  warned: { tone: "warn", said: "gives a warning on the test data" },
  failed: { tone: "bad", said: "fails on the test data" },
};
const id = (i: { kind: string; name: string }) => `${i.kind} ${i.name}`;

/** The question to the agent and its answer. The model page holds it, so that the answer stays when another step opens, and
 *  so that the page can lock what changes the model while the agent works. */
export function useCheckRewrites(domain: string) {
  const [picked, setPicked] = useState<Set<string>>(new Set());
  const ask = useMutation({
    mutationFn: ({ spec, params }: { spec: ModelSpec; params: Record<string, string> }) => api.rewriteChecks(domain, spec, params),
    onSuccess: (r) => setPicked(new Set(r.items.filter((i) => i.pick).map(id))),
  });
  return { ask, picked, setPicked };
}

export function OutOfDateChecks({ rewrites: { ask, picked, setPicked }, spec, checks, params, requestHref, onRemove, onChange }: {
  rewrites: ReturnType<typeof useCheckRewrites>; spec: ModelSpec; checks: ModelTestResult[]; params: Record<string, string>; requestHref: string | null;
  onRemove: (tests: ModelTestResult[]) => void; onChange: (spec: ModelSpec, change: CheckChange) => void;
}) {
  // A check that was used, removed or changed by hand since the agent read it is no longer on offer.
  const items = stillOld(spec, ask.data?.items ?? []);
  const chosen = items.filter((i) => picked.has(id(i)));
  if (!checks.length && !items.length) return null;
  const one = checks.length === 1;
  return (
    <div className="space-y-3">
      {checks.length > 0 && (
        <Callout tone="warn" icon={<AlertTriangle />} title={`${checks.length} ${one ? "check uses" : "checks use"} columns that do not exist`}>
          <p>Most likely an earlier build had these columns. Or a name has a typing mistake. A run stops until this is fixed.</p>
          <ul className="my-1.5 max-h-60 list-disc space-y-0.5 overflow-auto pl-4">
            {checks.map((t) => {
              const gone = goneColumns(t);
              return <li key={id(t)}><Mono className="text-xs">{t.name}</Mono> needs <Mono className="text-xs">{gone.slice(0, 6).join(", ")}</Mono>{gone.length > 6 && ` and ${gone.length - 6} more`}</li>;
            })}
          </ul>
          <p>Do you still need these columns? Then keep {one ? "the check" : "the checks"} and {requestHref ? <><a href={requestHref} className="underline">start a request</a>, so that the agent adds the columns to your SQL</> : "add the columns in Build"}.</p>
          <div className="mt-2 flex flex-wrap gap-2">
            <Button size="sm" onClick={() => ask.mutate({ spec, params })} disabled={ask.isPending}>
              <Sparkles /> {ask.isPending ? "The agent is working. This can take a minute…" : one ? "Ask the agent to rewrite it" : "Ask the agent to rewrite them"}
            </Button>
            <Button size="sm" variant="outline" onClick={() => onRemove(checks)} disabled={ask.isPending}><Trash2 /> {one ? "Remove this check" : `Remove these ${checks.length} checks`}</Button>
          </div>
          {ask.isPending && <p className="mt-2" role="status">You cannot change this model until the agent is done.</p>}
        </Callout>
      )}
      <ErrorState error={ask.error} />
      {ask.data && !ask.isPending && <Notes answer={ask.data} stillThere={checks} />}
      {items.length > 0 && !ask.isPending && (
        <section className="rounded-lg border" aria-label="What the agent suggests">
          <div className="flex flex-wrap items-center gap-2 border-b px-4 py-3">
            <Bot className="size-4 text-primary" />
            <div className="min-w-0 flex-1 text-sm">
              <div className="font-medium">What the agent suggests</div>
              <div className="text-xs text-muted-foreground">Compare the old and the new check, and tick the ones you agree with. PRISM ticks a check only when its names changed and nothing else.</div>
            </div>
            <Button size="sm" disabled={!chosen.length} onClick={() => { const next = applyRewrites(spec, chosen); onChange(next.spec, next.undo); }}>
              Use the ticked ones ({chosen.length})
            </Button>
          </div>
          <ul className="divide-y">
            {items.map((i) => (
              <Suggestion key={id(i)} item={i} ticked={picked.has(id(i))} onTick={() => setPicked((was) => {
                const next = new Set(was);
                if (!next.delete(id(i))) next.add(id(i));
                return next;
              })} />
            ))}
          </ul>
        </section>
      )}
    </div>
  );
}

function Notes({ answer, stillThere }: { answer: CheckRewrites; stillThere: ModelTestResult[] }) {
  const left = answer.left.filter((l) => stillThere.some((t) => id(t) === id(l)));
  return (
    <>
      {answer.notice && (
        <Callout tone="warn" icon={<Bot />} title="A note on the AI">
          {answer.notice} <a href={href.settings("llm")} className="underline">AI settings</a>
        </Callout>
      )}
      {left.length > 0 && (
        <Callout tone="warn" icon={<Bot />} title={`The agent has no good answer for ${left.length} ${left.length === 1 ? "check" : "checks"}`}>
          <ul className="list-disc pl-4">{left.map((l) => <li key={id(l)}><Mono className="text-xs">{l.name}</Mono>: {l.why}</li>)}</ul>
        </Callout>
      )}
    </>
  );
}

function Suggestion({ item, ticked, onTick }: { item: CheckRewrite; ticked: boolean; onTick: () => void }) {
  const result = item.result && RESULT[item.result.status];
  return (
    <li className="flex items-start gap-3 px-4 py-3 text-sm">
      <Checkbox className="mt-1" checked={ticked} onChange={onTick} aria-label={item.after ? `Use the new ${item.name}` : `Remove ${item.name}`} />
      <div className="min-w-0 flex-1 space-y-1.5">
        <div className="flex flex-wrap items-center gap-2">
          <Mono>{item.name}</Mono>
          <Badge tone={item.after ? "info" : "muted"}>{item.after ? "New check" : "Remove"}</Badge>
          {result && <Badge tone={result.tone} title={item.result!.message}>{result.said}</Badge>}
        </div>
        <p className="text-foreground/80">{item.how}</p>
        {item.kind === "business" ? (
          <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-3 gap-y-1 text-xs">
            <dt className="text-muted-foreground">Before</dt><dd><Mono className="break-words text-xs">{item.before.rule}</Mono></dd>
            {item.after && <><dt className="text-muted-foreground">After</dt><dd><Mono className="break-words text-xs">{item.after.rule}</Mono></dd></>}
          </dl>
        ) : item.after && <p className="text-xs text-muted-foreground">Only the column names change. Every value stays the same.</p>}
        {item.after?.description && item.after.description !== item.before.description && (
          <p className="text-xs text-muted-foreground">New description: {item.after.description}{item.before.description && <> (before: {item.before.description})</>}</p>
        )}
        {item.after && (
          <ul className="flex max-h-40 flex-wrap gap-x-4 gap-y-1 overflow-auto text-xs" aria-label={`Columns of ${item.name}`}>
            {Object.entries(item.columns).map(([old, now]) => (
              <li key={old} className="flex items-center gap-1"><Mono className="text-xs">{old}</Mono> <ArrowRight className="size-3 text-muted-foreground" /> {now.length ? <Mono className="text-xs">{now.join(", ")}</Mono> : <span className="text-danger">no column</span>}</li>
            ))}
          </ul>
        )}
        {item.result && item.result.status !== "passed" && <p className="text-xs text-muted-foreground">{item.result.message}</p>}
        {item.after ? <ConfidenceNote confidence={item.confidence} /> : <p className="text-xs text-muted-foreground">{item.confidence.reasons.join(" ")}</p>}
      </div>
    </li>
  );
}
