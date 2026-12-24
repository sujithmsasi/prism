// Small display helpers, kept pure so Vitest can cover them.

import type { FieldError } from "./api";

export type Tone = "good" | "bad" | "warn" | "muted";

const STATUS: Record<string, { label: string; tone: Tone }> = {
  succeeded: { label: "Loaded", tone: "good" },
  skipped_already_loaded: { label: "Skipped: already loaded", tone: "muted" },
  waiting_in_staging: { label: "Waiting in staging", tone: "muted" },
  stopped_schema_change: { label: "Stopped: schema change", tone: "warn" },
  stopped_tests_failed: { label: "Stopped: tests failed", tone: "bad" },
  stopped_empty_file: { label: "Stopped: empty file", tone: "bad" },
  failed: { label: "Failed", tone: "bad" },
};

export function runStatus(status: string): { label: string; tone: Tone } {
  return STATUS[status] ?? { label: status, tone: "muted" };
}

export function checkTone(status: string): Tone {
  return status === "pass" ? "good" : status === "warn" ? "warn" : "bad";
}

export function humanize(value: string): string {
  const s = value.replace(/_/g, " ");
  return s.charAt(0).toUpperCase() + s.slice(1);
}

/** The three latencies of a table, slowest first (D183). Code and the export call it "speed"; people read "Latency" (D206). */
export const SPEEDS = [
  { value: "end_of_day", label: "End of day" },
  { value: "intraday", label: "Intraday" },
  { value: "near_real_time", label: "Near real time" },
];

export function speedLabel(speed: string | null | undefined): string {
  return SPEEDS.find((s) => s.value === speed)?.label ?? "Not set";
}

/** "30 minutes" -> 30 and minute; null when there is nothing to read. */
export function splitInterval(value: string | null | undefined): { count: string; unit: string } | null {
  const m = /^(\d+)\s+(minute|hour|day|week|month)s?$/.exec((value ?? "").trim());
  return m ? { count: m[1], unit: m[2] } : null;
}

/** The text core keeps: 1 and day -> "1 day", 30 and minute -> "30 minutes". */
export function intervalText(count: string, unit: string): string {
  const n = Number(count);
  return `${n} ${unit}${n === 1 ? "" : "s"}`;
}

export function formatTime(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "never";
  const t = new Date(iso);
  if (Number.isNaN(t.getTime())) return iso;
  const secs = Math.round((now.getTime() - t.getTime()) / 1000);
  if (secs < 60) return "just now";
  if (secs < 3600) return `${Math.floor(secs / 60)} min ago`;
  if (secs < 86400) return `${Math.floor(secs / 3600)} h ago`;
  return t.toLocaleString();
}

/** The time of day, with the day in front when it is not today. */
export function clockTime(iso: string, now: Date = new Date()): string {
  const t = new Date(iso);
  const time = t.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return t.toDateString() === now.toDateString() ? time : `${t.toLocaleDateString()} ${time}`;
}

export function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export type DiffLine = { kind: "same" | "add" | "del"; text: string };

const lines = (text: string) => text.replace(/\n$/, "").split("\n");

/** Line diff (longest common subsequence), quick also for a spec with a thousand columns. */
export function diffLines(before: string, after: string): DiffLine[] {
  return diffOf(lines(before), lines(after));
}

const MAX_CELLS = 1_000_000; // a bigger comparison is cut in two

function diffOf(a: string[], b: string[]): DiffLine[] {
  const same = (text: string): DiffLine => ({ kind: "same", text });
  let head = 0;
  while (head < a.length && head < b.length && a[head] === b[head]) head++;
  let tail = 0;
  while (tail < a.length - head && tail < b.length - head && a[a.length - 1 - tail] === b[b.length - 1 - tail]) tail++;
  const midA = a.slice(head, a.length - tail);
  const midB = b.slice(head, b.length - tail);
  const at = midA.length * midB.length > MAX_CELLS ? anchor(midA, midB) : null;
  const middle = at
    ? [...diffOf(midA.slice(0, at[0]), midB.slice(0, at[1])), ...diffOf(midA.slice(at[0]), midB.slice(at[1]))]
    : shortDiff(midA, midB);
  return [...a.slice(0, head).map(same), ...middle, ...a.slice(a.length - tail).map(same)];
}

/** The line nearest the middle that both texts have exactly once: where a long comparison is cut in two. */
function anchor(a: string[], b: string[]): [number, number] | null {
  const once = (list: string[]) => {
    const at = new Map<string, number>();
    list.forEach((text, i) => at.set(text, at.has(text) ? -1 : i));
    return at;
  };
  const [inA, inB] = [once(a), once(b)];
  let best: [number, number] | null = null;
  for (const [text, i] of inA) {
    const j = inB.get(text) ?? -1;
    if (i > 0 && j > 0 && (!best || Math.abs(i - a.length / 2) < Math.abs(best[0] - a.length / 2))) best = [i, j];
  }
  return best;
}

function shortDiff(a: string[], b: string[]): DiffLine[] {
  const n = a.length;
  const m = b.length;
  const lcs: number[][] = Array.from({ length: n + 1 }, () => new Array<number>(m + 1).fill(0));
  for (let i = n - 1; i >= 0; i--) {
    for (let j = m - 1; j >= 0; j--) {
      lcs[i][j] = a[i] === b[j] ? lcs[i + 1][j + 1] + 1 : Math.max(lcs[i + 1][j], lcs[i][j + 1]);
    }
  }
  const out: DiffLine[] = [];
  let i = 0;
  let j = 0;
  while (i < n && j < m) {
    if (a[i] === b[j]) {
      out.push({ kind: "same", text: a[i] });
      i++;
      j++;
    } else if (lcs[i + 1][j] >= lcs[i][j + 1]) {
      out.push({ kind: "del", text: a[i++] });
    } else {
      out.push({ kind: "add", text: b[j++] });
    }
  }
  while (i < n) out.push({ kind: "del", text: a[i++] });
  while (j < m) out.push({ kind: "add", text: b[j++] });
  return out;
}

/** The lines that describe a spec change: breaking first, then compatible. Tolerates a change saved in an older
 * shape (a plain note, or lists left out), so one odd version record never breaks a page (D131). */
export function changeLines(change: unknown): string[] {
  if (change == null) return [];
  if (typeof change === "string") return change.trim() ? [change.trim()] : [];
  if (typeof change !== "object") return [String(change)];
  const c = change as { breaking?: unknown; compatible?: unknown };
  const list = (v: unknown): string[] =>
    Array.isArray(v) ? v.filter((x) => x != null).map(String) : v == null || v === false ? [] : [String(v)];
  return [...list(c.breaking), ...list(c.compatible)];
}

/** The kind of a spec change, or "none" when the record has no usable kind. */
export function changeKind(change: unknown): string {
  if (change && typeof change === "object" && typeof (change as { kind?: unknown }).kind === "string") {
    return (change as { kind: string }).kind;
  }
  return changeLines(change).length > 0 ? "compatible" : "none";
}

/**
 * An error as a person should read it (D142): no "500:" prefix, and the few errors that only a developer
 * understands ("Failed to fetch", "Internal Server Error", a field list from the API) said in plain words.
 * Messages written in core are already plain and pass through unchanged.
 */
export function plainError(error: unknown): string {
  const raw = error instanceof Error ? error.message : String(error ?? "");
  const status = Number(/^(\d{3}): /.exec(raw)?.[1] ?? 0);
  const text = raw.replace(/^\d{3}: /, "").trim();
  if (/failed to fetch|networkerror|load failed|network request failed/i.test(text)) {
    return "PRISM cannot reach its server. Check that PRISM is running, then try again.";
  }
  if (/^internal server error$/i.test(text) || (status >= 500 && !text)) {
    return "Something went wrong inside PRISM. The details are on the App logs page.";
  }
  if (/^not found$/i.test(text)) return "PRISM could not find this. It may have been renamed or deleted.";
  if (/^unauthorized$/i.test(text) || status === 401) return "Please sign in again.";
  if (/^forbidden$/i.test(text)) return "You do not have permission to do this.";
  if (/is not JSON serializable/i.test(text)) return "PRISM could not save this. The details are on the App logs page.";
  const fields = fieldProblems(text);
  if (fields) return fields;
  return text || "Something went wrong. Please try again.";
}

/** A 422 body as one plain sentence per field: a JSON list of {loc, msg}, or of {path, message} from a model. */
function fieldProblems(text: string): string | null {
  const items = fieldErrors(text);
  if (!items.length) return null;
  const lines = items.map((i) => {
    if (i.loc[0] === "spec") return i.msg.replace(/\.$/, ""); // about the whole model, not one field
    const field = String(i.loc.filter((p) => p !== "body").slice(-1)[0] ?? "a field").replace(/_/g, " ");
    return /field required|missing/i.test(i.msg) ? `${field} is missing` : `${field}: ${i.msg.replace(/^Value error, /, "").replace(/\.$/, "")}`;
  });
  return `Please check the form. ${lines.join("; ")}.`;
}

/** The fields a 422 answer names, so a form can show each message beside its field. Empty for any other error. */
export function fieldErrors(error: unknown): FieldError[] {
  const text = (error instanceof Error ? error.message : String(error ?? "")).replace(/^\d{3}: /, "").trim();
  if (!text.startsWith("[")) return [];
  try {
    const items = JSON.parse(text) as { loc?: (string | number)[]; msg?: string; path?: string; message?: string }[];
    if (!Array.isArray(items)) return [];
    return items.map((i) => ({ loc: (i.loc ?? i.path?.split(".") ?? []).map(String), msg: i.msg ?? i.message ?? "is not valid" }));
  } catch {
    return [];
  }
}
