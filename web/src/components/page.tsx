import type { ReactNode } from "react";
import { AlertCircle, Inbox } from "lucide-react";
import { requestIdOf } from "@/api";
import { cn } from "@/lib/utils";
import { href } from "@/router";
import { Card } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";

export function PageHeader({
  eyebrow,
  title,
  description,
  meta,
  actions,
}: {
  eyebrow?: ReactNode;
  title: ReactNode;
  description?: ReactNode;
  meta?: ReactNode;
  actions?: ReactNode;
}) {
  return (
    <div className="flex flex-col gap-4 lg:flex-row lg:flex-wrap lg:items-start lg:justify-between">
      {/* The title keeps at least 22rem; a long toolbar wraps onto its own line instead of squeezing it. */}
      <div className="min-w-0 space-y-1.5 lg:min-w-[22rem] lg:flex-1 lg:basis-[22rem]">
        {eyebrow && <div className="text-xs font-medium uppercase tracking-wider text-muted-foreground">{eyebrow}</div>}
        <h1 className="flex flex-wrap items-center gap-3 text-2xl font-semibold tracking-tight">{title}</h1>
        {description && <p className="max-w-3xl text-sm text-muted-foreground">{description}</p>}
        {meta && <div className="flex flex-wrap items-center gap-x-5 gap-y-1 pt-1 text-xs text-muted-foreground">{meta}</div>}
      </div>
      {actions && <div className="flex min-w-0 flex-wrap items-center gap-2 lg:max-w-full lg:justify-end">{actions}</div>}
    </div>
  );
}

export function Meta({ icon, label, children }: { icon?: ReactNode; label: string; children: ReactNode }) {
  return (
    <span className="inline-flex items-center gap-1.5 [&_svg]:size-3.5">
      {icon}
      <span>{label}</span>
      <span className="font-medium text-foreground">{children}</span>
    </span>
  );
}

export function StatCard({
  label,
  value,
  hint,
  icon,
  tone,
}: {
  label: string;
  value: ReactNode;
  hint?: ReactNode;
  icon?: ReactNode;
  tone?: "good" | "bad" | "warn";
}) {
  const t = STAT_TONES[tone ?? "info"];
  return (
    <Card className={cn("relative overflow-hidden border-t-[3px] p-4", t.top)}>
      <div aria-hidden className={cn("pointer-events-none absolute inset-x-0 top-0 h-16 bg-gradient-to-b to-transparent", t.wash)} />
      <div className="relative flex items-center justify-between gap-2 text-xs font-medium text-muted-foreground">
        {label}
        {icon && <span className={cn("grid size-7 place-items-center rounded-md [&_svg]:size-4", t.chip)}>{icon}</span>}
      </div>
      <div className={cn("relative mt-1.5 text-2xl font-semibold tabular-nums tracking-tight", t.value)}>{value}</div>
      {hint && <div className="relative mt-0.5 text-xs text-muted-foreground">{hint}</div>}
    </Card>
  );
}

/** KPI tile colours (D137): a top rule, a soft wash under it, a tinted icon chip and a coloured value per tone. */
const STAT_TONES = {
  info: { top: "border-t-primary/70", wash: "from-info-soft/70 dark:from-info-soft/40", chip: "bg-info-soft text-primary", value: "text-foreground" },
  good: { top: "border-t-success/70", wash: "from-success-soft/70 dark:from-success-soft/40", chip: "bg-success-soft text-success", value: "text-success" },
  bad: { top: "border-t-danger/70", wash: "from-danger-soft/70 dark:from-danger-soft/40", chip: "bg-danger-soft text-danger", value: "text-danger" },
  warn: { top: "border-t-warning/70", wash: "from-warning-soft/70 dark:from-warning-soft/40", chip: "bg-warning-soft text-warning", value: "text-warning" },
} as const;

export function EmptyState({ title, children, icon }: { title: string; children?: ReactNode; icon?: ReactNode }) {
  return (
    <div className="flex flex-col items-center justify-center rounded-xl border border-dashed px-6 py-12 text-center">
      <div className="mb-3 rounded-full bg-muted p-3 text-muted-foreground [&_svg]:size-5">{icon ?? <Inbox />}</div>
      <div className="text-sm font-medium">{title}</div>
      {children && <div className="mt-1 max-w-md text-sm text-muted-foreground">{children}</div>}
    </div>
  );
}

/** An error message; an API error also links to its request's lines on the App logs page (D89). */
export function ErrorState({ error, stripStatus = false }: { error: unknown; stripStatus?: boolean }) {
  if (!error) return null;
  const text = error instanceof Error ? error.message : String(error);
  const rid = requestIdOf(error);
  return (
    <div role="alert" className="flex items-start gap-3 rounded-lg border border-danger/30 bg-danger-soft px-4 py-3 text-sm text-danger">
      <AlertCircle className="mt-0.5 size-4 shrink-0" />
      <span className="min-w-0 flex-1">
        {stripStatus ? text.replace(/^\d+: /, "") : text}
        {rid && (
          <a href={href.logs({ request: rid })} className="ml-2 whitespace-nowrap text-xs text-danger underline underline-offset-2">
            Request {rid} · view in App logs
          </a>
        )}
      </span>
    </div>
  );
}

export function Callout({
  tone = "info",
  icon,
  title,
  children,
  action,
}: {
  tone?: "info" | "warn" | "bad" | "good";
  icon?: ReactNode;
  title: ReactNode;
  children?: ReactNode;
  action?: ReactNode;
}) {
  const tones = {
    info: "border-primary/25 bg-info-soft",
    warn: "border-warning/30 bg-warning-soft",
    bad: "border-danger/30 bg-danger-soft",
    good: "border-success/30 bg-success-soft",
  };
  const iconTone = { info: "text-primary", warn: "text-warning", bad: "text-danger", good: "text-success" };
  return (
    <div className={cn("flex items-start gap-3 rounded-lg border px-4 py-3", tones[tone])}>
      {icon && <div className={cn("mt-0.5 shrink-0 [&_svg]:size-4", iconTone[tone])}>{icon}</div>}
      <div className="min-w-0 flex-1 text-sm">
        <div className="font-medium">{title}</div>
        {children && <div className="mt-0.5 text-foreground/80">{children}</div>}
      </div>
      {action && <div className="shrink-0">{action}</div>}
    </div>
  );
}

export function PageSkeleton() {
  return (
    <div className="space-y-6">
      <Skeleton className="h-8 w-72" />
      <Skeleton className="h-4 w-96" />
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {[0, 1, 2, 3].map((i) => (
          <Skeleton key={i} className="h-24" />
        ))}
      </div>
      <Skeleton className="h-64" />
    </div>
  );
}

export const Mono = ({ children, className }: { children: ReactNode; className?: string }) => (
  <span className={cn("font-mono text-[13px]", className)}>{children}</span>
);
