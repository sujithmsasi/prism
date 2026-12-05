// App logs (D89): a live tail of the server's app log, filtered by level, text and request, and the Logging section
// of Settings, where the level is set. The server masks secrets before a line is written, so nothing here hides any.
import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Download, Lock, Pause, Play, RotateCcw, ScrollText, Settings, Trash2, X } from "lucide-react";
import { api, type AppLogLevel, type AppLogLine, type LoggingView } from "@/api";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, NativeSelect } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { href } from "@/router";

export const LEVELS: AppLogLevel[] = ["DEBUG", "INFO", "WARNING", "ERROR"];
const LEVEL_LABEL: Record<AppLogLevel, string> = { DEBUG: "Debug", INFO: "Info", WARNING: "Warning", ERROR: "Error" };
export const MAX_LINES = 2000;
const POLL_MS = 1500;

export function levelTone(level: string): "bad" | "warn" | "info" | "muted" {
  return level === "ERROR" ? "bad" : level === "WARNING" ? "warn" : level === "INFO" ? "info" : "muted";
}

/** Adds new lines after the ones shown, keeping the newest MAX_LINES; a server restart replaces them. */
export function mergeLines(prev: AppLogLine[], incoming: AppLogLine[], reset: boolean, max = MAX_LINES): AppLogLine[] {
  const base = reset ? [] : prev;
  const seen = new Set(base.map((l) => l.seq));
  const merged = [...base, ...incoming.filter((l) => !seen.has(l.seq))];
  return merged.length > max ? merged.slice(merged.length - max) : merged;
}

/** Local time with milliseconds; the log itself keeps UTC. */
export function logTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const pad = (n: number, w = 2) => String(n).padStart(w, "0");
  return `${pad(d.getHours())}:${pad(d.getMinutes())}:${pad(d.getSeconds())}.${pad(d.getMilliseconds(), 3)}`;
}

function LogRow({ line, onRequest }: { line: AppLogLine; onRequest: (id: string) => void }) {
  const [first, ...rest] = line.message.split("\n");
  return (
    <div
      className={cn(
        "border-b border-border/50 px-3 py-1 last:border-0",
        line.level === "ERROR" && "bg-danger-soft/40",
        line.level === "WARNING" && "bg-warning-soft/30",
      )}
      data-level={line.level}
    >
      <div className="flex flex-wrap items-baseline gap-x-2">
        <span className="text-muted-foreground" title={line.time}>
          {logTime(line.time)}
        </span>
        <Badge tone={levelTone(line.level)} className="px-1.5 py-0 text-[10px]">
          {line.level}
        </Badge>
        <span className="text-muted-foreground">{line.logger}</span>
        {line.request_id && (
          <button
            type="button"
            className="text-primary hover:underline"
            title="Show only this request"
            onClick={() => onRequest(line.request_id as string)}
          >
            [{line.request_id}]
          </button>
        )}
        <span className="min-w-0 flex-1 whitespace-pre-wrap break-words text-foreground">{first}</span>
      </div>
      {rest.length > 0 && <pre className="whitespace-pre-wrap break-words pl-6 text-muted-foreground">{rest.join("\n")}</pre>}
      {line.exc && (
        <details open={line.level === "ERROR"} className="pl-6">
          <summary className="cursor-pointer select-none text-muted-foreground">Traceback</summary>
          <pre className="whitespace-pre-wrap break-words text-danger">{line.exc}</pre>
        </details>
      )}
    </div>
  );
}

export function LogsPage({ level, request, q }: { level: string | null; request: string | null; q: string | null }) {
  const [minLevel, setMinLevel] = useState<AppLogLevel>(
    LEVELS.includes(level as AppLogLevel) ? (level as AppLogLevel) : request ? "DEBUG" : "INFO",
  );
  const [text, setText] = useState(q ?? "");
  const [search, setSearch] = useState(q ?? "");
  const [requestId, setRequestId] = useState<string | null>(request);
  const [lines, setLines] = useState<AppLogLine[]>([]);
  const [paused, setPaused] = useState(false);
  const [follow, setFollow] = useState(true);
  const [serverLevel, setServerLevel] = useState<string | null>(null);
  const [active, setActive] = useState(true);
  const [error, setError] = useState<unknown>(null);
  const next = useRef(0);
  const clearedAt = useRef(0);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => setRequestId(request), [request]);
  useEffect(() => {
    const t = setTimeout(() => setSearch(text), 300);
    return () => clearTimeout(t);
  }, [text]);

  // A new filter starts again from the oldest line the server keeps.
  useEffect(() => {
    next.current = clearedAt.current;
    setLines([]);
  }, [minLevel, search, requestId]);

  useEffect(() => {
    if (paused) return;
    let stopped = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const poll = async () => {
      try {
        const res = await api.appLogs({ after: next.current, level: minLevel, q: search, request_id: requestId ?? undefined });
        if (stopped) return;
        setError(null);
        setActive(res.active);
        setServerLevel(String(res.server_level));
        if (res.reset) clearedAt.current = 0;
        if (res.lines.length || res.reset) setLines((prev) => mergeLines(prev, res.lines, res.reset));
        next.current = res.next;
      } catch (e) {
        if (!stopped) setError(e);
      }
      if (!stopped) timer = setTimeout(poll, POLL_MS);
    };
    poll();
    return () => {
      stopped = true;
      if (timer) clearTimeout(timer);
    };
  }, [paused, minLevel, search, requestId]);

  useEffect(() => {
    if (follow && !paused) end.current?.scrollIntoView?.({ block: "end" });
  }, [lines.length, follow, paused]);

  const errors = lines.filter((l) => l.level === "ERROR").length;
  const quieterThanServer = serverLevel && LEVELS.indexOf(minLevel) < LEVELS.indexOf(serverLevel as AppLogLevel);

  return (
    <div className="mx-auto flex max-w-7xl flex-col gap-4">
      <PageHeader
        eyebrow="Operations"
        title="App logs"
        description="What the PRISM server is doing, live: every request with its id, GitHub calls, runs and any error with its full traceback. Tokens, keys and passwords are masked before a line is written."
        actions={
          <>
            <Button variant="outline" size="sm" onClick={() => setPaused((p) => !p)} aria-pressed={paused}>
              {paused ? <Play /> : <Pause />} {paused ? "Resume" : "Pause"}
            </Button>
            <Button
              variant="outline"
              size="sm"
              onClick={() => {
                clearedAt.current = next.current;
                setLines([]);
              }}
            >
              <Trash2 /> Clear
            </Button>
            <Button variant="outline" size="sm" asChild>
              <a href="/api/logs/download" download className="hover:no-underline">
                <Download /> Download file
              </a>
            </Button>
            <Button variant="ghost" size="sm" asChild>
              <a href={href.settings("logging")} className="hover:no-underline">
                <Settings /> Log level
              </a>
            </Button>
          </>
        }
      />

      <div className="flex flex-wrap items-center gap-2">
        <NativeSelect
          aria-label="Minimum level"
          className="w-52"
          value={minLevel}
          onChange={(e) => setMinLevel(e.target.value as AppLogLevel)}
        >
          {LEVELS.map((l) => (
            <option key={l} value={l}>
              {LEVEL_LABEL[l]} and above
            </option>
          ))}
        </NativeSelect>
        <Input aria-label="Search the log" className="w-72" placeholder="Search messages and tracebacks" value={text} onChange={(e) => setText(e.target.value)} />
        {requestId && (
          <Badge tone="info" className="gap-1">
            Request <Mono className="text-xs">{requestId}</Mono>
            <button type="button" aria-label="Show all requests" onClick={() => setRequestId(null)}>
              <X className="size-3" />
            </button>
          </Badge>
        )}
        <label className="ml-auto flex items-center gap-1.5 text-xs text-muted-foreground">
          <input type="checkbox" checked={follow} onChange={(e) => setFollow(e.target.checked)} /> Follow new lines
        </label>
      </div>

      <div className="flex flex-wrap items-center gap-3 text-xs text-muted-foreground">
        <span className="flex items-center gap-1.5">
          <span className={cn("size-1.5 rounded-full", paused ? "bg-muted-foreground" : "bg-success")} aria-hidden />
          {paused ? "Paused" : "Live"}
        </span>
        <span>
          {lines.length} line{lines.length === 1 ? "" : "s"}
          {errors ? `, ${errors} error${errors === 1 ? "" : "s"}` : ""}
        </span>
        {serverLevel && <span>The server records {LEVEL_LABEL[serverLevel as AppLogLevel] ?? serverLevel} and above</span>}
      </div>

      <ErrorState error={error} />
      {!active && (
        <Callout tone="info" icon={<ScrollText />} title="The app log is not set up in this process">
          Start the server with <Mono className="text-xs">python -m prism serve</Mono> to record and tail it.
        </Callout>
      )}
      {quieterThanServer && (
        <Callout tone="info" icon={<Settings />} title={`The server is not recording ${LEVEL_LABEL[minLevel].toLowerCase()} lines`}>
          It records {LEVEL_LABEL[serverLevel as AppLogLevel]} and above. <a href={href.settings("logging")}>Change the level in Settings</a> to see more.
        </Callout>
      )}

      <div className="max-h-[65vh] min-h-[20rem] overflow-auto rounded-lg border bg-muted/20 font-mono text-xs leading-5" aria-label="Log lines">
        {lines.length === 0 ? (
          <p className="p-4 font-sans text-sm text-muted-foreground">No log lines match yet. New lines appear here as they are written.</p>
        ) : (
          lines.map((l) => <LogRow key={l.seq} line={l} onRequest={setRequestId} />)
        )}
        <div ref={end} />
      </div>
    </div>
  );
}

/** Settings > Logging: the level, where the file is, and how it rotates. */
export function LoggingSettingsPage() {
  const qc = useQueryClient();
  const view = useQuery({ queryKey: ["settings", "logging"], queryFn: api.loggingSettings });
  const [choice, setChoice] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [saved, setSaved] = useState<string | null>(null);

  if (view.error) return <ErrorState error={view.error} />;
  if (!view.data) return <PageSkeleton />;
  const v: LoggingView = view.data;
  const current = choice || v.level;

  const save = async (level: string | null) => {
    setBusy(true);
    setError(null);
    setSaved(null);
    try {
      const res = await api.saveLogLevel(level);
      qc.setQueryData(["settings", "logging"], res);
      setChoice("");
      setSaved(level ? `The server now records ${LEVEL_LABEL[res.level]} and above.` : `Back to ${res.level} from config.yaml.`);
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto max-w-4xl space-y-6">
      <PageHeader
        eyebrow="Settings"
        title="Logging"
        description="PRISM writes an app log with every request, GitHub call, run and error, so a problem can be traced from the browser. Watch it live under App logs."
        actions={
          <Button variant="outline" size="sm" asChild>
            <a href={href.logs()} className="hover:no-underline">
              <ScrollText /> Open App logs
            </a>
          </Button>
        }
      />
      <ErrorState error={error} stripStatus />
      {saved && !error && <Callout tone="good" icon={<CheckCircle2 />} title={saved} />}
      {v.locked && (
        <Callout tone="info" icon={<Lock />} title={`Set by ${v.env_var}`}>
          The environment variable sets the level to {v.level}. Unset it and restart to change the level here.
        </Callout>
      )}
      <Card>
        <CardHeader>
          <div>
            <CardTitle className="flex items-center gap-2">
              <ScrollText className="size-4 text-primary" /> Log level
              <Badge tone={levelTone(v.level)}>{v.level}</Badge>
            </CardTitle>
            <CardDescription>
              Debug adds every GitHub call and Spark's own lines; Info shows what people did; Warning and Error only problems. A change
              applies at once and is kept in settings.local.yaml. Now from <Mono className="text-xs">{v.source}</Mono>.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center gap-2">
          <NativeSelect aria-label="Log level" className="w-48" value={current} onChange={(e) => setChoice(e.target.value)} disabled={v.locked || busy}>
            {v.levels.map((l) => (
              <option key={l} value={l}>
                {LEVEL_LABEL[l]}
              </option>
            ))}
          </NativeSelect>
          <Button onClick={() => save(current)} disabled={v.locked || busy || current === v.level}>
            Save level
          </Button>
          {v.source === "settings.local.yaml" && (
            <Button variant="outline" onClick={() => save(null)} disabled={busy}>
              <RotateCcw /> Use config.yaml
            </Button>
          )}
        </CardContent>
      </Card>
      <Card>
        <CardHeader>
          <div>
            <CardTitle>Log file</CardTitle>
            <CardDescription>
              One JSON object per line, in UTC. It rotates at {v.max_mb} MB and keeps {v.backups} older files (<Mono className="text-xs">logging</Mono> in
              config.yaml, or <Mono className="text-xs">PRISM_LOG_DIR</Mono> for another folder).
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-1 text-sm">
          <div>
            <Mono className="text-xs">{v.file}</Mono>
          </div>
          {v.files.length > 1 && <div className="text-xs text-muted-foreground">Files now: {v.files.join(", ")}</div>}
        </CardContent>
      </Card>
    </div>
  );
}
