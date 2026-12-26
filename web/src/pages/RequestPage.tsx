// One request (D134): the stage bar, the file the stage is about (intent.md, then spec.md) with its versions,
// the agent's questions, assumptions and conversation, sources, flags and the timeline. The agent drafts every
// file; people correct, answer and accept.
import { useEffect, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowRight,
  Bot,
  Check,
  FileText,
  Flag,
  GitCompare,
  HelpCircle,
  History,
  Link2,
  ListChecks,
  MessageSquare,
  PanelRightClose,
  PanelRightOpen,
  Pencil,
  Send,
  Sparkles,
  Ticket,
  Trash2,
  Undo2,
  Upload,
  Wand2,
  UserRound,
  X,
  Lock,
} from "lucide-react";
import { ConfidenceBadge, ReviewChecklist, useTicks } from "@/components/AiReview";
import { CheckableText, NameCheckProvider } from "@/components/CatalogNames";
import { ExampleDiff } from "@/components/ExampleDiff";
import { inline, Markdown } from "@/components/Markdown";
import { Callout, ErrorState, Meta, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, NativeSelect, Textarea } from "@/components/ui/input";
import { diffLines, formatTime } from "@/format";
import { cn } from "@/lib/utils";
import { href } from "@/router";
import {
  readTextFile,
  requestsApi,
  type BuildChange,
  type BuildTest,
  type ChangeRequest,
  type DeletePlan,
  type RollbackPlan,
  type CheckResult,
  type CheckRun,
  type CheckSuggestion,
  type FileName,
  type FixPlan,
  type FileVersion,
  type RequestFlag,
  type ReviewRound,
  type Person,
  type RequestQuestion,
  type RequestStage,
  type RequestWork,
  type TimelineEvent,
} from "@/requestsApi";
import { usageLine } from "@/pages/AiUsePage";
import { STAGE_TONE } from "@/pages/RequestsPage";


/** "an Emergency", "a Minor fix": the type name with its article. */
function withArticle(name: string): string {
  return `${/^[aeiou]/i.test(name) ? "an" : "a"} ${name}`;
}

function StageBar({ req }: { req: ChangeRequest }) {
  const at = req.stages.findIndex((s) => s.id === req.stage);
  return (
    <ol data-tour="stages" className="flex flex-wrap gap-1" aria-label="Stages">
      {req.stages.map((s, i) => (
        <li
          key={s.id}
          aria-current={s.id === req.stage ? "step" : undefined}
          className={cn(
            "flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs",
            i < at && "border-success/30 bg-success-soft text-success",
            i === at && "border-primary bg-info-soft font-medium text-primary",
            i > at && "text-muted-foreground",
            !s.built && i > at && "border-dashed",
            s.skipped && "border-dashed opacity-50 line-through",
          )}
          title={s.entered ? `Entered ${formatTime(s.entered)}${req.durations?.[s.id] != null ? `, ${formatDuration(req.durations[s.id]!)} so far` : ""}` : undefined}
        >
          {i < at || (s.id === "live" && i === at) ? <Check className="size-3" /> : <span className="tabular-nums">{i + 1}</span>}
          {s.title}
          {!s.built && i > at && !s.skipped && <span className="text-[10px] uppercase">later</span>}
          {s.skipped && <span className="sr-only">({withArticle(req.type_label ?? "request of this type")} leaves out this step)</span>}
        </li>
      ))}
    </ol>
  );
}

function Who({ kind, name }: { kind: "agent" | "person"; name: string }) {
  return (
    <span className="inline-flex items-center gap-1">
      {kind === "agent" ? <Bot className="size-3.5 text-primary" /> : <UserRound className="size-3.5" />}
      {kind === "agent" ? "Agent" : name}
    </span>
  );
}

function VersionLine({ v }: { v: FileVersion }) {
  return (
    <span className="inline-flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
      <Badge tone="outline">v{v.version}</Badge>
      <Who kind={v.actor_kind} name={v.author} />
      <span>{formatTime(v.time)}</span>
      {v.drafter && <span>{v.drafter === "ai" ? "AI draft" : "rule-based draft"}</span>}
      {v.note && <span>· {v.note}</span>}
    </span>
  );
}

function FileCard({
  req,
  file,
  editable,
  run,
}: {
  req: ChangeRequest;
  file: FileName;
  editable: boolean;
  run: Run;
}) {
  const versions = req.files[file] ?? [];
  const latest = versions[versions.length - 1];
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState("");
  const [note, setNote] = useState("");
  const [compare, setCompare] = useState(false);
  const previous = useQuery({
    queryKey: ["request-file", req.domain, req.id, file, (latest?.version ?? 1) - 1],
    queryFn: () => requestsApi.fileVersion(req.domain, req.id, file, latest!.version - 1),
    enabled: compare && !!latest && latest.version > 1,
  });
  const content = req.current[file];
  if (!latest || content == null) return null;

  const save = async () => {
    if (await run(() => requestsApi.editFile(req.domain, req.id, file, draft, note))) {
      setEditing(false);
      setNote("");
    }
  };

  return (
    <Card>
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2">
        <div className="space-y-1">
          <CardTitle className="flex items-center gap-2">
            <FileText className="size-4 text-primary" /> <Mono>{file}.md</Mono>
            {req.accepted[file] && (
              <Badge tone="good">
                <Check /> accepted v{req.accepted[file]!.version} by {req.accepted[file]!.by}
              </Badge>
            )}
          </CardTitle>
          <VersionLine v={latest} />
        </div>
        <div className="flex flex-wrap gap-2">
          {latest.version > 1 && (
            <Button variant="outline" size="sm" onClick={() => setCompare((c) => !c)} aria-pressed={compare}>
              <GitCompare /> {compare ? "Hide changes" : `Changes from v${latest.version - 1}`}
            </Button>
          )}
          {editable && !editing && (
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                setDraft(content);
                setEditing(true);
              }}
            >
              <Pencil /> Correct it
            </Button>
          )}
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        {editing ? (
          <div className="space-y-2">
            <Textarea value={draft} onChange={(e) => setDraft(e.target.value)} rows={18} className="font-mono text-xs" aria-label={`Edit ${file}.md`} />
            <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="What you changed (kept with the version)" aria-label="Change note" />
            <div className="flex gap-2">
              <Button size="sm" onClick={save} disabled={!draft.trim()}>
                Save as v{latest.version + 1}
              </Button>
              <Button size="sm" variant="ghost" onClick={() => setEditing(false)}>
                Cancel
              </Button>
            </div>
          </div>
        ) : compare && previous.data ? (
          <pre className="max-h-[32rem] overflow-auto rounded-md border bg-muted/30 p-3 text-xs" aria-label="Changes">
            {diffLines(previous.data.content, content).map((d, n) => (
              <div key={n} className={cn(d.kind === "add" && "bg-success-soft text-success", d.kind === "del" && "bg-danger-soft text-danger line-through")}>
                {d.kind === "add" ? "+ " : d.kind === "del" ? "- " : "  "}
                {d.text}
              </div>
            ))}
          </pre>
        ) : (
          <Markdown text={content} />
        )}
        {versions.length > 1 && (
          <details className="text-xs">
            <summary className="cursor-pointer text-muted-foreground">All {versions.length} versions</summary>
            <ul className="mt-2 space-y-1">
              {[...versions].reverse().map((v) => (
                <li key={v.version}>
                  <VersionLine v={v} />
                </li>
              ))}
            </ul>
          </details>
        )}
      </CardContent>
    </Card>
  );
}

function QuestionCard({ q, disabled, onAnswer }: { q: RequestQuestion; disabled: boolean; onAnswer: (answer: string) => void }) {
  const [own, setOwn] = useState("");
  return (
    <div className="space-y-2 rounded-md border p-3">
      <div className="text-sm font-medium">
        <CheckableText text={q.text} />
      </div>
      {q.why && <div className="text-xs text-muted-foreground">{q.why}</div>}
      <div className="flex flex-wrap gap-1.5">
        {q.options.map((o) => (
          <Button key={o} size="sm" variant="outline" disabled={disabled} onClick={() => onAnswer(o)}>
            {o}
          </Button>
        ))}
      </div>
      <div className="flex gap-2">
        <Input value={own} onChange={(e) => setOwn(e.target.value)} placeholder="Or your own answer" aria-label={`Answer: ${q.text}`} disabled={disabled} />
        <Button size="sm" variant="secondary" disabled={disabled || !own.trim()} onClick={() => onAnswer(own.trim())}>
          Answer
        </Button>
      </div>
    </div>
  );
}

function AttachRow({ req, run }: { req: ChangeRequest; run: Run }) {
  const [mode, setMode] = useState<"jira" | "confluence" | "text" | null>(null);
  const [value, setValue] = useState("");
  const [error, setError] = useState<unknown>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const submit = async () => {
    if (!mode || !value.trim()) return;
    const body = mode === "text" ? { kind: "text" as const, text: value } : { kind: mode, ref: value.trim() };
    if (await run(() => requestsApi.addSource(req.domain, req.id, body))) {
      setMode(null);
      setValue("");
    }
  };
  const upload = async (file: File | undefined) => {
    if (!file) return;
    setError(null);
    try {
      const text = await readTextFile(file);
      await run(() => requestsApi.addSource(req.domain, req.id, { kind: "upload", name: file.name, text }));
    } catch (e) {
      setError(e);
    } finally {
      if (fileRef.current) fileRef.current.value = "";
    }
  };
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap gap-1.5">
        <input ref={fileRef} type="file" accept=".md,.markdown,.txt" className="hidden" aria-label="Upload a requirement file" onChange={(e) => upload(e.target.files?.[0])} />
        <Button size="sm" variant="outline" onClick={() => fileRef.current?.click()}>
          <Upload /> Upload .md or .txt
        </Button>
        <Button size="sm" variant="outline" onClick={() => setMode(mode === "text" ? null : "text")}>
          <FileText /> Paste notes
        </Button>
        <Button size="sm" variant="outline" onClick={() => setMode(mode === "jira" ? null : "jira")}>
          <Ticket /> Link Jira
        </Button>
        <Button size="sm" variant="outline" onClick={() => setMode(mode === "confluence" ? null : "confluence")}>
          <Link2 /> Link Confluence
        </Button>
      </div>
      {mode && (
        <div className="flex gap-2">
          {mode === "text" ? (
            <Textarea value={value} onChange={(e) => setValue(e.target.value)} rows={4} placeholder="Paste meeting notes, an email or a requirement" aria-label="Notes to add" />
          ) : (
            <Input
              value={value}
              onChange={(e) => setValue(e.target.value)}
              placeholder={mode === "jira" ? "Jira key, for example FIN-101" : "Confluence page id or title, for example CONF-2001"}
              aria-label={mode === "jira" ? "Jira key" : "Confluence page"}
            />
          )}
          <Button size="sm" onClick={submit} disabled={!value.trim()}>
            Add
          </Button>
        </div>
      )}
      <ErrorState error={error} stripStatus />
    </div>
  );
}

function AgentPanel({ req, run, busy }: { req: ChangeRequest; run: Run; busy: boolean }) {
  const [text, setText] = useState("");
  const capture = req.stage === "capture";
  const open = req.questions.filter((q) => !q.answer);
  const answered = req.questions.filter((q) => q.answer);
  const send = async () => {
    if (!text.trim()) return;
    if (await run(() => requestsApi.message(req.domain, req.id, text.trim()), DOING.agent)) setText("");
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void send();
    }
  };
  const last = [...req.messages].reverse().find((m) => m.role === "agent");
  const listRef = useRef<HTMLOListElement>(null);
  useEffect(() => {
    // Newest message in view: the conversation box scrolls on its own.
    if (listRef.current) listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [req.messages.length]);
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Bot className="size-4 text-primary" /> The agent
            {req.drafter && <Badge tone={req.drafter === "ai" ? "info" : "muted"}>{req.drafter === "ai" ? "AI" : "rule-based"}</Badge>}
          </CardTitle>
          {last?.notice && <CardDescription>{last.notice}</CardDescription>}
        </CardHeader>
        <CardContent className="space-y-4">
          {open.length > 0 && !capture && (
            <details className="text-sm" aria-label="Questions left open">
              <summary className="cursor-pointer text-xs text-muted-foreground">
                {open.length} question{open.length === 1 ? "" : "s"} left open when the intent was accepted
              </summary>
              <p className="mt-1 text-xs text-muted-foreground">
                The agent picked an answer for each and raised a flag, and those decisions stand. To change one now, send the request back with a note.
              </p>
              <ul className="mt-1 list-disc space-y-0.5 pl-5">
                {open.map((q) => <li key={q.id}>{q.text}</li>)}
              </ul>
            </details>
          )}
          {open.length > 0 && capture && (
            <section className="space-y-2" aria-label="Open questions">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Questions that change the design</h3>
              {open.map((q) => (
                <QuestionCard key={q.id} q={q} disabled={!capture || busy} onAnswer={(a) => run(() => requestsApi.answer(req.domain, req.id, q.id, a), DOING.agent)} />
              ))}
            </section>
          )}
          {req.assumptions.length > 0 && (
            <section className="space-y-1" aria-label="Assumptions">
              <h3 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">What the agent assumed</h3>
              <ul className="list-disc space-y-0.5 pl-5 text-sm">
                {req.assumptions.map((a) => (
                  <li key={a.id}>{a.text}</li>
                ))}
              </ul>
              {capture && <p className="text-xs text-muted-foreground">Wrong? Say so below, or correct the intent.</p>}
            </section>
          )}
          {answered.length > 0 && (
            <details className="text-sm">
              <summary className="cursor-pointer text-xs text-muted-foreground">{answered.length} answered</summary>
              <ul className="mt-1 space-y-1">
                {answered.map((q) => (
                  <li key={q.id}>
                    <span className="text-muted-foreground">{q.text}</span> {q.answer}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <MessageSquare className="size-4 text-primary" /> Conversation and sources
          </CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          <ol ref={listRef} className="max-h-96 space-y-2 overflow-y-auto" aria-label="Conversation">
            {req.messages.map((m) => (
              <li key={m.id} className={cn("rounded-md px-3 py-2 text-sm", m.role === "agent" ? "bg-info-soft" : "bg-muted")}>
                <div className="mb-0.5 flex items-center gap-2 text-xs text-muted-foreground">
                  <Who kind={m.role} name={m.author} />
                  <span>{formatTime(m.time)}</span>
                  {m.kind === "review_note" && <Badge tone="warn">review note</Badge>}
                </div>
                <div className="whitespace-pre-wrap">{m.text}</div>
              </li>
            ))}
          </ol>
          {capture && (
            <>
              <div className="flex gap-2">
                <Textarea
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={onKey}
                  rows={2}
                  placeholder="Tell the agent more, or correct an assumption"
                  aria-label="Message the agent"
                />
                <Button size="icon" aria-label="Send" onClick={send} disabled={busy || !text.trim()}>
                  <Send />
                </Button>
              </div>
              <AttachRow req={req} run={run} />
            </>
          )}
          {req.sources.length > 0 && (
            <ul className="space-y-1 text-sm" aria-label="Sources">
              {req.sources.map((s) => (
                <li key={s.id} className="flex items-center gap-2">
                  {s.kind === "jira" ? <Ticket className="size-3.5" /> : s.kind === "confluence" ? <Link2 className="size-3.5" /> : <FileText className="size-3.5" />}
                  <span className="truncate">{s.name}</span>
                  {s.provenance?.server === "mock" && <Badge tone="outline">mock</Badge>}
                  <span className="ml-auto text-xs text-muted-foreground">{s.added_by === "agent" ? "read by the agent" : s.added_by}</span>
                </li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function NoteAction({ label, submitLabel, icon, placeholder, help, onSubmit }: { label: string; submitLabel?: string; icon: ReactNode; placeholder: string; help?: string; onSubmit: (note: string) => Promise<boolean> }) {
  const [open, setOpen] = useState(false);
  const [note, setNote] = useState("");
  if (!open) {
    return (
      <Button variant="outline" onClick={() => setOpen(true)}>
        {icon} {label}
      </Button>
    );
  }
  return (
    <div className="flex w-full flex-wrap gap-2">
      <Input className="min-w-0 flex-1" value={note} onChange={(e) => setNote(e.target.value)} placeholder={placeholder} aria-label={label} autoFocus />
      <Button
        disabled={!note.trim()}
        onClick={async () => {
          if (await onSubmit(note.trim())) {
            setOpen(false);
            setNote("");
          }
        }}
      >
        {submitLabel ?? label}
      </Button>
      <Button variant="ghost" onClick={() => setOpen(false)}>
        Cancel
      </Button>
      {help && <p className="basis-full text-xs text-muted-foreground">{help}</p>}
    </div>
  );
}

/** Runs an action on the request. `doing` says what runs, while the page waits for it. */
type Run = (fn: () => Promise<ChangeRequest>, doing?: string) => Promise<boolean>;

const KEEP = "Kept as it is";
const KEEP_WARNING = "Kept it as a warning";
/** Older requests stored this wording; show it the new way. */
const shownResolution = (text: string | null) => (text === "Kept the draft's choice" ? KEEP : text);

/** High findings about the built model, or a request aimed at the wrong model, need a written reason to go past. */
const needsReason = (f: RequestFlag) => f.severity === "high" && (f.kind === "review_finding" || f.kind === "target_mismatch");

/** Flags: what the agent or the rules could not decide alone. Each blocks acceptance until a person decides. */
/** Why the request is in Review again: the last round's changes, and what carries over. */
function BackInReview({ rounds, made }: { rounds: ReviewRound[]; made?: BuildChange[] }) {
  const last = rounds[rounds.length - 1];
  const n = last.changes.length;
  const missed = (made ?? []).filter((c) => c.done === "no" || c.done === "unknown");
  return (
    <div className="space-y-2 rounded-md border border-primary/25 bg-info-soft p-3 text-sm" aria-label="Back in review">
      <div className="font-medium">
        Back in review, round {last.round + 1}. In round {last.round}, {last.by} sent {n} {n === 1 ? "change" : "changes"} to Build
        {last.time ? ` (${formatTime(last.time)})` : ""}. The model changed, so it is checked again. This is expected: every
        change is reviewed before it goes live.
      </div>
      {n > 0 && (
        <ul className="list-disc space-y-0.5 pl-5 text-muted-foreground">
          {last.changes.map((c, i) => (
            <li key={i}>{c}</li>
          ))}
        </ul>
      )}
      {(made?.length ?? 0) > 0 && (
        <div aria-label="What the build did">
          {missed.length === 0 ? (
            <span>The build says every change was made. The points below are about the new model.</span>
          ) : (
            <>
              <span className="font-medium text-danger">
                {missed.length} of {made!.length} {made!.length === 1 ? "change was" : "changes were"} not made or not sure:
              </span>
              <ul className="list-disc space-y-0.5 pl-5">
                {missed.map((c, i) => (
                  <li key={i}>
                    {c.change} <Badge tone={CHANGE_RESULT[c.done].tone}>{CHANGE_RESULT[c.done].label}</Badge>{" "}
                    <span className="text-muted-foreground">{c.how}</span>
                  </li>
                ))}
              </ul>
            </>
          )}
        </div>
      )}
      <div className="text-muted-foreground">
        Decisions from the last round are kept where the point did not change. Points raised for the first time are marked{" "}
        <strong>new</strong>.
      </div>
      <details className="text-xs">
        <summary className="cursor-pointer text-muted-foreground">Flags of earlier rounds</summary>
        {rounds.map((r) => (
          <div key={r.round} className="mt-2">
            <div className="font-medium">Round {r.round}</div>
            <ul className="mt-1 space-y-1">
              {r.flags.map((f) => (
                <li key={f.id}>
                  <Mono className="text-xs">{f.id}</Mono> <CheckableText text={f.text} />{" "}
                  <span className="text-muted-foreground">({f.resolved_by ?? "open"}: {shownResolution(f.resolution) ?? ""})</span>
                </li>
              ))}
            </ul>
          </div>
        ))}
      </details>
    </div>
  );
}

const STAGE_WORD: Partial<Record<RequestStage, string>> = { spec: "Spec", plan: "Plan", build: "Build", verify: "Verify", review: "Review" };

const SENT_NOTE = " (sent with the last redraft. Check the new draft, and press Undo if the change is not there)";

function FlagList({ req, run, busy, locked = false }: { req: ChangeRequest; run: Run; busy: boolean; locked?: boolean }) {
  const [notes, setNotes] = useState<Record<string, string>>({});
  const [changing, setChanging] = useState<string | null>(null);
  const stage = req.stage;
  const flags = req.flags.filter((f) => (f.stage ?? "spec") === stage);
  const earlier = req.flags.filter((f) => (f.stage ?? "spec") !== stage);
  if (!flags.length && !earlier.length) return null;
  // From Spec on a change is queued, not made at once. "Send queued changes" sends every queued change together: to the agent
  // for one redraft (Spec, Plan) or to Build for one rebuild (Build, Verify, Review).
  const queues = ["spec", "plan", "build", "verify", "review"].includes(stage);
  const redraft = stage === "spec" || stage === "plan";
  const changeLabel = "Ask for a change";
  // Settings PRISM can change itself (a check that should stop the run, missing key checks) are made at once (D168).
  const fixes = ["build", "verify", "review"].includes(stage);
  const open = flags.filter((f) => !f.resolved_by && f.suggestion);
  const useOne = (f: RequestFlag) => run(() => requestsApi.useSuggestion(req.domain, req.id, f.id), fixes && f.fix ? DOING.settings : undefined);
  const useAll = () => run(() => requestsApi.useAll(req.domain, req.id));
  const decide = (f: RequestFlag, text: string) => run(() => requestsApi.resolveFlag(req.domain, req.id, f.id, text));
  const undo = (f: RequestFlag) => run(() => requestsApi.reopenFlag(req.domain, req.id, f.id));
  const change = async (f: RequestFlag, text?: string) => {
    const note = (text ?? notes[f.id])?.trim();
    if (!note) return;
    const ok = queues
      ? await run(() => requestsApi.resolveFlag(req.domain, req.id, f.id, note, true))
      : await run(() => requestsApi.sendBack(req.domain, req.id, `${f.id} (${f.text}) ${note}`));
    if (ok) {
      setChanging(null);
      setNotes({ ...notes, [f.id]: "" });
    }
  };
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Flag className="size-4 text-warning" /> {stage === "build" ? "The agent's review of the build" : "Flags for the reviewer"}
        </CardTitle>
      </CardHeader>
      <CardContent className="space-y-2">
        {stage === "build" && (
          <p className="text-sm text-muted-foreground">
            The agent checked the build against the team's rules once, here. Decide each point now. Review shows your
            decisions and does not ask them again.
          </p>
        )}
        {stage === "review" && (req.review_rounds?.length ?? 0) > 0 && <BackInReview rounds={req.review_rounds!} made={req.build?.changes} />}
        {locked ? (
          <p className="text-sm text-muted-foreground">
            {stage === "review" ? "The reviewer decides these flags." : "Another person decides these flags."} You can read them here.
          </p>
        ) : (
        <div className="space-y-1 text-sm text-muted-foreground">
          <p>A flag is a point a person must decide before this step is accepted. For each flag, pick one:</p>
          <ul className="list-disc space-y-0.5 pl-5" aria-label="What the choices do">
            <li>
              <strong>Keep as it is</strong>: nothing changes.
            </li>
            <li>
              <strong>Ask for a change</strong>: write what to change.{" "}
              {redraft
                ? "It waits in a queue. All queued changes go to the agent together, and it redoes this file once."
                : queues
                  ? "It waits in a queue. All queued changes are made together in one build."
                  : "The agent redoes this file."}
            </li>
            <li>
              Or write your own answer and press <strong>Save my answer</strong>.
            </li>
          </ul>
          {fixes && flags.some((f) => f.fix && !f.resolved_by) && (
            <p>
              When a suggestion only changes a setting (for example, make a check stop the run), PRISM makes it at once.
              No rebuild is needed.
            </p>
          )}
          <p>
            You can undo until this step is accepted.
            {queues && (
              <>
                {" "}
                When every flag is decided, press <strong>Send queued changes {redraft ? "to the agent" : "to Build"}</strong>.
              </>
            )}
          </p>
        </div>
        )}
        {!locked && queues && open.length > 1 && (
          <div className="flex flex-wrap items-center gap-2 rounded-md border border-primary/25 bg-info-soft p-2 text-sm">
            <Sparkles className="size-4 shrink-0 text-primary" />
            <span className="min-w-0 flex-1">The agent has a suggestion on {open.length} flags. Press Use all suggestions to use every one.</span>
            <Button size="sm" disabled={busy} onClick={useAll}>
              Use all suggestions
            </Button>
          </div>
        )}
        {flags.length === 0 && <p className="text-sm text-muted-foreground">No flags at this stage.</p>}
        {flags.map((f) => (
          <div key={f.id} className="space-y-2 rounded-md border p-3" aria-label={`Flag ${f.id}`}>
            <div className="flex items-start gap-2 text-sm">
              <Badge tone={f.change ? "warn" : f.resolved_by ? "good" : f.severity === "high" ? "bad" : "warn"}>
                {f.change ? "change queued" : f.closed ? "fixed" : f.resolved_by ? "decided" : f.severity}
              </Badge>
              {f.new && <Badge tone="info">new</Badge>}
              <span className="min-w-0 flex-1">
                <CheckableText text={f.text} />
                {f.rule && f.model && (
                  <>
                    {" "}
                    <a href={href.model(req.domain, f.model)} className="whitespace-nowrap text-xs">
                      See this check on the model page
                    </a>
                  </>
                )}
              </span>
              <Mono className="text-xs text-muted-foreground">{f.id}</Mono>
            </div>
            {f.fix_error && !f.resolved_by && (
              <div className="rounded border border-danger/30 bg-danger-soft px-2 py-1 text-xs" aria-label={`${f.id} not made`}>
                {f.fix_error} Use the suggestion again to send it to Build.
              </div>
            )}
            {f.asked_before && (
              <div className="rounded border border-warning/30 bg-warning-soft px-2 py-1 text-xs" aria-label={`${f.id} asked before`}>
                You asked for this in the last round ({f.asked_before}).
                {f.asked_result ? ` The build says: ${f.asked_result}` : " The build did not say what it did with it."}
              </div>
            )}
            {locked ? (
              f.resolved_by && (
                <div className="text-xs text-muted-foreground">
                  {f.closed ? "PRISM closed this" : `${f.resolved_by} decided`}: {shownResolution(f.resolution)}
                  {f.decided_in && f.decided_in !== stage
                    ? ` (decided in ${STAGE_WORD[f.decided_in] ?? f.decided_in})`
                    : f.carried && (f.sent ? SENT_NOTE : " (kept from the last time)")}
                </div>
              )
            ) : f.resolved_by ? (
              <div className="flex items-center gap-2 text-xs text-muted-foreground">
                <span className="min-w-0 flex-1">
                  {f.closed ? "PRISM closed this" : `${f.resolved_by} decided`}: {shownResolution(f.resolution)}
                  {f.decided_in && f.decided_in !== stage
                    ? ` (decided in ${STAGE_WORD[f.decided_in] ?? f.decided_in})`
                    : f.carried && (f.sent ? SENT_NOTE : " (kept from the last time)")}
                </span>
                <Button size="sm" variant="ghost" disabled={busy} onClick={() => undo(f)} aria-label={`Undo ${f.id}`}>
                  <Undo2 /> Undo
                </Button>
              </div>
            ) : (
              <div className="space-y-2">
                {f.suggestion && (
                  <div className="flex flex-wrap items-center gap-2 rounded-md bg-muted/60 p-2 text-sm" aria-label={`Suggestion for ${f.id}`}>
                    <Sparkles className="size-4 shrink-0 text-primary" />
                    <span className="min-w-0 flex-1">
                      <strong>Agent suggests:</strong> {f.suggestion}
                    </span>
                    <Button size="sm" disabled={busy} onClick={() => (queues ? useOne(f) : change(f, f.suggestion!))}>
                      {queues ? (fixes && f.fix ? "Make this change now" : "Use this suggestion") : "Ask the agent to do this"}
                    </Button>
                  </div>
                )}
                <div className="flex flex-wrap gap-2">
                  {!needsReason(f) && (
                    <Button size="sm" variant="secondary" disabled={busy} onClick={() => decide(f, f.rule ? KEEP_WARNING : KEEP)}>
                      <Check /> {f.rule ? "Keep it as a warning" : "Keep as it is"}
                    </Button>
                  )}
                  {f.kind === "target_mismatch" ? (
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => run(() => requestsApi.newModel(req.domain, req.id), DOING.agent)}>
                      <Sparkles /> Build a new {req.target_hint?.layer ?? ""} model instead
                    </Button>
                  ) : (
                    <Button size="sm" variant="outline" disabled={busy} onClick={() => setChanging(changing === f.id ? null : f.id)}>
                      <Sparkles /> {changeLabel}
                    </Button>
                  )}
                </div>
                {needsReason(f) && (
                  <div className="text-xs text-muted-foreground">
                    This is a serious point, so one click is not enough. To go ahead, write why it is safe. The approver sees your reason,
                    and review.md keeps a copy.
                  </div>
                )}
                <div className="flex gap-2">
                  <Input
                    value={notes[f.id] ?? ""}
                    onChange={(e) => setNotes({ ...notes, [f.id]: e.target.value })}
                    placeholder={
                      changing === f.id
                        ? f.rule
                          ? "What should change? For example: make this check stop the run"
                          : "What should change? For example: use net amounts"
                        : f.kind === "target_mismatch"
                          ? "Why is this model the right place? For example: these totals feed this model's daily check"
                          : needsReason(f)
                          ? "Why is it safe to go on? For example: pan_token is a safe token, not a card number"
                          : "Or write your own answer. For example: hide this column in the model"
                    }
                    aria-label={changing === f.id ? `Change for ${f.id}` : `Decision for ${f.id}`}
                  />
                  {changing === f.id ? (
                    <Button size="sm" disabled={busy || !notes[f.id]?.trim()} onClick={() => change(f)}>
                      {queues ? "Add to queue" : "Send to the agent"}
                    </Button>
                  ) : (
                    <Button size="sm" variant="secondary" disabled={busy || !notes[f.id]?.trim()} onClick={() => decide(f, notes[f.id].trim())}>
                      {needsReason(f) ? "Go ahead with this reason" : "Save my answer"}
                    </Button>
                  )}
                </div>
              </div>
            )}
          </div>
        ))}
        {earlier.length > 0 && (
          <details className="text-xs">
            <summary className="cursor-pointer text-muted-foreground">{earlier.length} flags decided at earlier stages</summary>
            <ul className="mt-2 space-y-1">
              {earlier.map((f) => (
                <li key={f.id}>
                  <Mono className="text-xs">{f.id}</Mono> <CheckableText text={f.text} /> <span className="text-muted-foreground">({f.resolved_by ?? "open"}: {shownResolution(f.resolution) ?? ""})</span>
                  {f.change && <Badge tone="info" className="ml-1">{f.stage === "spec" || f.stage === "plan" ? "sent to the agent" : "sent to Build"}</Badge>}
                </li>
              ))}
            </ul>
          </details>
        )}
      </CardContent>
    </Card>
  );
}

const RESULT: Record<CheckResult["status"], { label: string; tone: "good" | "bad" | "warn" }> = {
  passed: { label: "PASS", tone: "good" },
  failed: { label: "FAIL", tone: "bad" },
  not_observed: { label: "NOT OBSERVED", tone: "warn" },
};

function CheckRow({ req, r, run, busy }: { req: ChangeRequest; r: CheckResult; run: Run; busy: boolean }) {
  const [note, setNote] = useState("");
  const [help, setHelp] = useState(false);
  const [fixOpen, setFixOpen] = useState(false);
  const open = r.status !== "passed" || !!r.by;
  // A line the built model fails (a check, a query or a worked example): nobody can mark it as holding.
  const failing = r.status === "failed" && !r.by;
  const failed = r.status === "failed";
  const waiting = r.status === "not_observed" && !r.by;
  const suggestion = req.suggestions?.[r.id];
  const hint = suggestion?.help ?? r.hint;
  const fix = req.fixes?.[r.id];
  const queuedFix = req.queued_fixes?.[r.id];
  const askFix = async () => {
    if (fix || (await run(() => requestsApi.fixPlan(req.domain, req.id, r.id)))) setFixOpen(true);
  };
  return (
    <li className="space-y-1.5 rounded-md border p-3" aria-label={`Check ${r.id}`}>
      <div className="flex items-start gap-2 text-sm">
        <Badge tone={RESULT[r.status].tone}>{RESULT[r.status].label}</Badge>
        <span className="min-w-0 flex-1">
          <Mono className="mr-1 text-xs">{r.id}</Mono>
          {r.text}
        </span>
        {hint && (
          <Button
            size="icon"
            variant="ghost"
            className="size-6"
            aria-label={`How to check ${r.id}`}
            aria-expanded={help}
            onClick={() => setHelp((h) => !h)}
          >
            <HelpCircle />
          </Button>
        )}
        <Badge tone="outline">{r.automated_by && r.how === "sql" ? "query" : r.how}</Badge>
      </div>
      {help && hint && (
        <div role="note" aria-label={`Help for ${r.id}`} className="relative ml-auto max-w-xl rounded-lg border border-primary/25 bg-info-soft px-3 py-2 text-xs shadow-sm">
          <span className="absolute -top-1.5 right-10 size-3 rotate-45 border-l border-t border-primary/25 bg-info-soft" aria-hidden />
          {hint}
        </div>
      )}
      <div className="text-xs text-muted-foreground">
        {r.how !== "person" && <Mono className="mr-2 text-xs">{r.check}</Mono>}
        {r.message}
      </div>
      {r.agent_examples && r.agent_examples.length > 0 && !r.by && (
        <AgentExamples req={req} r={r} run={run} busy={busy} />
      )}
      {r.compare && r.compare.length > 0 && <ExampleDiff name={r.id} compare={r.compare} tested={r.tested_columns} total={r.compare_rows} />}
      {r.samples && r.samples.length > 0 && (
        <details className="text-xs">
          <summary className="cursor-pointer text-muted-foreground">
            {r.compare?.length ? "Full rows" : "Rows Verify looked at"} ({r.samples.length})
          </summary>
          <pre className="mt-1 max-h-32 overflow-auto rounded bg-muted/40 p-2 text-[11px]">{r.samples.map((x) => JSON.stringify(x)).join("\n")}</pre>
        </details>
      )}
      {r.automated_by && req.stage === "verify" && (
        <Button size="sm" variant="ghost" disabled={busy} onClick={() => run(() => requestsApi.manualCheck(req.domain, req.id, r.id))}>
          <Undo2 /> {r.how === "sql" ? "Back to a person" : "Undo this check change"}
        </Button>
      )}
      {open && waiting && !busy && (
        <div className="text-xs font-medium text-warning">
          Waiting for you. Check it yourself and press It holds or It fails. Or let the agent suggest a check.
        </div>
      )}
      {failed && req.stage === "verify" && queuedFix && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-primary/30 bg-primary/5 px-2.5 py-2" aria-label={`Queued fix for ${r.id}`}>
          <Badge tone="outline">fix queued</Badge>
          <span className="min-w-0 flex-1 text-xs">
            {queuedFix.title}. It goes to Build with the other queued fixes when you press Send queued changes to Build.
          </span>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => run(() => requestsApi.unqueueFix(req.domain, req.id, r.id))}>
            <Undo2 /> Undo
          </Button>
        </div>
      )}
      {failed && req.stage === "verify" && !queuedFix && (
        <div className="flex flex-wrap items-center gap-2 rounded-md border border-danger/30 bg-danger/5 px-2.5 py-2">
          <span className="min-w-0 flex-1 text-xs font-medium text-danger">
            This line failed. Fix with agent shows what it will change before it changes anything.
          </span>
          <Button size="sm" disabled={busy} onClick={askFix}>
            <Wand2 /> Fix with agent
          </Button>
        </div>
      )}
      {fixOpen && fix && <FixDialog req={req} plan={fix} run={run} busy={busy} onClose={() => setFixOpen(false)} />}
      {waiting && req.stage === "verify" && (
        <SuggestedCheck req={req} r={r} suggestion={suggestion} run={run} busy={busy} onNote={setNote} />
      )}
      {open && r.status !== "passed" && !failing && (
        <div className="flex gap-2">
          <Input value={note} onChange={(e) => setNote(e.target.value)} placeholder="What you looked at" aria-label={`Note for ${r.id}`} />
          <Button size="sm" variant="secondary" disabled={busy || !note.trim()} onClick={() => run(() => requestsApi.confirmCheck(req.domain, req.id, r.id, "passed", note.trim()))}>
            <Check /> It holds
          </Button>
          <Button size="sm" variant="outline" disabled={busy || !note.trim()} onClick={() => run(() => requestsApi.confirmCheck(req.domain, req.id, r.id, "failed", note.trim()))}>
            It fails
          </Button>
        </div>
      )}
    </li>
  );
}

const WIDE_STAGES = new Set<RequestStage>(["build", "verify", "review", "live"]);
const SIDE_KEY = "prism.request.sidePanel";

function readSide(): "open" | "closed" | null {
  try {
    const v = window.localStorage.getItem(SIDE_KEY);
    return v === "open" || v === "closed" ? v : null;
  } catch {
    return null;
  }
}

const FIX_KIND: Record<"check" | "model", string> = { check: "Changes the check", model: "Changes the model" };

/** Fix with agent: what is wrong and what the agent will do, in plain words; nothing changes until Do it. */
/** Roll back a Live request: a new request puts back the version before it, and goes through Review again. */
function RollbackDialog({ req, plan, onClose }: { req: ChangeRequest; plan: RollbackPlan; onClose: () => void }) {
  const [why, setWhy] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const start = async () => {
    setBusy(true);
    try {
      const back = await requestsApi.rollback(req.domain, req.id, why.trim());
      window.location.hash = href.request(req.domain, back.id);
      onClose();
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={`Roll back ${req.id}?`}>
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative w-full max-w-lg space-y-4 rounded-xl border bg-background p-5 text-sm shadow-2xl">
        <div className="flex items-center justify-between gap-3">
          <div className="text-base font-semibold">Roll back {req.id}?</div>
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close">
            <X />
          </Button>
        </div>
        {plan.allowed ? (
          <>
            <ol className="list-decimal space-y-1 pl-5">
              <li>
                A new request puts back version {plan.to_version} of <Mono className="text-xs">{plan.model}</Mono>, exactly as it was. Nothing is
                redrafted.
              </li>
              <li>It goes through Build, Verify and Review. Someone who did not start the roll back approves it.</li>
              <li>Live publishes the old logic as a new version. The domain repo pull request goes through IRIS as usual.</li>
              <li>{req.id} stays as it is, as the record.</li>
            </ol>
            <Textarea value={why} onChange={(e) => setWhy(e.target.value)} placeholder="Why roll back? For example: refund totals went wrong in the daily report" aria-label="Why roll back" rows={3} />
            <ErrorState error={error} />
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={onClose}>
                Cancel
              </Button>
              <Button disabled={busy || why.trim().length < 8} onClick={() => void start()}>
                <Undo2 /> Start the roll back
              </Button>
            </div>
          </>
        ) : (
          <>
            <p>{plan.reason}</p>
            <div className="flex justify-end">
              <Button variant="ghost" onClick={onClose}>
                Close
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

/** A roll back request says what it puts back; a rolled back request points to the request that undoes it. */
function RollbackNotes({ req }: { req: ChangeRequest }) {
  const rb = req.rollback;
  return (
    <>
      {rb && (
        <div aria-label="Roll back request">
          <Callout tone="info" icon={<Undo2 />} title={`This request rolls back ${rb.of}: ${rb.model} goes from version ${rb.from_version ?? "?"} back to version ${rb.to_version}.`}>
            Version {rb.to_version} is put back exactly as it was, so there is no intent, spec or plan to write. Check the build, then
            someone who did not start the roll back reviews and approves it. Reason: “{rb.reason}”.{" "}
            <a href={href.request(req.domain, rb.of)} className="underline underline-offset-2">
              Open {rb.of}
            </a>
          </Callout>
        </div>
      )}
      {req.rolled_back_by && (
        <div aria-label="Rolled back">
          <Callout tone="warn" icon={<Undo2 />} title={`${req.rolled_back_by} rolls back this request.`}>
            This request stays as it was, as the record.{" "}
            <a href={href.request(req.domain, req.rolled_back_by)} className="underline underline-offset-2">
              Open {req.rolled_back_by}
            </a>
          </Callout>
        </div>
      )}
    </>
  );
}

/** Before a request goes: what is removed and what stays. A Live request is archived, never deleted. */
function DeleteDialog({ plan, busy, onDelete, onArchive, onClose }: { plan: DeletePlan; busy: boolean; onDelete: (modelDraft: "keep" | "remove") => void; onArchive: () => void; onClose: () => void }) {
  const [draft, setDraft] = useState<"keep" | "remove">("keep");
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const title = plan.allowed ? `Delete ${plan.id}?` : `Archive ${plan.id}?`;
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={title}>
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative w-full max-w-lg space-y-4 rounded-xl border bg-background p-5 text-sm shadow-2xl">
        <div className="flex items-center justify-between gap-3">
          <div className="text-base font-semibold">{title}</div>
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close">
            <X />
          </Button>
        </div>
        {plan.allowed ? (
          <>
            <div>
              <div className="font-medium">This removes, and it cannot be undone:</div>
              <ul className="mt-1 list-disc space-y-0.5 pl-5">
                {plan.removes.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </div>
            <div>
              <div className="font-medium">This stays:</div>
              <ul className="mt-1 list-disc space-y-0.5 pl-5 text-muted-foreground">
                {plan.keeps.map((r) => (
                  <li key={r}>{r}</li>
                ))}
              </ul>
            </div>
            {plan.model_draft && (
              <fieldset className="space-y-1 rounded-md border p-3" aria-label="Model draft">
                <legend className="px-1 text-xs font-medium">The model draft {plan.model_draft.model}</legend>
                <label className="flex items-start gap-2">
                  <input type="radio" name="model-draft" checked={draft === "keep"} onChange={() => setDraft("keep")} />
                  <span>Keep it. You can still open it on the Models page.</span>
                </label>
                <label className="flex items-start gap-2">
                  <input type="radio" name="model-draft" checked={draft === "remove"} onChange={() => setDraft("remove")} />
                  <span>
                    Remove it too.{" "}
                    {plan.model_draft.new ? "This new model goes away." : "The model goes back to its published version."}
                  </span>
                </label>
              </fieldset>
            )}
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={onClose}>
                Cancel
              </Button>
              <Button variant="destructive" disabled={busy} onClick={() => onDelete(draft)}>
                <Trash2 /> Delete {plan.id}
              </Button>
            </div>
          </>
        ) : (
          <>
            <p>{plan.reason}</p>
            <div className="flex justify-end gap-2">
              <Button variant="ghost" onClick={onClose}>
                Cancel
              </Button>
              <Button disabled={busy} onClick={onArchive}>
                Archive {plan.id}
              </Button>
            </div>
          </>
        )}
      </div>
    </div>
  );
}

function FixDialog({ req, plan, run, busy, onClose }: { req: ChangeRequest; plan: FixPlan; run: Run; busy: boolean; onClose: () => void }) {
  const first = plan.options.find((o) => o.recommended && !o.blocked) ?? plan.options.find((o) => !o.blocked);
  const [pick, setPick] = useState(first?.id ?? "");
  const [words, setWords] = useState("");
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  const chosen = plan.options.find((o) => o.id === pick);
  const needsWords = pick === "own";
  // What to check before this option is done (D153); ticks start again when another option is picked.
  const ticks = useTicks(chosen?.checks, chosen?.id);
  const doIt = async () => {
    if (await run(() => requestsApi.applyFix(req.domain, req.id, plan.line, pick, needsWords ? words.trim() : undefined, ticks.checkedIds))) onClose();
  };
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={`Fix ${plan.line} with the agent`}>
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative flex max-h-[85vh] w-full max-w-2xl flex-col rounded-xl border bg-background shadow-2xl">
        <div className="flex items-center justify-between gap-3 border-b px-5 py-3">
          <div className="flex items-center gap-2 text-base font-semibold">
            <Wand2 className="size-4 text-primary" /> Fix {plan.line} with the agent
          </div>
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close">
            <X />
          </Button>
        </div>
        <div className="space-y-3 overflow-auto px-5 py-4 text-sm">
          <div>
            <div className="text-xs font-medium text-muted-foreground">What is wrong</div>
            <div>{plan.problem}</div>
            {(plan.findings?.length ?? 0) > 0 && (
              <ul className="mt-1 list-disc space-y-0.5 pl-5" aria-label="What Verify found">
                {plan.findings!.map((f) => (
                  <li key={f}>
                    <Mono className="text-xs">{f}</Mono>
                  </li>
                ))}
              </ul>
            )}
          </div>
          {plan.ai_down && (
            <Callout tone="warn" icon={<Flag />} title="The AI is not working right now">
              {plan.ai_down} Fixes that change the model need it, so they are off until it works again.{" "}
              <a href={href.settings("llm")}>Open Settings &gt; LLM connection</a>
            </Callout>
          )}
          <div className="text-xs font-medium text-muted-foreground">Pick one. This is what will happen:</div>
          <div role="radiogroup" aria-label="Ways to fix" className="space-y-2">
            {plan.options.map((o) => (
              <label
                key={o.id}
                className={cn(
                  "block rounded-md border p-3",
                  o.blocked ? "cursor-not-allowed opacity-60" : "cursor-pointer",
                  pick === o.id ? "border-primary bg-primary/5" : !o.blocked && "hover:bg-muted/40",
                )}
              >
                <div className="flex flex-wrap items-center gap-2">
                  <input type="radio" name={`fix-${plan.line}`} value={o.id} checked={pick === o.id} disabled={!!o.blocked} onChange={() => setPick(o.id)} aria-label={o.title} />
                  <span className="font-medium">{o.title}</span>
                  {o.recommended && <Badge tone="good">Suggested</Badge>}
                  <Badge tone="outline">{FIX_KIND[o.kind]}</Badge>
                  {o.confidence && <ConfidenceBadge confidence={o.confidence} />}
                </div>
                {o.confidence && (
                  <ul className="mt-1.5 list-disc space-y-0.5 pl-9 text-xs text-muted-foreground" aria-label={`Why this level for ${o.title}`}>
                    {o.confidence.reasons.map((r) => (
                      <li key={r}>{r}</li>
                    ))}
                  </ul>
                )}
                <ol className="mt-2 list-decimal space-y-1 pl-9 text-xs">
                  {o.steps.map((step) => (
                    <li key={step}>{step}</li>
                  ))}
                </ol>
                {o.id === "own" && pick === "own" && (
                  <Textarea
                    className="mt-2 text-xs"
                    rows={3}
                    value={words}
                    onChange={(e) => setWords(e.target.value)}
                    placeholder="For example: payments with no card must stay in the output, with the card token left blank."
                    aria-label={`Your words for ${plan.line}`}
                  />
                )}
                {o.also_fixes.length > 0 && (
                  <div className="mt-1.5 pl-6 text-xs text-muted-foreground">This also fixes {o.also_fixes.join(", ")}, which fails the same way.</div>
                )}
                {o.warning && <div className="mt-1.5 pl-6 text-xs font-medium text-warning">{o.warning}</div>}
                {o.blocked && <div className="mt-1.5 pl-6 text-xs font-medium text-danger">{o.blocked}</div>}
              </label>
            ))}
          </div>
          {chosen && !chosen.blocked && <ReviewChecklist ticks={ticks} action="go ahead" />}
        </div>
        <div className="flex items-center justify-end gap-2 border-t px-5 py-3">
          <span className="mr-auto text-xs text-muted-foreground">
            {chosen && !chosen.blocked && !ticks.allTicked
              ? "First tick each item under Check these things, below the choices."
              : chosen?.kind === "model"
              ? "This waits in the queue. Send queued changes to Build runs all queued fixes in one build."
              : "Verify runs again right away."}
          </span>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button
            disabled={busy || !chosen || !!chosen.blocked || (needsWords && !words.trim()) || !ticks.allTicked}
            title={ticks.allTicked ? undefined : "Tick each item under Check these things first"}
            onClick={doIt}
          >
            <Check /> {chosen?.kind === "model" ? "Add to queue" : "Do it"}
          </Button>
        </div>
      </div>
    </div>
  );
}

const RUN_TONE: Record<CheckRun["status"], "good" | "bad" | "warn"> = { passed: "good", failed: "bad", error: "warn" };

/** The agent's (or the rules') check for a line a person would otherwise check by hand. */
function SuggestedCheck({
  req,
  r,
  suggestion,
  run,
  busy,
  onNote,
}: {
  req: ChangeRequest;
  r: CheckResult;
  suggestion: CheckSuggestion | undefined;
  run: Run;
  busy: boolean;
  onNote: (note: string) => void;
}) {
  const [sql, setSql] = useState(suggestion?.query ?? "");
  const [tried, setTried] = useState<CheckRun | null>(null);
  const [trying, setTrying] = useState(false);
  useEffect(() => {
    setSql(suggestion?.query ?? "");
    setTried(null);
  }, [suggestion?.time, suggestion?.query]);
  if (!suggestion) {
    return (
      <Button size="sm" variant="outline" disabled={busy} onClick={() => run(() => requestsApi.suggestCheck(req.domain, req.id, r.id), "The agent looks for a way to check this line.")}>
        <Sparkles /> Suggest a check
      </Button>
    );
  }
  const result = tried ?? (sql === (suggestion.query ?? "") ? suggestion.result : null);
  const tryIt = async () => {
    setTrying(true);
    try {
      setTried(await requestsApi.tryCheck(req.domain, req.id, sql));
    } catch (e) {
      setTried({ status: "error", message: e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e) });
    } finally {
      setTrying(false);
    }
  };
  return (
    <div className="space-y-2 rounded-md border border-primary/20 bg-muted/30 p-2.5 text-xs" aria-label={`Suggested check for ${r.id}`}>
      <div className="flex items-center gap-2 font-medium">
        <Sparkles className="size-3.5 text-primary" /> Suggested check
        <Badge tone="outline">{suggestion.drafter === "ai" ? "AI" : "rules"}</Badge>
      </div>
      {suggestion.notice && <div className="text-muted-foreground">{suggestion.notice}</div>}
      {suggestion.query || sql ? (
        <>
          <div className="text-muted-foreground">
            {suggestion.why ?? "Rows come back only when the line breaks."} A query here can read{" "}
            <Mono className="text-[11px]">{suggestion.new ?? "output"}</Mono> (this build)
            {suggestion.published && (
              <>
                , <Mono className="text-[11px]">{suggestion.published}</Mono> (the version live now)
              </>
            )}
            {suggestion.inputs.length > 0 && <> and the inputs {suggestion.inputs.join(", ")}</>}. It runs here in PRISM; you do not need AWS.
          </div>
          <Textarea value={sql} onChange={(e) => setSql(e.target.value)} rows={4} className="font-mono text-[11px]" aria-label={`Check query for ${r.id}`} />
          {result && (
            <div className="flex flex-wrap items-center gap-2" aria-label={`Query result for ${r.id}`}>
              <Badge tone={RUN_TONE[result.status]}>{result.status === "passed" ? "holds" : result.status === "failed" ? "breaks" : "does not run"}</Badge>
              <span>{result.message}</span>
            </div>
          )}
          {result?.samples && result.samples.length > 0 && (
            <pre className="max-h-28 overflow-auto rounded bg-muted/40 p-2 text-[11px]">{result.samples.map((x) => JSON.stringify(x)).join("\n")}</pre>
          )}
          <div className="flex flex-wrap gap-2">
            <Button size="sm" variant="outline" disabled={busy || trying || !sql.trim()} onClick={tryIt}>
              {trying ? "Running…" : "Try it"}
            </Button>
            <Button size="sm" disabled={busy || !sql.trim()} onClick={() => run(() => requestsApi.automateCheck(req.domain, req.id, r.id, sql.trim()))}>
              <ListChecks /> Make it automatic
            </Button>
            {suggestion.note && sql === (suggestion.query ?? "") && (
              <Button size="sm" variant="ghost" disabled={busy} onClick={() => onNote(suggestion.note!)}>
                Use this note
              </Button>
            )}
          </div>
          <div className="text-muted-foreground">
            Make it automatic: Verify runs this query every time instead of asking a person. Use this note: fills the note below, and you still press It holds or It fails.
          </div>
        </>
      ) : (
        <div>The data cannot show this line, so a person checks it: {suggestion.help}</div>
      )}
    </div>
  );
}

/** The agent wrote the model and also the rows that check this line. A person reads the rows and says they are right
 * (D162). */
function AgentExamples({ req, r, run, busy }: { req: ChangeRequest; r: CheckResult; run: Run; busy: boolean }) {
  return (
    <div className="space-y-2 rounded-md border border-warning/40 bg-warning/5 p-2 text-xs" aria-label={`Agent examples for ${r.id}`}>
      <div className="font-medium text-warning">
        Only the agent&apos;s own example checks this line. The agent also wrote the model, so both can have the same mistake. Read the rows below.
      </div>
      {r.agent_examples!.map((ex) => (
        <div key={ex.name} className="space-y-1">
          <div>
            <Mono className="text-xs">{ex.name}</Mono>
            {ex.description && <span className="text-muted-foreground"> · {ex.description}</span>}
          </div>
          {Object.entries(ex.inputs).map(([alias, rows]) => (
            <div key={alias}>
              <div className="text-muted-foreground">Input rows for {alias}</div>
              <pre className="max-h-32 overflow-auto rounded bg-muted/40 p-2 text-[11px]">{rows.map((x) => JSON.stringify(x)).join("\n")}</pre>
            </div>
          ))}
          <div>
            <div className="text-muted-foreground">{ex.match === "exact" ? "The output must be exactly these rows" : "The output must have these rows"}</div>
            <pre className="max-h-32 overflow-auto rounded bg-muted/40 p-2 text-[11px]">{ex.expect.map((x) => JSON.stringify(x)).join("\n")}</pre>
          </div>
          <Button size="sm" variant="outline" disabled={busy} onClick={() => run(() => requestsApi.readExample(req.domain, req.id, ex.name))}
            title="Press this only if the expected rows are what the business needs for these input rows. Your name is kept on the example.">
            <Check /> I read it
          </Button>
        </div>
      ))}
      <div className="text-muted-foreground">If the rows are wrong, press Fix with agent or Send back to Build and say what is wrong.</div>
    </div>
  );
}

function exampleAuthor(t: BuildTest): string | null {
  if (t.kind !== "example") return null;
  if (t.earlier) return `written for ${t.request ?? "an earlier request"}; runs as a model test, checks none of this request's lines`;
  if (t.written_by === "person") return "written by a person";
  if (t.read_by) return `written by the agent, read by ${t.read_by}`;
  return t.written_by === "agent" ? "written by the agent, not read yet" : "writer not recorded";
}

function VerifyCard({ req, run, busy }: { req: ChangeRequest; run: Run; busy: boolean }) {
  const v = req.verify;
  if (!v) return null;
  const waiting = v.results.filter((r) => r.status === "not_observed");
  const failedLines = v.results.filter((r) => r.status === "failed");
  // A line only the agent's own unread example checks stays in view until a person reads the example (D162).
  const agentOnly = v.results.filter((r) => r.status === "passed" && !r.by && (r.agent_only?.length ?? 0) > 0);
  const passed = v.results.filter((r) => r.status === "passed" && !agentOnly.includes(r));
  const open = [...failedLines, ...waiting, ...agentOnly]; // failed lines first: they are the next step
  const queuedCount = Object.keys(req.queued_fixes ?? {}).length;
  const unfixed = failedLines.filter((r) => !req.queued_fixes?.[r.id]);
  const ids = (rows: CheckResult[]) => rows.map((r) => r.id).join(", ");
  const inVerify = req.stage === "verify";
  const sample = v.sample_inputs ?? [];
  // One next step first; everything else is a click away. Sample rows come first: a check on them cannot show the
  // real numbers, so no fix is asked for until the inputs have data (D164).
  const next = !inVerify || req.viewer_waits // the person named does the next step; the banner says who
    ? null
    : sample.length > 0
      ? { tone: "warn" as const, text: sampleStep(sample) }
      : unfixed.length > 0
      ? { tone: "bad" as const, text: `Fix ${ids(unfixed)}. Press Fix with agent on ${unfixed.length === 1 ? "that line" : "each line"}.` }
      : queuedCount > 0
        ? { tone: "info" as const, text: `${queuedCount} ${queuedCount === 1 ? "fix waits" : "fixes wait"} in the queue. Press Send queued changes to Build below.` }
        : waiting.length > 0
          ? { tone: "warn" as const, text: `Check ${ids(waiting)}. Press ? on a line to see what to look at.` }
          : agentOnly.length > 0
            ? { tone: "warn" as const, text: `Read the agent's example rows for ${ids(agentOnly)}. If they are right, press I read it.` }
            : { tone: "good" as const, text: `Every check passes. Press ${req.review_within_days != null ? "Make it live" : "Send to review"} below.` };
  return (
    <Card id="acceptance-checks">
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2">
        <div>
          <CardTitle className="flex items-center gap-2">
            <ListChecks className="size-4 text-primary" /> Acceptance checks
          </CardTitle>
          <CardDescription>
            {passed.length + agentOnly.length} pass · {failedLines.length} fail · {waiting.length} waiting
            {agentOnly.length > 0 && ` · ${agentOnly.length} checked only by the agent`}. Ran on {v.row_count} {sample.length > 0 ? "sample " : ""}rows of <Mono className="text-xs">{v.model}</Mono>,{" "}
            {formatTime(v.time)}.
          </CardDescription>
        </div>
        {inVerify && (
          <div className="flex flex-wrap gap-2">
            {waiting.length > 0 && (
              <Button size="sm" variant="outline" disabled={busy} onClick={() => run(() => requestsApi.writeExamples(req.domain, req.id), "The agent writes example rows, and PRISM runs them. This can take a minute.")}
                title="For each waiting line, the agent writes a few input rows and the output they must give. PRISM runs them on the model.">
                <Sparkles /> Write example tests
              </Button>
            )}
            <Button size="sm" variant="outline" disabled={busy} onClick={() => run(() => requestsApi.rerunVerify(req.domain, req.id), DOING.checks)}>
              Run again
            </Button>
          </div>
        )}
      </CardHeader>
      <CardContent className="space-y-3">
        {v.error && <Callout tone="bad" icon={<Flag />} title={v.error} />}
        {next && (
          <Callout tone={next.tone} icon={<ArrowRight />} title={<span aria-label="Next step">Next step: {next.text}</span>} />
        )}
        <ul className="space-y-2">
          {open.map((r) => (
            <CheckRow key={r.id} req={req} r={r} run={run} busy={busy || !inVerify} />
          ))}
        </ul>
        {passed.length > 0 && (
          <details className="rounded-md border px-3 py-2 text-sm" open={open.length === 0}>
            <summary className="cursor-pointer text-muted-foreground">
              {passed.length} {passed.length === 1 ? "line passes" : "lines pass"} ({ids(passed)})
            </summary>
            <ul className="mt-2 space-y-2">
              {passed.map((r) => (
                <CheckRow key={r.id} req={req} r={r} run={run} busy={busy || !inVerify} />
              ))}
            </ul>
          </details>
        )}
        <details className="text-xs text-muted-foreground">
          <summary className="cursor-pointer">How checks work</summary>
          <p className="mt-1">
            PRISM builds the model on this computer and runs each check on the output. A line a machine cannot check waits for a person. If nobody saw a
            check run, it shows NOT OBSERVED. That is never a pass.
          </p>
        </details>
      </CardContent>
    </Card>
  );
}

/** The next step when a build read sample rows for some inputs (D164). */
export function sampleStep(sample: string[], again = "Run again"): string {
  const names = sample.join(", ");
  const one = sample.length === 1;
  return `Load data for ${names} first. ${one ? "It has" : "They have"} no loaded rows, so these checks ran on sample rows and cannot show the real counts. Press Run now on ${one ? "the object" : "each object"}, then press ${again} here.`;
}

/** Where an input's rows came from, in plain words. */
export function sourceWords(source: string | null | undefined): string {
  if (source === "synthetic") return "sample rows, nothing loaded yet";
  return source ?? "local";
}

function Stat({ label, value, hint }: { label: string; value: ReactNode; hint?: string }) {
  return (
    <div className="min-w-[9rem] flex-1 rounded-md border px-3 py-2" title={hint}>
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="text-sm font-medium">{value}</div>
    </div>
  );
}

const CHANGE_RESULT: Record<BuildChange["done"], { label: string; tone: "good" | "bad" | "warn" }> = {
  yes: { label: "Made", tone: "good" },
  already: { label: "Already in place", tone: "good" },
  no: { label: "Not made", tone: "bad" },
  unknown: { label: "Not sure", tone: "warn" },
};

/** Where the request stands with a model a person changed on the model page: what to press next (D207). */
function SavedModelNote({ req, run, busy }: { req: ChangeRequest; run: Run; busy: boolean }) {
  const saved = req.saved_model;
  const atBuild = req.stage === "build";
  if (!saved?.edited) return null;
  if (saved.changed)
    return (
      <div aria-label="Saved model not in this request">
        <Callout
          tone="warn"
          icon={<GitCompare />}
          title="The model was changed on the model page. This request does not have that change yet."
          action={
            <Button size="sm" onClick={() => run(() => requestsApi.useModel(req.domain, req.id), atBuild ? DOING.useModel : DOING.checks)} disabled={busy}>
              Use the saved model
            </Button>
          }
        >
          {atBuild ? "PRISM runs the tests on the saved model and looks at the open points again." : "PRISM runs the checks again on the saved model."} No agent build runs, so the SQL
          stays as it was saved.
        </Callout>
      </div>
    );
  if (!atBuild) return null;
  if (!req.build?.ok)
    return (
      <div aria-label="Saved model does not build">
        <Callout tone="warn" icon={<Flag />} title="The saved model does not build yet">
          Fix it on the model page and save it. Then press Refresh here. You can also ask the agent to fix it: press Rebuild with a note.
        </Callout>
      </div>
    );
  return (
    <div aria-label="Saved model is in this request">
      <Callout tone="good" icon={<Check />} title="This request uses the model saved on the model page">
        {req.accept_block
          ? "Decide the open points below. Then press Mark build ready to go on to Verify. You do not need a new agent build."
          : "Press Mark build ready to go on to Verify. You do not need a new agent build."}
      </Callout>
    </div>
  );
}

/** Before an agent build that can change a model a person edited: go on with the saved model, or let the agent build. */
function AgentBuildDialog({ req, onBuild, onKeep }: { req: ChangeRequest; onBuild: () => void; onKeep: () => void }) {
  useEffect(() => {
    const onKey = (e: globalThis.KeyboardEvent) => e.key === "Escape" && onKeep();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onKeep]);
  const title = "Let the agent change your saved model?";
  return (
    <div className="fixed inset-0 z-50 m-0! flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={title}>
      <div className="absolute inset-0 bg-black/50" onClick={onKeep} />
      <div className="relative w-full max-w-lg space-y-4 rounded-xl border bg-background p-5 text-sm shadow-2xl">
        <div className="text-base font-semibold">{title}</div>
        <p>
          <Mono className="text-xs">{req.build?.model ?? req.model}</Mono> {req.build ? "was changed on the model page" : "has a saved draft on the model page"}. An agent build starts from that model and
          can change its SQL.
        </p>
        <p>PRISM keeps a copy of the saved model. You can bring it back on the model page, in the Build step.</p>
        {req.stage === "build" && <p>To go on with the saved model as it is, keep it and press Mark build ready.</p>}
        <div className="flex flex-wrap justify-end gap-2">
          <Button variant="outline" onClick={onBuild}>
            <Sparkles /> Start the agent build
          </Button>
          <Button onClick={onKeep} autoFocus>
            Keep my model
          </Button>
        </div>
      </div>
    </div>
  );
}

/** The changes sent to this build, and what the agent says it did with each one. */
function BuildChanges({ changes, edited }: { changes?: BuildChange[]; edited?: boolean }) {
  if (!changes?.length) return null;
  // One answer for all of them is said once, above the list.
  const same = changes.length > 1 && changes.every((c) => c.how === changes[0].how) ? changes[0].how : null;
  return (
    <div className="space-y-1.5" aria-label="Changes in this build">
      <div className="text-sm font-medium">Changes you asked for, in {edited ? "the last agent build" : "this build"}</div>
      {edited && <p className="text-xs text-muted-foreground">The model was changed on the model page after that build, so this list can be out of date.</p>}
      {same && <p className="text-xs text-muted-foreground">{same}</p>}
      <ul className="divide-y rounded-md border text-sm">
        {changes.map((c, i) => (
          <li key={i} aria-label={c.id ? `Change ${c.id}` : undefined} className="grid gap-x-3 gap-y-1 p-3 sm:grid-cols-[2.5rem_minmax(0,1fr)_8rem]">
            <span className="font-medium">{c.id}</span>
            <div className="min-w-0 space-y-1 whitespace-pre-wrap [overflow-wrap:anywhere]">
              {c.problem && <p className="text-muted-foreground">{inline(c.problem)}</p>}
              <p>
                {c.id && <span className="font-medium">Fix asked for: </span>}
                {inline(c.change)}
              </p>
              {c.how && !same && (
                <p className="text-xs text-muted-foreground">
                  <span className="font-medium">Answer: </span>
                  {inline(c.how)}
                </p>
              )}
            </div>
            <div className="sm:justify-self-end">
              <Badge tone={CHANGE_RESULT[c.done]?.tone ?? "warn"}>{CHANGE_RESULT[c.done]?.label ?? c.done}</Badge>
            </div>
          </li>
        ))}
      </ul>
    </div>
  );
}

function BuildCard({ req, run, busy }: { req: ChangeRequest; run: Run; busy: boolean }) {
  const b = req.build;
  if (!b) return null;
  const r = b.report;
  const refresh = () => run(() => requestsApi.refreshReport(req.domain, req.id), DOING.useModel);
  const editLink = (
    <Button variant="ghost" size="sm" asChild>
      <a href={href.model(req.domain, b.model)} className="hover:no-underline" title="Opens the model draft on the Models page; come back here to see the change report again">
        Edit on the Models page <ArrowRight />
      </a>
    </Button>
  );
  if (!r) {
    return (
      <Callout
        tone={b.ok ? "info" : "warn"}
        icon={<Bot />}
        title={b.ok ? `Model ${b.model} is drafted and builds.` : `The build needs attention: ${b.error}`}
        action={
          <div className="flex gap-2">
            <Button size="sm" onClick={refresh} disabled={busy}><GitCompare /> Show what changed and run the tests</Button>
            {editLink}
          </div>
        }
      >
        This build is older than the change report. The report compares the new draft with the published model on the same data. It also runs every test from the plan.
        <BuildChanges changes={b.changes} />
      </Callout>
    );
  }
  const tests = r.tests ?? [];
  const count = (k: string) => tests.filter((t) => t.status === k).length;
  const cols = r.columns ?? { added: [], removed: [], type_changed: [] };
  const rows = r.rows;
  const downstream = r.impact?.downstream ?? [];
  return (
    <Card aria-label="What this build changed">
      <CardHeader className="flex flex-row flex-wrap items-start justify-between gap-2">
        <div className="min-w-0">
          <CardTitle className="flex items-center gap-2">
            <GitCompare className="size-4 text-primary" /> What this build changed
          </CardTitle>
          <CardDescription>
            <Mono className="text-xs">{b.model}</Mono> {r.new ? "is a new model" : "draft compared with the published version"}. Both were built on this computer from the
            same input data{r.inputs?.length ? ` (${r.inputs.map((i) => `${i.alias} ${i.rows} rows, ${sourceWords(i.source)}`).join("; ")})` : ""}.
            {r.time ? ` Checked ${formatTime(r.time)}.` : ""}
          </CardDescription>
        </div>
        <div className="flex gap-2">
          <Button size="sm" variant="outline" onClick={refresh} disabled={busy} title="Takes in the saved model, runs its tests and looks at the open points again. No agent build runs.">
            Refresh
          </Button>
          {editLink}
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        {(r.error || !b.ok) && <Callout tone="bad" icon={<Flag />} title={r.error ?? `The build needs attention: ${b.error}`} />}
        {(r.sample_inputs?.length ?? 0) > 0 && (
          <Callout tone="warn" icon={<Flag />} title={<span aria-label="Sample rows">{sampleStep(r.sample_inputs ?? [], "Refresh")}</span>} />
        )}
        {b.kept_earlier && (
          <Callout tone="info" icon={<Undo2 />} title={`The agent changed the SQL. ${b.kept_person ? "Your saved model" : "The model before this build"} is kept.`}>
            To use it again, <a href={href.model(req.domain, b.model)}>open the model page</a>, go to its Build step and press Bring it back.
          </Callout>
        )}
        <BuildChanges changes={b.changes} edited={b.edited} />
        {b.ai_down && b.sql_kept ? (
          <Callout tone="warn" icon={<Flag />} title="The AI gave no answer that PRISM could use, so the SQL was not changed">
            {b.ai_down} You can also change the model yourself on the model page.
          </Callout>
        ) : b.ai_down ? (
          <Callout
            tone="warn"
            icon={<Flag />}
            title={b.ai_answered ? "The AI gave no answer that PRISM could use, so simple rules made this build" : "The AI is not working, so simple rules made this build"}
          >
            {b.ai_down} The rules cannot follow notes or fixes.{" "}
            {b.ai_answered ? (
              "The AI connection works. When this is put right, send the request back to Build."
            ) : (
              <>
                Fix the AI connection, then send the request back to Build. <a href={href.settings("llm")}>Open Settings &gt; LLM connection</a>
              </>
            )}
          </Callout>
        ) : null}
        {r.after && (
          <div className="flex flex-wrap gap-2">
            <Stat label="Rows" value={r.before ? `${r.before.rows} before, ${r.after.rows} after` : `${r.after.rows} (new)`} />
            {rows?.compared && (
              <Stat label="By key" value={`${rows.added} new · ${rows.removed} gone · ${rows.changed} changed · ${rows.unchanged} same`} hint="Rows matched on the model's key columns" />
            )}
            <Stat
              label="Columns"
              value={r.before ? `+${cols.added.length} · −${cols.removed.length} · ${cols.type_changed.length} type` : `${r.after.columns.length}`}
            />
            <Stat label="Tests" value={`${count("passed")} pass · ${count("failed")} fail${count("warned") ? ` · ${count("warned")} warn` : ""} · ${tests.filter((t) => !t.status || t.status === "not_observed").length} waiting`} />
          </div>
        )}
        {r.before_error && <div className="text-xs text-muted-foreground">{r.before_error}</div>}
        {rows && !rows.compared && rows.reason && <div className="text-xs text-muted-foreground">Rows not compared: {rows.reason}.</div>}
        {r.key_change && (
          <Callout tone="warn" icon={<Flag />} title={`The key changed: (${r.key_change.before.join(", ")}) to (${r.key_change.after.join(", ")}).`} />
        )}
        {(cols.added.length > 0 || cols.removed.length > 0 || cols.type_changed.length > 0 || (rows?.changed_columns?.length ?? 0) > 0) && (
          <div className="space-y-1.5 text-sm">
            <div className="font-medium">Columns</div>
            <div className="flex flex-wrap gap-1.5">
              {cols.added.map((c) => <Badge key={`a-${c}`} tone="good">+ {c}</Badge>)}
              {cols.removed.map((c) => <Badge key={`r-${c}`} tone="bad">− {c}</Badge>)}
              {cols.type_changed.map((c) => <Badge key={`t-${c.name}`} tone="warn">{c.name}: {c.before} to {c.after}</Badge>)}
            </div>
            {(rows?.changed_columns?.length ?? 0) > 0 && (
              <div className="text-xs text-muted-foreground">
                Values changed in {rows!.changed_columns!.map((c) => `${c.name} (${c.rows} rows)`).join(", ")}.
              </div>
            )}
          </div>
        )}
        <div className="space-y-1.5 text-sm">
          <div className="font-medium">Who uses this model</div>
          {downstream.length === 0 ? (
            <div className="text-xs text-muted-foreground">No model or workflow in PRISM reads {b.model}.</div>
          ) : (
            <ul className="space-y-1">
              {downstream.map((d) => (
                <li key={`${d.kind}-${d.name}`} className="flex flex-wrap items-center gap-2 text-xs">
                  <Badge tone="outline">{d.kind}</Badge>
                  <Mono className="text-xs">{d.name}</Mono>
                  {d.uses_removed.length > 0 && <Badge tone="bad">uses removed {d.uses_removed.join(", ")}</Badge>}
                  {d.uses_changed.length > 0 && <Badge tone="warn">uses changed {d.uses_changed.join(", ")}</Badge>}
                  {d.uses_removed.length === 0 && d.uses_changed.length === 0 && <span className="text-muted-foreground">does not use a removed or changed column</span>}
                </li>
              ))}
            </ul>
          )}
          {r.impact?.note && <div className="text-xs text-muted-foreground">{r.impact.note}</div>}
        </div>
        <div className="space-y-1.5 text-sm">
          <div className="font-medium">Tests for this build</div>
          <div className="text-xs text-muted-foreground">
            Each test shows which check (A1, A2 and so on) it covers and when it runs. Model tests run on every Run locally. Request checks run here and in Verify.
          </div>
          <div className="overflow-x-auto rounded-md border">
            <table className="w-full text-xs" aria-label="Tests for this build">
              <thead className="bg-muted/40 text-left">
                <tr>
                  <th className="px-2 py-1.5 font-medium">Result</th>
                  <th className="px-2 py-1.5 font-medium">Test</th>
                  <th className="px-2 py-1.5 font-medium">Covers</th>
                  <th className="px-2 py-1.5 font-medium">Why</th>
                  <th className="px-2 py-1.5 font-medium">Runs</th>
                </tr>
              </thead>
              <tbody className="divide-y">
                {tests.map((t) => (
                  <tr key={`${t.kind}-${t.name}`}>
                    <td className="px-2 py-1.5">
                      {t.status === "warned" ? <Badge tone="warn">WARN</Badge> : t.status ? <Badge tone={RESULT[t.status].tone}>{RESULT[t.status].label}</Badge> : <span className="text-muted-foreground">not run</span>}
                    </td>
                    <td className="px-2 py-1.5">
                      <Mono className="text-xs">{t.name}</Mono>
                      <div className="text-muted-foreground">{t.kind}</div>
                      {exampleAuthor(t) && <div className="text-muted-foreground">{exampleAuthor(t)}</div>}
                    </td>
                    <td className="px-2 py-1.5">{t.covers.join(", ") || "-"}</td>
                    <td className="px-2 py-1.5">
                      {t.why}
                      {t.kind.startsWith("model rule") && <div className="text-muted-foreground"><Mono className="text-[11px]">{t.check}</Mono></div>}
                    </td>
                    <td className="px-2 py-1.5 text-muted-foreground">{t.runs}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
        {(r.sql_diff?.length ?? 0) > 0 && (
          <details className="rounded-md border p-2 text-sm">
            <summary className="cursor-pointer font-medium">SQL changes ({r.sql_diff!.filter((l) => /^[+-][^+-]/.test(l)).length} lines)</summary>
            <Markdown text={"```diff\n" + r.sql_diff!.join("\n") + "\n```"} />
          </details>
        )}
        {(r.spec_diff?.length ?? 0) > 0 && (
          <details className="rounded-md border p-2 text-sm">
            <summary className="cursor-pointer font-medium">Spec changes</summary>
            <Markdown text={"```diff\n" + r.spec_diff!.join("\n") + "\n```"} />
          </details>
        )}
      </CardContent>
    </Card>
  );
}

/** Help under the note box when a model goes back to Build: plain words are enough, the agent works out the change. */
export const SEND_BACK_HELP =
  "Write what is wrong as you would tell a colleague. For example: \"Payments without a card are missing. Please keep them.\" " +
  "The agent works out the change and rebuilds. Lines you already confirmed stay confirmed.";

const ACTIONS: Partial<Record<RequestStage, { accept: string; next: string; back: string; backHint: string }>> = {
  intent_review: { accept: "Accept intent.md", next: "Next, the agent writes spec.md.", back: "Send back", backHint: "What is not clear? The person who asked will reply" },
  spec: { accept: "Accept spec.md", next: "Next, the agent writes plan.md.", back: "Redraft with a note", backHint: "What should the agent change?" },
  plan: { accept: "Accept plan.md", next: "Next, the agent builds the model.", back: "Redraft with a note", backHint: "What should the agent change?" },
  build: { accept: "Mark build ready", next: "Next, PRISM runs the checks on the model.", back: "Rebuild with a note", backHint: "What is wrong? Say it in your own words" },
  verify: { accept: "Send to review", next: "Next, the agent checks the model against the team's rules.", back: "Send back to Build", backHint: "What is wrong? Say it in your own words" },
  review: { accept: "Approve and publish", next: "This publishes the model in PRISM.", back: "Send back to Build with a note", backHint: "What should change? Say it in your own words" },
};

const TIMELINE_PAGE = 20;

/** Newest first, 20 rows at a time: a long request keeps the page short. */
function Timeline({ events }: { events: TimelineEvent[] }) {
  const [shown, setShown] = useState(TIMELINE_PAGE);
  const rows = [...events].reverse();
  const more = rows.length - shown;
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <History className="size-4 text-primary" /> Timeline
        </CardTitle>
        <CardDescription>
          Who did what, and when, newest first ({rows.length} {rows.length === 1 ? "event" : "events"}). Stage times feed the turnaround measures.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        <div className="overflow-x-auto rounded-md border">
          <table className="w-full text-sm" aria-label="Timeline">
            <thead className="bg-muted/40 text-left text-xs">
              <tr>
                <th className="w-40 px-2 py-1.5 font-medium">When</th>
                <th className="w-36 px-2 py-1.5 font-medium">Who</th>
                <th className="w-36 px-2 py-1.5 font-medium">What</th>
                <th className="px-2 py-1.5 font-medium">Detail</th>
              </tr>
            </thead>
            <tbody className="divide-y">
              {rows.slice(0, shown).map((e, n) => (
                <tr key={n} className="align-top">
                  <td className="whitespace-nowrap px-2 py-1.5 text-xs text-muted-foreground">{formatTime(e.time)}</td>
                  <td className="px-2 py-1.5 text-xs">
                    <Who kind={e.actor_kind} name={e.actor} />
                  </td>
                  <td className="px-2 py-1.5 text-xs text-muted-foreground">{e.event.replace(/_/g, " ")}</td>
                  <td className="px-2 py-1.5 text-xs">
                    <span className="line-clamp-2" title={e.detail}>
                      {e.detail}
                    </span>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {(more > 0 || shown > TIMELINE_PAGE) && (
          <div className="flex items-center gap-2 text-xs text-muted-foreground">
            Showing {Math.min(shown, rows.length)} of {rows.length}.
            {more > 0 && (
              <Button size="sm" variant="ghost" onClick={() => setShown(shown + TIMELINE_PAGE)}>
                Show {Math.min(more, TIMELINE_PAGE)} more
              </Button>
            )}
            {more > TIMELINE_PAGE && (
              <Button size="sm" variant="ghost" onClick={() => setShown(rows.length)}>
                Show all
              </Button>
            )}
            {shown > TIMELINE_PAGE && (
              <Button size="sm" variant="ghost" onClick={() => setShown(TIMELINE_PAGE)}>
                Show fewer
              </Button>
            )}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/** Plan, Build and Verify are the engineer's (D165): say so, so a steward does not take the engineer's step. */
const BACK_LATER = "The steward comes back at Review, or earlier if you ask to change the spec.";
const WHOSE_STEP: Partial<Record<RequestStage, string>> = {
  plan: `This step is for the engineer who builds the model. ${BACK_LATER}`,
  build: `This step is for the engineer who builds the model. Rebuild with a note until the model builds, then mark the build ready. ${BACK_LATER}`,
  verify: `This step is for the engineer who builds the model. Make every check pass, then send it to review. ${BACK_LATER}`,
};

const ENGINEER_STAGES: RequestStage[] = ["plan", "build", "verify"];

const SPEC_CHANGE_HELP =
  "Use this only when a fix would change what was agreed: a business rule, an expected number, or a column. The request goes back to Spec, to the person who accepted it. When they accept the new spec, it comes back to you.";

/** A Minor fix or Emergency has no spec, so asking for a change makes it a Change (D170). */
const NO_SPEC_CHANGE_HELP =
  "Use this only when a fix would change what was agreed: a business rule, an expected number, or a column. This request has no spec, so it becomes a Change. Then intent.md and spec.md are written and accepted first.";

/** What the person named on each hand-off does, for the picker label (D152). */
const HAND_OFF_DOES: Partial<Record<RequestStage, string>> = {
  intent_review: "accept intent.md",
  spec: "accept spec.md",
  plan: "build, verify and fix it",
  build: "build, verify and fix it",
  verify: "build, verify and fix it",
  review: "review and approve it",
};

/** Pick who takes the next stage. "Anyone allowed" names no one, as before. */
function PersonPicker({
  label,
  people,
  value,
  onChange,
}: {
  label: string;
  people: Person[];
  value: string;
  onChange: (v: string) => void;
}) {
  return (
    <label className="flex items-center gap-2 text-sm">
      <span className="text-muted-foreground">{label}</span>
      <NativeSelect aria-label={label} value={value} onChange={(e) => onChange(e.target.value)} className="h-9 w-auto min-w-48">
        {people.map((p) => (
          <option key={p.id} value={p.name}>
            {p.name}
          </option>
        ))}
        <option value="">Anyone allowed (no one named)</option>
      </NativeSelect>
    </label>
  );
}

/** Who the current hand-off stage is with, and a way to change it for the person named, who named them, or an admin. */
function AssigneeBar({ req, run, busy }: { req: ChangeRequest; run: Run; busy: boolean }) {
  const current = req.assign?.current;
  const [editing, setEditing] = useState(false);
  const [picked, setPicked] = useState<string | null>(null);
  if (!current) return null;
  const does = req.releasing ? "make it live" : (HAND_OFF_DOES[req.stage] ?? "take it");
  const value = picked ?? current.user ?? "";
  return (
    <div aria-label="Who this stage is with" className="flex flex-wrap items-center gap-2 rounded-md border bg-card px-3 py-2 text-sm">
      <UserRound className="size-4 text-muted-foreground" />
      {current.user ? (
        <span>
          With <strong>{current.user}</strong>, who will {does}.{" "}
          <span className="text-xs text-muted-foreground">
            Named by {current.by}
            {current.time ? `, ${formatTime(current.time)}` : ""}. Only {current.user} can act on this stage.
          </span>
        </span>
      ) : (
        <span>
          {req.needs_engineer
            ? "No engineer is named yet. Name the engineer first: only they build, verify and fix it."
            : `No one is named. Anyone allowed can ${does}.`}
        </span>
      )}
      {req.assign?.error && <span className="text-xs text-warning">{req.assign.error}</span>}
      {req.can_reassign && !editing && current.choices.length > 0 && (
        <Button size="sm" variant="ghost" onClick={() => setEditing(true)} disabled={busy}>
          <Pencil /> {current.user ? "Change person" : "Name a person"}
        </Button>
      )}
      {editing && (
        <>
          <PersonPicker label="Who takes it?" people={current.choices} value={value} onChange={setPicked} />
          <Button
            size="sm"
            disabled={busy || value === (current.user ?? "")}
            onClick={() => run(async () => { const out = await requestsApi.assign(req.domain, req.id, value); setEditing(false); setPicked(null); return out; })}
          >
            Save
          </Button>
          <Button size="sm" variant="ghost" onClick={() => { setEditing(false); setPicked(null); }}>
            Cancel
          </Button>
        </>
      )}
    </div>
  );
}

/** An Emergency went live before Review; a lead reviews it afterwards, by the due date (D170). */
function LateReviewBox({ req, run }: { req: ChangeRequest; run: Run }) {
  const late = req.late_review!;
  if (late.done) {
    return (
      <Callout tone="good" icon={<Check />} title={`Reviewed after it went live by ${late.done.by}, ${formatTime(late.done.time)}.`}>
        {late.done.late ? "The review came after the due date. " : ""}
        {late.done.note}
      </Callout>
    );
  }
  const overdue = new Date(late.due).getTime() < Date.now();
  return (
    <Callout
      tone={overdue ? "bad" : "warn"}
      icon={<Flag />}
      title={`Emergency fix: a lead must review it by ${formatTime(late.due)}${overdue ? ". This is overdue." : "."}`}
      action={
        <NoteAction
          label="Mark it as reviewed"
          icon={<Check />}
          placeholder="What did you check? For example: the load is right again and the fix is safe"
          onSubmit={(n) => run(() => requestsApi.lateReview(req.domain, req.id, n))}
        />
      }
    >
      It went live without Review, to fix production. Someone who did not build it reviews it now.
    </Callout>
  );
}

function StageActions({ req, run, runBuild, busy }: { req: ChangeRequest; run: Run; runBuild: Run; busy: boolean }) {
  const d = req.domain;
  const [rollback, setRollback] = useState<RollbackPlan | null>(null);
  const [planError, setPlanError] = useState<unknown>(null);
  const [picked, setPicked] = useState<string | null>(null);
  const next = req.assign?.next;
  const assignee = next ? (picked ?? next.default ?? "") : undefined;
  const picker = next && next.choices.length > 0 && (
    <PersonPicker label={`Who will ${HAND_OFF_DOES[next.stage] ?? "take it"}?`} people={next.choices} value={assignee ?? ""} onChange={setPicked} />
  );
  if (req.viewer_waits || (req.stage === "review" && req.viewer_is_author && !req.releasing)) return null; // the waiting banner says why
  if (req.stage === "capture") {
    return (
      <Callout
        tone="info"
        icon={<ListChecks />}
        title="When intent.md says what you mean, submit it."
        action={
          <Button onClick={() => run(() => requestsApi.submit(d, req.id, assignee))} disabled={busy}>
            {next?.stage === "build" ? "Send to the engineer" : "Submit for review"} <ArrowRight />
          </Button>
        }
      >
        {next?.stage === "build"
          ? `A ${req.type_label?.toLowerCase() ?? "light"} request skips intent, spec and plan. The engineer you name builds it now.${
              req.review_within_days != null
                ? ` It goes live after Verify, with no review first. A lead reviews it within ${req.review_within_days} ${req.review_within_days === 1 ? "day" : "days"} after that.`
                : ""
            }`
          : "A product owner reads it next. They accept it or send it back with a note. Questions can stay open; they show in the intent."}
        {picker && <div className="mt-2">{picker}</div>}
      </Callout>
    );
  }
  if (req.stage === "live") {
    const live = req.live;
    const pr = live?.pull_request;
    return (
      <>
      <Callout
        tone="good"
        icon={<Check />}
        title={`Live in PRISM: ${live?.model} v${live?.version ?? "?"} published by ${live?.by}.`}
        action={
          <div className="flex flex-wrap gap-2">
            {live?.model && (
              <Button variant="outline" asChild>
                <a href={href.model(d, live.model)} className="hover:no-underline">
                  Open {live.model}
                </a>
              </Button>
            )}
            {pr ? (
              <Button variant="outline" asChild>
                <a href={pr.url ?? "#"} target="_blank" rel="noreferrer" className="hover:no-underline">
                  {pr.repo}#{pr.number} <ArrowRight />
                </a>
              </Button>
            ) : (
              <Button onClick={() => run(() => requestsApi.openPullRequest(d, req.id))} disabled={busy}>
                Open domain repo pull request
              </Button>
            )}
            {!req.rolled_back_by && (
              <Button
                variant="outline"
                disabled={busy}
                onClick={() => {
                  setPlanError(null);
                  requestsApi.rollbackPlan(d, req.id).then(setRollback, setPlanError);
                }}
              >
                <Undo2 /> Roll back
              </Button>
            )}
          </div>
        }
      >
        The model page shows this version and links back here. The pull request carries the model and this request's accepted files
        (design/changes/). Release to production goes through IRIS.
        {(live?.overrides?.length ?? 0) > 0 && <> Approved past {live!.overrides!.length} serious finding{live!.overrides!.length === 1 ? "" : "s"} ({live!.overrides!.join(", ")}); review.md records why.</>}
      </Callout>
      {planError != null && <ErrorState error={planError} />}
      {rollback && <RollbackDialog req={req} plan={rollback} onClose={() => setRollback(null)} />}
      {req.late_review && <LateReviewBox req={req} run={run} />}
      </>
    );
  }
  const missing = STAGE_FILE[req.stage];
  if (missing && !req.files[missing]?.length) {
    return (
      <Callout
        tone="info"
        icon={<Sparkles />}
        title={`The agent has not written ${missing}.md for this stage yet.`}
        action={
          <Button onClick={() => run(() => requestsApi.draftStage(d, req.id), req.stage === "build" ? DOING.agentBuild : DOING.agent)} disabled={busy}>
            <Sparkles /> Draft {missing}.md
          </Button>
        }
      >
        This request reached {req.stages.find((s) => s.id === req.stage)?.title} before PRISM had this step. Press the button and the agent writes the file now.
      </Callout>
    );
  }
  if (req.releasing && req.approved) {
    return (
      <Card aria-label="Make it live">
        <CardContent className="flex flex-wrap items-center gap-2 pt-6">
          {picker}
          <Button onClick={() => run(() => requestsApi.accept(d, req.id))} disabled={busy || !req.can_accept}>
            <Check /> Make it live
          </Button>
          <NoteAction
            label="Take back the approval"
            icon={<Undo2 />}
            placeholder="What is wrong? The request goes back to Review with the approver"
            onSubmit={(n) => run(() => requestsApi.withdrawApproval(d, req.id, n))}
          />
          <span className="text-xs text-muted-foreground">
            {req.approved.by} approved it. {req.accept_block ?? `${req.waiting_for ?? "The engineer"} makes it live: this publishes the model in PRISM.`}
          </span>
        </CardContent>
      </Card>
    );
  }
  const lateReview = req.stage === "verify" && req.review_within_days != null;
  const a = lateReview
    ? {
        ...ACTIONS.verify!,
        accept: "Make it live",
        next: `This publishes the model in PRISM. A lead reviews it within ${req.review_within_days} ${req.review_within_days === 1 ? "day" : "days"}.`,
      }
    : ACTIONS[req.stage]!;
  const handsBack = req.stage === "review" && !!req.assignees?.engineer?.user;
  const others = req.stage === "review" && req.authors?.length ? ` Approval is by someone other than ${req.authors.join(", ")}.` : "";
  const waiting = req.stage === "verify" ? (req.verify?.results ?? []).filter((r) => r.status !== "passed") : [];
  const queuedFlags = req.flags.filter((f) => (f.stage ?? "spec") === req.stage && f.change);
  const queuedFixes = req.stage === "verify" ? Object.keys(req.queued_fixes ?? {}) : [];
  const queued = [...queuedFlags.map((f) => f.id), ...queuedFixes];
  const redraft = req.stage === "spec" || req.stage === "plan";
  const toWhom = redraft ? "to the agent" : "to Build";
  // Accepting the plan starts an agent build, so it asks first when a person's saved model waits (D207).
  const accept = () => {
    const send = () => requestsApi.accept(d, req.id, assignee);
    return req.stage === "plan" ? runBuild(send) : run(send, lateReview ? DOING.publish : handsBack ? undefined : ACCEPT_DOING[req.stage]);
  };
  const sendNote = (n: string) => {
    const send = () => requestsApi.sendBack(d, req.id, n);
    return req.stage === "intent_review" ? run(send) : redraft ? run(send, DOING.agent) : runBuild(send);
  };
  return (
    <Card>
      <CardContent className="flex flex-wrap items-center gap-2 pt-6">
        {picker}
        <Button onClick={() => accept()} disabled={busy || !req.can_accept}>
          <Check /> {handsBack ? "Approve" : a.accept}
        </Button>
        {queued.length > 0 && (
          <Button onClick={() => (redraft ? run(() => requestsApi.sendBack(d, req.id, ""), DOING.agent) : req.queued_build === false ? run(() => requestsApi.sendBack(d, req.id, ""), DOING.settings) : runBuild(() => requestsApi.sendBack(d, req.id, "")))} disabled={busy}>
            <Sparkles /> Send {queued.length} queued {queued.length === 1 ? "change" : "changes"} {toWhom}
          </Button>
        )}
        {queued.length > 0 ? (
          <NoteAction
            label="Add a note to these changes"
            submitLabel={`Send ${queued.length} queued ${queued.length === 1 ? "change" : "changes"} and my note`}
            icon={<Sparkles />}
            placeholder={`Anything else to change? It goes ${toWhom} with the queued changes`}
            help={redraft ? undefined : SEND_BACK_HELP}
            onSubmit={(n) => sendNote(n)}
          />
        ) : (
          <NoteAction label={a.back} icon={req.stage === "intent_review" ? <Undo2 /> : <Sparkles />} placeholder={a.backHint} help={["build", "verify", "review"].includes(req.stage) ? SEND_BACK_HELP : undefined} onSubmit={(n) => sendNote(n)} />
        )}
        {ENGINEER_STAGES.includes(req.stage) && (
          <NoteAction
            label="Ask to change the spec"
            icon={<Undo2 />}
            placeholder="What agreed rule or number must change, and why?"
            help={req.stages.some((s) => s.id === "spec" && s.skipped) ? NO_SPEC_CHANGE_HELP : SPEC_CHANGE_HELP}
            onSubmit={(n) => run(() => requestsApi.specChange(d, req.id, n))}
          />
        )}
        <span className="text-xs text-muted-foreground">
          {req.accept_block ?? (handsBack ? `Next, ${req.assignees!.engineer.user} makes it live.` : a.next)} PRISM records who accepted it.{others}
        </span>
        {WHOSE_STEP[req.stage] && (
          <div className="basis-full text-xs text-muted-foreground" aria-label="Whose step">
            {WHOSE_STEP[req.stage]}
          </div>
        )}
        {req.stage === "review" && (req.overrides?.length ?? 0) > 0 && (
          <div className="basis-full rounded-md border border-warning/30 bg-warning-soft p-2 text-xs" aria-label="Overrides">
            <div className="font-medium">Approving goes past {req.overrides!.length} serious finding{req.overrides!.length === 1 ? "" : "s"}:</div>
            <ul className="mt-1 space-y-0.5">
              {req.overrides!.map((o) => (
                <li key={o.id}>
                  <Mono className="text-xs">{o.id}</Mono> {o.text} <span className="text-muted-foreground">({o.by}: {o.reason})</span>
                </li>
              ))}
            </ul>
          </div>
        )}
        {waiting.length > 0 && (
          <div className="basis-full text-xs text-muted-foreground" aria-label={`Why ${a.accept} is off`}>
            {a.accept} stays off until every check passes. Still open: {waiting.map((r) => `${r.id} (${r.status === "failed" ? "fails" : "not checked yet"})`).join(", ")}.{" "}
            <a href="#acceptance-checks" onClick={(e) => { e.preventDefault(); document.getElementById("acceptance-checks")?.scrollIntoView({ behavior: "smooth" }); }}>
              Go to the checks
            </a>{" "}
            to let the agent write test examples, or check each line yourself. If a line fails, press Send back to Build and say what is wrong in
            your own words. You do not need to know SQL: the agent works out the change.
          </div>
        )}
      </CardContent>
    </Card>
  );
}

/**
 * What the agent is doing, or what went wrong, shown where the person acts: it sits under the stage actions and
 * sticks to the bottom of the screen while the request's cards are in view, so it never covers the Timeline.
 */
function StatusBar({ busy, doing, working, error, onDismiss }: { busy: boolean; doing: string | null; working: RequestWork | null; error: unknown; onDismiss: () => void }) {
  if (!busy && !working && !error) return null;
  return (
    <div className="sticky bottom-3 z-30 rounded-lg bg-card shadow-lg">
      {working ? (
        // Started earlier, here or on another page: the page shows the result when PRISM finishes (D172).
        <div role="status" aria-label="Agent working">
          <Callout tone="info" icon={<Sparkles className="animate-pulse" />} title="PRISM is still working on this request">
            {working.label}, started by {working.by} {formatTime(working.since)}. The buttons come back when it finishes, and
            this page then shows the new state. You can leave this page; the work goes on.
          </Callout>
        </div>
      ) : busy ? (
        <div role="status" aria-label="Agent working">
          <Callout tone="info" icon={<Sparkles className="animate-pulse" />} title="Working…">
            {doing ?? "PRISM is making this change."} The buttons come back when it finishes.
          </Callout>
        </div>
      ) : (
        <div className="relative [&>div]:pr-12" aria-label="Request error">
          <ErrorState error={error} stripStatus />
          <Button size="sm" variant="ghost" className="absolute right-2 top-1.5" onClick={onDismiss} aria-label="Dismiss the error">
            <X />
          </Button>
        </div>
      )}
    </div>
  );
}

const WORK_POLL_MS = 2000;

/** What runs while the page waits. Only an agent build says that the agent builds the model (D207). */
const DOING = {
  agentBuild: "The agent builds the model on this computer and runs its tests. This can take a minute. The page moves to the result.",
  useModel: "PRISM runs the tests on the saved model and looks at the open points again. No agent build runs. This can take a minute.",
  checks: "PRISM runs the checks on the saved model. No agent build runs. This can take a minute.",
  settings: "PRISM changes the settings and runs the checks again. No agent build runs.",
  agent: "The agent reads everything in the request and updates the files. This can take a minute.",
  review: "The agent checks the model against the team's rules. This can take a minute.",
  publish: "PRISM publishes the model.",
} as const;

/** What accepting a stage starts. */
const ACCEPT_DOING: Partial<Record<RequestStage, string>> = {
  intent_review: DOING.agent,
  spec: DOING.agent,
  plan: DOING.agentBuild,
  build: DOING.checks,
  verify: DOING.review,
  review: DOING.publish,
};

const FILE_ORDER: FileName[] = ["review", "test-record", "build", "plan", "spec", "intent"];
const STAGE_FILE: Partial<Record<RequestStage, FileName>> = {
  capture: "intent",
  intent_review: "intent",
  spec: "spec",
  plan: "plan",
  build: "build",
  verify: "test-record",
  review: "review",
};
const EDITABLE: Partial<Record<FileName, RequestStage[]>> = { intent: ["capture", "intent_review"], spec: ["spec"], plan: ["plan"] };

export function formatDuration(secs: number): string {
  if (secs < 60) return `${Math.round(secs)}s`;
  if (secs < 3600) return `${Math.round(secs / 60)}m`;
  if (secs < 86400) return `${Math.floor(secs / 3600)}h ${Math.round((secs % 3600) / 60)}m`;
  return `${Math.floor(secs / 86400)}d ${Math.round((secs % 86400) / 3600)}h`;
}

/** A request page (D134). */
export function RequestPage({ domain, id }: { domain: string; id: string }) {
  const qc = useQueryClient();
  const key = ["request", domain, id];
  // While PRISM works on the request (a build started here or on another page), ask again every few seconds so the
  // page shows the result when it is done; the buttons stay off until then (D172).
  const query = useQuery({
    queryKey: key,
    queryFn: () => requestsApi.get(domain, id),
    refetchInterval: (q) => (q.state.data?.working ? WORK_POLL_MS : false),
    refetchOnWindowFocus: true,
  });
  const [busy, setBusy] = useState(false);
  const [doing, setDoing] = useState<string | null>(null);
  const [asking, setAsking] = useState<{ build: () => void; keep: () => void } | null>(null);
  const [deleting, setDeleting] = useState<DeletePlan | null>(null);
  const [error, setError] = useState<unknown>(null);
  const [tab, setTab] = useState<FileName | null>(null);
  const [side, setSide] = useState<"open" | "closed" | null>(readSide);
  const toggleSide = (next: "open" | "closed") => {
    setSide(next);
    try {
      window.localStorage.setItem(SIDE_KEY, next);
    } catch {
      /* a browser without storage just forgets the choice */
    }
  };

  const run: Run = async (fn, what) => {
    setBusy(true);
    setDoing(what ?? null);
    setError(null);
    try {
      const before = qc.getQueryData<ChangeRequest>(key)?.stage;
      const next = await fn();
      qc.setQueryData(key, next);
      // The stage bar and the new stage's card sit at the top: move there so the result is in view.
      if (before && next.stage !== before) window.scrollTo({ top: 0, behavior: "smooth" });
      void qc.invalidateQueries({ queryKey: ["requests", domain] });
      void qc.invalidateQueries({ queryKey: ["domain", domain, "sidebar"] });
      return true;
    } catch (e) {
      setError(e);
      // The page may have shown an old state (another action ran meanwhile): read the request again.
      void qc.invalidateQueries({ queryKey: key });
      return false;
    } finally {
      setBusy(false);
    }
  };

  if (query.error) return <ErrorState error={query.error} />;
  if (!query.data) return <PageSkeleton />;
  const req = query.data;
  /** An action that starts an agent build: ask first when the build can change a model a person edited (D207). */
  const runBuild: Run = (fn) => {
    if (!req.saved_model?.edited) return run(fn, DOING.agentBuild);
    return new Promise<boolean>((done) =>
      setAsking({
        build: () => {
          setAsking(null);
          void run(fn, DOING.agentBuild).then(done);
        },
        keep: () => {
          setAsking(null);
          done(false);
        },
      }),
    );
  };
  const working = busy ? null : req.working ?? null;
  const locked = busy || !!working;
  const files = FILE_ORDER.filter((f) => req.files[f]?.length);
  const preferred = STAGE_FILE[req.stage];
  const shown = tab && files.includes(tab) ? tab : preferred && files.includes(preferred) ? preferred : files[0];
  const editable = (EDITABLE[shown] ?? []).includes(req.stage);
  const pending = !!req.viewer_waits || (req.stage === "review" && !!req.viewer_is_author && !req.releasing);
  const spent = Object.entries(req.durations ?? {}) as [RequestStage, number][];
  const story = req.sources.find((s) => s.kind === "jira");

  const askDelete = async () => {
    setBusy(true);
    try {
      setDeleting(await requestsApi.deletePlan(domain, id));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const archive = async () => {
    setBusy(true);
    try {
      await requestsApi.archive(domain, id);
      setDeleting(null);
      void qc.invalidateQueries({ queryKey: ["requests", domain] });
      window.location.hash = href.requests(domain);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const remove = async (modelDraft: "keep" | "remove") => {
    setBusy(true);
    try {
      await requestsApi.remove(domain, id, modelDraft);
      setDeleting(null);
      void qc.invalidateQueries({ queryKey: ["requests", domain] });
      window.location.hash = href.requests(domain);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <NameCheckProvider domain={req.domain} inputs={req.inputs ?? []}>
      <div className="space-y-5">
        <PageHeader
          eyebrow={`Request ${req.id}`}
          title={
            <>
              {req.title} <Badge tone={STAGE_TONE[req.stage]}>{req.stages.find((s) => s.id === req.stage)?.title}</Badge>
              {req.type_label && (
                <Badge tone={req.type === "emergency" ? "bad" : "outline"} className="ml-1">
                  {req.type_label}
                </Badge>
              )}
            </>
          }
          meta={
            <>
              <Meta icon={<UserRound />} label="Originator">
                {req.created_by}
              </Meta>
              <Meta label="Started">{formatTime(req.created)}</Meta>
              <Meta label={req.model ? "Changes" : "New model"}>
                <Mono className="text-xs">{req.model ?? req.model_name}</Mono> {req.layer && `(${req.layer})`}
              </Meta>
              {story && <Meta icon={<Ticket />} label="Jira">{story.ref}</Meta>}
              {req.inputs.length > 0 && <Meta label="Inputs">{req.inputs.join(", ")}</Meta>}
              {spent.length > 0 && (
                <Meta label="Time in stages">
                  {spent.map(([st, secs]) => `${req.stages.find((x) => x.id === st)?.title ?? st} ${formatDuration(secs)}`).join(" · ")}
                </Meta>
              )}
              {req.ai_use && req.ai_use.calls > 0 && (
                <Meta label="AI use">
                  <a href={href.aiUse({ request: `${domain}/${req.id}` })} className="text-primary hover:underline">
                    {usageLine(req.ai_use)}
                  </a>
                </Meta>
              )}
            </>
          }
          actions={
            <Button variant="ghost" size="sm" onClick={askDelete} disabled={locked} aria-label={req.stage === "live" ? "Archive request" : "Delete request"}>
              <Trash2 /> {req.stage === "live" ? "Archive" : "Delete"}
            </Button>
          }
        />
        {deleting && <DeleteDialog plan={deleting} busy={locked} onDelete={(m) => void remove(m)} onArchive={() => void archive()} onClose={() => setDeleting(null)} />}
        {asking && <AgentBuildDialog req={req} onBuild={asking.build} onKeep={asking.keep} />}
        <StageBar req={req} />
        <RollbackNotes req={req} />
        <AssigneeBar req={req} run={run} busy={locked} />
        {pending &&
          (req.stage === "review" && !req.releasing ? (
            <div aria-label="Review pending">
              <Callout tone="info" icon={<Lock />} title={req.waiting_for ? `Review pending with ${req.waiting_for}` : "Review pending"}>
                You started or built this request, so another person reviews and approves it. Review is locked for you.{" "}
                {req.waiting_for
                  ? `${req.waiting_for} is named to review it.`
                  : "Ask someone else, for example the data steward, to sign in and review it."}{" "}
                You can still read every file and flag.
              </Callout>
            </div>
          ) : (
            <div aria-label="Waiting for another person">
              <Callout
                tone="info"
                icon={<Lock />}
                title={
                  req.releasing
                    ? `Approved. Waiting for ${req.waiting_for ?? "the engineer"} to make it live`
                    : req.waiting_for
                      ? `Waiting for ${req.waiting_for}`
                      : `Waiting for another person to accept ${STAGE_FILE[req.stage]}.md`
                }
              >
                {req.accept_block}
              </Callout>
            </div>
          ))}
        {/* While the agent works every control in the request is off, so a second action cannot start on a stale page. */}
        <fieldset disabled={locked} aria-busy={locked} aria-label="Request actions" className="m-0 min-w-0 space-y-5 border-0 p-0">
        {files.length > 1 && (
          <div className="flex gap-1" role="tablist" aria-label="Files">
            {files.map((f) => (
              <Button key={f} role="tab" aria-selected={shown === f} size="sm" variant={shown === f ? "secondary" : "ghost"} onClick={() => setTab(f)}>
                <Mono className="text-xs">{f}.md</Mono>
              </Button>
            ))}
          </div>
        )}
        {/* The conversation panel folds away to the right; the choice is remembered. Until someone chooses, it is
            open before Build and folded from Build on, where the files are wide tables. */}
        {(() => {
          const open = (side ?? (WIDE_STAGES.has(req.stage) ? "closed" : "open")) === "open";
          return (
            <div className={cn("grid gap-5", open && "xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]")}>
              <div className="min-w-0 space-y-4">
                {/* The engineer's cards stay readable for everyone, but only the person named acts on them (D165). */}
                {(req.stage === "build" || req.stage === "verify") && <SavedModelNote req={req} run={run} busy={locked || pending} />}
                {req.stage === "build" && <BuildCard req={req} run={run} busy={locked || pending} />}
                {req.verify && req.stage === "verify" && <VerifyCard req={req} run={run} busy={locked || pending} />}
                <FileCard key={shown} req={req} file={shown} editable={editable} run={run} />
                <fieldset disabled={pending} className="m-0 min-w-0 space-y-4 border-0 p-0">
                  {req.verify && ["review", "live"].includes(req.stage) && <VerifyCard req={req} run={run} busy={locked} />}
                  {req.flags.length > 0 && <FlagList req={req} run={run} busy={locked} locked={pending} />}
                </fieldset>
                <StageActions req={req} run={run} runBuild={runBuild} busy={locked} />
                <StatusBar busy={busy} doing={doing} working={working} error={error} onDismiss={() => setError(null)} />
              </div>
              {open ? (
                <div className="min-w-0 space-y-2">
                  <div className="flex justify-end">
                    <Button size="sm" variant="ghost" onClick={() => toggleSide("closed")} aria-label="Hide the conversation panel">
                      <PanelRightClose /> Hide panel
                    </Button>
                  </div>
                  <AgentPanel req={req} run={run} busy={locked} />
                </div>
              ) : (
                <button
                  type="button"
                  onClick={() => toggleSide("open")}
                  aria-label="Show the conversation panel"
                  className="fixed right-0 top-1/3 z-30 flex flex-col items-center gap-2 rounded-l-md border border-r-0 bg-background px-1.5 py-3 text-xs shadow-md hover:bg-muted"
                >
                  <PanelRightOpen className="size-4" />
                  <span className="[writing-mode:vertical-rl]">Conversation and sources</span>
                </button>
              )}
            </div>
          );
        })()}
        </fieldset>
        <Timeline events={req.timeline} />
      </div>
    </NameCheckProvider>
  );
}
