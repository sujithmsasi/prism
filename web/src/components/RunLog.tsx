import { useEffect, useRef, useState } from "react";
import { X } from "lucide-react";
import { api, type LogLine } from "@/api";
import { Button } from "@/components/ui/button";
import { Checkbox } from "@/components/ui/input";
import { cn } from "@/lib/utils";

/** A run's progress lines (D65): pipeline steps, engine steps, Spark stages and Spark log lines. Spark's own lines are
 *  many, so they are folded away until asked for. While a run goes on, the newest one shows that Spark is working. */
export function LogLines({ lines, follow = false, working = false }: { lines: LogLine[]; follow?: boolean; working?: boolean }) {
  const end = useRef<HTMLDivElement>(null);
  const [all, setAll] = useState(false);
  const spark = lines.filter((l) => l.level === "spark").length;
  const shown = all ? lines : lines.filter((l, i) => l.level !== "spark" || (working && i === lines.length - 1));
  useEffect(() => {
    if (follow) end.current?.scrollIntoView?.({ block: "end" });
  }, [lines.length, follow, all]);
  if (!lines.length) return <p className="text-sm text-muted-foreground">No log lines yet.</p>;
  return (
    <div className="rounded-lg border bg-muted/30 p-3 font-mono text-xs leading-5">
      {spark > 0 && (
        <label className="sticky -top-5 z-10 -mx-3 -mt-3 mb-2 flex cursor-pointer items-center gap-2 rounded-t-lg border-b bg-background px-3 py-2 font-sans text-sm text-muted-foreground">
          <Checkbox checked={all} onChange={(e) => setAll(e.target.checked)} />
          Show {spark} Spark {spark === 1 ? "line" : "lines"}
        </label>
      )}
      {shown.map((l, i) => (
        <div
          key={i}
          className={cn(
            "whitespace-pre-wrap break-words",
            l.level === "error" && "text-danger",
            l.level === "warn" && "text-warning",
            l.level === "spark" && "text-muted-foreground",
          )}
        >
          <span className="mr-2 text-muted-foreground">{l.time}</span>
          {l.level === "spark" && <span className="mr-1 text-primary">spark</span>}
          {l.text}
        </div>
      ))}
      <div ref={end} />
    </div>
  );
}

function Dialog({ title, onClose, children }: { title: string; onClose: () => void; children: React.ReactNode }) {
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);
  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center p-4" role="dialog" aria-modal="true" aria-label={title}>
      <div className="absolute inset-0 bg-black/50" onClick={onClose} />
      <div className="relative flex max-h-[85vh] w-full max-w-4xl flex-col rounded-xl border bg-background shadow-2xl">
        <div className="flex items-center justify-between gap-3 border-b px-5 py-3">
          <div className="text-base font-semibold">{title}</div>
          <Button size="icon" variant="ghost" onClick={onClose} aria-label="Close">
            <X />
          </Button>
        </div>
        <div className="min-h-0 flex-1 overflow-auto p-5">{children}</div>
      </div>
    </div>
  );
}

/** Polls the live log of a run in progress every second until the server says it is done. */
export function LiveRunLog({ logId, engine, onClose }: { logId: string; engine: string; onClose: () => void }) {
  const [lines, setLines] = useState<LogLine[]>([]);
  const [state, setState] = useState<"running" | "done" | "failed">("running");
  const next = useRef(0);
  useEffect(() => {
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const res = await api.runLogLive(logId, next.current);
        if (stopped) return;
        if (res.lines.length) {
          next.current = res.next;
          setLines((prev) => [...prev, ...res.lines]);
        }
        if (res.done) {
          setState(res.failed ? "failed" : "done");
          return;
        }
      } catch {
        // the server is busy starting Spark: try again
      }
      if (!stopped) timer = setTimeout(poll, 1000);
    };
    poll();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [logId]);
  const label = state === "running" ? "running…" : state === "failed" ? "failed" : "finished";
  return (
    <Dialog title={`Run log · ${engine === "spark" ? "Spark" : "Local"} · ${label}`} onClose={onClose}>
      <LogLines lines={lines} follow working={state === "running"} />
    </Dialog>
  );
}

/** The saved log of a finished run. */
export function SavedRunLog({
  domain,
  object,
  batchId,
  onClose,
}: {
  domain: string;
  object: string;
  batchId: string;
  onClose: () => void;
}) {
  const [lines, setLines] = useState<LogLine[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    api
      .runLogSaved(domain, object, batchId)
      .then((res) => setLines(res.lines))
      .catch((e) => setError(e instanceof Error ? e.message : String(e)));
  }, [domain, object, batchId]);
  return (
    <Dialog title={`Run log · ${batchId}`} onClose={onClose}>
      {error && <p className="text-sm text-danger">{error}</p>}
      {lines && lines.length === 0 && (
        <p className="text-sm text-muted-foreground">No log was saved for this run (runs from before logs were kept).</p>
      )}
      {lines && lines.length > 0 && <LogLines lines={lines} />}
    </Dialog>
  );
}
