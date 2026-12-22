import { useState, type ReactNode } from "react";
import type { FieldError, RestPagingSettings, RestSource, RestValue, RestWindowSettings } from "@/api";
import { Input, NativeSelect, Textarea } from "@/components/ui/input";
import { cn } from "@/lib/utils";

// The settings of a REST API object (D177), shared by onboarding and the spec editor, so both ask in the same words.

/** One name=value on a line. Whole numbers and true or false are sent as such; the rest is text. */
export function linesToValues(text: string): Record<string, RestValue> {
  const out: Record<string, RestValue> = {};
  for (const line of text.split("\n")) {
    const at = line.indexOf("=");
    const name = (at < 0 ? line : line.slice(0, at)).trim();
    if (!name) continue;
    const value = at < 0 ? "" : line.slice(at + 1).trim();
    out[name] = value === "true" || value === "false" ? value === "true" : /^(0|[1-9]\d{0,14})$/.test(value) ? Number(value) : value;
  }
  return out;
}

export const valuesToLines = (values: Record<string, RestValue> | undefined) =>
  Object.entries(values ?? {})
    .map(([k, v]) => `${k}=${v}`)
    .join("\n");

export const PAGING_STYLES: { id: NonNullable<RestPagingSettings["style"]>; label: string; hint: string }[] = [
  { id: "none", label: "One page has everything", hint: "PRISM makes one call and reads that page only." },
  { id: "page_number", label: "Page number", hint: "PRISM asks for page 1, 2, 3 until a page is empty." },
  { id: "offset", label: "Offset (skip so many records)", hint: "PRISM skips the records it has already read." },
  { id: "cursor", label: "Cursor (a value from the last answer)", hint: "Each answer gives a value. PRISM sends it to get the next page." },
  { id: "next_link", label: "Next link in the answer", hint: "Each answer has the address of the next page." },
  { id: "link_header", label: "Next link in the Link header", hint: "The next address comes in the header named Link." },
];

const FORMATS: { id: string; label: string }[] = [
  { id: "iso_utc", label: "Date and time, 2026-05-01T10:00:00Z" },
  { id: "date", label: "Date only, 2026-05-01" },
  { id: "epoch_seconds", label: "Seconds since 1970" },
  { id: "epoch_millis", label: "Milliseconds since 1970" },
];

type Reads = "changed_since" | "date_range" | "full";
const readsOf = (s: RestSource): Reads => (s.extract === "incremental" ? (s.window?.kind ?? "changed_since") : "full");

/** Page numbers and offsets can skip a record that moved while PRISM was reading, so older days are read again. */
const recheckFor = (style: string | undefined) => (["page_number", "offset"].includes(style ?? "none") ? ({ every: "weekly", days: 30 } as const) : null);

/** The change to another way of paging, leaving no setting that way does not take. */
export function pagingPatch(source: RestSource, style: NonNullable<RestPagingSettings["style"]>): RestSource {
  const old = source.paging ?? {};
  const paging = { style, param: null, next_path: null, next_header: null, more_path: null, size_param: old.size_param, size: old.size };
  return readsOf(source) === "changed_since" && !source.recheck ? { paging, recheck: recheckFor(style) } : { paging };
}

/** The change that turns the source to another way of reading, leaving no setting that way does not take. */
export function readsPatch(source: RestSource, reads: Reads): RestSource {
  if (reads === "full") return { extract: "full", window: null, recheck: null, initial_from: null };
  const window: RestWindowSettings = { format: "iso_utc", from_param: "", ...source.window, kind: reads };
  if (reads === "changed_since") {
    return { extract: "incremental", window: { ...window, date_column: null }, recheck: recheckFor(source.paging?.style) };
  }
  return { extract: "incremental", window: { days_back: 7, days_ahead: 0, ...window }, recheck: null };
}

export function RestSourceFields({
  source,
  columns,
  errors = [],
  onChange,
}: {
  source: RestSource;
  /** The object's columns, to pick the changed time and the deleted mark from. */
  columns: { name: string; source: string }[];
  /** Errors with their path inside the source, for example ["window", "from_param"]. */
  errors?: FieldError[];
  onChange: (patch: RestSource) => void;
}) {
  const request = source.request ?? {};
  const response = source.response ?? {};
  const paging = source.paging ?? {};
  const window = source.window ?? null;
  const reads = readsOf(source);
  const style = paging.style ?? "none";
  const at = (...path: string[]) => errors.filter((e) => path.every((p, i) => e.loc[i] === p));
  const setRequest = (patch: Partial<typeof request>) => onChange({ request: { ...request, ...patch } });
  const setPaging = (patch: RestPagingSettings) => onChange({ paging: { ...paging, ...patch } });
  const setWindow = (patch: RestWindowSettings) => onChange({ window: { ...window, ...patch } });
  const number = (text: string) => (text.trim() === "" ? null : Number(text));
  const ownFormat = !!window?.format && !FORMATS.some((f) => f.id === window.format);
  const columnOptions = (blank: string) => (
    <>
      <option value="">{blank}</option>
      {columns.map((c) => (
        <option key={c.name} value={c.name}>{c.name}</option>
      ))}
    </>
  );

  return (
    <div className="space-y-5">
      <Group title="The call" note="PRISM only reads. It never sends a change.">
        <Field label="Method" errors={at("request", "method")}>
          <NativeSelect value={request.method ?? "GET"} onChange={(e) => setRequest({ method: e.target.value as "GET" | "POST" })}>
            <option value="GET">GET</option>
            <option value="POST">POST (a search that only reads)</option>
          </NativeSelect>
        </Field>
        <Field label="Path" errors={at("request", "path")} className="md:col-span-2" hint="The part after the API address, such as /v1/booking-times">
          <Input className="font-mono text-xs" placeholder="/v1/booking-times" value={request.path ?? ""} onChange={(e) => setRequest({ path: e.target.value })} />
        </Field>
        <Lines label="Fixed parameters" hint="One on a line, such as status=open. Sent with every call." values={request.params} errors={at("request", "params")} onChange={(params) => setRequest({ params })} />
        <Lines
          label="Fixed headers"
          hint="One on a line, such as X-Site=north. Never put a key here: keys go on the connection."
          values={request.headers}
          errors={at("request", "headers")}
          onChange={(h) => setRequest({ headers: Object.fromEntries(Object.entries(h).map(([k, v]) => [k, String(v)])) })}
        />
        <Field label="Where the records are" errors={at("response", "records_path")} hint="$ means the whole answer. $.data means the field named data. Leave it blank and Try it finds it.">
          <Input className="font-mono text-xs" placeholder="$.data" value={response.records_path ?? ""} onChange={(e) => onChange({ response: { ...response, records_path: e.target.value } })} />
        </Field>
        <Field label="Where the total is (optional)" errors={at("response", "total_path")} hint="If the API says how many records there are, PRISM checks that it got them all.">
          <Input className="font-mono text-xs" placeholder="$.total" value={response.total_path ?? ""} onChange={(e) => onChange({ response: { ...response, total_path: e.target.value || null } })} />
        </Field>
      </Group>

      <Group title="Next page" note={PAGING_STYLES.find((p) => p.id === style)?.hint}>
        <Field label="How to get the next page" errors={at("paging").filter((e) => e.loc.length === 1 || e.loc[1] === "style")}>
          <NativeSelect value={style} onChange={(e) => onChange(pagingPatch(source, e.target.value as NonNullable<RestPagingSettings["style"]>))}>
            {PAGING_STYLES.map((p) => (
              <option key={p.id} value={p.id}>{p.label}</option>
            ))}
          </NativeSelect>
        </Field>
        {["page_number", "offset", "cursor"].includes(style) && (
          <Field label={style === "page_number" ? "Page parameter" : style === "offset" ? "Skip parameter" : "Cursor parameter"} errors={at("paging", "param")}>
            <Input className="font-mono text-xs" placeholder={{ page_number: "page", offset: "offset", cursor: "after" }[style as "page_number"]} value={paging.param ?? ""} onChange={(e) => setPaging({ param: e.target.value || null })} />
          </Field>
        )}
        {["cursor", "next_link"].includes(style) && (
          <Field label={style === "cursor" ? "Where the next cursor is" : "Where the next link is"} errors={at("paging", "next_path")}>
            <Input className="font-mono text-xs" placeholder={style === "cursor" ? "$.meta.next_cursor" : "$.links.next"} value={paging.next_path ?? ""} onChange={(e) => setPaging({ next_path: e.target.value || null })} />
          </Field>
        )}
        {style === "cursor" && (
          <Field label="Or the header it is in" errors={at("paging", "next_header")} hint="Only when the next cursor comes in a header, not in the answer.">
            <Input className="font-mono text-xs" placeholder="X-Next-Cursor" value={paging.next_header ?? ""} onChange={(e) => setPaging({ next_header: e.target.value || null })} />
          </Field>
        )}
        {style !== "none" && style !== "link_header" && (
          <Field label="Where it says there is more (optional)" errors={at("paging", "more_path")} hint="A yes or no field, such as $.has_more. PRISM stops when it says no.">
            <Input className="font-mono text-xs" placeholder="$.has_more" value={paging.more_path ?? ""} onChange={(e) => setPaging({ more_path: e.target.value || null })} />
          </Field>
        )}
        <Field label="Page size parameter (optional)" errors={at("paging", "size_param")}>
          <Input className="font-mono text-xs" placeholder="per_page" value={paging.size_param ?? ""} onChange={(e) => setPaging({ size_param: e.target.value || null })} />
        </Field>
        <Field label={style === "offset" ? "Records on a page" : "Records on a page (optional)"} errors={at("paging", "size")}>
          <Input type="number" min={1} placeholder="100" value={paging.size ?? ""} onChange={(e) => setPaging({ size: number(e.target.value) })} />
        </Field>
        {style === "page_number" && (
          <Field label="First page is" errors={at("paging", "first_page")}>
            <NativeSelect value={String(paging.first_page ?? 1)} onChange={(e) => setPaging({ first_page: Number(e.target.value) })}>
              <option value="1">1</option>
              <option value="0">0</option>
            </NativeSelect>
          </Field>
        )}
      </Group>

      <Group title="What each run reads">
        <Field label="Each run reads" errors={at("extract")}>
          <NativeSelect value={reads} onChange={(e) => onChange(readsPatch(source, e.target.value as Reads))}>
            <option value="changed_since">Records changed since the last run</option>
            <option value="date_range">A range of dates around today</option>
            <option value="full">Everything, every run</option>
          </NativeSelect>
        </Field>
        {reads !== "full" && (
          <>
            <Field label="From parameter" errors={at("window", "from_param")}>
              <Input className="font-mono text-xs" placeholder="updated_from" value={window?.from_param ?? ""} onChange={(e) => setWindow({ from_param: e.target.value })} />
            </Field>
            <Field label="To parameter (optional)" errors={at("window", "to_param")}>
              <Input className="font-mono text-xs" placeholder="updated_to" value={window?.to_param ?? ""} onChange={(e) => setWindow({ to_param: e.target.value || null })} />
            </Field>
            <Field label="How the API wants the time" errors={at("window", "format")}>
              <NativeSelect value={ownFormat ? "own" : (window?.format ?? "iso_utc")} onChange={(e) => setWindow({ format: e.target.value === "own" ? "%d/%m/%Y" : e.target.value })}>
                {FORMATS.map((f) => (
                  <option key={f.id} value={f.id}>{f.label}</option>
                ))}
                <option value="own">Another pattern</option>
              </NativeSelect>
            </Field>
            {ownFormat && (
              <Field label="Pattern" errors={[]} hint="%d is the day, %m the month, %Y the year, %H:%M the time.">
                <Input className="font-mono text-xs" value={window?.format ?? ""} onChange={(e) => setWindow({ format: e.target.value })} />
              </Field>
            )}
            <Field label="First run reads from (optional)" errors={at("initial_from")} hint="Blank: the first run reads everything the API gives.">
              <Input type="date" value={source.initial_from ?? ""} onChange={(e) => onChange({ initial_from: e.target.value || null })} />
            </Field>
          </>
        )}
        {reads === "date_range" && (
          <>
            <Field label="Days back" errors={at("window", "days_back")}>
              <Input type="number" min={0} value={window?.days_back ?? 7} onChange={(e) => setWindow({ days_back: number(e.target.value) ?? 0 })} />
            </Field>
            <Field label="Days ahead" errors={at("window", "days_ahead")}>
              <Input type="number" min={0} value={window?.days_ahead ?? 0} onChange={(e) => setWindow({ days_ahead: number(e.target.value) ?? 0 })} />
            </Field>
            <Field label="Date the filter works on" errors={at("window", "date_column")} hint="Try it uses this to check the answer.">
              <NativeSelect value={window?.date_column ?? ""} onChange={(e) => setWindow({ date_column: e.target.value || null })}>{columnOptions("Not known")}</NativeSelect>
            </Field>
          </>
        )}
        <Field label="Last changed column (optional)" errors={at("watermark_column")} hint="When a record comes twice, the one changed last is kept.">
          <NativeSelect value={source.watermark_column ?? ""} onChange={(e) => onChange({ watermark_column: e.target.value || null })}>{columnOptions("Not known")}</NativeSelect>
        </Field>
        {reads === "changed_since" && (
          <Field label="Read older days again" errors={at("recheck")} hint="Page numbers can skip a record that moved. This picks it up later.">
            <NativeSelect value={source.recheck?.every ?? ""} onChange={(e) => onChange({ recheck: e.target.value ? { days: 30, ...source.recheck, every: e.target.value as "daily" } : null })}>
              <option value="">No</option>
              <option value="daily">Every day</option>
              <option value="weekly">Every week</option>
              <option value="monthly">Every month</option>
            </NativeSelect>
          </Field>
        )}
        {reads === "changed_since" && source.recheck && (
          <Field label="How many days back" errors={at("recheck", "days")}>
            <Input type="number" min={1} value={source.recheck.days} onChange={(e) => onChange({ recheck: { ...source.recheck!, days: number(e.target.value) ?? 1 } })} />
          </Field>
        )}
      </Group>

      <Group title="Deleted records and time zone">
        <Field label="How a deleted record shows" errors={at("deletes")}>
          <NativeSelect
            value={source.deletes ?? "none"}
            onChange={(e) => onChange({ deletes: e.target.value as "none", deleted_when: e.target.value === "flag" ? (source.deleted_when ?? { path: "", equals: "" }) : null })}
          >
            <option value="none">We do not track deletes</option>
            <option value="flag">A field marks it</option>
            <option value="full_compare">It is gone from a full read</option>
          </NativeSelect>
        </Field>
        {source.deletes === "flag" && (
          <>
            <Field label="Field that marks it" errors={at("deleted_when", "path")}>
              <Input className="font-mono text-xs" list="rest-paths" placeholder="$.status" value={source.deleted_when?.path ?? ""} onChange={(e) => onChange({ deleted_when: { equals: "", ...source.deleted_when, path: e.target.value } })} />
              <datalist id="rest-paths">
                {columns.map((c) => (
                  <option key={c.source} value={c.source} />
                ))}
              </datalist>
            </Field>
            <Field label="Value that means deleted" errors={at("deleted_when", "equals")}>
              <Input className="font-mono text-xs" placeholder="deleted" value={String(source.deleted_when?.equals ?? "")} onChange={(e) => onChange({ deleted_when: { path: "", ...source.deleted_when, equals: e.target.value } })} />
            </Field>
          </>
        )}
        {source.deletes === "full_compare" && (
          <p className="self-end pb-2 text-xs text-muted-foreground md:col-span-2">
            Only a run that reads everything can find these. PRISM stops if more than 5% are gone.
          </p>
        )}
        <Field label="Time zone of times without one" errors={at("time_zone")}>
          <Input className="font-mono text-xs" placeholder="UTC" value={source.time_zone ?? ""} onChange={(e) => onChange({ time_zone: e.target.value })} />
        </Field>
      </Group>
    </div>
  );
}

function Group({ title, note, children }: { title: string; note?: string; children: ReactNode }) {
  return (
    <fieldset className="min-w-0">
      <legend className="text-sm font-semibold">{title}</legend>
      {note && <p className="text-xs text-muted-foreground">{note}</p>}
      <div className="mt-2 grid gap-4 md:grid-cols-[repeat(auto-fill,minmax(15rem,1fr))]">{children}</div>
    </fieldset>
  );
}

function Field({ label, hint, errors, className, children }: { label: string; hint?: string; errors: FieldError[]; className?: string; children: ReactNode }) {
  return (
    <label className={cn("flex min-w-0 flex-col gap-1.5", className)}>
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      {children}
      {hint && <span className="text-xs text-muted-foreground">{hint}</span>}
      {errors.map((e) => (
        <span key={e.msg} className="text-xs text-danger">{e.msg}</span>
      ))}
    </label>
  );
}

/** Keeps the text as it is typed, so a half-typed line is not lost, and follows a change made elsewhere. */
function Lines({ label, hint, values, errors, onChange }: { label: string; hint: string; values?: Record<string, RestValue>; errors: FieldError[]; onChange: (v: Record<string, RestValue>) => void }) {
  const shown = valuesToLines(values);
  const [text, setText] = useState(shown);
  const [last, setLast] = useState(shown);
  if (shown !== last) {
    setLast(shown);
    if (valuesToLines(linesToValues(text)) !== shown) setText(shown);
  }
  return (
    <Field label={label} hint={hint} errors={errors}>
      <Textarea rows={2} className="font-mono text-xs" value={text} onChange={(e) => { setText(e.target.value); onChange(linesToValues(e.target.value)); }} />
    </Field>
  );
}
