// The Salesforce object picker on New object (D127): a combobox with the popup under the input at its full width,
// one compact row per object (API name, muted label, kind and status badges), matches highlighted, keyboard
// navigation and a capped list for orgs with well over a thousand objects.
import { useEffect, useId, useMemo, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { Check, ChevronDown, Search, X } from "lucide-react";
import type { SalesforceObject } from "@/api";
import { cn } from "@/lib/utils";

export const SF_PICKER_LIMIT = 100;

const MAIN = new Set(["standard", "custom"]);

/**
 * Objects that match the search, best first: API name equal, API name starts with it, API name contains it, then
 * the label contains it. Within each tier standard and custom objects come before history, share and feed objects.
 */
export function rankSfObjects(objects: SalesforceObject[], q: string, limit = SF_PICKER_LIMIT): { items: SalesforceObject[]; total: number } {
  const needle = q.trim().toLowerCase();
  const scored: { o: SalesforceObject; score: number }[] = [];
  for (const o of objects) {
    const name = o.name.toLowerCase();
    const label = o.label.toLowerCase();
    let tier: number;
    if (!needle) tier = 4;
    else if (name === needle) tier = 0;
    else if (name.startsWith(needle)) tier = 1;
    else if (name.includes(needle)) tier = 2;
    else if (label.includes(needle)) tier = 3;
    else continue;
    scored.push({ o, score: tier * 2 + (MAIN.has(o.category) ? 0 : 1) });
  }
  scored.sort((a, b) => a.score - b.score || a.o.name.localeCompare(b.o.name));
  return { items: scored.slice(0, limit).map((s) => s.o), total: scored.length };
}

/** Every object for browsing after one is chosen, with the chosen one kept in the list even past the cap. */
export function browseSfObjects(objects: SalesforceObject[], chosen: SalesforceObject | undefined, limit = SF_PICKER_LIMIT): { items: SalesforceObject[]; total: number } {
  const all = rankSfObjects(objects, "", limit);
  if (!chosen || all.items.some((o) => o.name === chosen.name)) return all;
  return { items: [chosen, ...all.items.slice(0, limit - 1)], total: all.total };
}

/** The text with the first case-insensitive match of the search marked. */
export function Highlight({ text, q }: { text: string; q: string }) {
  const needle = q.trim();
  const at = needle ? text.toLowerCase().indexOf(needle.toLowerCase()) : -1;
  if (at < 0) return <>{text}</>;
  return (
    <>
      {text.slice(0, at)}
      <mark className="rounded-sm bg-primary/20 px-px text-inherit">{text.slice(at, at + needle.length)}</mark>
      {text.slice(at + needle.length)}
    </>
  );
}

function Tag({ children, tone = "muted" }: { children: ReactNode; tone?: "muted" | "info" | "good" | "warn" }) {
  const cls = {
    muted: "border-border text-muted-foreground",
    info: "border-primary/30 bg-primary/10 text-primary",
    good: "border-success/30 bg-success-soft text-success",
    warn: "border-warning/30 bg-warning-soft text-warning",
  }[tone];
  return <span className={cn("shrink-0 rounded border px-1.5 py-px text-[10px] font-medium leading-4", cls)}>{children}</span>;
}

export function SfObjectCombobox({
  objects,
  value,
  onChange,
  disabled,
  invalid,
  placeholder,
  describedBy,
  inputId,
}: {
  objects: SalesforceObject[];
  value: string;
  onChange: (value: string) => void;
  disabled?: boolean;
  invalid?: boolean;
  placeholder?: string;
  /** Id of the hint under the picker, read out with it. */
  describedBy?: string;
  /** Id for the input, so a visible label can point at it with htmlFor. */
  inputId?: string;
}) {
  const id = useId();
  const listId = `${id}-list`;
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const root = useRef<HTMLDivElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const listEl = useRef<HTMLUListElement>(null);
  const exact = objects.find((o) => o.name.toLowerCase() === value.trim().toLowerCase());
  // With an object chosen, opening the list shows every object again rather than only that one.
  const [browsing, setBrowsing] = useState(false);
  const q = exact && browsing ? "" : value;
  const { items, total } = useMemo(
    () => (exact && browsing ? browseSfObjects(objects, exact) : rankSfObjects(objects, q)),
    [objects, q, exact, browsing],
  );
  // Kept in range here rather than reset in an effect, so Enter right after typing picks the first match.
  const cur = Math.min(active, Math.max(0, items.length - 1));
  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (root.current && !root.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);
  useEffect(() => {
    if (!open) return;
    listEl.current?.querySelector<HTMLElement>(`[data-index="${cur}"]`)?.scrollIntoView?.({ block: "nearest" });
  }, [cur, open, items]);

  /** Opens the list; with an object chosen it lists every object with the chosen one highlighted. */
  const openList = () => {
    if (!objects.length) return;
    setOpen(true);
    setBrowsing(true);
    setActive(exact ? Math.max(0, browseSfObjects(objects, exact).items.findIndex((o) => o.name === exact.name)) : 0);
  };
  const optionId = (o: SalesforceObject) => `${id}-opt-${o.name.replace(/[^A-Za-z0-9_-]/g, "_")}`;

  const pick = (o: SalesforceObject) => {
    onChange(o.name);
    setOpen(false);
    setBrowsing(false);
    input.current?.focus();
  };
  const onKey = (e: KeyboardEvent<HTMLInputElement>) => {
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      if (!open) {
        openList();
        return;
      }
      const n = items.length;
      if (n) setActive(e.key === "ArrowDown" ? (cur + 1) % n : (cur - 1 + n) % n);
    } else if (e.key === "Enter") {
      if (open && items[cur]) {
        e.preventDefault();
        pick(items[cur]);
      }
    } else if (e.key === "Escape") {
      if (open) {
        e.preventDefault();
        setOpen(false);
      }
    } else if (e.key === "Home" && open) {
      e.preventDefault();
      setActive(0);
    } else if (e.key === "End" && open) {
      e.preventDefault();
      setActive(Math.max(0, items.length - 1));
    } else if (e.key === "Tab") {
      setOpen(false);
    }
  };

  const shown = open && objects.length > 0;
  const activeId = shown && items[cur] ? optionId(items[cur]) : undefined;
  return (
    <div
      ref={root}
      className="relative min-w-0 flex-1"
      onBlur={(e) => {
        if (!root.current?.contains(e.relatedTarget as Node | null)) setOpen(false);
      }}
    >
      <div
        className={cn(
          "flex h-9 items-center gap-2 rounded-md border border-input bg-card px-2.5 shadow-xs transition-colors focus-within:border-ring focus-within:ring-2 focus-within:ring-ring/30",
          invalid && !open && "border-danger focus-within:border-danger focus-within:ring-danger/30",
          disabled && "opacity-60",
        )}
      >
        <Search className="size-4 shrink-0 text-muted-foreground" />
        <input
          ref={input}
          id={inputId}
          role="combobox"
          aria-label="Salesforce object"
          aria-expanded={shown}
          aria-controls={listId}
          aria-autocomplete="list"
          aria-activedescendant={activeId}
          aria-invalid={invalid}
          aria-describedby={describedBy}
          disabled={disabled}
          autoComplete="off"
          spellCheck={false}
          placeholder={placeholder}
          value={value}
          onChange={(e) => {
            onChange(e.target.value);
            setActive(0);
            setBrowsing(false);
            setOpen(true);
          }}
          onClick={() => {
            if (!open) openList(); // a click inside an open list only moves the caret
          }}
          onKeyDown={onKey}
          className="h-full min-w-0 flex-1 bg-transparent font-mono text-xs outline-none placeholder:font-sans placeholder:text-muted-foreground disabled:cursor-not-allowed"
        />
        {exact && exact.label !== exact.name && <span className="hidden truncate text-xs text-muted-foreground sm:inline">{exact.label}</span>}
        {value && !disabled && (
          <button
            type="button"
            aria-label="Clear Salesforce object"
            onMouseDown={(e) => e.preventDefault()}
            onClick={() => {
              onChange("");
              setOpen(true);
              input.current?.focus();
            }}
            className="cursor-pointer rounded p-0.5 text-muted-foreground hover:text-foreground"
          >
            <X className="size-3.5" />
          </button>
        )}
        <button
          type="button"
          tabIndex={-1}
          aria-label={open ? "Close the object list" : "Open the object list"}
          disabled={disabled || !objects.length}
          onMouseDown={(e) => e.preventDefault()}
          onClick={() => {
            if (open) setOpen(false);
            else openList();
            input.current?.focus();
          }}
          className="cursor-pointer rounded p-0.5 text-muted-foreground hover:text-foreground disabled:cursor-default disabled:opacity-40"
        >
          <ChevronDown className={cn("size-4 transition-transform", open && "rotate-180")} />
        </button>
      </div>
      {shown && (
        <div className="absolute inset-x-0 top-full z-50 mt-1 overflow-hidden rounded-md border bg-popover text-popover-foreground shadow-lg">
          <ul ref={listEl} id={listId} role="listbox" aria-label="Salesforce objects" className="max-h-80 overflow-auto py-1">
            {items.map((o, i) => {
              const inPrism = o.object ?? o.draft_object;
              const chosen = exact?.name === o.name;
              return (
                <li
                  key={o.name}
                  id={optionId(o)}
                  role="option"
                  aria-selected={i === cur}
                  data-index={i}
                  onMouseDown={(e) => e.preventDefault()}
                  onMouseEnter={() => setActive(i)}
                  onClick={() => pick(o)}
                  className={cn(
                    "flex cursor-pointer items-center gap-2 px-2.5 py-1.5 text-[13px]",
                    i === cur ? "bg-accent" : "hover:bg-accent/60",
                    inPrism && "text-muted-foreground",
                  )}
                >
                  <Check className={cn("size-3.5 shrink-0 text-primary", !chosen && "invisible")} />
                  <span className="shrink-0 font-mono text-xs font-medium">
                    <Highlight text={o.name} q={q} />
                  </span>
                  <span className="min-w-0 flex-1 truncate text-xs text-muted-foreground">
                    <Highlight text={o.label} q={q} />
                  </span>
                  {o.category !== "standard" && <Tag tone={o.category === "custom" ? "info" : "muted"}>{o.category}</Tag>}
                  {o.cdc && <Tag>CDC</Tag>}
                  {o.object ? <Tag tone="good">In PRISM</Tag> : o.draft_object ? <Tag tone="warn">Draft</Tag> : null}
                </li>
              );
            })}
          </ul>
          {items.length === 0 && <div className="px-3 py-3 text-center text-xs text-muted-foreground">No object matches “{q.trim()}”.</div>}
          <div className="flex items-center justify-between gap-2 border-t bg-muted/40 px-2.5 py-1.5 text-[11px] text-muted-foreground">
            <span aria-live="polite">
              {total > items.length
                ? `Showing ${items.length} of ${total.toLocaleString()} matches. Keep typing to narrow.`
                : `${total.toLocaleString()} ${total === 1 ? "match" : "matches"}`}
            </span>
            <span className="hidden sm:inline">↑↓ to move · Enter to pick · Esc to close</span>
          </div>
        </div>
      )}
    </div>
  );
}
