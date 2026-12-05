// Browser errors go to the server's app log as prism.web (D89), so a script error shows on the App logs page next
// to the request that caused it. The server limits how many it takes; this sends each distinct message once a minute.
import { api } from "@/api";

const recent = new Map<string, number>();

export function reportClientError(message: string, detail?: string | null): void {
  const now = Date.now();
  const key = message.slice(0, 200);
  if ((recent.get(key) ?? 0) > now - 60_000) return;
  recent.set(key, now);
  api
    .clientLog({ level: "ERROR", message: message.slice(0, 2000), detail: detail?.slice(0, 8000) ?? null, url: window.location.href })
    .catch(() => {
      /* the server is unreachable: nothing to log to */
    });
}

export function installErrorReporting(target: Window = window): void {
  target.addEventListener("error", (e: ErrorEvent) => {
    reportClientError(e.message || "Script error", e.error instanceof Error ? e.error.stack : `${e.filename}:${e.lineno}`);
  });
  target.addEventListener("unhandledrejection", (e: PromiseRejectionEvent) => {
    const reason = e.reason;
    reportClientError(
      `Unhandled promise rejection: ${reason instanceof Error ? reason.message : String(reason)}`,
      reason instanceof Error ? reason.stack : null,
    );
  });
}
