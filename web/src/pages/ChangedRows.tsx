// Which rows each run of a model builds (D192): all, or only the ones that a change in an input touches. PRISM works out
// what a change touches and core checks it; this form shows the proposal and keeps what the person decides.
import { useMutation, useQuery } from "@tanstack/react-query";
import { AlertTriangle, CheckCircle2, ShieldCheck, Wand2, XCircle } from "lucide-react";
import { useState } from "react";
import { api, type BuiltRows, type ChangedCheck, type ChangedRowsOption, type ModelInput, type ModelSpec } from "@/api";
import { Callout, Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { plainError } from "@/format";
import { href } from "@/router";
import { DEFAULT_LOAD, buildAllRows, changeWhen, sameTouches, setInput, setWhen, touchesSql, type ChangeWhen } from "./modelEdit";

const WHEN: Record<ChangeWhen, string> = {
  touched: "Build the rows it touches",
  all: "Build all rows",
  ignore: "Wait for the next build of all rows",
};

export function ChangedRows({ domain, spec, setSpec, saved, check, onChecked }: {
  domain: string;
  spec: ModelSpec;
  setSpec: (s: ModelSpec) => void;
  /** The form shows the saved model, so the check looks at what is on the screen. */
  saved: boolean;
  check?: ChangedCheck | null;
  onChecked: () => void;
}) {
  const on = spec.load?.rebuild === "changed";
  const [refused, setRefused] = useState<string | null>(null);
  const ask = [spec.inputs.map((i) => [i.ref, i.alias, i.kind, i.read, i.filter]), spec.build, spec.key, spec.params];
  const options = useQuery({
    queryKey: ["changed-rows", domain, spec.model, JSON.stringify(ask)],
    queryFn: () => api.changedRows(domain, spec),
    enabled: on,
    retry: false,
  });
  const turnOn = useMutation({
    mutationFn: () => api.changedRows(domain, spec),
    onSuccess: (found) => {
      if (!found.possible) return setRefused(found.reason);
      setRefused(null);
      const touches = new Map(found.inputs.map((i) => [i.alias, i.touches]));
      setSpec({
        ...spec,
        load: { ...(spec.load ?? { ...DEFAULT_LOAD, delete_missing: true }), pattern: "merge", rebuild: "changed" },
        inputs: spec.inputs.map((i) => ({ ...i, touches: i.touches ?? touches.get(i.alias) ?? null })),
      });
    },
    onError: (e) => setRefused(plainError(e)),
  });
  const turnOff = () => {
    setRefused(null);
    setSpec(buildAllRows(spec));
  };
  const found = options.data;
  return (
    <div className="space-y-3 rounded-lg border p-4">
      <div className="flex flex-wrap items-end gap-4">
        <div className="min-w-64 flex-1">
          <div className="text-sm font-medium">Rebuild</div>
          <p className="text-xs text-muted-foreground">
            {on ? "A run builds only the rows that a change in an input touches, and merges them into the table. The other rows stay as they are."
              : "A run builds all rows each time. For a big table with few changes, choose only the changed rows: each run is then much shorter."}
          </p>
        </div>
        <NativeSelect value={on ? "changed" : "all"} onChange={(e) => (e.target.value === "changed" ? turnOn.mutate() : turnOff())} disabled={turnOn.isPending} aria-label="Rebuild" className="w-60">
          <option value="all">All rows</option>
          <option value="changed">Only the changed rows</option>
        </NativeSelect>
        {on && (
          <div className="space-y-1">
            <Label className="block text-xs" htmlFor="full-every">Build all rows again every</Label>
            <Input id="full-every" value={spec.load?.full_every ?? ""} placeholder={found?.full_every ?? "7 days"} className="w-28"
              onChange={(e) => setSpec({ ...spec, load: { ...spec.load!, full_every: e.target.value || null } })} />
          </div>
        )}
      </div>
      {refused && <Callout tone="bad" icon={<XCircle />} title="This model has to build all rows">{refused}</Callout>}
      {on && found && !found.possible && <Callout tone="bad" icon={<XCircle />} title="This model has to build all rows">{found.reason}</Callout>}
      {on && options.error && <Callout tone="warn" icon={<AlertTriangle />} title="PRISM could not read the model">{plainError(options.error)}</Callout>}
      {on && (
        <ul className="divide-y rounded-lg border">
          {spec.inputs.map((input, n) => (
            <InputChange key={input.alias} domain={domain} input={input} option={found?.inputs.find((o) => o.alias === input.alias)}
              onChange={(next) => setSpec(setInput(spec, n, next))} />
          ))}
        </ul>
      )}
      {on && <CheckChanged domain={domain} model={spec.model} saved={saved} check={check} onChecked={onChecked} />}
    </div>
  );
}

function InputChange({ domain, input, option, onChange }: {
  domain: string;
  input: ModelInput;
  option?: ChangedRowsOption;
  onChange: (i: ModelInput) => void;
}) {
  const when = changeWhen(input);
  const proposed = option?.touches ?? null;
  const other = when === "touched" && proposed != null && !sameTouches(input.touches, proposed);
  return (
    <li className="space-y-2 p-3">
      <div className="flex flex-wrap items-center gap-3">
        <div className="min-w-48 flex-1">
          <Mono className="font-medium">{input.ref}</Mono> <span className="text-xs text-muted-foreground">as {input.alias}</span>
        </div>
        <span className="text-xs text-muted-foreground">When this input changes</span>
        <NativeSelect value={when} onChange={(e) => onChange(setWhen(input, e.target.value as ChangeWhen, proposed))} aria-label={`When ${input.ref} changes`} className="w-72">
          {(Object.keys(WHEN) as ChangeWhen[]).map((w) => <option key={w} value={w}>{WHEN[w]}</option>)}
        </NativeSelect>
      </div>
      {when === "touched" && (
        <div className="space-y-1">
          <div className="flex flex-wrap items-center gap-2">
            <Label className="text-xs" htmlFor={`touches-${input.alias}`}>A change here touches</Label>
            {other && (
              <Button size="sm" variant="outline" className="ml-auto" onClick={() => onChange({ ...input, touches: proposed })}>
                <Wand2 /> Use PRISM's proposal
              </Button>
            )}
          </div>
          {input.touches && typeof input.touches === "object" ? (
            <p className="flex flex-wrap items-center gap-2 text-sm">
              <span>
                The rows with the same {Object.entries(input.touches).map(([key, column], i) => (
                  <span key={key}>{i > 0 && ", "}<Mono>{key}</Mono>{key !== column && <> (here <Mono>{column}</Mono>)</>}</span>
                ))}
              </span>
              <Button size="sm" variant="ghost" onClick={() => onChange({ ...input, touches: touchesSql(input.alias, input.touches as Record<string, string>) })}>
                Write it as SQL
              </Button>
            </p>
          ) : (
            <>
              <Textarea id={`touches-${input.alias}`} value={input.touches ?? ""} rows={Math.max(4, (input.touches ?? "").split("\n").length + 1)} className="font-mono text-xs"
                onChange={(e) => onChange({ ...input, touches: e.target.value })} />
              <p className="text-xs text-muted-foreground">
                A SELECT that gives key columns of this model. In it, <Mono>{input.alias}</Mono> has only the changed rows of this input.
              </p>
            </>
          )}
        </div>
      )}
      {when === "ignore" && <p className="text-xs text-muted-foreground">Rows built from it can be old until then. Runs name the inputs that wait.</p>}
      {when === "all" && option && !proposed && <p className="text-xs text-muted-foreground">PRISM found no way to tell which rows a change here touches.</p>}
      {when === "touched" && option?.read_in_full && <p className="text-xs text-muted-foreground">Each run still reads all rows of this input. {option.read_in_full}.</p>}
      {when === "touched" && option && !option.change_list && (
        <p className="flex flex-wrap items-center gap-1.5 text-xs text-warning">
          <AlertTriangle className="size-3.5" />
          {option.kind === "model" ? (
            <>This model builds all its rows, so it keeps no change list, and a change here builds all rows. <a href={href.model(domain, input.ref)} className="underline">Set Rebuild on {input.ref}</a></>
          ) : (
            <>This input keeps no change list, so a change here builds all rows. <a href={href.edit(domain, input.ref)} className="underline">Turn it on for {input.ref}</a></>
          )}
        </p>
      )}
    </li>
  );
}

function CheckChanged({ domain, model, saved, check, onChecked }: {
  domain: string;
  model: string;
  saved: boolean;
  check?: ChangedCheck | null;
  onChecked: () => void;
}) {
  const run = useMutation({ mutationFn: () => api.checkChangedRows(domain, model), onSuccess: onChecked });
  const failed = check?.current ? check.inputs.filter((i) => i.status === "failed") : [];
  return (
    <div className="space-y-2">
      <div className="flex flex-wrap items-center gap-3">
        <Button size="sm" variant="outline" onClick={() => run.mutate()} disabled={!saved || run.isPending} title={saved ? undefined : "Save the draft first"}>
          <ShieldCheck /> {run.isPending ? "Checking…" : "Check changed rows"}
        </Button>
        {check?.current && <Badge tone={check.passed ? "good" : "bad"}>{check.passed ? "Check passed" : "Check failed"}</Badge>}
        <span className="flex-1 text-xs text-muted-foreground">
          {!check?.current ? "Runs build all rows until this check passes. It makes random changes to some rows, in memory, and builds the model both ways."
            : check.passed ? "Both ways gave the same table after every change that was tried." : "Runs build all rows until the check passes."}
        </span>
      </div>
      {run.error && <Callout tone="bad" icon={<XCircle />} title="The check did not run">{plainError(run.error)}</Callout>}
      {check?.current && check.error && <Callout tone="bad" icon={<XCircle />} title="This model cannot build only its changed rows">{check.error}</Callout>}
      {failed.map((i) => (
        <Callout key={i.ref} tone="bad" icon={<XCircle />} title={`${i.ref}: a change here touches more rows than the model says`}>
          {i.message}
          <ul className="mt-1 list-disc pl-5">
            {i.rows.map((r, n) => <li key={n}><Mono>{Object.entries(r.key).map(([k, v]) => `${k} = ${v}`).join(", ")}</Mono> {r.problem}</li>)}
          </ul>
        </Callout>
      ))}
      {check?.current && check.passed && check.inputs.filter((i) => i.reached === 0).map((i) => (
        <p key={i.ref} className="flex items-center gap-1.5 text-xs text-warning"><AlertTriangle className="size-3.5" /> {i.ref}: {i.message}.</p>
      ))}
      {check?.current && check.passed && check.inputs.some((i) => i.status === "left_out") && (
        <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
          <CheckCircle2 className="size-3.5" /> Not checked: {check.inputs.filter((i) => i.status === "left_out").map((i) => i.ref).join(", ")}
        </p>
      )}
    </div>
  );
}

/** "500 of 1,00,00,000 rows built" on a run, in a warning tone when a build of all rows found wrong ones. */
export function BuiltBadge({ built }: { built: BuiltRows }) {
  const count = (n: number) => n.toLocaleString("en-IN");
  if (built.mode === "changed") return <Badge tone="info">{count(built.rows)} of {count(built.of)} rows built</Badge>;
  return <Badge tone={built.corrected ? "warn" : "outline"} title={built.reason}>All rows built{built.corrected ? `, ${count(built.corrected)} were wrong` : ""}</Badge>;
}
