// Fill history (D217): the days before the first run, built from the datalake.
import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { History, Square } from "lucide-react";
import { api } from "@/api";
import { Callout, ErrorState } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect } from "@/components/ui/input";

/** About how long: a guess from the last run. */
export function aboutTime(seconds: number): string {
  if (seconds < 60) return "less than a minute";
  const minutes = Math.round(seconds / 60);
  if (minutes < 90) return `about ${minutes} ${minutes === 1 ? "minute" : "minutes"}`;
  return `about ${Math.round(minutes / 60)} hours`;
}

/** On the page of a published model that keeps history, while its table has no old versions. `onDone`: a fill came to its end. */
export function FillHistory({ domain, model, engine, blocked, oldVersions, onDone }: {
  domain: string;
  model: string;
  engine: string;
  blocked?: string; // why it cannot start now, for example changes that are not saved
  oldVersions: number;
  onDone: () => void;
}) {
  const [open, setOpen] = useState(false);
  const [first, setFirst] = useState("");
  const [every, setEvery] = useState<"day" | "month">("day");
  const plan = useQuery({
    queryKey: ["models", domain, "fill-plan", model, engine, first, every],
    queryFn: () => api.fillPlan(domain, model, engine, first, every),
    enabled: open && oldVersions === 0,
    placeholderData: (before) => before,
  });
  const progress = useQuery({
    queryKey: ["models", domain, "fill-progress", model],
    queryFn: () => api.fillProgress(domain, model),
    refetchInterval: (q) => (q.state.data?.running ? 1500 : false),
  });
  const running = progress.data?.running;
  const wasRunning = useRef(false);
  useEffect(() => {
    if (wasRunning.current && progress.data && !running) onDone();
    wasRunning.current = !!running;
  }, [running]); // eslint-disable-line react-hooks/exhaustive-deps
  const start = useMutation({
    mutationFn: () => api.fillStart(domain, model, engine, first, every),
    onSuccess: () => progress.refetch(),
  });
  const stop = useMutation({ mutationFn: () => api.fillStop(domain, model), onSuccess: () => progress.refetch() });
  if (running) {
    return (
      <div className="space-y-2 rounded-lg border p-4 text-sm" role="status">
        <div className="flex items-center justify-between gap-3">
          <span className="font-medium">Filling the past: build {Math.min(running.done + 1, running.builds)} of {running.builds}{running.day ? ` (${running.day})` : " (the rows of now)"}</span>
          <Button size="sm" variant="outline" onClick={() => stop.mutate()} disabled={running.stopping || stop.isPending}>
            <Square /> {running.stopping ? "Stopping…" : "Stop"}
          </Button>
        </div>
        <div className="h-2 overflow-hidden rounded-full bg-muted" role="progressbar" aria-label="Builds done" aria-valuenow={running.done} aria-valuemin={0} aria-valuemax={running.builds}>
          <div className="h-full rounded-full bg-primary transition-all" style={{ width: `${(100 * running.done) / running.builds}%` }} />
        </div>
        <p className="text-xs text-muted-foreground">You can leave this page. The table changes only at the end, in one step.</p>
      </div>
    );
  }
  if (oldVersions > 0) return null;
  const p = plan.data;
  return (
    <div className="space-y-3 rounded-lg border p-4 text-sm">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="font-medium">The past of this table</div>
          <p className="text-xs text-muted-foreground">History starts with the first run. PRISM can build the days before it from the datalake.</p>
        </div>
        {!open && <Button size="sm" variant="outline" onClick={() => setOpen(true)}><History /> Fill history</Button>}
      </div>
      {open && (
        <>
          <ErrorState error={plan.error ?? start.error} />
          {p && (p.earliest || !p.why) && (
            <div className="flex flex-wrap items-end gap-3">
              <div>
                <Label className="block">First day</Label>
                <Input type="date" aria-label="First day" className="mt-1 w-40" value={first || p.earliest || ""} min={p.earliest ?? undefined} onChange={(e) => setFirst(e.target.value)} />
              </div>
              <div>
                <Label className="block">Build the rows of</Label>
                <NativeSelect aria-label="Build the rows of" className="mt-1 w-64" value={every} onChange={(e) => setEvery(e.target.value as "day" | "month")}>
                  <option value="day">Each day</option>
                  <option value="month">The last day of each month</option>
                </NativeSelect>
              </div>
            </div>
          )}
          {p?.why ? <Callout tone="warn" icon={<History />} title="The past cannot be filled now">{p.why}</Callout> : p && (
            <>
              <p>
                <strong>{p.builds.toLocaleString()} builds</strong>
                {p.seconds ? `, ${aboutTime(p.seconds)}.` : ". PRISM can tell the time after the first run of this model."}{" "}
                <span className="text-muted-foreground">{p.first_build !== p.first && `The first build is for ${p.first_build}. `}{p.every_day ? "The model uses a value of the run, such as the business date, so no build is left out." : "Days without a change in the datalake are left out."} The last build gives the rows of now.</span>
              </p>
              {p.notes.map((n) => <p key={n} className="text-xs text-muted-foreground">{n}</p>)}
              {blocked && <p className="text-xs text-muted-foreground">{blocked}</p>}
            </>
          )}
          <div className="flex gap-2">
            <Button size="sm" onClick={() => start.mutate()} disabled={!p || !!p.why || !!blocked || start.isPending || plan.isPlaceholderData}>
              <History /> {p && !p.why ? `Start ${p.builds.toLocaleString()} builds` : "Start"}
            </Button>
            <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>Close</Button>
          </div>
        </>
      )}
    </div>
  );
}
