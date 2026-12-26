// Ctrl+K (Cmd+K on macOS): find domains, source systems, objects and columns, or run an action (D42). With nothing
// typed it lists the objects recently opened in this browser, which left the side menu (D157).
// Hand-built on plain elements so it needs no new dependency.
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Clock, Columns3, Compass, FolderTree, Search, Settings, Table2, Upload } from "lucide-react";
import type { SearchHit } from "@/api";
import { ConnectorIcon } from "@/components/health";
import { useRecent } from "@/lib/recent";
import { cn } from "@/lib/utils";
import { useSearch } from "@/queries";
import { href } from "@/router";

export interface PaletteItem {
  id: string;
  group: string;
  label: string;
  detail?: string | null;
  icon: ReactNode;
  to: string;
}

export function hitToItem(hit: SearchHit): PaletteItem {
  const base = { label: hit.label, detail: hit.detail };
  switch (hit.kind) {
    case "domain":
      return { ...base, id: `d:${hit.domain}`, group: "Domains", icon: <FolderTree />, to: href.domain(hit.domain) };
    case "system":
      return {
        ...base,
        id: `s:${hit.domain}:${hit.system}`,
        group: "Source systems",
        icon: <ConnectorIcon connector={hit.detail ?? "file_csv"} />,
        to: href.system(hit.domain, hit.system as string),
      };
    case "object":
      return {
        ...base,
        id: `o:${hit.domain}:${hit.object}`,
        group: "Objects",
        icon: <Table2 />,
        to: href.object(hit.domain, hit.object as string),
      };
    default:
      return {
        ...base,
        id: `c:${hit.domain}:${hit.object}:${hit.column}`,
        group: "Columns",
        icon: <Columns3 />,
        to: href.object(hit.domain, hit.object as string),
      };
  }
}

function useDebounced(value: string, ms = 150): string {
  const [v, setV] = useState(value);
  useEffect(() => {
    const t = setTimeout(() => setV(value), ms);
    return () => clearTimeout(t);
  }, [value, ms]);
  return v;
}

export function CommandPalette({ open, onClose, domain }: { open: boolean; onClose: () => void; domain: string | null }) {
  const [q, setQ] = useState("");
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const query = useDebounced(q);
  const results = useSearch(query);
  const recent = useRecent(domain);

  useEffect(() => {
    if (open) {
      setQ("");
      setActive(0);
      setTimeout(() => input.current?.focus(), 0);
    }
  }, [open]);

  const actions: PaletteItem[] = useMemo(() => {
    const out: PaletteItem[] = [];
    if (domain) {
      out.push({ id: "a:onboard", group: "Actions", label: "Onboard a source object", icon: <Upload />, to: href.onboard(domain) });
      out.push({ id: "a:domain", group: "Actions", label: `Go to ${domain}`, icon: <FolderTree />, to: href.domain(domain) });
    }
    out.push({ id: "a:settings", group: "Actions", label: "Settings: LLM connection", icon: <Settings />, to: href.settings("llm") });
    out.push({ id: "a:tour", group: "Actions", label: "Take a tour of PRISM", icon: <Compass />, to: href.tour() });
    return out;
  }, [domain]);

  const items = useMemo(() => {
    const needle = q.trim().toLowerCase();
    const hits = needle ? (results.data ?? []).map(hitToItem) : [];
    const acts = needle ? actions.filter((a) => a.label.toLowerCase().includes(needle)) : actions;
    const opened: PaletteItem[] = needle
      ? []
      : recent.map((r) => ({
          id: `r:${r.domain}:${r.object}`,
          group: "Recently opened",
          label: r.object,
          detail: r.system ?? null,
          icon: <Clock />,
          to: href.object(r.domain, r.object),
        }));
    return [...opened, ...hits, ...acts];
  }, [q, results.data, actions, recent]);

  useEffect(() => setActive(0), [items.length]);

  if (!open) return null;

  const go = (item: PaletteItem | undefined) => {
    if (!item) return;
    window.location.hash = item.to;
    onClose();
  };

  const onKey = (e: React.KeyboardEvent) => {
    if (e.key === "ArrowDown") {
      e.preventDefault();
      setActive((a) => Math.min(a + 1, items.length - 1));
    } else if (e.key === "ArrowUp") {
      e.preventDefault();
      setActive((a) => Math.max(a - 1, 0));
    } else if (e.key === "Enter") {
      e.preventDefault();
      go(items[active]);
    } else if (e.key === "Escape") {
      e.preventDefault();
      onClose();
    }
  };

  let lastGroup = "";
  return (
    <div className="fixed inset-0 z-50 flex items-start justify-center px-4 pt-[12vh]" role="dialog" aria-modal aria-label="Search">
      <div className="absolute inset-0 bg-black/40 backdrop-blur-[1px]" onClick={onClose} />
      <div className="relative w-full max-w-xl overflow-hidden rounded-xl border bg-popover text-popover-foreground shadow-2xl">
        <div className="flex items-center gap-2 border-b px-3">
          <Search className="size-4 text-muted-foreground" />
          <input
            ref={input}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            onKeyDown={onKey}
            placeholder="Search domains, source systems, objects, columns…"
            className="h-12 flex-1 bg-transparent text-sm outline-none placeholder:text-muted-foreground"
            aria-label="Search the catalog"
            role="combobox"
            aria-expanded
            aria-controls="palette-results"
            aria-activedescendant={items[active] ? `palette-${items[active].id}` : undefined}
          />
          <kbd className="rounded border px-1.5 text-[10px] text-muted-foreground">Esc</kbd>
        </div>
        <ul id="palette-results" role="listbox" className="max-h-[60vh] overflow-y-auto p-1.5">
          {q.trim() && results.isFetching && !results.data && <li className="px-3 py-6 text-center text-sm text-muted-foreground">Searching…</li>}
          {q.trim() && !results.isFetching && items.length === 0 && (
            <li className="px-3 py-6 text-center text-sm text-muted-foreground">No matches for “{q.trim()}”</li>
          )}
          {items.map((item, i) => {
            const header = item.group !== lastGroup ? item.group : null;
            lastGroup = item.group;
            return (
              <li key={item.id} role="presentation">
                {header && <div className="px-2.5 pb-1 pt-2 text-[11px] font-semibold uppercase tracking-wider text-muted-foreground">{header}</div>}
                <div
                  id={`palette-${item.id}`}
                  role="option"
                  aria-selected={i === active}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => go(item)}
                  className={cn(
                    "flex cursor-pointer items-center gap-2.5 rounded-md px-2.5 py-2 text-sm [&_svg]:size-4 [&_svg]:shrink-0",
                    i === active ? "bg-accent text-foreground" : "text-foreground/90",
                  )}
                >
                  <span className="text-muted-foreground">{item.icon}</span>
                  <span className="truncate font-mono text-[13px]">{item.label}</span>
                  {item.detail && <span className="ml-auto truncate pl-3 text-xs text-muted-foreground">{item.detail}</span>}
                </div>
              </li>
            );
          })}
        </ul>
        <div className="flex items-center gap-3 border-t px-3 py-2 text-[11px] text-muted-foreground">
          <span><kbd className="rounded border px-1">↑</kbd> <kbd className="rounded border px-1">↓</kbd> to move</span>
          <span><kbd className="rounded border px-1">Enter</kbd> to open</span>
        </div>
      </div>
    </div>
  );
}
