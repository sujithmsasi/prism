// Latency, expected refresh and allowed delay of a table (D183), the same fields for objects and models.
import { useState, type ReactNode } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, type FieldError, type Refresh } from "@/api";
import { Input, NativeSelect } from "@/components/ui/input";
import { SPEEDS, intervalText, splitInterval } from "@/format";
import { cn } from "@/lib/utils";

/** The part of an object or model spec these fields change. */
export interface SpeedValue {
  freshness_tier?: string | null;
  refresh?: Refresh | null;
}

const UNITS = { slow: ["day", "week", "month"], fast: ["minute", "hour"], delay: ["minute", "hour", "day"] };

/** A number and a unit. Clearing the number gives null, which means "use the standard". */
export function IntervalInput({ label, value, units, standard, onChange }: {
  label: string;
  value: string | null | undefined;
  units: string[];
  standard: string | null | undefined;
  onChange: (value: string | null) => void;
}) {
  const parts = splitInterval(value);
  const [picked, setPicked] = useState<string | null>(null);
  const fallback = splitInterval(standard);
  const unit = parts?.unit ?? picked ?? (fallback && units.includes(fallback.unit) ? fallback.unit : units[0]);
  return (
    <div className="flex gap-2">
      <Input
        type="number"
        min={0}
        step={1}
        value={parts?.count ?? ""}
        placeholder={fallback && fallback.unit === unit ? fallback.count : ""}
        onChange={(e) => {
          setPicked(unit); // keep "months" while the number is blank between two values
          onChange(/^\d+$/.test(e.target.value) ? intervalText(e.target.value, unit) : null);
        }}
        aria-label={label}
        className="w-24"
      />
      <NativeSelect
        value={unit}
        onChange={(e) => {
          setPicked(e.target.value);
          if (parts) onChange(intervalText(parts.count, e.target.value));
        }}
        aria-label={`${label}, unit`}
        className="w-28"
      >
        {(units.includes(unit) ? units : [unit, ...units]).map((u) => <option key={u} value={u}>{u}s</option>)}
      </NativeSelect>
    </div>
  );
}

function Labelled({ label, hint, errors = [], children }: { label: string; hint?: ReactNode; errors?: FieldError[]; children: ReactNode }) {
  return (
    <div className="flex flex-col gap-1.5">
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      {children}
      {errors.map((e) => <span key={e.msg} className="text-xs text-danger">{e.msg}</span>)}
      {hint && !errors.length && <span className="text-xs text-muted-foreground">{hint}</span>}
    </div>
  );
}

export function SpeedFields({ value, onChange, errors = [], allowUnset = false, className }: {
  value: SpeedValue;
  onChange: (next: { freshness_tier: string | null; refresh: Refresh | null }) => void;
  errors?: FieldError[];
  /** A model may have no latency yet; an object always has one. */
  allowUnset?: boolean;
  className?: string;
}) {
  const standards = useQuery({ queryKey: ["freshness-standards"], queryFn: api.freshnessStandards, staleTime: 60_000 });
  const speed = value.freshness_tier ?? null;
  const standard = speed ? standards.data?.[speed] : undefined;
  const at = (field: string) => errors.filter((e) => e.loc[0] === field);
  const forDelay = (e: FieldError) => e.loc[1] === "allowed_delay";
  const set = (patch: Partial<Refresh>) => {
    const next: Refresh = { every: value.refresh?.every ?? null, allowed_delay: value.refresh?.allowed_delay ?? null, ...patch };
    onChange({ freshness_tier: speed, refresh: next.every || next.allowed_delay ? next : null });
  };
  return (
    <div className={cn("grid gap-4 md:grid-cols-3", className)}>
      <Labelled label="Latency" hint="How soon new data reaches this table." errors={at("freshness_tier")}>
        {/* A new latency starts from its own standard: "every 1 day" means nothing for an intraday table. */}
        <NativeSelect aria-label="Latency" value={speed ?? ""} onChange={(e) => onChange({ freshness_tier: e.target.value || null, refresh: null })}>
          {allowUnset && <option value="">Not set</option>}
          {SPEEDS.map((s) => <option key={s.value} value={s.value}>{s.label}</option>)}
        </NativeSelect>
      </Labelled>
      {speed && (
        <>
          <Labelled
            label="Refresh every"
            errors={at("refresh").filter((e) => !forDelay(e))}
            hint={standard?.every && `Leave it blank to use the standard: every ${standard.every}.`}
          >
            <IntervalInput
              key={speed}
              label="Refresh every"
              value={value.refresh?.every}
              units={speed === "end_of_day" ? UNITS.slow : UNITS.fast}
              standard={standard?.every}
              onChange={(every) => set({ every })}
            />
          </Labelled>
          <Labelled
            label="Allowed delay"
            errors={at("refresh").filter(forDelay)}
            hint={standard?.allowed_delay && `How late it can be before it counts as late. Standard: ${standard.allowed_delay}.`}
          >
            <IntervalInput
              key={speed}
              label="Allowed delay"
              value={value.refresh?.allowed_delay}
              units={UNITS.delay}
              standard={standard?.allowed_delay}
              onChange={(allowed_delay) => set({ allowed_delay })}
            />
          </Labelled>
        </>
      )}
    </div>
  );
}
