// The run group editor (D80, D91): a form in four steps, never hand-written YAML. Core checks every change through
// the preview call; the YAML on the right is what is saved.
import { useEffect, useMemo, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  ArrowDown,
  ArrowLeft,
  ArrowRight,
  ArrowUp,
  Boxes,
  CalendarClock,
  Check,
  ClipboardCheck,
  FileCode2,
  Hand,
  ListOrdered,
  Loader2,
  Rocket,
  Save,
  Search,
  SlidersHorizontal,
  Users,
  Workflow,
  X,
} from "lucide-react";
import { api, type FailurePolicy, type RunGroupCandidate, type RunGroupPreview, type RunGroupSpec, type RunGroupTrigger } from "@/api";
import { ConnectorIcon } from "@/components/health";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { POLICY, SizeBadge, minutes } from "@/components/RunGroupBits";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { cn } from "@/lib/utils";
import { useRunGroup, useRunGroupCandidates } from "@/queries";
import { href } from "@/router";

const STEPS = [
  { label: "Name and trigger", icon: CalendarClock },
  { label: "Members", icon: Users },
  { label: "Order and settings", icon: SlidersHorizontal },
  { label: "Review", icon: ClipboardCheck },
];

const TRIGGERS: { value: RunGroupTrigger; label: string; hint: string; icon: typeof Hand }[] = [
  { value: "schedule", label: "On a schedule", hint: "A cron schedule; the scheduler (Control-M) runs the group then", icon: CalendarClock },
  { value: "on_inputs", label: "When inputs arrive", hint: "Once every member's input is there, or the ready ones after a wait limit", icon: Workflow },
  { value: "manual", label: "Manually", hint: "Run group now here, or started by the scheduler (Control-M)", icon: Hand },
];

const SCHEDULES = [
  { label: "Daily 06:00 UTC", value: "cron(0 6 * * ? *)" },
  { label: "Daily 02:00 UTC", value: "cron(0 2 * * ? *)" },
  { label: "Every hour", value: "cron(0 * * * ? *)" },
  { label: "Weekdays 07:30 UTC", value: "cron(30 7 ? * MON-FRI *)" },
];

export const emptyGroup = (): RunGroupSpec => ({
  name: "",
  description: "",
  owner: "",
  enabled: true,
  trigger: "manual",
  schedule: null,
  wait_limit_minutes: null,
  max_parallel: 4,
  failure_policy: "continue",
  job_fails_on: "partial",
  member_timeout_minutes: 20,
  budget: { max_members: 40, max_minutes: 45 },
  members: [],
});

/** The body the API takes: empty optional fields left out, so the YAML stays tidy. */
export function toBody(spec: RunGroupSpec): Partial<RunGroupSpec> {
  const body: Partial<RunGroupSpec> = { ...spec };
  delete body.spec_version;
  delete body.domain;
  if (!spec.description?.trim()) delete body.description;
  if (!spec.owner?.trim()) delete body.owner;
  if (spec.trigger !== "schedule") delete body.schedule;
  if (spec.trigger !== "on_inputs" || !spec.wait_limit_minutes) delete body.wait_limit_minutes;
  return body;
}

function Steps({ at, onPick, reachable }: { at: number; onPick: (i: number) => void; reachable: number }) {
  return (
    <ol className="flex flex-wrap items-center gap-2" aria-label="Run group steps">
      {STEPS.map((s, i) => {
        const Icon = i < at ? Check : s.icon;
        const canPick = i !== at && i <= reachable;
        return (
          <li key={s.label} className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => canPick && onPick(i)}
              className={cn(
                "flex items-center gap-2 rounded-full border px-3 py-1.5 text-xs font-medium [&_svg]:size-3.5",
                i < at && "cursor-pointer border-success/40 bg-success-soft text-success",
                i === at && "border-primary/50 bg-info-soft text-primary",
                i > at && (canPick ? "cursor-pointer text-foreground" : "cursor-default text-muted-foreground"),
              )}
              aria-current={i === at ? "step" : undefined}
            >
              <Icon /> {i + 1}. {s.label}
            </button>
            {i < STEPS.length - 1 && <span className="h-px w-4 bg-border" />}
          </li>
        );
      })}
    </ol>
  );
}

function Field({ label, hint, error, children, htmlFor }: { label: string; hint?: string; error?: string; children: React.ReactNode; htmlFor?: string }) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
      {error ? <p className="text-xs text-danger">{error}</p> : hint ? <p className="text-xs text-muted-foreground">{hint}</p> : null}
    </div>
  );
}

function Choice({ active, onClick, icon, label, hint }: { active: boolean; onClick: () => void; icon?: React.ReactNode; label: string; hint: string }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn(
        "flex h-full flex-col items-start gap-1 rounded-lg border p-3 text-left transition-colors hover:bg-accent [&_svg]:size-4",
        active ? "border-primary/60 bg-info-soft ring-1 ring-primary/30" : "bg-card",
      )}
    >
      <span className={cn("flex items-center gap-2 text-sm font-medium", active && "text-primary")}>
        {icon} {label}
      </span>
      <span className="text-xs text-muted-foreground">{hint}</span>
    </button>
  );
}

export function RunGroupEditor({ domain, group, add }: { domain: string; group: string; add: string[] }) {
  const isNew = group === "new";
  const existing = useRunGroup(domain, isNew ? "" : group);
  const candidates = useRunGroupCandidates(domain, isNew ? null : group);
  const qc = useQueryClient();
  const [spec, setSpec] = useState<RunGroupSpec | null>(isNew ? { ...emptyGroup(), members: add.map((o) => ({ object: o, after: [] })) } : null);
  const [step, setStep] = useState(isNew && add.length ? 0 : 0);
  const [reachable, setReachable] = useState(isNew ? 0 : STEPS.length - 1);
  const [preview, setPreview] = useState<RunGroupPreview | null>(null);
  const [busy, setBusy] = useState<"save" | "publish" | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!isNew && existing.data && !spec) {
      const s = existing.data.spec;
      const members = [...s.members];
      for (const o of add) if (!members.some((m) => m.object === o)) members.push({ object: o, after: [] });
      setSpec({ ...emptyGroup(), ...s, description: s.description ?? "", owner: s.owner ?? "", members });
      if (add.length) setStep(1);
    }
  }, [existing.data, isNew, spec, add]);

  useEffect(() => {
    if (!spec) return;
    const t = setTimeout(() => {
      api
        .previewRunGroup(domain, toBody({ ...spec, name: isNew ? spec.name : group }))
        .then(setPreview)
        .catch(() => setPreview(null));
    }, 250);
    return () => clearTimeout(t);
  }, [spec, domain, group, isNew]);

  if (!isNew && existing.error) return <ErrorState error={existing.error} />;
  if (!spec || candidates.isLoading) return <PageSkeleton />;

  const set = (patch: Partial<RunGroupSpec>) => setSpec({ ...spec, ...patch });
  const name = isNew ? spec.name : group;
  const nameError = name && !/^[a-z][a-z0-9_]*$/.test(name) ? "snake_case: lowercase letters, digits and underscores, starting with a letter" : undefined;
  const fieldError = (path: string) => preview?.errors.find((e) => e.path === path || e.path.startsWith(`${path}.`))?.message;
  const rows = candidates.data ?? [];
  const stepValid = [
    !!name && !nameError && !fieldError("schedule") && !fieldError("wait_limit_minutes") && (spec.trigger !== "schedule" || !!spec.schedule),
    spec.members.length > 0,
    !preview?.errors.length,
    !!preview?.valid,
  ];
  const go = (i: number) => {
    setStep(i);
    setReachable((r) => Math.max(r, i));
  };

  const save = async (andPublish: boolean) => {
    setBusy(andPublish ? "publish" : "save");
    setError(null);
    try {
      let detail = await api.saveRunGroup(domain, name, toBody(spec));
      if (andPublish && detail.status === "draft") detail = await api.publishRunGroup(domain, name);
      qc.setQueryData(["run-groups", domain, "detail", name], detail);
      await qc.invalidateQueries({ queryKey: ["run-groups", domain] });
      await qc.invalidateQueries({ queryKey: ["object"] });
      window.location.hash = href.runGroup(domain, name);
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(null);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Run groups"
        title={isNew ? "New run group" : <>Edit <Mono className="text-2xl">{group}</Mono></>}
        description="Pick small objects that can run together in one execution, say when the group runs, and what a failure does. Saving makes a draft; publishing makes it the version that runs and can go to the domain repository."
      />
      <Steps at={step} onPick={go} reachable={reachable} />
      <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_400px]">
        <Card className="min-w-0">
          <CardHeader className="flex-col gap-1">
            <CardTitle>{STEPS[step].label}</CardTitle>
            <CardDescription>
              {
                [
                  "Name the group and choose what starts it.",
                  "Tick the objects that run together. Streaming sources, large objects and objects already in another group cannot be ticked.",
                  "Set the run order, what waits on what, how many members run at once and what a failure does.",
                  "Check the plan, then save the group as a draft or publish it.",
                ][step]
              }
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-5">
            {step === 0 && (
              <>
                <div className="grid gap-4 md:grid-cols-2">
                  <Field label="Name" htmlFor="rg-name" error={nameError} hint={isNew ? "snake_case, unique in the domain" : "The name cannot change"}>
                    <Input id="rg-name" value={name} disabled={!isNew} onChange={(e) => set({ name: e.target.value.trim().toLowerCase() })} placeholder="aps_daily_small" aria-invalid={!!nameError} />
                  </Field>
                  <Field label="Owner" htmlFor="rg-owner" hint="Gets one digest when the group is partial or failed">
                    <Input id="rg-owner" value={spec.owner ?? ""} onChange={(e) => set({ owner: e.target.value })} placeholder="domain owner" />
                  </Field>
                </div>
                <Field label="Description" htmlFor="rg-desc">
                  <Textarea id="rg-desc" value={spec.description ?? ""} onChange={(e) => set({ description: e.target.value })} placeholder="Small APS reference tables loaded together after the nightly extract" />
                </Field>
                <div className="space-y-2">
                  <Label>Trigger</Label>
                  <div className="grid gap-3 md:grid-cols-3">
                    {TRIGGERS.map((t) => (
                      <Choice key={t.value} active={spec.trigger === t.value} onClick={() => set({ trigger: t.value })} icon={<t.icon />} label={t.label} hint={t.hint} />
                    ))}
                  </div>
                </div>
                {spec.trigger === "schedule" && (
                  <Field label="Schedule (cron)" htmlFor="rg-cron" error={fieldError("schedule")} hint="EventBridge style cron(min hour day month weekday year), or five fields. Times are UTC.">
                    <Input id="rg-cron" value={spec.schedule ?? ""} onChange={(e) => set({ schedule: e.target.value })} placeholder="cron(0 6 * * ? *)" className="font-mono" />
                    <div className="flex flex-wrap gap-1.5 pt-1">
                      {SCHEDULES.map((p) => (
                        <button key={p.value} type="button" onClick={() => set({ schedule: p.value })} className={cn("rounded-full border px-2.5 py-0.5 text-xs hover:bg-accent", spec.schedule === p.value && "border-primary/50 bg-info-soft text-primary")}>
                          {p.label}
                        </button>
                      ))}
                    </div>
                  </Field>
                )}
                {spec.trigger === "on_inputs" && (
                  <Field label="Wait limit (minutes, optional)" htmlFor="rg-wait" error={fieldError("wait_limit_minutes")} hint="After this long, the members whose input has arrived run without the rest. Empty waits for all.">
                    <Input id="rg-wait" type="number" min={1} className="w-40" value={spec.wait_limit_minutes ?? ""} onChange={(e) => set({ wait_limit_minutes: e.target.value ? Number(e.target.value) : null })} />
                  </Field>
                )}
                <label className="flex items-center gap-2 text-sm">
                  <Checkbox checked={spec.enabled} onChange={(e) => set({ enabled: e.target.checked })} /> Enabled
                  <span className="text-xs text-muted-foreground">A disabled group keeps its definition; its members run alone again.</span>
                </label>
              </>
            )}

            {step === 1 && <MemberPicker rows={rows} spec={spec} onChange={(members) => set({ members })} />}

            {step === 2 && <OrderAndSettings spec={spec} rows={rows} set={set} fieldError={fieldError} />}

            {step === 3 && <Review spec={spec} preview={preview} rows={rows} />}

            {error && <ErrorState error={error} />}
            <div className="flex flex-wrap items-center justify-between gap-2 border-t pt-4">
              <Button
                variant="ghost"
                onClick={() => (step ? setStep(step - 1) : (window.location.hash = isNew ? href.runGroups(domain) : href.runGroup(domain, group)))}
              >
                <ArrowLeft /> {step ? "Back" : "Cancel"}
              </Button>
              <div className="flex flex-wrap gap-2">
                {!isNew && step < STEPS.length - 1 && (
                  <Button variant="outline" onClick={() => save(false)} disabled={!!busy || !preview?.valid}>
                    {busy === "save" ? <Loader2 className="animate-spin" /> : <Save />} Save draft
                  </Button>
                )}
                {step < STEPS.length - 1 ? (
                  <Button onClick={() => go(step + 1)} disabled={!stepValid[step]}>
                    Continue <ArrowRight />
                  </Button>
                ) : (
                  <>
                    <Button variant="outline" onClick={() => save(false)} disabled={!!busy || !preview?.valid}>
                      {busy === "save" ? <Loader2 className="animate-spin" /> : <Save />} Save draft
                    </Button>
                    <Button onClick={() => save(true)} disabled={!!busy || !preview?.valid}>
                      {busy === "publish" ? <Loader2 className="animate-spin" /> : <Rocket />} Save and publish
                    </Button>
                  </>
                )}
              </div>
            </div>
          </CardContent>
        </Card>

        <Card className="h-fit min-w-0 xl:sticky xl:top-20">
          <CardHeader className="flex-col gap-1">
            <CardTitle className="flex items-center gap-2">
              <FileCode2 className="size-4 text-primary" /> Run group spec
              {preview && (
                <Badge tone={preview.valid ? "good" : "bad"}>
                  {preview.valid ? "Valid" : `${preview.errors.length + preview.problems.length} issue(s)`}
                </Badge>
              )}
            </CardTitle>
            <CardDescription>
              Saved as <Mono className="text-xs">run_groups/{name || "<name>"}.yaml</Mono>, checked by the same model as repo specs.
            </CardDescription>
          </CardHeader>
          <CardContent className="space-y-3">
            {preview && (preview.errors.length > 0 || preview.problems.length > 0) && (
              <ul className="space-y-1 text-xs text-danger" aria-label="Spec issues">
                {preview.errors.map((e) => (
                  <li key={`${e.path}:${e.message}`}>
                    <Mono className="text-xs">{e.path}</Mono>: {e.message}
                  </li>
                ))}
                {preview.problems.map((p) => (
                  <li key={p}>{p}</li>
                ))}
              </ul>
            )}
            <pre className="max-h-[480px] overflow-auto rounded-lg border bg-muted/40 p-3 font-mono text-xs leading-relaxed" aria-label="Run group spec preview">
              {preview?.yaml ?? (spec.members.length ? "Fill in the required fields to see the spec." : "Pick members to see the spec.")}
            </pre>
          </CardContent>
        </Card>
      </div>
    </div>
  );
}

function MemberPicker({ rows, spec, onChange }: { rows: RunGroupCandidate[]; spec: RunGroupSpec; onChange: (m: RunGroupSpec["members"]) => void }) {
  const [q, setQ] = useState("");
  const [system, setSystem] = useState("");
  const systems = useMemo(() => [...new Set(rows.map((r) => r.system))].sort(), [rows]);
  const picked = new Set(spec.members.map((m) => m.object));
  const shown = rows.filter(
    (r) => (!system || r.system === system) && (!q.trim() || `${r.object} ${r.description ?? ""}`.toLowerCase().includes(q.trim().toLowerCase())),
  );
  const toggle = (name: string, on: boolean) => {
    if (on) onChange([...spec.members, { object: name, after: [] }]);
    else onChange(spec.members.filter((m) => m.object !== name).map((m) => ({ ...m, after: m.after.filter((a) => a !== name) })));
  };
  const eligibleShown = shown.filter((r) => r.eligible);
  const allShown = eligibleShown.length > 0 && eligibleShown.every((r) => picked.has(r.object));
  const toggleShown = () => {
    if (allShown) {
      const drop = new Set(eligibleShown.map((r) => r.object));
      onChange(spec.members.filter((m) => !drop.has(m.object)).map((m) => ({ ...m, after: m.after.filter((a) => !drop.has(a)) })));
    } else {
      onChange([...spec.members, ...eligibleShown.filter((r) => !picked.has(r.object)).map((r) => ({ object: r.object, after: [] }))]);
    }
  };
  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center gap-2">
        <div className="relative min-w-56 flex-1">
          <Search className="absolute left-2.5 top-2 size-4 text-muted-foreground" />
          <Input value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter objects" className="pl-8" aria-label="Filter objects" />
        </div>
        <NativeSelect aria-label="Source system" className="w-48" value={system} onChange={(e) => setSystem(e.target.value)}>
          <option value="">All source systems</option>
          {systems.map((s) => (
            <option key={s} value={s}>
              {s}
            </option>
          ))}
        </NativeSelect>
        <Badge tone={spec.members.length ? "info" : "muted"} className="h-8 px-3 text-sm">
          {spec.members.length} selected
        </Badge>
      </div>
      <div className="overflow-x-auto rounded-lg border">
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead className="w-10">
                <Checkbox aria-label="Select every eligible object shown" checked={allShown} onChange={toggleShown} disabled={!eligibleShown.length} />
              </TableHead>
              <TableHead>Object</TableHead>
              <TableHead>Source system</TableHead>
              <TableHead>Size class</TableHead>
              <TableHead className="text-right">Datalake rows</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {shown.map((r) => {
              const on = picked.has(r.object);
              return (
                <TableRow key={r.object} className={cn(!r.eligible && !on && "opacity-60")} data-state={on ? "selected" : undefined}>
                  <TableCell>
                    <Checkbox aria-label={`Include ${r.object}`} checked={on} disabled={!r.eligible && !on} onChange={(e) => toggle(r.object, e.target.checked)} />
                  </TableCell>
                  <TableCell className="max-w-56">
                    <Mono className="font-medium">{r.object}</Mono>
                    {r.reason ? (
                      <div className="mt-0.5 text-xs text-warning">{r.reason}</div>
                    ) : (
                      r.description && <div className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">{r.description}</div>
                    )}
                  </TableCell>
                  <TableCell>
                    <span className="inline-flex items-center gap-1.5 text-sm">
                      <ConnectorIcon connector={r.connector} className="size-3.5 text-muted-foreground" />
                      <Mono className="text-xs">{r.system}</Mono>
                    </span>
                  </TableCell>
                  <TableCell>
                    <SizeBadge size={r.size} />
                  </TableCell>
                  <TableCell className="text-right">
                    <div className="tabular-nums text-sm">{r.last_run ? r.datalake_rows.toLocaleString() : "—"}</div>
                    <div className="text-xs text-muted-foreground">{r.last_run ? `last run ${minutes(r.last_run.minutes)}` : "Never run"}</div>
                  </TableCell>
                </TableRow>
              );
            })}
          </TableBody>
        </Table>
      </div>
      <p className="text-xs text-muted-foreground">
        Size classes are estimated from current datalake rows until LUMEN measures them from run history (D81). Large objects run on their own.
      </p>
    </div>
  );
}

function OrderAndSettings({
  spec,
  rows,
  set,
  fieldError,
}: {
  spec: RunGroupSpec;
  rows: RunGroupCandidate[];
  set: (patch: Partial<RunGroupSpec>) => void;
  fieldError: (path: string) => string | undefined;
}) {
  const sys = Object.fromEntries(rows.map((r) => [r.object, r.system]));
  const move = (i: number, by: number) => {
    const next = [...spec.members];
    const [m] = next.splice(i, 1);
    next.splice(i + by, 0, m);
    set({ members: next });
  };
  const setAfter = (name: string, after: string[]) => set({ members: spec.members.map((m) => (m.object === name ? { ...m, after } : m)) });
  const num = (v: string, fallback: number) => (v === "" ? fallback : Math.max(0, Math.floor(Number(v))));
  return (
    <div className="space-y-6">
      <div className="space-y-2">
        <div className="flex items-center gap-2 text-sm font-medium">
          <ListOrdered className="size-4 text-muted-foreground" /> Run order
        </div>
        <ol className="divide-y rounded-lg border">
          {spec.members.map((m, i) => {
            const others = spec.members.filter((o) => o.object !== m.object && !m.after.includes(o.object));
            return (
              <li key={m.object} className="flex flex-wrap items-center gap-3 px-3 py-2">
                <span className="w-6 text-right text-xs tabular-nums text-muted-foreground">{i + 1}</span>
                <div className="min-w-44 flex-1">
                  <Mono className="font-medium">{m.object}</Mono>
                  <span className="ml-2 text-xs text-muted-foreground">{sys[m.object]}</span>
                </div>
                <div className="flex flex-wrap items-center gap-1.5">
                  {m.after.map((a) => (
                    <Badge key={a} tone="info" className="gap-1">
                      after <Mono className="text-[11px]">{a}</Mono>
                      <button type="button" aria-label={`Remove wait on ${a}`} onClick={() => setAfter(m.object, m.after.filter((x) => x !== a))}>
                        <X className="size-3" />
                      </button>
                    </Badge>
                  ))}
                  {others.length > 0 && (
                    <NativeSelect aria-label={`${m.object} waits on`} className="h-7 w-40 text-xs" value="" onChange={(e) => e.target.value && setAfter(m.object, [...m.after, e.target.value])}>
                      <option value="">Waits on…</option>
                      {others.map((o) => (
                        <option key={o.object} value={o.object}>
                          {o.object}
                        </option>
                      ))}
                    </NativeSelect>
                  )}
                </div>
                <div className="flex gap-1">
                  <Button size="icon" variant="ghost" className="size-7" aria-label={`Move ${m.object} up`} disabled={i === 0} onClick={() => move(i, -1)}>
                    <ArrowUp />
                  </Button>
                  <Button size="icon" variant="ghost" className="size-7" aria-label={`Move ${m.object} down`} disabled={i === spec.members.length - 1} onClick={() => move(i, 1)}>
                    <ArrowDown />
                  </Button>
                </div>
              </li>
            );
          })}
        </ol>
        {fieldError("members") && <p className="text-xs text-danger">{fieldError("members")}</p>}
        <p className="text-xs text-muted-foreground">Members start in this order; a member that waits on others starts once they have finished.</p>
      </div>

      <div className="space-y-2">
        <Label>When a member fails</Label>
        <div className="grid gap-3 md:grid-cols-3">
          {(Object.keys(POLICY) as FailurePolicy[]).map((p) => (
            <Choice key={p} active={spec.failure_policy === p} onClick={() => set({ failure_policy: p })} label={POLICY[p].label} hint={POLICY[p].hint} />
          ))}
        </div>
      </div>

      <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
        <Field label="Members at once" htmlFor="rg-par" error={fieldError("max_parallel")} hint="In LUMEN, threads in one Spark session. Locally members run one at a time.">
          <Input id="rg-par" type="number" min={1} max={32} value={spec.max_parallel} onChange={(e) => set({ max_parallel: num(e.target.value, 1) })} />
        </Field>
        <Field label="Member timeout (minutes)" htmlFor="rg-timeout" error={fieldError("member_timeout_minutes")} hint="LUMEN cancels just that member when it overruns">
          <Input id="rg-timeout" type="number" min={1} value={spec.member_timeout_minutes} onChange={(e) => set({ member_timeout_minutes: num(e.target.value, 1) })} />
        </Field>
        <Field label="Job reports failure" htmlFor="rg-fails" hint="What the scheduler sees, so it can alert and rerun failed members">
          <NativeSelect id="rg-fails" value={spec.job_fails_on} onChange={(e) => set({ job_fails_on: e.target.value as RunGroupSpec["job_fails_on"] })}>
            <option value="partial">When any member fails</option>
            <option value="failed">Only when every member fails</option>
          </NativeSelect>
        </Field>
        <Field label="Budget: most members" htmlFor="rg-maxm" error={fieldError("budget.max_members")}>
          <Input id="rg-maxm" type="number" min={1} value={spec.budget.max_members} onChange={(e) => set({ budget: { ...spec.budget, max_members: num(e.target.value, 1) } })} />
        </Field>
        <Field label="Budget: longest run (minutes)" htmlFor="rg-maxmin" error={fieldError("budget.max_minutes")} hint="The plan warns when the estimate is over it">
          <Input id="rg-maxmin" type="number" min={1} value={spec.budget.max_minutes} onChange={(e) => set({ budget: { ...spec.budget, max_minutes: num(e.target.value, 1) } })} />
        </Field>
      </div>
    </div>
  );
}

function Review({ spec, preview, rows }: { spec: RunGroupSpec; preview: RunGroupPreview | null; rows: RunGroupCandidate[] }) {
  if (!preview) {
    return (
      <div className="flex items-center gap-2 text-sm text-muted-foreground">
        <Loader2 className="size-4 animate-spin" /> Checking the group…
      </div>
    );
  }
  const plan = preview.plan;
  const sys = Object.fromEntries(rows.map((r) => [r.object, r]));
  return (
    <div className="space-y-4">
      {preview.problems.map((p) => (
        <Callout key={p} tone="bad" icon={<X />} title="Cannot save as it is">
          {p}
        </Callout>
      ))}
      {plan && (
        <>
          <div className="grid gap-3 sm:grid-cols-3">
            <Card className="p-4">
              <div className="text-xs font-medium text-muted-foreground">Executions saved per trigger</div>
              <div className="mt-1 text-2xl font-semibold tabular-nums">{plan.runs_saved_per_trigger}</div>
              <div className="text-xs text-muted-foreground">
                1 Glue run instead of {plan.order.length}
              </div>
            </Card>
            <Card className="p-4">
              <div className="text-xs font-medium text-muted-foreground">Estimated in LUMEN ({spec.max_parallel} at once)</div>
              <div className={cn("mt-1 text-2xl font-semibold tabular-nums", plan.over_budget && "text-warning")}>{minutes(plan.parallel_minutes)}</div>
              <div className="text-xs text-muted-foreground">budget {plan.budget_minutes} min</div>
            </Card>
            <Card className="p-4">
              <div className="text-xs font-medium text-muted-foreground">Estimated locally (one at a time)</div>
              <div className="mt-1 text-2xl font-semibold tabular-nums">{minutes(plan.sequential_minutes)}</div>
              <div className="text-xs text-muted-foreground">from each member's last run</div>
            </Card>
          </div>
          <div className="overflow-hidden rounded-lg border">
            <Table>
              <TableHeader>
                <TableRow className="hover:bg-transparent">
                  <TableHead className="w-10">#</TableHead>
                  <TableHead>Member</TableHead>
                  <TableHead>Waits on</TableHead>
                  <TableHead>Size class</TableHead>
                  <TableHead className="text-right">Last run</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {plan.order.map((n, i) => (
                  <TableRow key={n}>
                    <TableCell className="tabular-nums text-muted-foreground">{i + 1}</TableCell>
                    <TableCell>
                      <Mono className="font-medium">{n}</Mono> <span className="text-xs text-muted-foreground">{sys[n]?.system}</span>
                    </TableCell>
                    <TableCell className="text-xs">{spec.members.find((m) => m.object === n)?.after.join(", ") || "—"}</TableCell>
                    <TableCell>{sys[n] ? <SizeBadge size={sys[n].size} /> : null}</TableCell>
                    <TableCell className="text-right text-xs text-muted-foreground">{minutes(plan.member_minutes[n])}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          {plan.warnings.length > 0 && (
            <Callout tone="warn" icon={<Boxes />} title="Worth a look">
              <ul className="list-disc space-y-0.5 pl-4">
                {plan.warnings.map((w) => (
                  <li key={w}>{w}</li>
                ))}
              </ul>
            </Callout>
          )}
        </>
      )}
    </div>
  );
}
