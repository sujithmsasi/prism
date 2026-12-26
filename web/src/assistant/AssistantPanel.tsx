// The PRISM assistant panel (D100): opens from any page (header button or Ctrl+I), knows which page it was asked on,
// and answers with read-only lookups. Spec changes come back as proposals with a diff; nothing is saved until the
// person presses "Save as draft", and the draft then goes through the usual review, approve and publish steps.
import { useEffect, useMemo, useRef, useState, type KeyboardEvent as ReactKeyboardEvent } from "react";
import { GuardNote } from "@/components/GuardNote";
import {
  ArrowUp,
  Check,
  ChevronRight,
  CircleAlert,
  Copy,
  ExternalLink,
  FilePenLine,
  Loader2,
  MapPin,
  ShieldCheck,
  Sparkles,
  SquarePen,
  X,
} from "lucide-react";
import {
  assistantApi,
  type AssistantCheck,
  type AssistantContext,
  type AssistantMessage,
  type AssistantProposal,
  type AssistantReply,
} from "@/api";
import { ConfidenceBadge, ReviewChecklist, useTicks } from "@/components/AiReview";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { queryClient, useLlmStatus } from "@/queries";
import { href } from "@/router";
import { contextLabel, withEditorSql } from "./context";
import { Markdown } from "./markdown";

export interface ChatEntry {
  role: "user" | "assistant";
  content: string;
  reply?: AssistantReply;
  error?: boolean;
}

const STORE_KEY = "prism.assistant.chat.v1";

function loadChat(): ChatEntry[] {
  try {
    const raw = sessionStorage.getItem(STORE_KEY);
    return raw ? (JSON.parse(raw) as ChatEntry[]) : [];
  } catch {
    return [];
  }
}

/** The transcript sent to the API: text only, without failed turns. */
export function transcript(entries: ChatEntry[]): AssistantMessage[] {
  return entries.filter((e) => !e.error && e.content.trim()).map((e) => ({ role: e.role, content: e.content }));
}

function ChangeBadge({ kind }: { kind: AssistantProposal["change"]["kind"] }) {
  const cls =
    kind === "breaking"
      ? "bg-danger-soft text-danger border-danger/30"
      : "bg-success-soft text-success border-success/30";
  return <span className={cn("rounded border px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide", cls)}>{kind}</span>;
}

export function DiffView({ diff }: { diff: string }) {
  const lines = diff.split("\n").filter((l, i) => !(i < 2 && (l.startsWith("---") || l.startsWith("+++"))));
  return (
    <pre className="max-h-64 overflow-auto rounded-md border bg-muted/40 py-1.5 font-mono text-[11.5px] leading-[1.45]">
      {lines.map((l, i) => (
        <div
          key={i}
          className={cn(
            "px-2.5 whitespace-pre",
            l.startsWith("+") && "bg-success-soft text-success",
            l.startsWith("-") && "bg-danger-soft text-danger",
            l.startsWith("@@") && "text-muted-foreground",
          )}
        >
          {l || " "}
        </div>
      ))}
    </pre>
  );
}

export function ProposalCard({ proposal }: { proposal: AssistantProposal }) {
  const [state, setState] = useState<"idle" | "saving" | "saved">("idle");
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const ticks = useTicks(proposal.review);
  const save = async () => {
    setState("saving");
    setError(null);
    try {
      await assistantApi.saveProposal(proposal, ticks.checkedIds);
      setState("saved");
      void queryClient.invalidateQueries({ queryKey: ["object", proposal.domain, proposal.object] });
      window.location.hash = href.edit(proposal.domain, proposal.object);
    } catch (e) {
      setState("idle");
      setError((e as Error).message);
    }
  };
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(proposal.yaml);
      setCopied(true);
      setTimeout(() => setCopied(false), 1500);
    } catch {
      /* clipboard blocked: nothing to do */
    }
  };
  return (
    <div className="rounded-lg border bg-card shadow-xs" data-testid="proposal">
      <div className="flex items-start gap-2 border-b px-3 py-2.5">
        <FilePenLine className="mt-0.5 size-4 shrink-0 text-primary" />
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[13px] font-medium">{proposal.title}</span>
            <ChangeBadge kind={proposal.change.kind} />
            {proposal.confidence && <ConfidenceBadge confidence={proposal.confidence} />}
          </div>
          <div className="mt-0.5 font-mono text-[11px] text-muted-foreground">
            {proposal.domain}.{proposal.object} · proposed, not saved
          </div>
        </div>
      </div>
      <div className="space-y-2 px-3 py-2.5">
        {proposal.reason && <p className="text-[13px] text-muted-foreground">{proposal.reason}</p>}
        {(proposal.change.breaking ?? []).length > 0 && (
          <ul className="list-disc pl-5 text-xs text-danger">
            {(proposal.change.breaking ?? []).map((b) => (
              <li key={b}>{b}</li>
            ))}
          </ul>
        )}
        <DiffView diff={proposal.diff} />
        {proposal.confidence && (
          <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground" aria-label="Why this confidence level">
            {proposal.confidence.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
        )}
        {proposal.confidence?.needs_review && (
          <p className="text-xs font-medium text-danger">Look at this change closely before you save it.</p>
        )}
        {state !== "saved" && <ReviewChecklist ticks={ticks} action="save it" />}
        {error && (
          <div className="flex items-start gap-1.5 rounded-md bg-danger-soft px-2 py-1.5 text-xs text-danger">
            <CircleAlert className="mt-0.5 size-3.5 shrink-0" />
            <span>
              {error}{" "}
              <a href={href.edit(proposal.domain, proposal.object)} className="underline">
                Open the editor
              </a>
            </span>
          </div>
        )}
        <div className="flex flex-wrap items-center gap-2 pt-0.5">
          <Button
            size="sm"
            onClick={save}
            disabled={state !== "idle" || !ticks.allTicked}
            title={ticks.allTicked ? undefined : "Tick each item under Check these things first"}
          >
            {state === "saving" ? <Loader2 className="animate-spin" /> : state === "saved" ? <Check /> : <FilePenLine />}
            {state === "saved" ? "Saved as draft" : "Save as draft and review"}
          </Button>
          <Button size="sm" variant="outline" onClick={copy}>
            {copied ? <Check /> : <Copy />} {copied ? "Copied" : "Copy YAML"}
          </Button>
        </div>
        <p className="text-[11px] text-muted-foreground">
          Saving opens it in the spec editor as a draft. It still needs your approval and publish.
        </p>
      </div>
    </div>
  );
}

const EXPECT_LABEL: Record<AssistantCheck["expect"], string> = {
  no_rows: "expects no rows",
  some_rows: "expects at least one row",
  row_count: "expects an exact count",
};

/** A requirement the assistant checked with a read-only query (D102): the verdict, the numbers and the SQL. */
export function CheckCard({ check }: { check: AssistantCheck }) {
  const passed = check.status === "passed";
  return (
    <div className="rounded-lg border bg-card shadow-xs" data-testid="check">
      <div className="flex items-start gap-2 border-b px-3 py-2.5">
        {passed ? (
          <ShieldCheck className="mt-0.5 size-4 shrink-0 text-success" />
        ) : (
          <CircleAlert className="mt-0.5 size-4 shrink-0 text-danger" />
        )}
        <div className="min-w-0 flex-1">
          <div className="flex flex-wrap items-center gap-1.5">
            <span className="text-[13px] font-medium">{check.requirement ?? "Requirement check"}</span>
            <span
              className={cn(
                "rounded-full px-1.5 py-px text-[11px] font-semibold",
                passed ? "bg-success-soft text-success" : "bg-danger-soft text-danger",
              )}
            >
              {passed ? "Passed" : "Failed"}
            </span>
          </div>
          <div className="mt-0.5 text-[11px] text-muted-foreground">
            {check.detail} · {EXPECT_LABEL[check.expect]}
            {check.expect === "row_count" && check.count != null ? ` (${check.count})` : ""} · local test data
          </div>
        </div>
      </div>
      <div className="space-y-2 px-3 py-2.5">
        <pre className="max-h-40 overflow-auto rounded-md bg-muted px-2 py-1.5 font-mono text-[11px] whitespace-pre-wrap">{check.sql}</pre>
        {check.href && (
          <a
            href={check.href}
            className="inline-flex items-center gap-1 rounded-md border bg-card px-2 py-1 text-xs font-medium shadow-xs hover:bg-accent hover:no-underline"
          >
            Open in query <ExternalLink className="size-3" />
          </a>
        )}
      </div>
    </div>
  );
}

function Steps({ reply }: { reply: AssistantReply }) {
  if (!reply.steps.length) return null;
  return (
    <details className="group text-xs text-muted-foreground">
      <summary className="flex cursor-pointer list-none items-center gap-1 select-none hover:text-foreground">
        <ChevronRight className="size-3.5 transition-transform group-open:rotate-90" />
        Looked at {reply.steps.length} {reply.steps.length === 1 ? "thing" : "things"}
      </summary>
      <ul className="mt-1.5 space-y-1 border-l pl-3">
        {reply.steps.map((s, i) => (
          <li key={i} className="flex min-w-0 items-center gap-1.5">
            {s.ok ? <Check className="size-3 shrink-0 text-success" /> : <X className="size-3 shrink-0 text-danger" />}
            <span className="shrink-0 whitespace-nowrap">{s.label}</span>
            {s.target && (
              <span className="min-w-0 truncate font-mono text-[11px]" title={s.target}>
                {s.target.split("/").pop()}
              </span>
            )}
          </li>
        ))}
      </ul>
    </details>
  );
}

function AssistantTurn({ entry }: { entry: ChatEntry }) {
  const reply = entry.reply;
  return (
    <div className="flex gap-2.5" data-testid="assistant-turn">
      <div className="mt-0.5 flex size-6 shrink-0 items-center justify-center rounded-md bg-gradient-to-br from-primary to-primary/70 text-primary-foreground">
        <Sparkles className="size-3.5" />
      </div>
      <div className="min-w-0 flex-1 space-y-2.5">
        {entry.error ? (
          <div className="flex items-start gap-1.5 rounded-md bg-danger-soft px-2.5 py-2 text-sm text-danger">
            <CircleAlert className="mt-0.5 size-4 shrink-0" /> {entry.content}
          </div>
        ) : (
          <>
            {reply?.mode === "offline" && (
              <span className="inline-flex items-center gap-1 rounded-full border border-warning/40 bg-warning-soft px-2 py-0.5 text-[11px] font-medium text-warning">
                AI offline · answering from the docs
              </span>
            )}
            {entry.content && <Markdown text={entry.content} />}
            {reply?.notice && reply.mode === "ai" && (
              <div className="rounded-md bg-warning-soft px-2.5 py-1.5 text-xs text-warning">{reply.notice}</div>
            )}
            <GuardNote report={reply?.guard} />
            {reply?.checks?.map((c) => <CheckCard key={c.id} check={c} />)}
            {reply?.proposals.map((p) => <ProposalCard key={p.id} proposal={p} />)}
            {reply && reply.links.length > 0 && (
              <div className="flex flex-wrap gap-1.5">
                {reply.links.map((l) => (
                  <a
                    key={l.href}
                    href={l.href}
                    className="inline-flex items-center gap-1 rounded-md border bg-card px-2 py-1 text-xs font-medium shadow-xs hover:bg-accent hover:no-underline"
                  >
                    {l.label} <ExternalLink className="size-3" />
                  </a>
                ))}
              </div>
            )}
            {reply && <Steps reply={reply} />}
          </>
        )}
      </div>
    </div>
  );
}

function Thinking() {
  const [secs, setSecs] = useState(0);
  useEffect(() => {
    const t = setInterval(() => setSecs((s) => s + 1), 1000);
    return () => clearInterval(t);
  }, []);
  return (
    <div className="flex items-center gap-2.5 text-sm text-muted-foreground" role="status">
      <div className="flex size-6 items-center justify-center rounded-md bg-primary/10 text-primary">
        <Loader2 className="size-3.5 animate-spin" />
      </div>
      Looking into it{secs >= 3 ? ` · ${secs}s` : "…"}
    </div>
  );
}

export function AssistantPanel({
  open,
  onClose,
  context,
}: {
  open: boolean;
  onClose: () => void;
  context: AssistantContext;
}) {
  const [entries, setEntries] = useState<ChatEntry[]>(loadChat);
  const [draft, setDraft] = useState("");
  const [busy, setBusy] = useState(false);
  const [useContext, setUseContext] = useState(true);
  const [prompts, setPrompts] = useState<string[]>([]);
  const status = useLlmStatus();
  const scroller = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLTextAreaElement>(null);
  const label = useMemo(() => contextLabel(context), [context]);

  useEffect(() => {
    try {
      sessionStorage.setItem(STORE_KEY, JSON.stringify(entries.slice(-40)));
    } catch {
      /* storage full or blocked */
    }
  }, [entries]);

  useEffect(() => {
    if (!open) return;
    let live = true;
    assistantApi
      .suggestions(context.page)
      .then((r) => live && setPrompts(r.prompts))
      .catch(() => live && setPrompts([]));
    return () => {
      live = false;
    };
  }, [open, context.page]);

  useEffect(() => setUseContext(true), [label]);

  useEffect(() => {
    if (open) setTimeout(() => input.current?.focus(), 50);
  }, [open]);

  useEffect(() => {
    scroller.current?.scrollTo({ top: scroller.current.scrollHeight, behavior: "smooth" });
  }, [entries, busy]);

  const send = async (text: string) => {
    const question = text.trim();
    if (!question || busy) return;
    const next: ChatEntry[] = [...entries, { role: "user", content: question }];
    setEntries(next);
    setDraft("");
    setBusy(true);
    try {
      const reply = await assistantApi.chat(transcript(next), useContext ? withEditorSql(context) : { page: "home" });
      setEntries((e) => [...e, { role: "assistant", content: reply.reply, reply }]);
    } catch (err) {
      setEntries((e) => [...e, { role: "assistant", content: `The assistant could not answer: ${(err as Error).message}`, error: true }]);
    } finally {
      setBusy(false);
    }
  };

  const onKey = (e: ReactKeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
      e.preventDefault();
      void send(draft);
    }
    if (e.key === "Escape") onClose();
  };

  const s = status.data;
  const connected = s?.state === "connected" || s?.state === "untested";
  const modelLine = s ? `${s.provider === "bedrock" ? "Bedrock" : "Anthropic"} · ${s.model}` : "Checking connection…";

  return (
    <aside
      aria-label="PRISM assistant"
      aria-hidden={!open}
      className={cn(
        "fixed inset-y-0 right-0 z-40 flex w-full flex-col border-l bg-background transition-transform duration-200 sm:w-[420px]",
        open ? "translate-x-0 shadow-2xl" : "pointer-events-none translate-x-full",
      )}
    >
      <header className="flex h-14 shrink-0 items-center gap-2.5 border-b px-3.5">
        <div className="flex size-8 items-center justify-center rounded-lg bg-gradient-to-br from-primary to-primary/70 text-primary-foreground shadow-sm">
          <Sparkles className="size-4" />
        </div>
        <div className="min-w-0 flex-1 leading-tight">
          <div className="text-sm font-semibold">PRISM Assistant</div>
          <a href={href.settings("llm")} className="flex items-center gap-1.5 truncate text-[11px] text-muted-foreground hover:text-foreground hover:no-underline">
            <span className={cn("size-1.5 rounded-full", connected ? "bg-success" : s ? "bg-warning" : "bg-muted-foreground/40")} />
            {modelLine}
          </a>
        </div>
        <Button variant="ghost" size="icon" onClick={() => setEntries([])} disabled={busy || !entries.length} aria-label="New chat" title="New chat">
          <SquarePen />
        </Button>
        <Button variant="ghost" size="icon" onClick={onClose} aria-label="Close assistant" title="Close (Esc)">
          <X />
        </Button>
      </header>

      <div ref={scroller} className="flex-1 space-y-5 overflow-y-auto px-4 py-4">
        {entries.length === 0 && (
          <div className="space-y-4 pt-2">
            <div>
              <h2 className="text-base font-semibold">How can I help?</h2>
              <p className="mt-1 text-sm text-muted-foreground">
                Ask about specs, runs, failed checks, schema changes, models or how PRISM works. I can read this workspace and the
                docs, and suggest changes for you to review.
              </p>
            </div>
            <div className="space-y-1.5">
              <div className="text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">Suggested</div>
              {prompts.map((p) => (
                <button
                  key={p}
                  type="button"
                  onClick={() => void send(p)}
                  className="flex w-full items-center gap-2 rounded-lg border bg-card px-3 py-2 text-left text-sm shadow-xs hover:border-primary/40 hover:bg-accent"
                >
                  <Sparkles className="size-3.5 shrink-0 text-primary" />
                  {p}
                </button>
              ))}
            </div>
            <div className="flex items-start gap-2 rounded-lg border border-dashed px-3 py-2.5 text-xs text-muted-foreground">
              <ShieldCheck className="mt-0.5 size-4 shrink-0 text-success" />
              <span>
                Read-only. The assistant never runs, saves or publishes anything. Proposed changes show a diff, and you decide
                whether to save them as a draft.
              </span>
            </div>
          </div>
        )}
        {entries.map((e, i) =>
          e.role === "user" ? (
            <div key={i} className="flex justify-end">
              <div className="max-w-[85%] whitespace-pre-wrap rounded-2xl rounded-br-sm bg-primary px-3.5 py-2 text-sm text-primary-foreground">
                {e.content}
              </div>
            </div>
          ) : (
            <AssistantTurn key={i} entry={e} />
          ),
        )}
        {busy && <Thinking />}
      </div>

      <div className="shrink-0 border-t bg-card/60 p-3">
        <div className="mb-2 flex items-center gap-1.5 text-[11px] text-muted-foreground">
          {useContext ? (
            <span className="inline-flex max-w-full items-center gap-1 rounded-full border bg-background px-2 py-0.5">
              <MapPin className="size-3 shrink-0 text-primary" />
              <span className="truncate font-mono" title="The assistant knows which page you are on">{label}</span>
              <button type="button" onClick={() => setUseContext(false)} aria-label="Leave out page context" className="ml-0.5 hover:text-foreground">
                <X className="size-3" />
              </button>
            </span>
          ) : (
            <button type="button" onClick={() => setUseContext(true)} className="inline-flex items-center gap-1 rounded-full border border-dashed px-2 py-0.5 hover:text-foreground">
              <MapPin className="size-3" /> Use this page as context
            </button>
          )}
        </div>
        <div className="flex items-end gap-2 rounded-xl border bg-background px-2.5 py-2 shadow-xs focus-within:ring-2 focus-within:ring-ring/40">
          <textarea
            ref={input}
            value={draft}
            rows={1}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={onKey}
            placeholder="Ask about this page or how to do something"
            aria-label="Message the assistant"
            className="max-h-36 min-h-[24px] flex-1 resize-none bg-transparent text-sm outline-none placeholder:text-muted-foreground"
            style={{ height: `${Math.min(144, Math.max(24, draft.split("\n").length * 20))}px` }}
          />
          <Button size="icon" onClick={() => void send(draft)} disabled={busy || !draft.trim()} aria-label="Send" className="size-7 rounded-lg">
            {busy ? <Loader2 className="animate-spin" /> : <ArrowUp />}
          </Button>
        </div>
        <div className="mt-1.5 flex justify-between gap-3 px-0.5 text-[10.5px] text-muted-foreground">
          <span className="truncate">Answers can be wrong. Check before you act.</span>
          <span className="shrink-0" title="Shift+Enter for a new line">Enter to send</span>
        </div>
      </div>
    </aside>
  );
}
