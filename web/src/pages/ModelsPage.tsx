import { useMemo, useState, type KeyboardEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ClipboardList, Copy, FileInput, Layers, MoreHorizontal, Play, Plus, Search, Sparkles, SquareTerminal, Trash2, X } from "lucide-react";
import { api, type ModelListItem } from "@/api";
import { Callout, EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import { Checkbox, Input, NativeSelect, Textarea } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { cn } from "@/lib/utils";
import { useModels } from "@/queries";
import { requestsApi } from "@/requestsApi";
import { href } from "@/router";

export const MODEL_STATUS: Record<string, { label: string; tone: "good" | "warn" | "muted" | "info" }> = {
  draft: { label: "Draft", tone: "warn" },
  published: { label: "Published", tone: "good" },
  baseline: { label: "In repo", tone: "info" },
};

/** Model layers (D50, D94, D132): what each is for, shown in the header and the side bar. */
export const MODEL_LAYERS: { value: string; label: string; title: string; description: string }[] = [
  { value: "base", label: "Base", title: "Base models", description: "Cleaned, conformed tables built from datalake objects." },
  { value: "master", label: "Master", title: "Master models", description: "One golden record per business entity, merged across sources." },
  { value: "mart", label: "Mart", title: "Mart models", description: "Facts and dimensions at a stated grain, ready for reporting." },
];

const errorText = (e: unknown) => (e instanceof Error ? e.message : String(e)).replace(/^\d+: /, "");

/** A free name for a copy: <model>_copy, then <model>_copy_2 and so on. */
export function copyName(model: string, taken: string[]): string {
  const base = `${model}_copy`;
  if (!taken.includes(base)) return base;
  for (let i = 2; ; i++) if (!taken.includes(`${base}_${i}`)) return `${base}_${i}`;
}

/** "Describe what you need" (D132): the agent drafts first, so a new model can start from words, not a form. */
function AskBox({ domain, layer }: { domain: string; layer: string | null }) {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  // A request follows the delivery stages (D134); Quick draft opens a model draft straight away for small changes.
  const start = async () => {
    if (!text.trim() || busy) return;
    setBusy(true);
    setError(null);
    try {
      const req = await requestsApi.create(domain, { text: text.trim(), layer });
      window.location.hash = href.request(domain, req.id);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const quick = () => {
    if (!text.trim()) return;
    window.location.hash = href.model(domain, "new", { layer, prompt: text.trim() });
  };
  const onKey = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault();
      void start();
    }
  };
  return (
    <Card className="p-4">
      <div className="flex items-start gap-3">
        <Sparkles className="mt-2 size-5 shrink-0 text-primary" />
        <div className="min-w-0 flex-1 space-y-2">
          <Textarea
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={onKey}
            rows={2}
            className="min-h-12 resize-y text-sm"
            placeholder="Describe what you need, in your own words. For example: one row per merchant per day with settled, refunded and fee totals."
            aria-label="Describe what you need"
          />
          <ErrorState error={error} stripStatus />
          <div className="flex flex-wrap items-center gap-2">
            <Button size="sm" onClick={start} disabled={!text.trim() || busy}>
              <ClipboardList /> {busy ? "The agent is reading…" : "Start a request"}
            </Button>
            <Button size="sm" variant="outline" onClick={quick} disabled={!text.trim()}>
              <Sparkles /> Quick draft
            </Button>
            <span className="text-xs text-muted-foreground">
              A request: the agent drafts the intent and spec for review, then the model. Quick draft opens a new {layer ? `${layer} ` : ""}model
              straight away, for small changes.
            </span>
          </div>
        </div>
      </div>
    </Card>
  );
}

type Pending = { action: "delete"; models: ModelListItem[] } | null;

/** Base, master and mart models of a domain (D50, D132). Onboarding ends at the datalake; models are built here. */
export function ModelsPage({ domain, layer = null }: { domain: string; layer?: string | null }) {
  const qc = useQueryClient();
  const models = useModels(domain);
  const [status, setStatus] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [pending, setPending] = useState<Pending>(null);
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<{ tone: "good" | "bad" | "warn"; title: string; lines: string[] } | null>(null);

  const layerInfo = MODEL_LAYERS.find((l) => l.value === layer);
  const all = models.data ?? [];
  const shown = useMemo(() => {
    const q = search.trim().toLowerCase();
    return all.filter(
      (m) =>
        (!layer || m.layer === layer) &&
        (!status || m.status === status) &&
        (!q || m.model.includes(q) || (m.description ?? "").toLowerCase().includes(q) || m.inputs.some((i) => i.includes(q))),
    );
  }, [all, layer, status, search]);
  const chosen = shown.filter((m) => selected.has(m.model));
  const allShownChosen = shown.length > 0 && chosen.length === shown.length;

  const toggle = (name: string) =>
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  const toggleAll = () => setSelected(allShownChosen ? new Set() : new Set(shown.map((m) => m.model)));
  const refresh = () => qc.invalidateQueries({ queryKey: ["models", domain] }).then(() => qc.invalidateQueries({ queryKey: ["domain", domain, "sidebar"] }));

  const runMany = async (list: ModelListItem[]) => {
    setBusy(true);
    setResult(null);
    const lines: string[] = [];
    let failed = 0;
    for (const m of list) {
      try {
        const run = await api.runModel(domain, m.model);
        if (run.status !== "passed") failed++;
        lines.push(`${m.model}: ${run.message}`);
      } catch (e) {
        failed++;
        lines.push(`${m.model}: ${errorText(e)}`);
      }
    }
    setBusy(false);
    setResult({ tone: failed ? "bad" : "good", title: failed ? `${failed} of ${list.length} runs failed` : `Ran ${list.length} model${list.length === 1 ? "" : "s"}`, lines });
    refresh();
  };

  const deleteMany = async (list: ModelListItem[]) => {
    setBusy(true);
    const lines: string[] = [];
    const done: string[] = [];
    for (const m of list) {
      try {
        const out = await api.deleteModel(domain, m.model);
        done.push(m.model);
        lines.push(out.hidden_in_workspace ? `${m.model}: hidden in this workspace (it lives in the repo)` : `${m.model}: deleted`);
      } catch (e) {
        lines.push(`${m.model}: ${errorText(e)}`);
      }
    }
    setBusy(false);
    setPending(null);
    setSelected((prev) => new Set([...prev].filter((n) => !done.includes(n))));
    const refused = list.length - done.length;
    setResult({
      tone: refused ? (done.length ? "warn" : "bad") : "good",
      title: refused ? `Deleted ${done.length} of ${list.length}; ${refused} refused` : `Deleted ${done.length} model${done.length === 1 ? "" : "s"}`,
      lines,
    });
    refresh();
  };

  const duplicate = async (m: ModelListItem) => {
    try {
      const detail = await api.model(domain, m.model);
      const name = copyName(m.model, all.map((x) => x.model));
      await api.saveModel(domain, name, { ...detail.spec, model: name, description: detail.spec.description ? `Copy of ${m.model}: ${detail.spec.description}` : `Copy of ${m.model}` });
      await refresh();
      window.location.hash = href.model(domain, name);
    } catch (e) {
      setResult({ tone: "bad", title: `Could not duplicate ${m.model}`, lines: [errorText(e)] });
    }
  };

  if (models.isLoading) return <PageSkeleton />;
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Models"
        title={layerInfo?.title ?? "Models"}
        description={
          layerInfo
            ? `${layerInfo.description} Describe what you need and the agent drafts it, or design it in steps or SQL; preview on the inputs' test data and run it locally.`
            : "A model builds a base, master or mart table from catalog objects and other models. Describe what you need and the agent drafts it, or design it in steps or SQL; preview on the inputs' test data and run it locally."
        }
        actions={
          <>
            <Button variant="outline" asChild>
              <a href={href.modelImport(domain)} className="hover:no-underline" title="Turn an existing PySpark or SQL job into a draft multi-step model">
                <FileInput /> Import existing job
              </a>
            </Button>
            <Button variant="outline" asChild>
              <a href={href.model(domain, "new", { layer })} className="hover:no-underline">
                <Plus /> New model
              </a>
            </Button>
          </>
        }
      />
      <AskBox domain={domain} layer={layer} />
      <ErrorState error={models.error} />

      {all.length > 0 && (
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex rounded-md border p-0.5" role="tablist" aria-label="Layer">
            {[{ value: null as string | null, label: "All" }, ...MODEL_LAYERS].map((l) => {
              const count = l.value ? all.filter((m) => m.layer === l.value).length : all.length;
              return (
                <a
                  key={l.label}
                  href={href.models(domain, l.value)}
                  role="tab"
                  aria-selected={layer === l.value}
                  className={cn(
                    "rounded px-2.5 py-1 text-xs font-medium hover:no-underline",
                    layer === l.value ? "bg-accent text-foreground" : "text-muted-foreground hover:text-foreground",
                  )}
                >
                  {l.label} <span className="tabular-nums text-muted-foreground">{count}</span>
                </a>
              );
            })}
          </div>
          <NativeSelect value={status} onChange={(e) => setStatus(e.target.value)} className="h-8 w-40 text-xs" aria-label="Status">
            <option value="">Any status</option>
            <option value="draft">Draft</option>
            <option value="published">Published</option>
            <option value="baseline">In repo</option>
          </NativeSelect>
          <div className="relative">
            <Search className="pointer-events-none absolute left-2 top-2 size-4 text-muted-foreground" />
            <Input value={search} onChange={(e) => setSearch(e.target.value)} placeholder="Search name, description or input" className="h-8 w-72 pl-8 text-xs" aria-label="Search models" />
          </div>
        </div>
      )}

      {chosen.length > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded-lg border bg-muted/50 px-3 py-2 text-sm" role="toolbar" aria-label="Selected models">
          <span className="font-medium">{chosen.length} selected</span>
          <Button size="sm" variant="outline" onClick={() => runMany(chosen)} disabled={busy}>
            <Play /> Run
          </Button>
          <Button size="sm" variant="outline" className="text-danger" onClick={() => setPending({ action: "delete", models: chosen })} disabled={busy}>
            <Trash2 /> Delete
          </Button>
          <Button size="sm" variant="ghost" onClick={() => setSelected(new Set())} disabled={busy}>
            <X /> Clear
          </Button>
        </div>
      )}

      {pending && (
        <Callout
          tone="bad"
          icon={<Trash2 />}
          title={`Delete ${pending.models.length === 1 ? pending.models[0].model : `${pending.models.length} models`}?`}
          action={
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={() => setPending(null)} disabled={busy}>Cancel</Button>
              <Button variant="destructive" size="sm" onClick={() => deleteMany(pending.models)} disabled={busy}>
                {busy ? "Deleting…" : pending.models.length === 1 ? "Delete model" : `Delete ${pending.models.length} models`}
              </Button>
            </div>
          }
        >
          <div className="space-y-1">
            {pending.models.length > 1 && <p className="font-mono text-xs">{pending.models.map((m) => m.model).join(", ")}</p>}
            <p>The draft, the published copy and the run history are removed. The output table is left as it is.</p>
            {pending.models.some((m) => m.status === "baseline") && (
              <p>
                Models marked In repo come from specs/: they are hidden in this workspace only, and Reset local data brings them back. Removing one from a
                domain repo is a publish pull request.
              </p>
            )}
            <p>A model that another model or a workflow reads is refused, with the reader named.</p>
          </div>
        </Callout>
      )}

      {result && (
        <Callout tone={result.tone} icon={result.tone === "good" ? <Layers /> : <Trash2 />} title={result.title} action={<Button size="icon" variant="ghost" onClick={() => setResult(null)} aria-label="Dismiss"><X /></Button>}>
          <ul className="space-y-0.5 text-xs">{result.lines.map((l) => <li key={l}>{l}</li>)}</ul>
        </Callout>
      )}

      {models.data && all.length === 0 && (
        <EmptyState title="No models yet" icon={<Layers />}>
          Describe what you need above, or pick the source objects a base table needs and define how they join.
        </EmptyState>
      )}
      {all.length > 0 && shown.length === 0 && (
        <EmptyState title="No models match" icon={<Search />}>
          {layerInfo ? `No ${layerInfo.value} models${status || search ? " match these filters" : " yet"}. Describe one above to start.` : "Clear the filters to see every model."}
        </EmptyState>
      )}
      {shown.length > 0 && (
        <Card className="overflow-hidden p-0">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="w-10">
                  <Checkbox
                    checked={allShownChosen}
                    ref={(el) => {
                      if (el) el.indeterminate = chosen.length > 0 && !allShownChosen;
                    }}
                    onChange={toggleAll}
                    aria-label="Select all models"
                  />
                </TableHead>
                <TableHead>Model</TableHead>
                <TableHead>Layer</TableHead>
                <TableHead>Inputs</TableHead>
                <TableHead>Built with</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Last run</TableHead>
                <TableHead className="w-10"><span className="sr-only">Actions</span></TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.map((m) => (
                <TableRow
                  key={m.model}
                  className={cn("cursor-pointer", selected.has(m.model) && "bg-accent/50")}
                  onClick={() => (window.location.hash = href.model(domain, m.model))}
                  aria-selected={selected.has(m.model)}
                >
                  <TableCell onClick={(e) => e.stopPropagation()}>
                    <Checkbox checked={selected.has(m.model)} onChange={() => toggle(m.model)} aria-label={`Select ${m.model}`} />
                  </TableCell>
                  <TableCell className="max-w-80">
                    <a href={href.model(domain, m.model)} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">
                      {m.model}
                    </a>
                    {m.description && <div className="mt-0.5 line-clamp-1 text-xs text-muted-foreground" title={m.description}>{m.description}</div>}
                  </TableCell>
                  <TableCell>
                    <Badge tone="outline" className="capitalize">{m.layer}</Badge>
                  </TableCell>
                  <TableCell className="max-w-72">
                    <div className="flex flex-wrap gap-1">
                      {m.inputs.map((i) => (
                        <Mono key={i} className="rounded bg-muted px-1.5 py-0.5 text-xs">{i}</Mono>
                      ))}
                    </div>
                  </TableCell>
                  <TableCell className="text-sm">{m.mode === "sql" ? "SQL" : m.mode === "steps" ? "Steps" : "Visual mapping"}</TableCell>
                  <TableCell>
                    <Badge tone={MODEL_STATUS[m.status]?.tone ?? "muted"}>{MODEL_STATUS[m.status]?.label ?? m.status}</Badge>
                  </TableCell>
                  <TableCell>
                    {m.last_run ? (
                      <>
                        <Badge tone={m.last_run.status === "passed" ? "good" : "bad"}>{m.last_run.status}</Badge>
                        <div className="mt-1 text-xs text-muted-foreground">
                          {m.last_run.rows_out} rows · {formatTime(m.last_run.finished)}
                        </div>
                      </>
                    ) : (
                      <span className="text-xs text-muted-foreground">Never run</span>
                    )}
                  </TableCell>
                  <TableCell onClick={(e) => e.stopPropagation()}>
                    <DropdownMenu>
                      <DropdownMenuTrigger asChild>
                        <Button size="icon" variant="ghost" aria-label={`Actions for ${m.model}`}><MoreHorizontal /></Button>
                      </DropdownMenuTrigger>
                      <DropdownMenuContent align="end">
                        <DropdownMenuItem onSelect={() => (window.location.hash = href.model(domain, m.model))}><Layers /> Open</DropdownMenuItem>
                        <DropdownMenuItem onSelect={() => runMany([m])} disabled={busy}><Play /> Run now</DropdownMenuItem>
                        <DropdownMenuItem onSelect={() => duplicate(m)}><Copy /> Duplicate</DropdownMenuItem>
                        <DropdownMenuItem onSelect={() => (window.location.hash = href.query(domain, { model: m.model }))}><SquareTerminal /> Query output</DropdownMenuItem>
                        <DropdownMenuSeparator />
                        <DropdownMenuItem className="text-danger" onSelect={() => setPending({ action: "delete", models: [m] })}><Trash2 /> Delete</DropdownMenuItem>
                      </DropdownMenuContent>
                    </DropdownMenu>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      )}
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Sparkles className="size-3.5" /> Inputs with no loaded data use a seeded synthetic sample made from their spec, so every
        object can be modelled before its connector runs.
      </p>
    </div>
  );
}
