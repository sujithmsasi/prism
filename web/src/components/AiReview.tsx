// How far to trust an AI suggestion, and what to check before accepting it (D153).
// The level and the list come from core; this only shows them and keeps the ticks.
import { useCallback, useMemo, useState } from "react";
import { ListChecks } from "lucide-react";
import type { AiConfidence, ReviewItem } from "@/api";
import { Badge } from "@/components/ui/badge";
import { Checkbox } from "@/components/ui/input";
import { cn } from "@/lib/utils";

const LEVEL: Record<AiConfidence["level"], { tone: "good" | "warn" | "bad"; label: string }> = {
  high: { tone: "good", label: "High confidence" },
  medium: { tone: "warn", label: "Medium confidence" },
  low: { tone: "bad", label: "Low confidence: check closely" },
};

export function ConfidenceBadge({ confidence }: { confidence: AiConfidence }) {
  const { tone, label } = LEVEL[confidence.level];
  return (
    <Badge tone={tone} dot data-testid="ai-confidence" title={confidence.reasons.join(" ")}>
      {label}
    </Badge>
  );
}

/** The level and the reasons behind it, in plain words. */
export function ConfidenceNote({ confidence, className }: { confidence: AiConfidence; className?: string }) {
  return (
    <div className={cn("space-y-1", className)} aria-label="How sure the AI is">
      <ConfidenceBadge confidence={confidence} />
      <ul className="list-disc space-y-0.5 pl-5 text-xs text-muted-foreground">
        {confidence.reasons.map((r) => (
          <li key={r}>{r}</li>
        ))}
      </ul>
      {confidence.needs_review && (
        <p className="text-xs font-medium text-danger">A person must look at this closely before it is accepted.</p>
      )}
    </div>
  );
}

const tickKey = (i: ReviewItem, scope: string) => `${scope}\u0000${i.id}\u0000${i.text}`;

/** Ticks for a check list. A tick is kept per item text and scope (such as the option picked), so an item whose
 * text changes, or the list of another option, must be ticked again. */
export function useTicks(items: ReviewItem[] | null | undefined, scope = "") {
  const [ticked, setTicked] = useState<Set<string>>(() => new Set());
  const list = useMemo(() => items ?? [], [items]);
  const toggle = useCallback(
    (item: ReviewItem) =>
      setTicked((prev) => {
        const next = new Set(prev);
        const k = tickKey(item, scope);
        if (next.has(k)) next.delete(k);
        else next.add(k);
        return next;
      }),
    [scope],
  );
  const isTicked = useCallback((item: ReviewItem) => ticked.has(tickKey(item, scope)), [ticked, scope]);
  const checkedIds = list.filter(isTicked).map((i) => i.id);
  return { items: list, toggle, isTicked, checkedIds, allTicked: checkedIds.length === list.length };
}

/** "Check these things": one tick box per item; accepting stays off until every box is ticked. */
export function ReviewChecklist({
  ticks,
  action,
  className,
}: {
  ticks: ReturnType<typeof useTicks>;
  action: string;
  className?: string;
}) {
  if (ticks.items.length === 0) return null;
  return (
    <fieldset className={cn("space-y-1.5 rounded-md border bg-background p-3", className)} aria-label="Check these things">
      <legend className="flex items-center gap-1.5 px-1 text-xs font-medium">
        <ListChecks className="size-3.5 text-primary" /> Check these things, then tick each one to {action}
      </legend>
      {ticks.items.map((item) => (
        <label key={item.id} className="flex cursor-pointer items-start gap-2 text-xs">
          <Checkbox className="mt-0.5" checked={ticks.isTicked(item)} onChange={() => ticks.toggle(item)} aria-label={item.label} />
          <span>
            <span className="font-medium">{item.label}</span>
            {item.changed && (
              <Badge tone="info" className="ml-1.5 align-middle">
                Changed
              </Badge>
            )}
            <span className="block text-muted-foreground">{item.text}</span>
          </span>
        </label>
      ))}
      {!ticks.allTicked && (
        <p className="pt-0.5 text-[11px] text-muted-foreground">
          {ticks.items.length - ticks.checkedIds.length} of {ticks.items.length} still to tick.
        </p>
      )}
    </fieldset>
  );
}
