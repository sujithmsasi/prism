// Small display helpers, kept pure so Vitest can cover them.

export type Tone = "good" | "bad" | "warn" | "muted";

const STATUS: Record<string, { label: string; tone: Tone }> = {
  succeeded: { label: "Loaded", tone: "good" },
  skipped_already_loaded: { label: "Skipped: already loaded", tone: "muted" },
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

export function formatCell(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

export type DiffLine = { kind: "same" | "add" | "del"; text: string };

/** Line diff (longest common subsequence). Specs are small, so O(n*m) is fine. */
export function diffLines(before: string, after: string): DiffLine[] {
  const a = before.replace(/\n$/, "").split("\n");
  const b = after.replace(/\n$/, "").split("\n");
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
