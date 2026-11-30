import { AlertTriangle, CheckCircle2, CircleDashed, MinusCircle, XCircle } from "lucide-react";
import { Badge } from "@/components/ui/badge";
import { checkTone, runStatus, type Tone } from "@/format";

const ICON: Record<Tone, typeof CheckCircle2> = {
  good: CheckCircle2,
  bad: XCircle,
  warn: AlertTriangle,
  muted: MinusCircle,
};

export function RunStatusBadge({ status }: { status: string | null | undefined }) {
  if (!status) {
    return (
      <Badge tone="outline">
        <CircleDashed /> Not run yet
      </Badge>
    );
  }
  const s = runStatus(status);
  const Icon = ICON[s.tone];
  return (
    <Badge tone={s.tone}>
      <Icon /> {s.label}
    </Badge>
  );
}

export function CheckStatusBadge({ status }: { status: string }) {
  const tone = checkTone(status);
  const Icon = ICON[tone];
  return (
    <Badge tone={tone} className="min-w-16 justify-center">
      <Icon /> {status === "pass" ? "Pass" : status === "warn" ? "Warn" : "FAIL"}
    </Badge>
  );
}

export function StatusIcon({ tone, className }: { tone: Tone; className?: string }) {
  const Icon = ICON[tone];
  const color = { good: "text-success", bad: "text-danger", warn: "text-warning", muted: "text-muted-foreground" }[tone];
  return <Icon className={`${color} ${className ?? "size-4"}`} />;
}
