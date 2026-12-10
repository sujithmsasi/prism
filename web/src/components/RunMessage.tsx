// A run's message in a list: one readable line, with the full text behind "Show details" in a scrolling box.
// Engine errors (a Spark analysis dump can run to pages) are cut to their first sentence and the column hint.
import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";

const MAX_SUMMARY = 220;

export function summarizeRunMessage(message: string): { summary: string; long: boolean } {
  const text = (message ?? "").trim();
  const unresolved = text.match(/UNRESOLVED_COLUMN[A-Z_.]*\]\s*A column[^`]*`([^`]+)`(?:\.`([^`]+)`)?\s*cannot be resolved\.(?:\s*Did you mean one of the following\?\s*\[([^\]]*)\])?/);
  const prefix = text.match(/^([^:\n]{0,60}failed):/i)?.[1];
  if (unresolved) {
    const column = unresolved[2] ? `${unresolved[1]}.${unresolved[2]}` : unresolved[1];
    const hints = (unresolved[3] ?? "").split(",").map((h) => h.trim().replace(/`/g, "")).filter(Boolean).slice(0, 5);
    const summary = `${prefix ? `${prefix}: ` : ""}column ${column} does not exist in the input.` + (hints.length ? ` Closest columns: ${hints.join(", ")}.` : "");
    return { summary, long: true };
  }
  const firstLine = text.split("\n")[0];
  const cut = firstLine.search(/;\s*line \d+ pos \d+|\sSQLSTATE[: ]|\s'Project \[|\s\+- /);
  let summary = cut > 0 ? firstLine.slice(0, cut) : firstLine;
  if (summary.length > MAX_SUMMARY) summary = `${summary.slice(0, MAX_SUMMARY).trimEnd()}…`;
  return { summary, long: summary !== text };
}

export function RunMessage({ message }: { message: string }) {
  const [open, setOpen] = useState(false);
  const { summary, long } = summarizeRunMessage(message);
  if (!long) return <span className="min-w-0 flex-1 break-words">{message}</span>;
  return (
    <span className="min-w-0 flex-1 space-y-1">
      <span className="block break-words">{summary}</span>
      <button
        type="button"
        className="inline-flex items-center gap-1 text-xs text-primary hover:underline"
        aria-expanded={open}
        onClick={() => setOpen(!open)}
      >
        {open ? <ChevronDown className="size-3" /> : <ChevronRight className="size-3" />} {open ? "Hide details" : "Show details"}
      </button>
      {open && (
        <pre className="max-h-64 overflow-auto whitespace-pre-wrap break-words rounded-md border bg-muted/40 p-2 font-mono text-[11px] leading-relaxed">
          {message}
        </pre>
      )}
    </span>
  );
}
