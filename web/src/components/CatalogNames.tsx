// Catalog names a reviewer can check (D160). A flag or spec.md names tables and columns the agent read from the
// catalog; each name that PRISM knows becomes a chip, and a click opens a side panel with the columns and types,
// where rows were loaded, a few masked sample rows and links to query the table.
import { createContext, useContext, useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { Database, Search, X } from "lucide-react";
import { api, type CatalogCard, type PickableInput } from "@/api";
import { CodeRenderer } from "@/components/Markdown";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { formatTime } from "@/format";
import { cn } from "@/lib/utils";
import { href } from "@/router";

export interface NameHit {
  ref: string;
  column?: string;
}

const NAME = /^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)?$/;

/** Find what a `name` stands for: a catalog table, table.column, or a column of a table (the request's own inputs
 * first). `near` maps names the text itself ties to a table ("`amount` column in `adyen_received_payments`"). */
export function resolveName(token: string, items: PickableInput[], inputs: string[], near: Record<string, string> = {}): NameHit | null {
  const t = token.trim();
  if (!NAME.test(t)) return null;
  const refs = new Set(items.map((i) => i.ref));
  const [a, b] = t.split(".");
  if (b) return refs.has(a) ? { ref: a, column: b } : null;
  if (refs.has(a)) return { ref: a };
  if (near[a] && refs.has(near[a])) return { ref: near[a], column: a };
  const owners = items.filter((i) => i.columns.some((c) => c.name === a));
  if (!owners.length) return null;
  return { ref: (owners.find((o) => inputs.includes(o.ref)) ?? owners[0]).ref, column: a };
}

/** Names a sentence ties to one table: "`x` column in `t`", "`x` in `t`". */
export function nearNames(text: string): Record<string, string> {
  const out: Record<string, string> = {};
  for (const m of text.matchAll(/`([a-z][a-z0-9_]*)`\s+(?:column\s+)?(?:in|of|from)\s+`([a-z][a-z0-9_]*)`/g)) out[m[1]] = m[2];
  return out;
}

const OpenCard = createContext<{ items: PickableInput[]; inputs: string[]; open: (hit: NameHit) => void } | null>(null);

function NameChip({ text, hit }: { text: string; hit: NameHit }) {
  const ctx = useContext(OpenCard);
  return (
    <button
      type="button"
      onClick={() => ctx?.open(hit)}
      className="rounded border border-primary/30 bg-info-soft px-1 font-mono text-[0.85em] text-primary underline decoration-dotted underline-offset-2 hover:bg-primary/10"
      title={hit.column ? `Check column ${hit.column} in ${hit.ref}` : `Check ${hit.ref}`}
      aria-label={`Check ${text}`}
    >
      {text}
    </button>
  );
}

/** Plain text with `names` (a flag's sentence): each name PRISM knows is a chip. */
export function CheckableText({ text }: { text: string }) {
  const ctx = useContext(OpenCard);
  const near = nearNames(text);
  const parts = text.split(/(`[^`]+`)/g);
  return (
    <>
      {parts.map((p, n) => {
        if (!(p.startsWith("`") && p.endsWith("`") && p.length > 2)) return p;
        const name = p.slice(1, -1);
        const hit = ctx ? resolveName(name, ctx.items, ctx.inputs, near) : null;
        return hit ? <NameChip key={n} text={name} hit={hit} /> : (
          <code key={n} className="rounded bg-muted px-1 font-mono text-[0.85em]">{name}</code>
        );
      })}
    </>
  );
}

/** Wrap a request page: names in Markdown and in CheckableText become chips, and the panel opens beside the page. */
export function NameCheckProvider({ domain, inputs, children }: { domain: string; inputs: string[]; children: ReactNode }) {
  const [hit, setHit] = useState<NameHit | null>(null);
  const catalog = useQuery({ queryKey: ["model-inputs", domain], queryFn: () => api.modelInputs(domain), staleTime: 30_000 });
  const items = [...(catalog.data?.objects ?? []), ...(catalog.data?.models ?? [])];
  const render = (text: string) => {
    const found = resolveName(text, items, inputs);
    return found ? <NameChip text={text} hit={found} /> : null;
  };
  return (
    <OpenCard.Provider value={{ items, inputs, open: setHit }}>
      <CodeRenderer.Provider value={render}>
        {children}
        {hit && <NamePanel domain={domain} hit={hit} onOpen={setHit} onClose={() => setHit(null)} />}
      </CodeRenderer.Provider>
    </OpenCard.Provider>
  );
}

const DATA_NOTE: Record<string, string> = {
  datalake: "Rows are loaded.",
  base: "The model has run.",
  synthetic: "No rows loaded yet. Checks use made-up sample rows.",
  preview: "The model has not run yet.",
};

function NamePanel({ domain, hit, onOpen, onClose }: { domain: string; hit: NameHit; onOpen: (h: NameHit) => void; onClose: () => void }) {
  const card = useQuery({
    queryKey: ["catalog-card", domain, hit.ref, hit.column ?? null],
    queryFn: () => api.catalogCard(domain, hit.ref, hit.column),
  });
  const c: CatalogCard | undefined = card.data;
  return (
    <aside
      className="fixed inset-y-0 right-0 z-50 flex w-full max-w-md flex-col border-l bg-card shadow-xl"
      role="dialog"
      aria-label={`Check ${hit.ref}`}
    >
      <div className="flex items-start justify-between gap-2 border-b p-4">
        <div className="min-w-0 space-y-1">
          <div className="flex items-center gap-2 font-mono text-sm font-semibold">
            <Database className="size-4 shrink-0 text-primary" /> <span className="truncate">{hit.ref}</span>
          </div>
          {c?.found && (
            <div className="text-xs text-muted-foreground">
              {c.kind === "model" ? c.system : `Source system ${c.system}, ${c.connector}`}
            </div>
          )}
        </div>
        <Button size="sm" variant="ghost" onClick={onClose} aria-label="Close">
          <X />
        </Button>
      </div>
      <div className="min-h-0 flex-1 space-y-4 overflow-y-auto p-4 text-sm">
        {card.isLoading && <p className="text-muted-foreground">Looking it up…</p>}
        {card.isError && <p className="text-danger">PRISM could not look this up. Try again.</p>}
        {c && !c.found && (
          <div className="space-y-2">
            <p>
              <strong>{c.ref}</strong> is not in this domain's catalog.
            </p>
            {!!c.closest?.length && (
              <p>
                Did you mean:{" "}
                {c.closest.map((n) => (
                  <Button key={n} size="sm" variant="outline" className="mr-1 font-mono" onClick={() => onOpen({ ref: n })}>
                    {n}
                  </Button>
                ))}
              </p>
            )}
          </div>
        )}
        {c?.found && (
          <>
            {c.description && <p className="text-muted-foreground">{c.description}</p>}
            {c.column && (
              <div
                className={cn("rounded-md border p-2", c.column.found ? "border-success/30 bg-success-soft" : "border-warning/30 bg-warning-soft")}
                aria-label="Column check"
              >
                {c.column.found ? (
                  <>
                    Column <code className="font-mono">{c.column.name}</code> is in {c.ref}.
                  </>
                ) : (
                  <>
                    {c.ref} has no column <code className="font-mono">{c.column.name}</code>.
                    {c.column.closest.length > 0 && (
                      <>
                        {" "}Closest: {c.column.closest.map((n) => <code key={n} className="mr-1 font-mono">{n}</code>)}
                      </>
                    )}
                  </>
                )}
              </div>
            )}
            <section className="space-y-1">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">Where the rows are</h4>
              {c.loads && c.loads.length > 0 ? (
                <ul className="space-y-1">
                  {c.loads.map((l) => (
                    <li key={l.engine} className="flex flex-wrap items-center gap-2">
                      <Badge tone="good">{l.engine === "spark" ? "Spark" : "Local"} engine</Badge>
                      <span>datalake, last load {formatTime(l.time)}</span>
                      {l.file && <span className="truncate text-xs text-muted-foreground">{l.file}</span>}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="text-muted-foreground">{DATA_NOTE[c.data ?? ""] ?? c.data}</p>
              )}
            </section>
            <section className="space-y-1">
              <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Columns ({c.columns?.length ?? 0})
              </h4>
              <table className="w-full text-left text-xs" aria-label="Columns">
                <tbody>
                  {(c.columns ?? []).map((col) => (
                    <tr
                      key={col.name}
                      className={cn(
                        "border-b last:border-0",
                        (col.name === c.column?.name || c.column?.closest.includes(col.name)) && "bg-info-soft",
                      )}
                    >
                      <td className="py-0.5 pr-2 font-mono">
                        {col.name}
                        {c.key?.includes(col.name) && <span className="ml-1 text-muted-foreground">(key)</span>}
                      </td>
                      <td className="py-0.5 text-muted-foreground">{col.type || "not given"}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </section>
            {c.sample && (
              <section className="space-y-1">
                <h4 className="text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                  Sample rows ({c.sample.rows.length} of {c.sample.total}, {c.sample.engine === "spark" ? "Spark" : "local"} datalake)
                </h4>
                {c.sample.masked.length > 0 && (
                  <p className="text-xs text-muted-foreground">Masked: {c.sample.masked.join(", ")}.</p>
                )}
                <div className="max-h-64 overflow-auto rounded border">
                  <table className="text-left text-xs" aria-label="Sample rows">
                    <thead>
                      <tr className="border-b bg-muted/50">
                        {c.sample.columns.map((h) => <th key={h} className="px-2 py-1 font-mono font-medium">{h}</th>)}
                      </tr>
                    </thead>
                    <tbody>
                      {c.sample.rows.map((r, n) => (
                        <tr key={n} className="border-b last:border-0">
                          {c.sample!.columns.map((h) => (
                            <td key={h} className="max-w-48 truncate whitespace-nowrap px-2 py-0.5" title={String(r[h] ?? "")}>
                              {String(r[h] ?? "")}
                            </td>
                          ))}
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            )}
          </>
        )}
      </div>
      {c?.found && (
        <div className="flex flex-wrap gap-2 border-t p-4">
          <a
            className="inline-flex items-center gap-1 text-sm"
            href={href.query(domain, c.kind === "model" ? { model: c.ref } : { object: c.ref, layer: "datalake" })}
          >
            <Search className="size-4" /> Open in query
          </a>
          <a className="text-sm" href={c.kind === "model" ? href.model(domain, c.ref) : href.object(domain, c.ref)}>
            Open the {c.kind === "model" ? "model" : "object"} page
          </a>
        </div>
      )}
    </aside>
  );
}
