// The models that a change to a spec reaches (D193): one line for each column that goes away, gets a new name or a new
// type, and is used by a model. Core finds them in the lineage; this only says it in words.
import type { ColumnImpact } from "@/api";
import { Mono } from "@/components/page";
import { href } from "@/router";

const SHOWN = 4;

function what(c: ColumnImpact) {
  const name = <Mono className="text-xs">{c.column}</Mono>;
  if (c.change === "removed") return <>{name} goes away</>;
  const to = <Mono className="text-xs">{c.to}</Mono>;
  return c.change === "renamed" ? <>{name} becomes {to}</> : <>{name} gets the type {to}</>;
}

/** What a model does with the column: the columns it makes from it, or that the column decides its rows. */
export function useOf(m: ColumnImpact["models"][number]): string {
  const more = m.columns.length > SHOWN ? ` and ${m.columns.length - SHOWN} more` : "";
  const made = m.columns.length ? `in ${m.columns.slice(0, SHOWN).join(", ")}${more}` : "";
  const rows = m.rows.length ? "to decide its rows" : "";
  return [made, rows].filter(Boolean).join(", and ");
}

export function ImpactList({ domain, impact }: { domain: string; impact: ColumnImpact[] }) {
  if (!impact.length) return null;
  return (
    <div className="mt-3 border-t pt-2" data-testid="impact">
      <div className="text-xs font-medium">Models that use these columns</div>
      <ul className="mt-1 space-y-2 text-xs">
        {impact.map((c) => (
          <li key={`${c.table}.${c.column}`}>
            {what(c)}
            <ul className="mt-0.5 list-disc space-y-0.5 pl-4">
              {c.models.map((m) => (
                <li key={m.model}>
                  <a href={href.model(domain, m.model)} className="font-mono">{m.model}</a>
                  {m.status === "draft" && " (draft)"} uses it {useOf(m)}
                </li>
              ))}
              {c.unclear.map((m) => (
                <li key={m}>
                  <a href={href.model(domain, m)} className="font-mono">{m}</a> may use it. PRISM cannot follow its SQL.
                </li>
              ))}
            </ul>
          </li>
        ))}
      </ul>
      <div className="mt-2 text-xs">Change these models too, or they stop working or give other results.</div>
    </div>
  );
}
