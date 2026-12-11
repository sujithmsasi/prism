// Small shared pieces for run groups (D80, D91): status badges and plain-words labels for triggers and policies.
import { AlertTriangle, CheckCircle2, CircleDashed, MinusCircle, PauseCircle, SkipForward, XCircle } from "lucide-react";
import type { FailurePolicy, GroupRunStatus, MemberRunStatus, RunGroupCandidate, RunGroupSpec, RunGroupSummary } from "@/api";
import { Badge } from "@/components/ui/badge";

type Tone = "good" | "bad" | "warn" | "info" | "muted" | "outline";

export const GROUP_STATUS: Record<GroupRunStatus, { label: string; tone: Tone }> = {
  succeeded: { label: "Succeeded", tone: "good" },
  partial: { label: "Partial", tone: "warn" },
  failed: { label: "Failed", tone: "bad" },
  no_input: { label: "Nothing to load", tone: "muted" },
};

export const MEMBER_STATUS: Record<MemberRunStatus, { label: string; tone: Tone }> = {
  succeeded: { label: "Succeeded", tone: "good" },
  skipped: { label: "Already loaded", tone: "muted" },
  no_input: { label: "Nothing to load", tone: "muted" },
  failed: { label: "Failed", tone: "bad" },
  skipped_dependency: { label: "Skipped: dependency", tone: "warn" },
  not_started: { label: "Not started", tone: "warn" },
  not_runnable_locally: { label: "Runs in AWS only", tone: "outline" },
};

const ICONS: Record<Tone, typeof CheckCircle2> = {
  good: CheckCircle2,
  bad: XCircle,
  warn: AlertTriangle,
  info: CircleDashed,
  muted: MinusCircle,
  outline: PauseCircle,
};

export function GroupRunBadge({ status }: { status: GroupRunStatus | null | undefined }) {
  if (!status) {
    return (
      <Badge tone="outline">
        <CircleDashed /> Not run yet
      </Badge>
    );
  }
  const s = GROUP_STATUS[status] ?? { label: status, tone: "muted" as Tone };
  const Icon = ICONS[s.tone];
  return (
    <Badge tone={s.tone}>
      <Icon /> {s.label}
    </Badge>
  );
}

export function MemberStatusBadge({ status }: { status: MemberRunStatus }) {
  const s = MEMBER_STATUS[status] ?? { label: status, tone: "muted" as Tone };
  const Icon = status === "skipped_dependency" ? SkipForward : ICONS[s.tone];
  return (
    <Badge tone={s.tone}>
      <Icon /> {s.label}
    </Badge>
  );
}

export const GROUP_SPEC_STATUS: Record<RunGroupSummary["status"], { label: string; tone: Tone }> = {
  draft: { label: "Draft", tone: "warn" },
  published: { label: "Published", tone: "good" },
  baseline: { label: "In repo", tone: "info" },
};

export const POLICY: Record<FailurePolicy, { label: string; hint: string }> = {
  continue: { label: "Continue", hint: "A failed member stops nothing else. Members that wait on it still run once it has finished." },
  stop_dependents: { label: "Skip dependants", hint: "Members that wait on a failed member, directly or through others, are skipped. The rest run." },
  stop_all: { label: "Stop the group", hint: "The first failure skips every member that has not started yet." },
};

export function triggerText(g: Pick<RunGroupSpec, "trigger" | "schedule" | "wait_limit_minutes">): string {
  if (g.trigger === "schedule") return `On a schedule: ${g.schedule ?? ""}`;
  if (g.trigger === "on_inputs") {
    return `When every member's input has arrived${g.wait_limit_minutes ? ` (or after ${g.wait_limit_minutes} min, the ready ones)` : ""}`;
  }
  return "Manually, from Run group now or the scheduler (Control-M)";
}

export function SizeBadge({ size }: { size: RunGroupCandidate["size"] }) {
  const tone: Tone = size.class === "large" ? "bad" : size.class === "medium" ? "info" : size.class === "small" ? "good" : "outline";
  return (
    <Badge tone={tone} title={size.basis}>
      {size.class === "unknown" ? "Not measured" : size.class.charAt(0).toUpperCase() + size.class.slice(1)}
    </Badge>
  );
}

export function minutes(value: number | null | undefined): string {
  if (value == null) return "—";
  if (value < 1) return `${Math.max(1, Math.round(value * 60))} s`;
  return `${value.toFixed(value < 10 ? 1 : 0)} min`;
}
