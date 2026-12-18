import { useEffect, useState, type ReactNode } from "react";
import { AlertCircle, Loader2 } from "lucide-react";
import { requestIdOf } from "@/api";
import { plainError } from "@/format";
import { href } from "@/router";
import { cn } from "@/lib/utils";

/** Seconds since `on` became true; 0 while it is false. */
export function useElapsed(on: boolean): number {
  const [seconds, setSeconds] = useState(0);
  useEffect(() => {
    setSeconds(0);
    if (!on) return;
    const start = Date.now();
    const timer = setInterval(() => setSeconds(Math.floor((Date.now() - start) / 1000)), 1000);
    return () => clearInterval(timer);
  }, [on]);
  return seconds;
}

/**
 * The buttons for the next step of a page, with a short status line on the left.
 *
 * The bar sticks to the bottom of the window, so the next step is always one click away on a long page:
 * - `sticky="always"` keeps it there all the time (long forms such as the spec editor);
 * - `sticky="working"` keeps it there only while background work runs or after that work failed, so the person
 *   sees the progress and the result even after scrolling up to read the page.
 *
 * `attached` draws the bar as the bottom strip of the card just above it (that card takes `rounded-b-none`).
 */
export function ActionBar({
  children,
  status,
  working = null,
  workingNote,
  error = null,
  sticky = "working",
  attached = false,
  label = "Next step",
  className,
}: {
  children: ReactNode;
  /** Shown on the left when nothing runs and nothing failed. */
  status?: ReactNode;
  /** What is running, for example "Drafting with AI". Null when nothing runs. */
  working?: string | null;
  /** One more line while it runs, for example how long it takes and what happens next. */
  workingNote?: ReactNode;
  error?: unknown;
  sticky?: "always" | "working";
  attached?: boolean;
  label?: string;
  className?: string;
}) {
  const seconds = useElapsed(working !== null);
  const stuck = sticky === "always" || working !== null || !!error;
  return (
    <div
      role="region"
      aria-label={label}
      data-testid="action-bar"
      data-sticky={stuck ? "true" : "false"}
      className={cn(
        "flex flex-wrap items-center gap-x-4 gap-y-2 border bg-card px-5 py-3",
        attached ? "rounded-b-xl" : "rounded-xl",
        stuck && "sticky bottom-3 z-20 shadow-lg",
        className,
      )}
    >
      <div className="min-w-0 flex-1 text-xs" aria-live="polite">
        {working !== null ? (
          <span className="flex items-start gap-2 font-medium text-foreground">
            <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin text-primary" aria-hidden />
            <span>
              {working}… {seconds > 0 && <span className="tabular-nums text-muted-foreground">{seconds}s</span>}
              {workingNote && <span className="block font-normal text-muted-foreground">{workingNote}</span>}
            </span>
          </span>
        ) : error ? (
          <span role="alert" className="flex items-start gap-2 text-danger">
            <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden />
            <span>
              {plainError(error)}
              {requestIdOf(error) && (
                <a href={href.logs({ request: requestIdOf(error)! })} className="ml-2 whitespace-nowrap underline underline-offset-2">
                  Details in App logs
                </a>
              )}
            </span>
          </span>
        ) : (
          <span className="text-muted-foreground">{status}</span>
        )}
      </div>
      <div className="ml-auto flex flex-wrap justify-end gap-2">{children}</div>
    </div>
  );
}
