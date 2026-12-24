// Requests (D134): every model build or change starts here as a request. The originator describes the need in
// their own words (or starts from a Jira story); the request agent drafts the intent and asks what it needs.
import { useState, type KeyboardEvent } from "react";
import { useQuery } from "@tanstack/react-query";
import { ClipboardList, Search, Sparkles, Ticket, X } from "lucide-react";
import { Callout, EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { href } from "@/router";
import { accessApi } from "@/pages/AccessSettings";
import { REQUEST_TYPE_LABEL, requestsApi, type RequestListItem, type RequestStage, type RequestType, type StoryHit } from "@/requestsApi";

/** Stages handed to a named person (D152); with no one named, anyone allowed can take them. */
const HAND_OFF: string[] = ["intent_review", "spec", "plan", "build", "verify", "review"];

export const STAGE_TONE: Record<RequestStage, "info" | "warn" | "good" | "muted"> = {
  capture: "info",
  intent_review: "warn",
  spec: "warn",
  plan: "muted",
  build: "muted",
  verify: "muted",
  review: "warn",
  live: "good",
};

function StoryPicker({ onPick }: { onPick: (story: StoryHit) => void }) {
  const [q, setQ] = useState("");
  const stories = useQuery({ queryKey: ["work-items", "stories", q], queryFn: () => requestsApi.stories(q), retry: false });
  return (
    <div className="space-y-2 rounded-md border bg-muted/30 p-3">
      <div className="relative">
        <Search className="absolute left-2.5 top-2.5 size-4 text-muted-foreground" />
        <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search Jira by key or words" aria-label="Search Jira stories" className="pl-8" />
      </div>
      <ErrorState error={stories.error} stripStatus />
      <ul className="max-h-48 space-y-1 overflow-y-auto" aria-label="Jira stories">
        {(stories.data ?? []).map((s) => (
          <li key={s.key}>
            <button
              type="button"
              className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left text-sm hover:bg-accent"
              onClick={() => onPick(s)}
            >
              <Mono className="text-xs">{s.key}</Mono>
              <span className="min-w-0 flex-1 truncate">{s.summary}</span>
              <Badge tone="outline">{s.status}</Badge>
            </button>
          </li>
        ))}
        {stories.data && stories.data.length === 0 && <li className="px-2 text-sm text-muted-foreground">No stories match.</li>}
      </ul>
    </div>
  );
}

function StartBox({ domain, model, story: startStory }: { domain: string; model: string | null; story: string | null }) {
  const [text, setText] = useState("");
  const [story, setStory] = useState<StoryHit | null>(startStory ? { key: startStory, summary: "", status: "" } : null);
  const [picking, setPicking] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [kind, setKind] = useState<RequestType>(model ? "change" : "new_asset");
  // The types an admin or governance lead switched on, with what each is for (D170). If Access cannot be read,
  // every type shows and PRISM still refuses one that is off.
  const access = useQuery({ queryKey: ["settings", "access"], queryFn: accessApi.view, retry: false });
  const fits: RequestType[] = model ? ["change", "minor_fix", "emergency"] : ["new_asset"];
  const types = fits.filter((k) => access.data?.request_types.find((t) => t.id === k)?.enabled ?? true);
  const useFor = access.data?.request_types.find((t) => t.id === kind)?.use_for;
  const ready = !!text.trim() || !!story;

  const start = async () => {
    if (!ready || busy) return;
    setBusy(true);
    setError(null);
    try {
      const req = await requestsApi.create(domain, { text: text.trim(), model, story: story?.key ?? null, type: kind });
      window.location.hash = href.request(domain, req.id);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void start();
    }
  };

  return (
    <Card className="space-y-3 p-4" data-tour="ask">
      <div className="flex items-start gap-3">
        <Sparkles className="mt-2 size-5 shrink-0 text-primary" />
        <div className="min-w-0 flex-1 space-y-2">
          <Textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKey}
            rows={3}
            className="min-h-16 resize-y text-sm"
            aria-label="Describe the need"
            placeholder={
              model
                ? `What should change in ${model}, and why? In your own words.`
                : "What do you need, and who needs it? Use your own words. For example: Finance needs settled totals per merchant per day, to match payouts each morning."
            }
          />
          {story && (
            <div className="flex items-center gap-2 text-sm">
              <Ticket className="size-4 text-primary" /> Starts from <Mono className="text-xs">{story.key}</Mono>
              {story.summary && <span className="text-muted-foreground">{story.summary}</span>}
              <Button variant="ghost" size="icon" aria-label="Remove the story" onClick={() => setStory(null)}>
                <X />
              </Button>
            </div>
          )}
          {picking && (
            <StoryPicker
              onPick={(s) => {
                setStory(s);
                setPicking(false);
              }}
            />
          )}
          <ErrorState error={error} stripStatus />
          <div className="flex flex-wrap items-center gap-2">
            <Label htmlFor="request-type" className="text-xs">
              Type
            </Label>
            <NativeSelect id="request-type" value={kind} onChange={(e) => setKind(e.target.value as RequestType)} className="h-8 w-40">
              {types.map((k) => (
                <option key={k} value={k}>
                  {REQUEST_TYPE_LABEL[k]}
                </option>
              ))}
            </NativeSelect>
            {useFor && types.length > 1 && (
              <span className="text-xs text-muted-foreground" aria-label="What this type is for">
                {useFor}
              </span>
            )}
            <Button size="sm" onClick={start} disabled={!ready || busy}>
              <Sparkles /> {busy ? "The agent is reading…" : "Start request"}
            </Button>
            <Button size="sm" variant="outline" onClick={() => setPicking((p) => !p)}>
              <Ticket /> {picking ? "Close Jira" : "Start from Jira"}
            </Button>
            <span className="text-xs text-muted-foreground">
              The agent writes intent.md and asks only the questions that matter. You correct it. You can add notes or Confluence pages on the next page.
            </span>
          </div>
        </div>
      </div>
    </Card>
  );
}

function RequestRow({ domain, r }: { domain: string; r: RequestListItem }) {
  const open = () => (window.location.hash = href.request(domain, r.id));
  return (
    <TableRow className="cursor-pointer" onClick={open}>
      <TableCell>
        <a href={href.request(domain, r.id)} className="font-mono text-xs" onClick={(e) => e.stopPropagation()}>
          {r.id}
        </a>
        {r.archived && (
          <Badge tone="muted" className="ml-1">
            archived
          </Badge>
        )}
      </TableCell>
      <TableCell className="max-w-md">
        <div className="truncate font-medium">{r.title}</div>
        <div className="text-xs text-muted-foreground">
          {r.type && r.type !== "change" && r.type !== "new_asset" && <Badge tone={r.type === "emergency" ? "bad" : "outline"} className="mr-1">{REQUEST_TYPE_LABEL[r.type]}</Badge>}
          {r.model ? `Change to ${r.model}` : `New ${r.layer ?? ""} model ${r.model_name ?? ""}`}
          {r.jira && ` · ${r.jira}`}
          {r.late_review && !r.late_review.done && <span className="ml-1 text-warning">· review due {formatTime(r.late_review.due)}</span>}
        </div>
      </TableCell>
      <TableCell>
        <Badge tone={STAGE_TONE[r.stage]}>{r.stage_title}</Badge>
      </TableCell>
      <TableCell className="text-sm" aria-label={`${r.id} waiting for`}>
        {r.waiting_for ?? (HAND_OFF.includes(r.stage) ? <span className="text-xs text-muted-foreground">Anyone allowed</span> : null)}
      </TableCell>
      <TableCell className="text-xs text-muted-foreground">
        {r.open_questions > 0 && <div>{r.open_questions} open question{r.open_questions === 1 ? "" : "s"}</div>}
        {r.open_flags > 0 && <div className="text-warning">{r.open_flags} flag{r.open_flags === 1 ? "" : "s"} to clear</div>}
        {!r.open_questions && !r.open_flags && "Nothing open"}
      </TableCell>
      <TableCell className="text-sm">{r.created_by}</TableCell>
      <TableCell className="text-xs text-muted-foreground">{formatTime(r.updated ?? r.created)}</TableCell>
    </TableRow>
  );
}

/** A domain's requests and the box that starts one (D134). */
export function RequestsPage({ domain, model = null, story = null }: { domain: string; model?: string | null; story?: string | null }) {
  const list = useQuery({ queryKey: ["requests", domain, model], queryFn: () => requestsApi.list(domain, model) });
  const [showArchived, setShowArchived] = useState(false);
  const archived = list.data?.filter((r) => r.archived).length ?? 0;
  const rows = list.data?.filter((r) => showArchived || !r.archived);
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={domain}
        title={model ? `Change ${model}` : "Requests"}
        description="Ask for a new model, or a change to one, in your own words. The agent writes each file (intent, spec, plan), builds the model and tests it. People correct and accept each step. Someone who did not write it gives the final approval. PRISM keeps every version with who wrote it and when."
        actions={
          model ? (
            <Button variant="outline" size="sm" asChild>
              <a href={href.requests(domain)} className="hover:no-underline">
                All requests
              </a>
            </Button>
          ) : undefined
        }
      />
      <StartBox domain={domain} model={model} story={story} />
      <ErrorState error={list.error} />
      {!list.data && !list.error ? (
        <PageSkeleton />
      ) : list.data && list.data.length === 0 ? (
        <EmptyState icon={<ClipboardList />} title={model ? `No requests for ${model} yet` : "No requests yet"}>
          Describe a need above, or start from a Jira story.
        </EmptyState>
      ) : (
        <Card>
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead className="w-24">Request</TableHead>
                <TableHead>Title</TableHead>
                <TableHead>Stage</TableHead>
                <TableHead>Waiting for</TableHead>
                <TableHead>Open</TableHead>
                <TableHead>Asked by</TableHead>
                <TableHead>Updated</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>{rows?.map((r) => <RequestRow key={r.id} domain={domain} r={r} />)}</TableBody>
          </Table>
          {archived > 0 && (
            <div className="border-t p-2 text-xs">
              <Button size="sm" variant="ghost" onClick={() => setShowArchived(!showArchived)}>
                {showArchived ? "Hide archived requests" : `Show ${archived} archived ${archived === 1 ? "request" : "requests"}`}
              </Button>
            </div>
          )}
        </Card>
      )}
      {!model && (
        <Callout tone="info" icon={<Sparkles />} title="Small change? Use Quick draft on the Models page.">
          A request is for work where people must agree on what is needed first. A one-line fix can go straight to a model draft.
        </Callout>
      )}
    </div>
  );
}
