// AI use (D145): every call PRISM made to the AI model, from the AI action log. It shows how much each call
// cost, how much came from the cache, how long it took, and what became of the answer. No prompt or reply text is
// kept, so nothing here shows data.
import { useQuery } from "@tanstack/react-query";
import { Bot, Coins, DatabaseZap, Gauge, ShieldCheck, Timer } from "lucide-react";
import { api, type AiCall, type AiTotals } from "@/api";
import { Callout, ErrorState, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { NativeSelect } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { href } from "@/router";
import { EvalRunsCard } from "./AiEvals";

/** Plain names for the parts of PRISM that call the AI. */
export const FEATURE_LABEL: Record<string, string> = {
  intent: "Request intent",
  spec: "Request spec",
  plan: "Request plan",
  model_draft: "Model draft",
  examples: "Worked examples",
  suggest_check: "Check help",
  review: "Review",
  object_draft: "Object draft",
  assistant: "Ask PRISM",
  glossary: "Glossary draft",
  rewrite_checks: "Old checks",
  connection_test: "Test connection",
  other: "Other",
};

/** The request stage a call belongs to, by the file it writes. */
const STAGE_LABEL: Record<string, string> = {
  intent: "Intent", spec: "Spec", plan: "Plan", build: "Build", "test-record": "Verify", review: "Review",
};

export function featureLabel(feature: string | undefined | null): string {
  return FEATURE_LABEL[feature || "other"] ?? feature ?? "Other";
}

/** 1234 -> "1,234"; 1234567 -> "1.2M". */
export function tokens(n: number): string {
  if (n >= 1_000_000) return `${(n / 1_000_000).toFixed(1)}M`;
  return n.toLocaleString("en-IN");
}

/** What the Bedrock limit tile says (D163). On the invoke endpoint each output token counts several times; on the
 * mantle endpoint input and output have their own limits. */
export function limitLine(t: AiTotals): { value: string; hint: string } {
  const hold = t.reserved_max ? ` The largest hold when a call started was ${tokens(t.reserved_max)} tokens.` : "";
  if (t.quota_tokens !== null && t.quota_tokens !== undefined) {
    const unknown = t.quota_unknown ?? 0;
    return {
      value: tokens(t.quota_tokens),
      hint:
        `Counted against your Bedrock tokens-per-minute limit. Each token the AI writes counts several times (10 times for current Claude models).${hold}` +
        (unknown > 0 ? ` ${unknown === 1 ? "1 call is" : `${unknown} calls are`} left out, because the rate for its model is not known. Set it under llm.burndown.` : ""),
    };
  }
  return { value: "Separate limits", hint: `This Bedrock endpoint has one limit for input and one for output, so nothing counts more than once.${hold}` };
}

/** Estimated cost in US dollars; "no price" when the model's price is not known. */
export function cost(usd: number | null | undefined, complete = true): string {
  if (usd === null || usd === undefined) return "no price";
  const text = usd < 0.01 ? `$${usd.toFixed(4)}` : `$${usd.toFixed(2)}`;
  return complete ? text : `${text}+`;
}

export function seconds(ms: number): string {
  return ms < 1000 ? `${ms} ms` : `${(ms / 1000).toFixed(1)} s`;
}

/** One line for a request page: "6 AI calls, 41,200 tokens, 63% from cache, about $0.21". */
export function usageLine(t: AiTotals): string {
  const parts = [`${t.calls} AI call${t.calls === 1 ? "" : "s"}`, `${tokens(t.input_tokens + t.cache_read_tokens + t.cache_write_tokens + t.output_tokens)} tokens`];
  if (t.cache_read_tokens) parts.push(`${Math.round(t.cache_share * 100)}% from cache`);
  if (t.cost_usd !== null) parts.push(`about ${cost(t.cost_usd, t.cost_complete)}`);
  return parts.join(", ");
}

function ResultBadge({ call }: { call: AiCall }) {
  if (call.status !== "ok") {
    return (
      <Badge tone="bad" title={call.error ?? undefined}>
        Call failed
      </Badge>
    );
  }
  if (!call.result) return <span className="text-muted-foreground">-</span>;
  const tone = call.result === "used" ? "good" : call.result === "retried" ? "warn" : "bad";
  const label = call.result === "used" ? "Used" : call.result === "retried" ? "Asked again" : "Not used";
  return (
    <Badge tone={tone} title={call.reason ?? undefined}>
      {label}
    </Badge>
  );
}

function OutcomeBadge({ call }: { call: AiCall }) {
  if (!call.outcome) return <span className="text-muted-foreground">-</span>;
  return (
    <Badge tone={call.outcome === "accepted" ? "good" : "warn"} title={call.outcome_by ? `By ${call.outcome_by}` : undefined}>
      {call.outcome === "accepted" ? "Accepted" : "Sent back"}
    </Badge>
  );
}

/** What the sensitive-data guard did on one call (D154): column names only, never values. */
export function GuardBadge({ call }: { call: AiCall }) {
  const masked = call.masked_columns ?? [];
  const hidden = call.hidden_columns ?? [];
  const replaced = call.replaced_values ?? 0;
  if (!masked.length && !hidden.length && !replaced) return <span className="text-muted-foreground">-</span>;
  const lines = [
    masked.length ? `Format only: ${masked.join(", ")}` : "",
    hidden.length ? `Left out: ${hidden.join(", ")}` : "",
    replaced ? `${replaced} email, card or IBAN values removed from the text` : "",
  ].filter(Boolean);
  return (
    <Badge tone="info" title={lines.join("\n")}>
      <ShieldCheck /> Masked
    </Badge>
  );
}

export function AiUsePage({ feature, request }: { feature: string | null; request: string | null }) {
  const q = useQuery({
    queryKey: ["ai-use", feature, request],
    queryFn: () => api.aiUse({ feature, request, limit: 300 }),
    refetchInterval: 10_000,
  });
  if (q.isLoading) return <PageSkeleton />;
  if (q.error) return <ErrorState error={q.error} />;
  const data = q.data!;
  const t = data.totals;
  const go = (next: { feature?: string | null; request?: string | null }) =>
    (window.location.hash = href.aiUse({ feature: next.feature === undefined ? feature : next.feature, request: next.request === undefined ? request : next.request }));

  return (
    <div className="flex flex-col gap-4">
      <PageHeader
        eyebrow="Operations"
        title="AI use"
        description="Every call PRISM made to the AI model. Tokens are small pieces of text the AI reads and writes. See the tokens each call used and how many came from the cache. You also see the cost estimate, the time taken and what became of the answer. No question or answer text is kept here."
        actions={
          <NativeSelect aria-label="Part of PRISM" value={feature ?? ""} onChange={(e) => go({ feature: e.target.value || null })}>
            <option value="">All parts of PRISM</option>
            {Object.entries(FEATURE_LABEL)
              .filter(([k]) => k !== "other")
              .map(([k, label]) => (
                <option key={k} value={k}>
                  {label}
                </option>
              ))}
          </NativeSelect>
        }
      />
      {request && (
        <Callout tone="info" title={`Only request ${request}`}>
          <button type="button" className="text-primary hover:underline" onClick={() => go({ request: null })}>
            Show all requests
          </button>
        </Callout>
      )}
      <div data-tour="ai-use" className="grid grid-cols-[repeat(auto-fit,minmax(min(100%,13rem),1fr))] gap-3">
        <StatCard label="AI calls" icon={<Bot />} value={t.calls} hint={t.failed ? `${t.failed} failed` : "None failed"} tone={t.failed ? "warn" : undefined} />
        <StatCard
          label="Tokens sent and received"
          icon={<DatabaseZap />}
          value={tokens(t.input_tokens + t.cache_read_tokens + t.cache_write_tokens + t.output_tokens)}
          hint={`${tokens(t.output_tokens)} written by the AI`}
        />
        <StatCard
          label="From the cache"
          icon={<DatabaseZap />}
          value={`${Math.round(t.cache_share * 100)}%`}
          hint="Prompt tokens read again at a lower price"
          tone={t.cache_share >= 0.3 ? "good" : undefined}
        />
        <StatCard label="Cost estimate" icon={<Coins />} value={cost(t.cost_usd, t.cost_complete)} hint="At list prices, in US dollars" />
        <StatCard label="Time taken" icon={<Timer />} value={seconds(t.latency_ms)} hint={`${t.used} used, ${t.retried} asked again, ${t.dropped} not used`} />
        {(t.bedrock_calls ?? 0) > 0 && <StatCard label="Bedrock limit used" icon={<Gauge />} {...limitLine(t)} />}
      </div>
      {(t.cut_short ?? 0) > 0 && (
        <Callout tone="warn" title={`${t.cut_short} ${t.cut_short === 1 ? "answer was" : "answers were"} cut short`}>
          The answer was longer than that part of PRISM allows, so PRISM did not use it. Raise the part&apos;s number under llm.output_limits in config.yaml, then try again.
        </Callout>
      )}
      {t.calls === 0 ? (
        <Callout tone="info" title="No AI calls yet">
          Calls appear here once an agent drafts something, for example a request or a model.
        </Callout>
      ) : (
        <>
          <Card>
            <CardHeader>
              <CardTitle>By part of PRISM</CardTitle>
              <CardDescription>Which parts use the AI most. Click a row to see only its calls.</CardDescription>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>Part</TableHead>
                    <TableHead className="text-right">Calls</TableHead>
                    <TableHead className="text-right">Tokens</TableHead>
                    <TableHead className="text-right">From cache</TableHead>
                    <TableHead className="text-right">Cost</TableHead>
                    <TableHead className="text-right">Asked again</TableHead>
                    <TableHead className="text-right">Accepted</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.features.map((f) => (
                    <TableRow key={f.feature} className="cursor-pointer" onClick={() => go({ feature: f.feature })}>
                      <TableCell>{featureLabel(f.feature)}</TableCell>
                      <TableCell className="text-right tabular-nums">{f.calls}</TableCell>
                      <TableCell className="text-right tabular-nums">{tokens(f.input_tokens + f.cache_read_tokens + f.cache_write_tokens + f.output_tokens)}</TableCell>
                      <TableCell className="text-right tabular-nums">{Math.round(f.cache_share * 100)}%</TableCell>
                      <TableCell className="text-right tabular-nums">{cost(f.cost_usd, f.cost_complete)}</TableCell>
                      <TableCell className="text-right tabular-nums">{f.retried}</TableCell>
                      <TableCell className="text-right tabular-nums">{f.accepted}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
          <Card>
            <CardHeader>
              <CardTitle>Latest calls</CardTitle>
              <CardDescription>Newest first. Point at a badge to see the reason.</CardDescription>
            </CardHeader>
            <CardContent className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>When</TableHead>
                    <TableHead>Part</TableHead>
                    <TableHead>Request</TableHead>
                    <TableHead>Model</TableHead>
                    <TableHead className="text-right">Tokens in</TableHead>
                    <TableHead className="text-right">From cache</TableHead>
                    <TableHead className="text-right">Tokens out</TableHead>
                    <TableHead className="text-right" title="Most tokens the AI may write in this call">Limit</TableHead>
                    {(t.bedrock_calls ?? 0) > 0 && <TableHead className="text-right" title="Tokens counted against your Bedrock limit">Bedrock limit used</TableHead>}
                    <TableHead className="text-right">Cost</TableHead>
                    <TableHead className="text-right">Time</TableHead>
                    <TableHead title="What PRISM masked before the AI saw it">Sensitive data</TableHead>
                    <TableHead>Answer</TableHead>
                    <TableHead>Person</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.calls.map((c) => (
                    <TableRow key={c.id} data-status={c.status}>
                      <TableCell className="whitespace-nowrap" title={c.time}>
                        {formatTime(c.time)}
                      </TableCell>
                      <TableCell>{featureLabel(c.feature)}</TableCell>
                      <TableCell className="whitespace-nowrap">
                        {c.request ? (
                          <button type="button" className="text-primary hover:underline" onClick={() => go({ request: c.request ?? null })}>
                            {c.request.split("/").pop()}
                            {c.stage ? ` (${STAGE_LABEL[c.stage] ?? c.stage})` : ""}
                          </button>
                        ) : (
                          <span className="text-muted-foreground">-</span>
                        )}
                      </TableCell>
                      <TableCell className="whitespace-nowrap font-mono text-xs">{c.model}</TableCell>
                      <TableCell className="text-right tabular-nums">{tokens(c.input_tokens + c.cache_write_tokens)}</TableCell>
                      <TableCell className="text-right tabular-nums">{tokens(c.cache_read_tokens)}</TableCell>
                      <TableCell className="text-right tabular-nums">
                        {tokens(c.output_tokens)}
                        {c.stop_reason === "max_tokens" && <Badge tone="warn" className="ml-1">cut short</Badge>}
                      </TableCell>
                      <TableCell className="text-right tabular-nums">{c.max_tokens ? tokens(c.max_tokens) : "-"}</TableCell>
                      {(t.bedrock_calls ?? 0) > 0 && (
                        <TableCell
                          className="text-right tabular-nums"
                          title={c.burndown ? `Each output token counted ${c.burndown} times` : c.endpoint === "mantle" ? "Separate input and output limits" : undefined}
                        >
                          {c.quota_tokens !== null && c.quota_tokens !== undefined ? tokens(c.quota_tokens) : "-"}
                        </TableCell>
                      )}
                      <TableCell className="text-right tabular-nums">{c.status === "ok" ? cost(c.cost_usd) : "-"}</TableCell>
                      <TableCell className="whitespace-nowrap text-right tabular-nums">{seconds(c.latency_ms)}</TableCell>
                      <TableCell>
                        <GuardBadge call={c} />
                      </TableCell>
                      <TableCell>
                        <ResultBadge call={c} />
                      </TableCell>
                      <TableCell>
                        <OutcomeBadge call={c} />
                      </TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </CardContent>
          </Card>
          {data.file && <p className="text-xs text-muted-foreground">Kept in {data.file.replace(/\\/g, "/").split("/").slice(-2).join("/")} on this computer.</p>}
        </>
      )}
      {!request && <EvalRunsCard />}
    </div>
  );
}
