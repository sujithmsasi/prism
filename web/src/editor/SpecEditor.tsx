import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { AlertTriangle, ArrowDown, ArrowLeft, ArrowUp, Check, CheckCircle2, FileCode2, GitCompare, Info, KeyRound, Pencil, Play, Plus, Rocket, Save, ShieldCheck, Sparkles, Trash2, XCircle } from "lucide-react";
import { api, type AiDraftInfo, type SensitiveScheme, type AppFlowFilter, type AppFlowOptions, type Draft, type DraftStatus, type FieldError, type ObjectSpec, type RenameCheck, type SchemaEvent, type SpecPreview } from "@/api";
import { ActionBar } from "@/components/ActionBar";
import { AssetLock, lockKey, locksApi } from "@/components/AssetLock";
import { ImpactList } from "@/components/ImpactList";
import { SpeedFields } from "@/components/SpeedFields";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { ConfidenceBadge, ReviewChecklist, useTicks } from "@/components/AiReview";
import { GuardNote } from "@/components/GuardNote";
import { LongList } from "@/components/LongList";
import { RenameObject } from "@/components/RenameObject";
import { RestSourceFields } from "@/components/RestSourceFields";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { DayCheckField } from "@/components/DayCheck";
import { ChangeListField } from "@/components/ChangeList";
import { TableFormatField } from "@/components/TableFormat";
import { DatalakeCheckbox, FoundToDatalake, neededInDatalake, stagingOnlyNote } from "./Datalake";
import { TimeZoneSelect, UnusedTimeZone } from "./TimeZone";
import { ChildTablesCard, JsonSourceFields, PickSelect } from "./ChildTables";
import { Checkbox, Input, NativeSelect, Textarea } from "@/components/ui/input";
import { changeLines, diffLines } from "@/format";
import { cn } from "@/lib/utils";
import { afterObjectDeleted, queryClient, useDomain, useSensitiveScheme } from "@/queries";
import { href } from "@/router";
import {
  GENERATED_TESTS,
  keyUniqueNote,
  TYPES,
  addBusinessTest,
  addColumn,
  blankToNull,
  describeLoc,
  errorsAt,
  moveKey,
  pullsRecords,
  removeBusinessTest,
  removeColumn,
  setBase,
  toggleGenerated,
  toggleKey,
  updateBusinessTest,
  updateColumn,
  zoneFromColumn,
} from "./model";

interface Props {
  domain: string;
  object: string;
  event: string | null;
}

export function SpecEditor({ domain, object, event }: Props) {
  const [published, setPublished] = useState<{ spec: ObjectSpec | null; yaml: string } | null>(null);
  const [record, setRecord] = useState<Draft | null>(null);
  const [draft, setDraft] = useState<ObjectSpec | null>(null);
  const [savedJson, setSavedJson] = useState("");
  const [fromEvent, setFromEvent] = useState<SchemaEvent | null>(null);
  const [preview, setPreview] = useState<SpecPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [actionError, setActionError] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [confirmBreaking, setConfirmBreaking] = useState(false);
  const [confirmUnseen, setConfirmUnseen] = useState("");
  const [side, setSide] = useState<"yaml" | "diff">("yaml");
  const [renameCheck, setRenameCheck] = useState<RenameCheck | undefined>(undefined);
  const [deleteCheck, setDeleteCheck] = useState<RenameCheck | undefined>(undefined);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [renaming, setRenaming] = useState(false);
  const [refused, setRefused] = useState<string | null>(null);
  const [locked, setLocked] = useState(false);
  const [attempt, setAttempt] = useState(0); // opened again: the lock came to this person, or Edit again
  const scheme = useSensitiveScheme().data;

  const adopt = (d: Draft) => {
    setRecord(d);
    setDraft(d.spec);
    setSavedJson(JSON.stringify(d.spec));
  };

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        // A new object (onboarded from a sample) has no live spec until its first publish.
        const detail = await api.object(domain, object).catch((e: Error) => {
          if (e.message.startsWith("404")) return null;
          throw e;
        });
        const d = await api.startDraft(domain, object, event);
        // An open draft can be left behind when its lock was released: nobody can save it until someone opens the
        // object again, so show that instead of a form that cannot be saved.
        const lock = await locksApi.get(domain, "object", object).catch(() => null);
        if (cancelled) return;
        if (lock?.enforced && !lock.lock && !lock.can_edit) {
          queryClient.setQueryData(lockKey(domain, "object", object), lock);
          setLocked(true);
          return;
        }
        let ev: SchemaEvent | null = null;
        if (d.source_event) {
          ev = (await api.schemaEvents(domain, object)).find((e) => e.batch_id === d.source_event) ?? null;
        }
        if (cancelled) return;
        setPublished(detail ? { spec: detail.spec, yaml: detail.yaml } : { spec: null, yaml: "" });
        // An object not published yet has only its draft, which can always be renamed.
        setRenameCheck(detail ? detail.rename : { allowed: true, reason: null });
        setDeleteCheck(detail ? detail.delete : { allowed: true, reason: null });
        adopt(d);
        setFromEvent(ev);
        if (ev) setSide("diff");
        // Refresh the object page's open draft; a new object has no page to refresh yet.
        if (detail) void queryClient.invalidateQueries({ queryKey: ["object", domain, object] });
      } catch (e) {
        if (cancelled) return;
        const message = e instanceof Error ? e.message : String(e);
        // Refused by the asset lock (D171): show the lock card, so the lead can open the object from here.
        if (message.startsWith("409")) {
          const lock = await locksApi.get(domain, "object", object).catch(() => null);
          if (cancelled) return;
          if (lock?.enforced && !lock.can_edit) {
            queryClient.setQueryData(lockKey(domain, "object", object), lock);
            setLocked(true);
            return;
          }
        }
        // A flag with no new columns opens no draft (D106): say why and point to its choices, not a bare error.
        if (event && message.startsWith("409")) setRefused(message.replace(/^\d+: /, ""));
        else setError(message);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, [domain, object, event, attempt]);

  // Validate in core on every change (debounced); the form never keeps its own copy of the rules.
  useEffect(() => {
    if (!draft || !published) return;
    const t = setTimeout(() => {
      api
        .previewSpec(draft, published?.spec ? `${domain}/${object}` : undefined)
        .then(setPreview)
        .catch((e) => setError(e instanceof Error ? e.message : String(e)));
    }, 250);
    return () => clearTimeout(t);
  }, [draft, domain, object, published]);

  const diff = useMemo(
    () => (published && preview?.yaml ? diffLines(published.yaml, preview.yaml) : []),
    [published, preview],
  );

  // Bring the first changed line into view inside the diff panel.
  const diffRef = useRef<HTMLPreElement>(null);
  useEffect(() => {
    const pre = diffRef.current;
    const first = pre?.querySelector<HTMLElement>("[data-changed]");
    if (pre && first) pre.scrollTop = Math.max(0, first.offsetTop - pre.clientHeight / 3);
  }, [diff, side]);

  // An AI draft is approved only once every item of its check list is ticked (D153).
  const ticks = useTicks(record?.status === "draft" ? record.review : null);

  if (locked) {
    const again = () => {
      setLocked(false);
      setAttempt((n) => n + 1);
    };
    return <EditLocked domain={domain} object={object} onEditable={again} />;
  }
  if (refused) return <EventRefused domain={domain} object={object} reason={refused} />;
  if (error) return <ErrorState error={error} />;
  if (!draft || !published || !record) return <PageSkeleton />;

  const errors = preview?.errors ?? [];
  const set = (next: ObjectSpec) => setDraft(next);
  const setSource = (patch: Partial<ObjectSpec["source"]>) =>
    setDraft((d) => (d ? { ...d, source: { ...d.source, ...patch } } : d));
  const colNames = draft.columns.map((c) => c.name);
  const isJson = draft.source.connector === "file_json";
  const needed = neededInDatalake(draft);
  const hasLists = isJson || draft.source.connector === "rest_api"; // JSON records: a list can have its own table
  const live = published.spec && new Set(published.spec.columns.map((c) => c.source));
  const isNewColumn = (source: string) => live !== null && !live.has(source);
  const added = diff.filter((d) => d.kind === "add").length;
  const removed = diff.filter((d) => d.kind === "del").length;
  const dirty = JSON.stringify(draft) !== savedJson;
  const isNewObject = published.spec === null;
  const unseen = preview?.unseen ?? [];
  const unseenKey = unseen.map((u) => u.source).join(", "); // the tick holds only for the columns it was given for
  const unseenOk = unseen.length === 0 || confirmUnseen === unseenKey;
  const changeKind: string = preview?.change?.kind ?? (isNewObject ? "new" : "none");
  const isPublished = record.status === "published";
  const nextVersion = published.spec ? published.spec.spec_version + 1 : 1;

  const act = async (name: string, fn: () => Promise<Draft>) => {
    setBusy(name);
    setActionError(null);
    try {
      const d = await fn();
      adopt(d);
      if (name === "publish" || name === "discard") {
        await queryClient.invalidateQueries();
      }
    } catch (e) {
      setActionError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(null);
    }
  };
  const save = () => act("save", () => api.saveDraft(record.id, draft));
  const approve = () => act("approve", () => api.approveDraft(record.id, confirmBreaking, record.review ? ticks.checkedIds : undefined, unseen.length > 0 && unseenOk));
  const publish = () => act("publish", () => api.publishDraft(record.id));
  // Start the next draft from the version just published. A flag's link starts from the flag, so it goes to the plain
  // editor. When the lock is needed first, the lock card shows.
  const editAgain = () => {
    setConfirmBreaking(false);
    if (event) window.location.hash = href.edit(domain, object);
    else setAttempt((n) => n + 1);
  };
  const discard = () => act("discard", () => api.discardDraft(record.id));

  let primary: ReactNode = null;
  if (isPublished || record.status === "discarded") {
    primary = null;
  } else if (dirty || record.status === "draft" && !record.valid) {
    primary = (
      <Button onClick={save} disabled={busy !== null || !dirty}>
        <Save /> {busy === "save" ? "Saving…" : dirty ? "Save draft" : "Saved"}
      </Button>
    );
  } else if (record.status === "draft") {
    primary = (
      <Button
        onClick={approve}
        disabled={busy !== null || !preview?.valid || changeKind === "none" || (changeKind === "breaking" && !confirmBreaking) || !unseenOk || !ticks.allTicked}
        title={
          changeKind === "none"
            ? "Nothing changed compared with the published spec"
            : !unseenOk
              ? "Remove the column that no file has, or tick that the source will send it"
            : !ticks.allTicked
              ? "Tick each item under Check these things first"
              : undefined
        }
      >
        <ShieldCheck /> {busy === "approve" ? "Approving…" : "Approve"}
      </Button>
    );
  } else if (record.status === "approved") {
    primary = (
      <Button onClick={publish} disabled={busy !== null}>
        <Rocket /> {busy === "publish" ? "Publishing…" : `Publish version ${nextVersion}`}
      </Button>
    );
  }

  // Save, Approve, Publish and Discard sit in a bar fixed to the bottom of the window, so a long form never sends
  // the person back to the top for the next step. The bar also says why the next step is not ready yet.
  const editing = !isPublished && record.status !== "discarded";
  const hint = nextStepHint({
    status: record.status,
    dirty,
    problems: errors.length,
    checked: preview !== null,
    changeKind,
    confirmBreaking,
    unseenOk,
    allTicked: ticks.allTicked,
    nextVersion,
  });

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={isNewObject ? <>Spec editor · new object</> : <>Spec editor · draft from version {record.base_version}</>}
        title={
          <>
            <Mono className="text-2xl">{object}</Mono>
            <StatusLine preview={preview} isNew={isNewObject} />
          </>
        }
        description="Edit the form, save the draft, approve it, then publish it as the live spec. Core validates every change and writes the YAML."
        actions={
          deleteCheck?.allowed && (
            <Button variant="outline" className="text-danger" onClick={() => setConfirmDelete(true)} disabled={busy !== null}>
              <Trash2 /> Delete object
            </Button>
          )
        }
      />

      {confirmDelete && (
        <Callout
          tone="bad"
          icon={<Trash2 />}
          title={`Delete ${object}?`}
          action={
            <div className="flex gap-2">
              <Button variant="outline" size="sm" onClick={() => setConfirmDelete(false)}>
                Cancel
              </Button>
              <Button
                variant="destructive"
                size="sm"
                disabled={busy !== null}
                onClick={() =>
                  act("delete", async () => {
                    await api.deleteObject(domain, object);
                    await afterObjectDeleted(
                      queryClient,
                      domain,
                      object,
                      draft.source.system ? href.system(domain, draft.source.system) : href.domain(domain),
                    );
                    return record;
                  })
                }
              >
                {busy === "delete" ? "Deleting…" : "Delete object"}
              </Button>
            </div>
          }
        >
          Removes the spec with its drafts and versions, its tables, its run records and load state. Files in landing
          are kept.
        </Callout>
      )}

      <LifecycleSteps status={record.status} dirty={dirty} record={record} />

      {renaming && (
        <RenameObject
          domain={domain}
          object={object}
          check={renameCheck}
          onCancel={() => setRenaming(false)}
          onRenamed={(name) => {
            setRenaming(false);
            window.location.hash = href.edit(domain, name);
          }}
        />
      )}

      {actionError && !editing && <ErrorState error={actionError} />}

      {isPublished && (
        <Callout
          tone="good"
          icon={<Rocket />}
          title={`Version ${record.published_version} is live`}
          action={
            <div className="flex flex-wrap gap-2">
              <Button variant="outline" onClick={editAgain}>
                <Pencil /> Edit again
              </Button>
              <Button asChild>
                <a href={href.object(domain, object, "runs")} className="hover:no-underline">
                  <Play /> Go to the object and run
                </a>
              </Button>
            </div>
          }
        >
          {fromEvent
            ? `The schema change is accepted. Run ${fromEvent.file} again${isJson ? "" : " (Sample 3)"} and it loads with the new column${fromEvent.added.length > 1 ? "s" : ""}.`
            : isNewObject
              ? "The object is in the catalog. Run the uploaded sample to load it from landing to base."
              : "The next run uses this version."}
        </Callout>
      )}
      {record.status === "discarded" && (
        <Callout tone="info" icon={<Trash2 />} title="Draft discarded" action={
          <Button variant="outline" asChild>
            <a href={href.object(domain, object)} className="hover:no-underline">Back to the object</a>
          </Button>
        }>
          The live spec did not change.
        </Callout>
      )}

      {record.status === "draft" && !dirty && !isNewObject && changeKind === "none" && preview && (
        <NoChangeNotice
          version={record.base_version}
          event={fromEvent}
          busy={busy !== null}
          onDiscard={discard}
          eventsHref={href.object(domain, object, "alerts")}
        />
      )}

      {fromEvent && fromEvent.added.length > 0 && !isPublished && (
        <Callout tone="warn" icon={<AlertTriangle />} title={`Draft started from the schema change in ${fromEvent.file}`}>
          The new column{fromEvent.added.length > 1 ? "s were" : " was"} added as optional text (highlighted below). Adjust the
          name, type and description, then save, approve and publish.
        </Callout>
      )}

      {record.ai && !isPublished && record.status !== "discarded" && (
        <AiDraftPanel info={record.ai} ticks={record.status === "draft" && !dirty ? ticks : null} />
      )}

      {record.status === "draft" && !dirty && changeKind === "breaking" && (
        <Callout tone="bad" icon={<AlertTriangle />} title="Breaking change">
          <label className="mt-1 inline-flex cursor-pointer items-center gap-2">
            <Checkbox checked={confirmBreaking} onChange={(e) => setConfirmBreaking(e.target.checked)} />
            I understand this changes data already in base, and the prototype does not rebuild it.
          </label>
        </Callout>
      )}

      {editing && unseen.length > 0 && (
        <UnseenColumns
          columns={unseen}
          confirmed={unseenOk}
          onConfirm={record.status === "draft" ? (on) => setConfirmUnseen(on ? unseenKey : "") : undefined}
        />
      )}

      <div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_420px]">
        <div className="space-y-6">
          <Section title="Basics" description="What this object is and how often it lands.">
            <div className="grid gap-4 md:grid-cols-3">
              <Field label="Object name" errors={errorsAt(errors, ["object"])} className="md:col-span-3">
                <div className="flex items-center gap-2">
                  <Input value={draft.object} readOnly aria-label="Object name" className="max-w-sm font-mono text-muted-foreground" />
                  <Button
                    variant="outline"
                    size="sm"
                    onClick={() => setRenaming(true)}
                    disabled={dirty || busy !== null}
                    title={dirty ? "Save the draft before renaming" : renameCheck?.reason ?? "Rename this object"}
                  >
                    <Pencil /> Rename…
                  </Button>
                  {dirty && <span className="text-xs text-muted-foreground">Save the draft first.</span>}
                </div>
              </Field>
              <Field label="Description" errors={errorsAt(errors, ["description"])} className="md:col-span-3">
                <Textarea value={draft.description ?? ""} onChange={(e) => set({ ...draft, description: blankToNull(e.target.value) })} />
              </Field>
              <Field label="Owner" errors={errorsAt(errors, ["owner"])}>
                <Input value={draft.owner} onChange={(e) => set({ ...draft, owner: e.target.value })} />
              </Field>
              <Field label="Load mode" errors={errorsAt(errors, ["load_mode"])}>
                <NativeSelect value={draft.load_mode} onChange={(e) => set({ ...draft, load_mode: e.target.value })}>
                  <option value="incremental_file">{draft.source.connector === "rest_api" ? "Add and update records" : "Incremental file"}</option>
                  {draft.source.connector !== "rest_api" && <option value="full_file">Full file</option>}
                </NativeSelect>
              </Field>
              <SpeedFields
                className="border-t pt-4 md:col-span-3"
                value={draft}
                errors={errors}
                onChange={(v) => set({ ...draft, freshness_tier: v.freshness_tier ?? draft.freshness_tier, refresh: v.refresh })}
              />
            </div>
          </Section>

          <Section
            title="Source"
            description={
              draft.source.connector === "jdbc"
                ? "The database table this object reads; the connection is set on the source system."
                : draft.source.connector === "cdc"
                  ? "Where change files land, and which columns carry the operation and the order."
                  : draft.source.connector === "kafka"
                    ? "The topic this object reads; the brokers are set on the source system. Run is not available yet."
                    : draft.source.connector === "salesforce"
                      ? draft.source.api === "appflow"
                        ? "The Salesforce object and the AppFlow flow that copies it to landing; the connection is set on the source system."
                        : "The Salesforce object and the API that reads it; the connection is set on the source system. Run is not available yet."
                      : draft.source.connector === "rest_api"
                        ? "The call that reads this object. The address and the sign-in are on the source system."
                      : isJson
                        ? "Where files land, which ones belong to this object, and where the records are inside a file."
                        : "Where files land and which ones belong to this object."
            }
          >
            {draft.source.connector === "rest_api" && (
              <div className="mb-5 border-b pb-5">
                <RestSourceFields
                  source={draft.source}
                  columns={draft.columns}
                  errors={errorsAt(errors, ["source", "rest_api"]).map((e) => ({ ...e, loc: e.loc.slice(2) }))}
                  onChange={setSource}
                />
              </div>
            )}
            <div className="grid gap-4 md:grid-cols-3">
              {draft.source.connector === "rest_api" ? null : draft.source.connector === "jdbc" ? (
                <>
                  <Field label="Source schema" errors={errorsAt(errors, ["source", "jdbc", "source_schema"])}>
                    <Input className="font-mono text-xs" value={draft.source.source_schema ?? ""} onChange={(e) => setSource({ source_schema: e.target.value })} />
                  </Field>
                  <Field label="Source table" errors={errorsAt(errors, ["source", "jdbc", "source_table"])}>
                    <Input className="font-mono text-xs" value={draft.source.source_table ?? ""} onChange={(e) => setSource({ source_table: e.target.value })} />
                  </Field>
                  <Field label="Extract" errors={errorsAt(errors, ["source", "jdbc", "extract"])}>
                    <NativeSelect value={draft.source.extract ?? "full"} onChange={(e) => setSource({ extract: e.target.value })}>
                      <option value="full">Full</option>
                      <option value="incremental">Incremental</option>
                    </NativeSelect>
                  </Field>
                  <Field label="Watermark column" errors={errorsAt(errors, ["source", "jdbc", "watermark_column"])} className="md:col-span-2">
                    <NativeSelect value={draft.source.watermark_column ?? ""} onChange={(e) => setSource({ watermark_column: e.target.value || null })}>
                      <option value="">None</option>
                      {draft.columns.map((c) => (
                        <option key={c.name} value={c.name}>{c.name}</option>
                      ))}
                    </NativeSelect>
                  </Field>
                </>
              ) : draft.source.connector === "kafka" ? (
                <>
                  <Field label="Topic" errors={errorsAt(errors, ["source", "kafka", "topic"])}>
                    <Input className="font-mono text-xs" value={draft.source.topic ?? ""} onChange={(e) => setSource({ topic: e.target.value })} />
                  </Field>
                  <Field label="Message format" errors={errorsAt(errors, ["source", "kafka", "value_format"])}>
                    <NativeSelect value={draft.source.value_format ?? "json"} onChange={(e) => setSource({ value_format: e.target.value })}>
                      <option value="json">JSON</option>
                      <option value="avro">Avro</option>
                      <option value="csv">CSV</option>
                    </NativeSelect>
                  </Field>
                  <Field label="Start from" errors={errorsAt(errors, ["source", "kafka", "start_from"])}>
                    <NativeSelect value={draft.source.start_from ?? "earliest"} onChange={(e) => setSource({ start_from: e.target.value })}>
                      <option value="earliest">Earliest offset</option>
                      <option value="latest">Latest offset</option>
                    </NativeSelect>
                  </Field>
                </>
              ) : draft.source.connector === "salesforce" ? (
                <>
                  <Field label="API" errors={errorsAt(errors, ["source", "salesforce", "api"])}>
                    <NativeSelect
                      value={draft.source.api ?? "bulk_api"}
                      onChange={(e) =>
                        setSource(
                          e.target.value === "appflow"
                            ? { api: e.target.value, channel: null, appflow: draft.source.appflow ?? { schedule: "rate(1days)" } }
                            : { api: e.target.value, appflow: null, ...(pullsRecords(e.target.value) ? {} : { deletes: null }) },
                        )
                      }
                    >
                      <option value="bulk_api">Bulk API</option>
                      <option value="rest_api">REST API</option>
                      <option value="appflow">AppFlow</option>
                      <option value="pubsub_api">Pub/Sub API</option>
                    </NativeSelect>
                  </Field>
                  <Field label="Salesforce object" errors={errorsAt(errors, ["source", "salesforce", "sobject"])}>
                    <Input className="font-mono text-xs" value={draft.source.sobject ?? ""} onChange={(e) => setSource({ sobject: e.target.value })} />
                  </Field>
                  <SalesforceConnectionField
                    domain={domain}
                    system={draft.source.system}
                    value={draft.source.connection ?? null}
                    errors={errorsAt(errors, ["source", "salesforce", "connection"])}
                    onChange={(connection) => setSource({ connection })}
                  />
                  <Field label="Extract" errors={errorsAt(errors, ["source", "salesforce", "extract"])}>
                    <NativeSelect value={draft.source.extract ?? "full"} onChange={(e) => setSource({ extract: e.target.value })}>
                      <option value="full">Full every run</option>
                      <option value="incremental">Full first pull, then only changes (watermark)</option>
                    </NativeSelect>
                  </Field>
                  <Field label="Watermark column" errors={errorsAt(errors, ["source", "salesforce", "watermark_column"])}>
                    <NativeSelect value={draft.source.watermark_column ?? ""} onChange={(e) => setSource({ watermark_column: e.target.value || null })}>
                      <option value="">None</option>
                      {draft.columns.map((c) => (
                        <option key={c.name} value={c.name}>{c.name}</option>
                      ))}
                    </NativeSelect>
                  </Field>
                  {(draft.source.api ?? "bulk_api") !== "pubsub_api" && (
                    <Field label="Deleted records" errors={errorsAt(errors, ["source", "salesforce", "deletes"])}>
                      <NativeSelect value={draft.source.deletes ?? ""} onChange={(e) => setSource({ deletes: (e.target.value || null) as ObjectSpec["source"]["deletes"] })}>
                        <option value="">Not set</option>
                        <option value="query_all">{draft.source.api === "appflow" ? "Include deleted records (IsDeleted)" : "queryAll with IsDeleted"}</option>
                        <option value="key_compare">Compare Ids with current keys</option>
                        <option value="none">Not tracked (append-only)</option>
                      </NativeSelect>
                    </Field>
                  )}
                  {draft.source.api === "appflow" && (
                    <AppFlowFields
                      options={draft.source.appflow ?? {}}
                      flowName={draft.source.flow_name ?? null}
                      columns={colNames}
                      errors={errors}
                      onChange={setSource}
                    />
                  )}
                  {draft.source.api === "pubsub_api" && (
                    <Field label="Event channel" errors={errorsAt(errors, ["source", "salesforce", "channel"])}>
                      <Input className="font-mono text-xs" value={draft.source.channel ?? ""} onChange={(e) => setSource({ channel: e.target.value || null })} />
                    </Field>
                  )}
                </>
              ) : (
                <>
                  <Field label="Landing location" errors={errorsAt(errors, ["source", draft.source.connector, "location"])} className="md:col-span-3">
                    <Input className="font-mono text-xs" value={draft.source.location ?? ""} onChange={(e) => setSource({ location: e.target.value })} />
                  </Field>
                  <Field label="File pattern" errors={errorsAt(errors, ["source", draft.source.connector, "file_pattern"])} className="md:col-span-2">
                    <Input className="font-mono text-xs" value={draft.source.file_pattern ?? ""} onChange={(e) => setSource({ file_pattern: e.target.value })} />
                  </Field>
                  {isJson && <JsonSourceFields source={draft.source} columns={draft.columns} errors={errors} onChange={setSource} />}
                  {draft.source.connector === "cdc" && (
                    <>
                      <Field label="Operation column" errors={errorsAt(errors, ["source", "cdc", "op_column"])}>
                        <Input className="font-mono text-xs" value={draft.source.op_column ?? ""} onChange={(e) => setSource({ op_column: e.target.value })} />
                      </Field>
                      <Field label="Sequence column" errors={errorsAt(errors, ["source", "cdc", "sequence_column"])}>
                        <Input className="font-mono text-xs" value={draft.source.sequence_column ?? ""} onChange={(e) => setSource({ sequence_column: e.target.value })} />
                      </Field>
                      <Field label="File format" errors={errorsAt(errors, ["source", "cdc", "file_format"])}>
                        <NativeSelect
                          aria-label="File format"
                          value={draft.source.file_format ?? "csv"}
                          onChange={(e) => setSource({ file_format: e.target.value as "csv" | "parquet", ...(e.target.value === "parquet" ? { csv_header: null } : {}) })}
                        >
                          <option value="csv">CSV</option>
                          <option value="parquet">Parquet</option>
                        </NativeSelect>
                      </Field>
                      {draft.source.file_format !== "parquet" && (
                        <Field label="Header row" errors={errorsAt(errors, ["source", "cdc", "csv_header"])}>
                          <NativeSelect
                            aria-label="Header row"
                            value={draft.source.csv_header === false ? "false" : "true"}
                            onChange={(e) => setSource({ csv_header: e.target.value === "false" ? false : null })}
                          >
                            <option value="true">Yes</option>
                            <option value="false">No: by column order</option>
                          </NativeSelect>
                        </Field>
                      )}
                      <Field label="Full-load files" errors={errorsAt(errors, ["source", "cdc", "full_load_pattern"])}>
                        <Input
                          className="font-mono text-xs"
                          aria-label="Full-load files"
                          placeholder="none, e.g. LOAD*"
                          value={draft.source.full_load_pattern ?? ""}
                          onChange={(e) => setSource({ full_load_pattern: e.target.value || null })}
                        />
                      </Field>
                    </>
                  )}
                </>
              )}
              <Field label="Group" errors={errorsAt(errors, ["group"])}>
                <Input className="font-mono text-xs" placeholder="optional, e.g. a schema" value={draft.group ?? ""} onChange={(e) => set({ ...draft, group: e.target.value || null })} />
              </Field>
              {isJson ? (
                <Field label="New attributes" errors={[]}>
                  <span className="text-sm">The file still loads. PRISM shows the new attributes for review.</span>
                </Field>
              ) : (
                <Field label="Schema change policy" errors={errorsAt(errors, ["schema_change"])}>
                  <NativeSelect value={draft.schema_change} onChange={(e) => set({ ...draft, schema_change: e.target.value })}>
                    <option value="stop_and_flag">Stop and flag</option>
                    <option value="allow_new_columns">Allow new columns</option>
                  </NativeSelect>
                </Field>
              )}
            </div>
          </Section>

          <Card>
            <CardHeader className="items-center">
              <div>
                <CardTitle>Columns</CardTitle>
                <CardDescription>
                  {draft.columns.length} columns · tick Key to add a column to the business key.{" "}
                  {stagingOnlyNote(draft.columns) ?? "Untick Datalake to keep a column in staging only"}.
                </CardDescription>
              </div>
              <Button variant="outline" size="sm" onClick={() => set(addColumn(draft))}>
                <Plus /> Add column
              </Button>
            </CardHeader>
            <UnusedTimeZone spec={draft} />
            <LongList
              items={draft.columns}
              text={(c) => `${c.name} ${c.source}`}
              what="columns"
              always={(i) => errorsAt(errors, ["columns", i]).length > 0 || isNewColumn(draft.columns[i].source)}
              actions={(found) => <FoundToDatalake columns={draft.columns} found={found} needed={needed} onChange={(columns) => set({ ...draft, columns })} />}
            >
              {(rows) => (
                <div className="overflow-x-auto">
                  <table className="w-full text-sm">
                    <thead className="bg-muted/60">
                      <tr className="border-b text-left text-[11px] font-semibold uppercase tracking-wide text-muted-foreground">
                        <th className="px-3 py-2">Name</th>
                        <th className="px-2 py-2 text-center" title="Staging gets every column. Untick one to leave it out of the datalake">Datalake</th>
                        <th className="px-3 py-2">{hasLists ? "Path in the record" : "Source header"}</th>
                        {hasLists && <th className="px-3 py-2" title="Which value to take when the path holds a list">Take</th>}
                        <th className="px-3 py-2">Type</th>
                        <th className="px-2 py-2 text-center" title="Required: blank values fail required_not_null">Req.</th>
                        <th className="px-2 py-2 text-center">Key</th>
                        <th className="px-3 py-2" title="Sensitivity decides what the AI may see of this column's values">Sensitivity</th>
                        <th className="px-3 py-2">Pattern</th>
                        <th className="px-3 py-2">Description</th>
                        <th className="px-2 py-2" />
                      </tr>
                    </thead>
                    <tbody>
                      {rows.map(({ item: c, index: i }) => {
                        const errs = errorsAt(errors, ["columns", i]);
                        const bad = (f: string) => errorsAt(errors, ["columns", i, f]).length > 0;
                        const isNew = isNewColumn(c.source);
                        return (
                          <tr key={i} className={cn("border-b last:border-0", isNew && "bg-success-soft/60", errs.length > 0 && "bg-danger-soft/40")}>
                            <td className="px-3 py-1.5 align-top">
                              <Input aria-label={`Column ${i + 1} name`} aria-invalid={bad("name")} className="min-w-44 font-mono text-xs" value={c.name} onChange={(e) => set(updateColumn(draft, i, { name: e.target.value }))} />
                              {errs.map((er) => (
                                <div key={er.msg} className="mt-1 max-w-56 text-xs text-danger">{er.msg}</div>
                              ))}
                            </td>
                            <td className="px-2 py-1.5 text-center align-middle">
                              <DatalakeCheckbox column={c} label={`Column ${i + 1} to the datalake`} needed={needed.get(c.name)} onChange={(staging_only) => set(updateColumn(draft, i, { staging_only }))} />
                            </td>
                            <td className="px-3 py-1.5 align-top">
                              <Input aria-label={`Column ${i + 1} source header`} className="min-w-44" value={c.source} onChange={(e) => set(updateColumn(draft, i, { source: e.target.value }))} />
                            </td>
                            {hasLists && (
                              <td className="px-3 py-1.5 align-top">
                                <PickSelect column={c} label={`Column ${i + 1} take`} winners={!!draft.source.values} onChange={(pick) => set(updateColumn(draft, i, { pick }))} />
                              </td>
                            )}
                            <td className="px-3 py-1.5 align-top">
                              <Input aria-label={`Column ${i + 1} type`} aria-invalid={bad("type")} className="min-w-32 font-mono text-xs" list="types" value={c.type} onChange={(e) => set(updateColumn(draft, i, { type: e.target.value }))} />
                              {(zoneFromColumn(draft) || c.time_zone_from) && (
                                <TimeZoneSelect column={c} columns={draft.columns} label={`Column ${i + 1} time zone`} onChange={(time_zone_from) => set(updateColumn(draft, i, { time_zone_from }))} />
                              )}
                            </td>
                            <td className="px-2 py-1.5 text-center align-middle">
                              <Checkbox aria-label={`Column ${i + 1} required`} checked={c.required} onChange={(e) => set(updateColumn(draft, i, { required: e.target.checked }))} />
                            </td>
                            <td className="px-2 py-1.5 text-center align-middle">
                              <Checkbox aria-label={`Column ${i + 1} in key`} checked={draft.key.includes(c.name)} onChange={() => set(toggleKey(draft, c.name))} />
                            </td>
                            <td className="px-3 py-1.5 align-top">
                              <SensitivitySelect index={i} value={c.classification ?? null} scheme={scheme} onChange={(v) => set(updateColumn(draft, i, { classification: v }))} />
                            </td>
                            <td className="px-3 py-1.5 align-top">
                              <Input aria-label={`Column ${i + 1} pattern`} aria-invalid={bad("pattern")} className="min-w-28 font-mono text-xs" value={c.pattern ?? ""} onChange={(e) => set(updateColumn(draft, i, { pattern: blankToNull(e.target.value) }))} />
                            </td>
                            <td className="px-3 py-1.5 align-top">
                              <Input aria-label={`Column ${i + 1} description`} className="min-w-44" value={c.description ?? ""} onChange={(e) => set(updateColumn(draft, i, { description: blankToNull(e.target.value) }))} />
                            </td>
                            <td className="px-2 py-1.5 align-top">
                              <Button variant="ghost" size="icon" title="Remove column" aria-label={`Remove column ${i + 1}`} onClick={() => set(removeColumn(draft, i))}>
                                <Trash2 className="text-muted-foreground" />
                              </Button>
                            </td>
                          </tr>
                        );
                      })}
                    </tbody>
                  </table>
                  <datalist id="types">
                    {TYPES.map((t) => (
                      <option key={t} value={t} />
                    ))}
                  </datalist>
                </div>
              )}
            </LongList>
          </Card>

          {hasLists && <ChildTablesCard
              draft={draft}
              draftId={record?.id}
              errors={errors}
              onChange={set}
              sensitivity={(label, value, onChange) => <SensitivitySelect index={0} label={label} value={value} scheme={scheme} onChange={onChange} />}
            />}

          <div className="grid gap-6 lg:grid-cols-2">
            <Section title="Key order" description="Base MERGEs on these columns, in this order.">
              {[...errorsAt(errors, ["key"]), ...errors.filter((e) => e.loc.length === 0)].map((e) => (
                <div key={e.msg} className="mb-2 text-xs text-danger">{e.msg}</div>
              ))}
              {draft.key.length === 0 ? (
                <p className="text-sm text-muted-foreground">Tick Key on at least one column.</p>
              ) : (
                <ol className="divide-y rounded-lg border">
                  {draft.key.map((k, i) => (
                    <li key={k} className="flex items-center gap-3 px-3 py-1.5">
                      <span className="grid size-5 place-items-center rounded bg-muted text-[11px] font-semibold">{i + 1}</span>
                      <KeyRound className="size-3.5 text-muted-foreground" />
                      <Mono className={cn("flex-1 text-xs", !colNames.includes(k) && "text-danger")}>{k}</Mono>
                      <span className="text-xs text-muted-foreground">
                        {draft.columns.find((c) => c.name === k)?.required ? "required" : "may be blank"}
                      </span>
                      <Button variant="ghost" size="icon" className="size-7" disabled={i === 0} onClick={() => set(moveKey(draft, i, -1))} aria-label="Move up">
                        <ArrowUp />
                      </Button>
                      <Button variant="ghost" size="icon" className="size-7" disabled={i === draft.key.length - 1} onClick={() => set(moveKey(draft, i, 1))} aria-label="Move down">
                        <ArrowDown />
                      </Button>
                    </li>
                  ))}
                </ol>
              )}
            </Section>

            <Section title="Datalake" description="How rows are kept in the datalake. The standard is SCD2 (keep every old version of every row). Each version has record_effective_date, record_expiration_date and latest_row_indicator (Y or N).">
              <div className="grid gap-4 sm:grid-cols-2">
                <Field label="History" errors={errorsAt(errors, ["datalake", "history"])}>
                  <NativeSelect
                    aria-label="Datalake history"
                    value={draft.datalake?.history ?? "scd2"}
                    onChange={(e) => set({ ...draft, datalake: { description: null, ...draft.datalake, history: e.target.value, table_format: e.target.value === "append" ? 2 : draft.datalake?.table_format } })}
                  >
                    <option value="scd2">SCD2 (standard: keep every version)</option>
                    <option value="append">Append only (every landed row)</option>
                  </NativeSelect>
                </Field>
                {(draft.datalake?.history ?? "scd2") === "scd2" && (
                  <Field label="Effective date from" errors={errorsAt(errors, ["datalake", "effective_date"])}>
                    <NativeSelect
                      aria-label="Effective date from"
                      value={draft.datalake?.effective_date ?? "arrival"}
                      onChange={(e) => set({ ...draft, datalake: { history: "scd2", description: null, ...draft.datalake, effective_date: e.target.value === "arrival" ? null : e.target.value } })}
                    >
                      <option value="arrival">Arrival time of the batch</option>
                      <option value="business_date">The run's business date (etl_business_date)</option>
                      <option value="column">A date or timestamp column</option>
                      <option value="file_name">A date in the file name</option>
                    </NativeSelect>
                  </Field>
                )}
                {draft.datalake?.effective_date === "column" && (
                  <Field label="Effective date column" errors={errorsAt(errors, ["datalake"])}>
                    <NativeSelect
                      aria-label="Effective date column"
                      value={draft.datalake?.effective_date_column ?? ""}
                      onChange={(e) => set({ ...draft, datalake: { history: "scd2", description: null, ...draft.datalake, effective_date_column: e.target.value || null } })}
                    >
                      <option value="">Choose a column</option>
                      {draft.columns.filter((c) => c.type === "date" || c.type === "timestamp").map((c) => (
                        <option key={c.name} value={c.name}>{c.name}</option>
                      ))}
                    </NativeSelect>
                  </Field>
                )}
                {draft.datalake?.effective_date === "file_name" && (
                  <>
                    <Field label="Date pattern in the file name (first group is the date)" errors={errorsAt(errors, ["datalake"])}>
                      <Input
                        aria-label="Effective date pattern"
                        className="font-mono"
                        placeholder="_(\d{8})\.csv$"
                        value={draft.datalake?.effective_date_pattern ?? ""}
                        onChange={(e) => set({ ...draft, datalake: { history: "scd2", description: null, ...draft.datalake, effective_date_pattern: e.target.value || null } })}
                      />
                    </Field>
                    <Field label="Date format (%Y%m%d when empty)" errors={[]}>
                      <Input
                        aria-label="Effective date format"
                        className="font-mono"
                        placeholder="%Y%m%d"
                        value={draft.datalake?.effective_date_format ?? ""}
                        onChange={(e) => set({ ...draft, datalake: { history: "scd2", description: null, ...draft.datalake, effective_date_format: e.target.value || null } })}
                      />
                    </Field>
                  </>
                )}
              </div>
              <ChangeListField spec={draft} onChange={set} />
              <DayCheckField spec={draft} onChange={set} />
              {draft.datalake?.history !== "append" && (
                <div className="mt-4">
                  <TableFormatField domain={draft.domain} kind="object" name={draft.object} value={draft.datalake?.table_format ?? 2}
                    onChange={(table_format) => set({ ...draft, datalake: { history: "scd2", description: null, ...draft.datalake, table_format } })} />
                </div>
              )}
            </Section>

            <Section
              title="1:1 base table"
              description="Onboarding ends at the datalake. Base tables are normally built on the Models page. Tick this only if you also want a base table that copies the datalake one to one. The next load of the object also copies the rows that the datalake has already."
            >
              <label className="inline-flex cursor-pointer items-center gap-2 text-sm">
                <Checkbox
                  aria-label="Also keep a 1:1 base table"
                  checked={draft.base.enabled === true}
                  onChange={(e) => set(setBase(draft, e.target.checked, published.spec))}
                />
                Also keep a 1:1 base table
              </label>
              {draft.base.enabled === true && (
                <div className="mt-3 grid gap-4 sm:grid-cols-2">
                  <Field label="History" errors={errorsAt(errors, ["base", "history"])}>
                    <NativeSelect value={draft.base.history} onChange={(e) => set({ ...draft, base: { ...draft.base, history: e.target.value } })}>
                      <option value="scd1">SCD1 (keep latest)</option>
                      <option value="scd2">SCD2 (keep history)</option>
                    </NativeSelect>
                  </Field>
                  <Field label="Dedupe" errors={errorsAt(errors, ["base", "dedupe"])}>
                    <NativeSelect value={draft.base.dedupe} onChange={(e) => set({ ...draft, base: { ...draft.base, dedupe: e.target.value } })}>
                      <option value="exact_duplicates">Skip exact duplicates</option>
                      <option value="none">None</option>
                    </NativeSelect>
                  </Field>
                </div>
              )}
            </Section>
          </div>

          <Section title="Tests" description="Generated tests come from the platform standard. Business tests are conditions every row must meet (for example net_amount = gross_amount - fees); they run on every load, in staging.">
            <div className="flex flex-wrap gap-2">
              {GENERATED_TESTS.map((t) => {
                const on = draft.tests.generated.includes(t);
                return (
                  <label
                    key={t}
                    className={cn(
                      "inline-flex cursor-pointer items-center gap-2 rounded-md border px-2.5 py-1.5 font-mono text-xs transition-colors",
                      on ? "border-primary/40 bg-info-soft" : "text-muted-foreground",
                    )}
                  >
                    <Checkbox checked={on} onChange={() => set(toggleGenerated(draft, t))} />
                    {t}
                  </label>
                );
              })}
            </div>
            {keyUniqueNote(draft) && <p className="mt-2 text-xs text-muted-foreground">{keyUniqueNote(draft)}</p>}
            {draft.tests.business.map((b, i) => (
              <div key={i} className="mt-4 space-y-2 rounded-lg border bg-muted/30 p-3">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <Input
                    aria-label={`Business test ${i + 1} name`}
                    className="h-8 max-w-xs font-mono text-xs"
                    value={b.name}
                    onChange={(e) => set(updateBusinessTest(draft, i, { name: e.target.value }))}
                  />
                  <div className="flex items-center gap-3">
                    <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-muted-foreground">
                      <Checkbox
                        checked={b.status === "to_confirm"}
                        onChange={(e) => set(updateBusinessTest(draft, i, { status: e.target.checked ? "to_confirm" : "active" }))}
                      />
                      To confirm (warns instead of failing)
                    </label>
                    <Button variant="ghost" size="sm" aria-label={`Remove business test ${b.name}`} onClick={() => set(removeBusinessTest(draft, i))}>
                      <Trash2 />
                    </Button>
                  </div>
                </div>
                <Textarea
                  aria-label={`Business test ${b.name} rule`}
                  placeholder="for example: net_amount = gross_amount - fees"
                  value={b.rule}
                  onChange={(e) => set(updateBusinessTest(draft, i, { rule: e.target.value }))}
                />
                {errorsAt(errors, ["tests", "business", i]).map((e, j) => (
                  <p key={j} className="text-xs text-danger">{e.msg}</p>
                ))}
              </div>
            ))}
            <div className="mt-3">
              <Button variant="outline" size="sm" onClick={() => set(addBusinessTest(draft))}>
                <Plus /> Add business test
              </Button>
            </div>
          </Section>
        </div>

        <aside className="space-y-4 xl:sticky xl:top-20">
          {errors.length > 0 && (
            <Callout tone="bad" icon={<XCircle />} title={`${errors.length} problem${errors.length > 1 ? "s" : ""} to fix`}>
              <ul className="mt-1 space-y-1">
                {errors.map((e, i) => (
                  <li key={i}>
                    <Mono className="text-xs">{describeLoc(e.loc)}</Mono>: {e.msg}
                  </li>
                ))}
              </ul>
            </Callout>
          )}
          {preview?.change && preview.change.kind !== "none" && (
            <Callout
              tone={preview.change.kind === "breaking" ? "bad" : "info"}
              icon={<GitCompare />}
              title={preview.change.kind === "breaking" ? "Breaking change" : "Compatible change"}
            >
              <ul className="mt-1 list-disc space-y-0.5 pl-4">
                {changeLines(preview.change).map((c) => (
                  <li key={c}>{c}</li>
                ))}
              </ul>
              <ImpactList domain={domain} impact={preview.impact ?? []} />
              {preview.change.kind === "breaking" && (
                <div className="mt-1 text-xs">The prototype does not rebuild base after a breaking change.</div>
              )}
            </Callout>
          )}
          <Card className="overflow-hidden">
            <div className="flex items-center justify-between border-b px-3 py-2">
              <div className="inline-flex rounded-lg border bg-muted/40 p-0.5">
                {(["yaml", "diff"] as const).map((s) => (
                  <button
                    key={s}
                    onClick={() => setSide(s)}
                    className={cn(
                      "inline-flex cursor-pointer items-center gap-1.5 rounded-md px-2.5 py-1 text-xs font-medium [&_svg]:size-3.5",
                      side === s ? "bg-card text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground",
                    )}
                  >
                    {s === "yaml" ? <FileCode2 /> : <GitCompare />}
                    {s === "yaml" ? "YAML preview" : "Diff vs published"}
                  </button>
                ))}
              </div>
              {side === "diff" && diff.length > 0 && (
                <span className="font-mono text-xs">
                  <span className="text-success">+{added}</span> <span className="text-danger">−{removed}</span>
                </span>
              )}
            </div>
            {side === "yaml" ? (
              <pre className="max-h-[70vh] overflow-auto bg-muted/30 p-4 font-mono text-xs leading-relaxed">
                {preview?.yaml ?? (preview ? "Fix the problems to see the YAML." : "…")}
              </pre>
            ) : (
              <pre ref={diffRef} className="relative max-h-[70vh] overflow-auto bg-muted/30 py-3 font-mono text-xs leading-relaxed">
                {diff.length === 0 ? (
                  <div className="px-4">Fix the problems to see the diff.</div>
                ) : (
                  diff.map((d, i) => (
                    <div
                      key={i}
                      data-changed={d.kind !== "same" || undefined}
                      className={cn(
                        "px-4",
                        d.kind === "add" && "bg-success-soft text-success",
                        d.kind === "del" && "bg-danger-soft text-danger",
                      )}
                    >
                      {d.kind === "add" ? "+ " : d.kind === "del" ? "− " : "  "}
                      {d.text}
                    </div>
                  ))
                )}
              </pre>
            )}
          </Card>
        </aside>
      </div>
      {editing && (
        <ActionBar
          sticky="always"
          label="Next step for this draft"
          working={busy !== null && busy !== "delete" ? WORKING[busy] ?? null : null}
          error={actionError}
          status={hint}
        >
          <Button variant="outline" onClick={discard} disabled={busy !== null}>
            <Trash2 /> Discard draft
          </Button>
          {primary}
        </ActionBar>
      )}
    </div>
  );
}

/** Shows why the AI drafted what it did, how sure it is, and what to check before approving (D153); or why it
 * fell back to the rule-based draft. */
export function AiDraftPanel({ info, ticks }: { info: AiDraftInfo; ticks?: ReturnType<typeof useTicks> | null }) {
  if (info.drafter !== "ai") {
    return (
      <Callout tone="warn" icon={<AlertTriangle />} title="AI draft not used: this is the rule-based draft">
        {info.notice ?? "The AI drafter did not return a usable draft."}
      </Callout>
    );
  }
  const low = info.confidence?.level === "low";
  return (
    <Callout
      tone={low ? "warn" : "info"}
      icon={<Sparkles />}
      title={
        <span className="flex flex-wrap items-center gap-2">
          Drafted with AI · review before approving
          {info.confidence && <ConfidenceBadge confidence={info.confidence} />}
          <Badge tone="outline" className="font-mono">{info.provider} · {info.model}</Badge>
        </span>
      }
    >
      <p>
        The draft below validates against the spec model and was checked against the sample. Names, descriptions,
        the key, patterns and tests are proposals: change anything, then save and approve.
      </p>
      {info.confidence && (
        <div className="mt-2">
          <div className="text-xs font-medium">Why this level</div>
          <ul className="mt-0.5 list-disc space-y-0.5 pl-5" aria-label="Why this confidence level">
            {info.confidence.reasons.map((r) => (
              <li key={r}>{r}</li>
            ))}
          </ul>
          {info.confidence.needs_review && (
            <p className="mt-1 text-xs font-medium text-danger">A person must look at this draft closely before it is approved.</p>
          )}
        </div>
      )}
      {info.rationale.length > 0 && info.confidence && <div className="mt-2 text-xs font-medium">What the AI says about its draft</div>}
      {info.rationale.length > 0 && (
        <ul className={cn("list-disc space-y-0.5 pl-5", info.confidence ? "mt-0.5" : "mt-2")} aria-label="AI rationale">
          {info.rationale.map((r, i) => (
            <li key={i}>{r}</li>
          ))}
        </ul>
      )}
      <GuardNote report={info.guard} />
      {ticks && <ReviewChecklist ticks={ticks} action="approve" className="mt-3" />}
    </Callout>
  );
}

const AI_GETS: Record<string, string> = { keep: "AI sees the values", mask: "AI sees the format only", hide: "AI does not see the values" };

/** The column's sensitivity label. Blank means PRISM decides from the name and the values. */
export function SensitivitySelect({ index, label, value, scheme, onChange }: { index: number; label?: string; value: string | null; scheme?: SensitiveScheme; onChange: (v: string | null) => void }) {
  const labels = scheme?.labels ?? [];
  const known = value === null || labels.some((l) => l.label === value);
  const picked = labels.find((l) => l.label === value);
  return (
    <div className="min-w-36">
      <NativeSelect
        aria-label={label ?? `Column ${index + 1} sensitivity`}
        title={picked ? AI_GETS[picked.ai] : "PRISM decides from the column name and its values"}
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value || null)}
      >
        <option value="">Not set</option>
        {labels.map((l) => (
          <option key={l.label} value={l.label}>{l.label}</option>
        ))}
        {!known && <option value={value ?? ""}>{value} (unknown)</option>}
      </NativeSelect>
      {!known && <div className="mt-1 max-w-56 text-xs text-danger">Not a label here. The AI treats it as the highest label.</div>}
    </div>
  );
}

export function LifecycleSteps({ status, dirty, record }: { status: DraftStatus; dirty: boolean; record: Draft }) {
  const order = ["draft", "approved", "published"];
  const at = status === "discarded" ? -1 : order.indexOf(status);
  const steps = [
    { key: "draft", label: dirty ? "Draft · unsaved changes" : "Draft saved", hint: `by ${record.author}`, icon: Pencil },
    { key: "approved", label: "Approved", hint: record.approved_by ? `by ${record.approved_by}` : "Needs a valid, saved draft", icon: ShieldCheck },
    { key: "published", label: "Published", hint: record.published_version ? `version ${record.published_version} is live` : "Becomes the live spec", icon: Rocket },
  ];
  return (
    <ol className="grid gap-3 sm:grid-cols-3" aria-label="Spec lifecycle">
      {steps.map((s, i) => {
        const done = i < at || (i === at && !(i === 0 && dirty));
        const current = i === at + 1 || (i === 0 && dirty);
        const Icon = done ? Check : s.icon;
        return (
          <li
            key={s.key}
            className={cn(
              "flex items-center gap-3 rounded-xl border bg-card px-4 py-3",
              current && "border-primary/50 ring-2 ring-primary/15",
              status === "discarded" && "opacity-50",
            )}
          >
            <span
              className={cn(
                "grid size-8 shrink-0 place-items-center rounded-full [&_svg]:size-4",
                done ? "bg-success text-white" : current ? "bg-primary text-primary-foreground" : "bg-muted text-muted-foreground",
              )}
            >
              <Icon />
            </span>
            <div className="min-w-0">
              <div className="text-sm font-medium">{s.label}</div>
              <div className="truncate text-xs text-muted-foreground">{s.hint}</div>
            </div>
          </li>
        );
      })}
    </ol>
  );
}

/** Which of the system's Salesforce connections the object reads through (D124); shown once the system has more than one. */
function SalesforceConnectionField({
  domain,
  system,
  value,
  errors,
  onChange,
}: {
  domain: string;
  system: string;
  value: string | null;
  errors: FieldError[];
  onChange: (connection: string | null) => void;
}) {
  const dom = useDomain(domain);
  const method = dom.data?.source_systems.find((s) => s.name === system)?.methods.find((m) => m.connector === "salesforce");
  const named = method?.connections ?? [];
  if (!named.length && !value) return null;
  return (
    <Field label="Connection" errors={errors}>
      <NativeSelect aria-label="Salesforce connection" value={value ?? ""} onChange={(e) => onChange(e.target.value || null)}>
        <option value="">default ({method?.connection_ref ?? "the system's connection"})</option>
        {named.map((c) => (
          <option key={c.name} value={c.name}>
            {c.name} ({c.connection_ref})
          </option>
        ))}
        {value && !named.some((c) => c.name === value) && <option value={value}>{value} (not on the system)</option>}
      </NativeSelect>
    </Field>
  );
}

function StatusLine({ preview, isNew }: { preview: SpecPreview | null; isNew: boolean }) {
  if (!preview) return <Badge tone="muted">Checking…</Badge>;
  if (!preview.valid)
    return (
      <Badge tone="bad">
        <XCircle /> Not valid
      </Badge>
    );
  const kind = preview.change?.kind ?? "none";
  return (
    <span className="flex gap-2">
      <Badge tone="good">
        <CheckCircle2 /> Valid
      </Badge>
      {isNew ? (
        <Badge tone="info">New object</Badge>
      ) : kind === "none" ? (
        <Badge tone="muted">No changes</Badge>
      ) : (
        <Badge tone={kind === "breaking" ? "bad" : "warn"}>{kind === "breaking" ? "Breaking" : "Compatible"}</Badge>
      )}
    </span>
  );
}

function Section({ title, description, children }: { title: string; description?: string; children: ReactNode }) {
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>{title}</CardTitle>
          {description && <CardDescription>{description}</CardDescription>}
        </div>
      </CardHeader>
      <CardContent>{children}</CardContent>
    </Card>
  );
}

const AF_OPERATORS: [AppFlowFilter["operator"], string][] = [
  ["equal_to", "="], ["not_equal_to", "≠"], ["greater_than", ">"], ["greater_than_or_equal_to", "≥"],
  ["less_than", "<"], ["less_than_or_equal_to", "≤"], ["between", "between"], ["contains", "contains"],
];

/** The appflow block of a Salesforce source (D112): who owns the flow, when it runs, how it writes, filters. */
export function AppFlowFields({
  options,
  flowName,
  columns,
  errors,
  onChange,
}: {
  options: AppFlowOptions;
  flowName: string | null;
  columns: string[];
  errors: FieldError[];
  onChange: (patch: Partial<ObjectSpec["source"]>) => void;
}) {
  const at = (...path: string[]) => errorsAt(errors, ["source", "salesforce", "appflow", ...path]);
  const set = (patch: Partial<AppFlowOptions>) => onChange({ appflow: { ...options, ...patch } });
  const existing = options.flow === "existing";
  const onDemand = options.trigger === "on_demand";
  const filters = options.filters ?? [];
  const setFilter = (i: number, patch: Partial<AppFlowFilter>) =>
    set({ filters: filters.map((f, j) => (j === i ? { ...f, ...patch } : f)) });
  return (
    <>
      <Field label="AppFlow flow" errors={at("flow")}>
        <NativeSelect aria-label="AppFlow flow" value={options.flow ?? "generated"} onChange={(e) => set({ flow: e.target.value as AppFlowOptions["flow"] })}>
          <option value="generated">PRISM generates it</option>
          <option value="existing">An existing flow writes to landing</option>
        </NativeSelect>
      </Field>
      <Field label={existing ? "Flow name" : "Flow name (optional)"} errors={errorsAt(errors, ["source", "salesforce", "flow_name"])}>
        <Input
          aria-label="AppFlow flow name"
          className="font-mono text-xs"
          placeholder={existing ? "salesforce-account-to-landing" : "prism-<domain>-<system>-<object>"}
          value={flowName ?? ""}
          onChange={(e) => onChange({ flow_name: e.target.value || null })}
        />
      </Field>
      <Field label={existing ? "Landing prefix" : "Landing prefix (optional)"} errors={at("landing_prefix")}>
        <Input
          aria-label="Landing prefix"
          className="font-mono text-xs"
          placeholder="appflow/<domain>/<system>/<object>"
          value={options.landing_prefix ?? ""}
          onChange={(e) => set({ landing_prefix: e.target.value || null })}
        />
      </Field>
      {!existing && (
        <>
          <Field label="Runs" errors={at("trigger")}>
            <NativeSelect
              aria-label="Runs"
              value={options.trigger ?? "scheduled"}
              onChange={(e) =>
                set(e.target.value === "on_demand" ? { trigger: "on_demand", schedule: null } : { trigger: "scheduled", schedule: options.schedule || "rate(1days)" })
              }
            >
              <option value="scheduled">On an AppFlow schedule</option>
              <option value="on_demand">On demand (Control-M starts it)</option>
            </NativeSelect>
          </Field>
          {!onDemand && (
            <Field label="Schedule" errors={at("schedule")}>
              <Input aria-label="Schedule" className="font-mono text-xs" placeholder="rate(1hours)" value={options.schedule ?? ""} onChange={(e) => set({ schedule: e.target.value || null })} />
            </Field>
          )}
          <Field label="Salesforce API" errors={at("data_transfer_api")}>
            <NativeSelect aria-label="Salesforce API" value={options.data_transfer_api ?? "bulkv2"} onChange={(e) => set({ data_transfer_api: e.target.value as AppFlowOptions["data_transfer_api"] })}>
              <option value="bulkv2">Bulk API 2.0</option>
              <option value="rest">REST API (small objects)</option>
            </NativeSelect>
          </Field>
          <Field label="Initial load" errors={at("initial_load")}>
            <NativeSelect aria-label="Initial load" value={options.initial_load ?? "full_flow"} onChange={(e) => set({ initial_load: e.target.value as AppFlowOptions["initial_load"] })}>
              <option value="full_flow">Whole object once (initial flow)</option>
              <option value="last_30_days">Last 30 days only</option>
            </NativeSelect>
          </Field>
          {(options.initial_load ?? "full_flow") === "full_flow" && (
            <Field label="Initial flow from (optional)" errors={at("initial_from")}>
              <Input aria-label="Initial flow from" type="date" value={options.initial_from ?? ""} onChange={(e) => set({ initial_from: e.target.value || null })} />
            </Field>
          )}
          {!onDemand && (
            <Field label="Start offset (minutes)" errors={at("schedule_offset_minutes")}>
              <Input
                aria-label="Start offset"
                type="number"
                min={0}
                max={599}
                value={options.schedule_offset_minutes ?? 0}
                onChange={(e) => set({ schedule_offset_minutes: Number(e.target.value) || 0 })}
              />
            </Field>
          )}
          {!onDemand && (
            <Field label="Deactivate after failures (optional)" errors={at("deactivate_after_failures")}>
              <Input
                aria-label="Deactivate after failures"
                type="number"
                min={1}
                max={100}
                value={options.deactivate_after_failures ?? ""}
                onChange={(e) => set({ deactivate_after_failures: e.target.value ? Number(e.target.value) : null })}
              />
            </Field>
          )}
        </>
      )}
      <Field label="File type" errors={at("file_type")}>
        <NativeSelect aria-label="AppFlow file type" value={options.file_type ?? "csv"} onChange={(e) => set({ file_type: e.target.value as AppFlowOptions["file_type"] })}>
          <option value="csv">CSV</option>
          <option value="parquet">Parquet (keeps source types)</option>
        </NativeSelect>
      </Field>
      <Field label="Flow description (optional)" errors={at("description")} className="md:col-span-2">
        <Input aria-label="Flow description" value={options.description ?? ""} onChange={(e) => set({ description: e.target.value || null })} />
      </Field>
      {!existing && (
        <div className="flex flex-col gap-1.5 md:col-span-3">
          <span className="text-xs font-medium text-muted-foreground">Filters (applied by Salesforce, before transfer)</span>
          {filters.map((f, i) => (
            <div key={i} className="flex flex-wrap items-center gap-2">
              <NativeSelect aria-label={`Filter ${i + 1} column`} value={f.column} onChange={(e) => setFilter(i, { column: e.target.value })} className="w-44">
                {columns.map((c) => (
                  <option key={c} value={c}>{c}</option>
                ))}
              </NativeSelect>
              <NativeSelect
                aria-label={`Filter ${i + 1} operator`}
                value={f.operator}
                onChange={(e) => {
                  const operator = e.target.value as AppFlowFilter["operator"];
                  setFilter(i, { operator, value_to: operator === "between" ? f.value_to ?? "" : null });
                }}
                className="w-32"
              >
                {AF_OPERATORS.map(([v, l]) => (
                  <option key={v} value={v}>{l}</option>
                ))}
              </NativeSelect>
              <Input aria-label={`Filter ${i + 1} value`} className="w-44 font-mono text-xs" value={f.value} onChange={(e) => setFilter(i, { value: e.target.value })} />
              {f.operator === "between" && (
                <Input aria-label={`Filter ${i + 1} upper bound`} className="w-44 font-mono text-xs" value={f.value_to ?? ""} onChange={(e) => setFilter(i, { value_to: e.target.value })} />
              )}
              <Button variant="ghost" size="sm" aria-label={`Remove filter ${i + 1}`} onClick={() => set({ filters: filters.filter((_, j) => j !== i) })}>
                <Trash2 />
              </Button>
              {at("filters", String(i)).map((e) => (
                <span key={e.msg} className="text-xs text-danger">{e.msg}</span>
              ))}
            </div>
          ))}
          <div>
            <Button
              variant="outline"
              size="sm"
              onClick={() => set({ filters: [...filters, { column: columns[0] ?? "", operator: "equal_to", value: "" }] })}
              disabled={columns.length === 0}
            >
              <Plus /> Add filter
            </Button>
          </div>
        </div>
      )}
    </>
  );
}

function Field({ label, errors, className, children }: { label: string; errors: FieldError[]; className?: string; children: ReactNode }) {
  return (
    <label className={cn("flex flex-col gap-1.5", className)}>
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      {children}
      {errors.map((e) => (
        <span key={e.msg} className="text-xs text-danger">{e.msg}</span>
      ))}
    </label>
  );
}

/** A draft equal to the live spec has nothing to approve: say why and offer to discard it (D106). */
const WORKING: Record<string, string> = {
  save: "Saving the draft",
  approve: "Approving the draft",
  publish: "Publishing",
  discard: "Discarding the draft",
};

/** The line beside Save, Approve and Publish: what the next step is, or what stops it. */
export function nextStepHint(s: {
  status: DraftStatus;
  dirty: boolean;
  problems: number;
  checked: boolean;
  changeKind: string;
  confirmBreaking: boolean;
  unseenOk: boolean;
  allTicked: boolean;
  nextVersion: number;
}): string {
  if (s.dirty) return "You have changes that are not saved. Save the draft to keep them.";
  if (s.status === "approved") return `Approved. Publish to make version ${s.nextVersion} the live spec.`;
  if (s.status !== "draft") return "";
  if (!s.checked) return "PRISM is checking the draft.";
  if (s.problems > 0) return `Fix ${s.problems} problem${s.problems > 1 ? "s" : ""} in the form, then save again.`;
  if (s.changeKind === "none") return "Nothing changed from the live spec, so there is nothing to approve.";
  if (s.changeKind === "breaking" && !s.confirmBreaking) return "This is a breaking change. Tick the box under Breaking change to approve it.";
  if (!s.unseenOk) return "No file has the new column. Remove it, or tick that the source will send it.";
  if (!s.allTicked) return "Tick each item under Check these things first, then approve.";
  return "Draft saved and checked. Approve it when it is right.";
}

/** New columns whose header is in no file PRISM has (D190): PRISM only copies what a file has, so they stay blank. */
export function UnseenColumns({ columns, confirmed, onConfirm }: {
  columns: { name: string; source: string }[];
  confirmed: boolean;
  onConfirm?: (on: boolean) => void;
}) {
  const many = columns.length > 1;
  return (
    <Callout
      tone="warn"
      icon={<AlertTriangle />}
      title={`No file has ${many ? "these columns" : "this column"}: ${columns.map((c) => c.name).join(", ")}`}
    >
      <p>
        PRISM looked for {columns.map((c) => `"${c.source}"`).join(", ")} in the files it has, and did not find{" "}
        {many ? "them" : "it"}. PRISM only copies what a file has, so {many ? "these columns" : "this column"} will stay
        blank. If the value must be worked out, such as a date from the load time, remove the column here and add it in a
        base model.
      </p>
      {onConfirm && (
        <label className="mt-1 inline-flex cursor-pointer items-center gap-2">
          <Checkbox checked={confirmed} onChange={(e) => onConfirm(e.target.checked)} />
          The source will send {many ? "these columns" : "this column"} in its next files.
        </label>
      )}
    </Callout>
  );
}

export function NoChangeNotice({
  version,
  event,
  busy,
  onDiscard,
  eventsHref,
}: {
  version: number | null;
  event: SchemaEvent | null;
  busy: boolean;
  onDiscard: () => void;
  eventsHref: string;
}) {
  const missingOnly = event !== null && event.added.length === 0;
  const action = (
    <Button variant="outline" onClick={onDiscard} disabled={busy}>
      <Trash2 /> Discard draft
    </Button>
  );
  if (missingOnly) {
    return (
      <Callout tone="info" icon={<Info />} title={`Nothing to change for ${event.file}`} action={action}>
        The file is missing {event.missing.map((m) => `"${m}"`).join(", ")} rather than adding columns, so the spec has
        nothing to approve. Discard this draft, then use Load with blanks or Dismiss on the object's{" "}
        <a href={eventsHref}>Schema changes</a> tab.
      </Callout>
    );
  }
  return (
    <Callout tone="info" icon={<Info />} title={`No changes from version ${version ?? "live"}`} action={action}>
      This draft is the same as the live spec, so there is nothing to approve. Change a field to edit the spec, or
      discard the draft.
    </Callout>
  );
}

/** The person may not change this object now (D171): say who can, with the actions they have. */
function EditLocked({ domain, object, onEditable }: { domain: string; object: string; onEditable: () => void }) {
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Spec editor</>}
        title={<Mono className="text-2xl">{object}</Mono>}
        actions={
          <Button variant="outline" asChild>
            <a href={href.object(domain, object)} className="hover:no-underline">
              <ArrowLeft /> Back to the object
            </a>
          </Button>
        }
      />
      <AssetLock domain={domain} kind="object" name={object} onEditable={onEditable} />
    </div>
  );
}

/** The editor was opened for a schema change flag that opens no draft (D106): explain and link to its choices. */
function EventRefused({ domain, object, reason }: { domain: string; object: string; reason: string }) {
  return (
    <div className="space-y-6">
      <PageHeader eyebrow={<>Spec editor</>} title={<Mono className="text-2xl">{object}</Mono>} />
      <Callout
        tone="info"
        icon={<Info />}
        title="No draft for this schema change"
        action={
          <div className="flex flex-wrap gap-2">
            <Button asChild>
              <a href={href.object(domain, object, "alerts")} className="hover:no-underline">
                <AlertTriangle /> Go to Schema changes
              </a>
            </Button>
            <Button variant="outline" asChild>
              <a href={href.edit(domain, object)} className="hover:no-underline">
                <Pencil /> Edit the spec
              </a>
            </Button>
          </div>
        }
      >
        {reason}
      </Callout>
    </div>
  );
}
