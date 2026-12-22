import { useRef, useState } from "react";
import { Braces, KeyRound, ListTree, ScanSearch, Sparkles, Upload, Wand2 } from "lucide-react";
import { api, isJsonName, JSON_SAMPLE_BYTES, type ColumnProfile, type JsonChoices, type JsonProfile, type ListChoice, type LoadedBefore } from "@/api";
import { ActionBar } from "@/components/ActionBar";
import { MANY_TABLES, useFold } from "@/components/Fold";
import { LongList } from "@/components/LongList";
import { methodsLabel } from "@/components/health";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton, StatCard } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, NativeSelect } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { queryClient, useDomain } from "@/queries";
import { href } from "@/router";
import { METHOD_NAME_HINT, methodOnlyName } from "@/workspace";
import { ChangeType, ensureMethod, LoadedBeforeNote, methodOf, Stepper } from "./OnboardWizard";

const PLACES: Record<string, string> = { "@index": "Place in the list", "@parent_index": "Place of the outer item" };
const SNAKE = /^[a-z][a-z0-9_]*$/;
const errText = (e: unknown) => (e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
const LAYOUT: Record<string, string> = {
  lines: "One record per line",
  array: "One long list",
  wrapped: "A list inside one object",
  concatenated: "Records one after another",
};

const firstFew = (names: string[], most = 6) =>
  names.slice(0, most).join(", ") + (names.length > most ? ` and ${names.length - most} more` : "");

/** Where the items of a table are, in words. */
function childNote(t: JsonProfile["child_tables"][number]): string {
  const inside = t.path.includes("[]") ? " This list is inside the items of another list." : "";
  return `One row for each item of ${t.path}. One list has up to ${t.most_items} of them.${inside}`;
}

const LIST_CHOICES: [ListChoice, string][] = [["table", "Its own table"], ["text", "One column, as text"], ["leave_out", "Leave out"]];

/** One choice for each list in the record. */
function ListChoices({ profile, choice, busy, onRead }: { profile: JsonProfile; choice: JsonChoices; busy: boolean; onRead: (next: JsonChoices) => void }) {
  const lists = choice.lists ?? {};
  const set = (next: JsonChoices["lists"]) => onRead({ ...choice, lists: next });
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>What to do with each list</CardTitle>
          <CardDescription>
            Make a table when people need to filter, join or count the items. Else keep the list as JSON text in one column. A list left out stays only in the
            landed file.
          </CardDescription>
        </div>
        <div className="ml-auto flex flex-wrap gap-2">
          <Button size="sm" variant="outline" disabled={busy} onClick={() => set({ "*": "text" })}>Keep all as text</Button>
          <Button size="sm" variant="outline" disabled={busy || Object.keys(lists).length === 0} onClick={() => set(undefined)}>Use the suggestions</Button>
        </div>
      </CardHeader>
      <LongList items={profile.lists} text={(l) => l.path} what="lists">
        {(rows) => (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>List</TableHead>
                <TableHead>What is in it</TableHead>
                <TableHead className="text-right">Most items</TableHead>
                <TableHead>Becomes</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map(({ item: l }) => (
                <TableRow key={l.path}>
                  <TableCell className="py-2 font-mono text-xs">{l.path}</TableCell>
                  <TableCell className="py-2">{l.objects ? "Items with fields" : "Values without field names"}</TableCell>
                  <TableCell className="py-2 text-right tabular-nums">{l.most_items.toLocaleString()}</TableCell>
                  <TableCell className="py-2">
                    <NativeSelect aria-label={`${l.path} becomes`} className="min-w-44" value={l.choice} disabled={busy} onChange={(e) => set({ ...lists, [l.path]: e.target.value as ListChoice })}>
                      {LIST_CHOICES.map(([value, label]) => (
                        <option key={value} value={value}>{label}{value === l.suggested ? " (suggested)" : ""}</option>
                      ))}
                    </NativeSelect>
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </LongList>
    </Card>
  );
}

/** Onboard a JSON object from a sample (D178). For a very large file only its first part is sent. */
export function JsonOnboarding({ domain, system: initialSystem = null }: { domain: string; system?: string | null }) {
  const dom = useDomain(domain);
  const [system, setSystem] = useState<string | null>(initialSystem);
  const [newSystem, setNewSystem] = useState("");
  const [profile, setProfile] = useState<JsonProfile | null>(null);
  const [choice, setChoice] = useState<JsonChoices>({});
  const [loadedBefore, setLoadedBefore] = useState<LoadedBefore[]>([]);
  const [objectName, setObjectName] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [draftError, setDraftError] = useState<unknown>(null);
  const fileInput = useRef<HTMLInputElement>(null);

  if (dom.error) return <ErrorState error={dom.error} />;
  if (!dom.data) return <PageSkeleton />;
  const systems = [...dom.data.source_systems].sort(
    (a, b) => Number(!methodOf(a, "file_json")) - Number(!methodOf(b, "file_json")) || a.name.localeCompare(b.name),
  );
  const sys = system ?? systems[0]?.name ?? "__new";
  const chosen = systems.find((s) => s.name === sys);
  const method = methodOf(chosen, "file_json");
  const newOk = SNAKE.test(newSystem) && !methodOnlyName(newSystem);

  const during = async (what: string, work: () => Promise<void>) => {
    setBusy(what);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError(errText(e));
    } finally {
      setBusy(null);
    }
  };
  const createSystem = () =>
    during("system", async () => {
      const s = await api.addSourceSystem(domain, { name: newSystem, connector: "file_json" });
      await queryClient.invalidateQueries();
      setSystem(s.name);
      setNewSystem("");
    });
  const loadSample = (get: () => Promise<{ id: string }>) =>
    during("upload", async () => {
      if (sys === "__new") throw new Error("Add the source system first, then give its sample file.");
      const sample = await get();
      const [p, s] = await Promise.all([api.jsonProfile(sample.id), api.suggest(domain, sys, sample.id)]);
      setProfile(p);
      setChoice({});
      setLoadedBefore(s.loaded_before ?? []);
      setObjectName(s.object);
    });
  const onFile = (file: File | undefined) => {
    if (!file) return;
    if (!isJsonName(file.name) && !/\.zip$/i.test(file.name)) {
      setError("Choose a JSON file: .json, .jsonl or .ndjson, also as .gz or .zip.");
      return;
    }
    void loadSample(() => api.uploadSample(file, true));
  };
  const read = (next: JsonChoices) =>
    during("read", async () => {
      if (!profile) return;
      setProfile(await api.jsonProfile(profile.sample.id, next));
      setChoice(next);
    });
  const createDraft = async () => {
    if (!profile) return;
    setBusy("draft");
    setDraftError(null);
    try {
      await ensureMethod(domain, chosen, "file_json");
      await api.onboard({ domain, system: sys, object: objectName, sample_id: profile.sample.id, ...choice });
      await queryClient.invalidateQueries();
      window.location.hash = href.edit(domain, objectName);
    } catch (e) {
      setDraftError(e);
      setBusy(null);
    }
  };

  const tooMany = profile ? [profile, ...profile.child_tables].reduce((n, t) => n + t.more_columns, 0) : 0;
  const allColumns = profile ? [profile, ...profile.child_tables].reduce((n, t) => n + t.columns.length, 0) : 0;
  const nameOk = SNAKE.test(objectName);
  const taken = dom.data.objects.some((o) => o.object === objectName);

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Onboard a source object · {domain}{initialSystem ? ` · ${initialSystem}` : ""}</>}
        title="Onboard JSON files"
        description="Give a sample file. PRISM finds the records in it, suggests a column for each value and a table for each list. You check the draft in the spec editor."
      />
      <Stepper at={profile ? 2 : 1} />
      <ChangeType domain={domain} label="JSON files" system={initialSystem} />
      <ErrorState error={error} />

      <Card>
        <CardHeader>
          <div>
            <CardTitle>2. Source and sample</CardTitle>
            <CardDescription>Pick the source system and give PRISM a sample file.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="grid gap-6 lg:grid-cols-[260px_minmax(0,1fr)]">
          <div className="flex flex-col gap-1.5">
            <span className="text-xs font-medium text-muted-foreground">Source system</span>
            <NativeSelect aria-label="Source system" value={sys} onChange={(e) => setSystem(e.target.value)} disabled={!!profile}>
              {systems.map((s) => (
                <option key={s.name} value={s.name}>{s.name} · {methodsLabel(s.methods)}</option>
              ))}
              <option value="__new">New source system…</option>
            </NativeSelect>
            {sys === "__new" ? (
              <>
                <Input className="font-mono text-xs" aria-label="New system name" placeholder="customer_hub" value={newSystem} onChange={(e) => setNewSystem(e.target.value)} />
                <span className={methodOnlyName(newSystem) ? "text-xs text-danger" : "text-xs text-muted-foreground"}>
                  {methodOnlyName(newSystem) ? METHOD_NAME_HINT : `Files land in landing/${domain}/${newSystem || "system"}/`}
                </span>
                <Button size="sm" variant="outline" disabled={!newOk || !!busy} onClick={createSystem}>
                  {busy === "system" ? "Adding…" : "Add source system"}
                </Button>
              </>
            ) : (
              <span className="text-xs text-muted-foreground">
                {method ? method.landing_location : `${sys} has no JSON files method yet. PRISM adds it when it makes the draft.`}
              </span>
            )}
          </div>
          <div
            onDragOver={(e) => e.preventDefault()}
            onDrop={(e) => {
              e.preventDefault();
              onFile(e.dataTransfer.files[0]);
            }}
            className="flex flex-col items-center justify-center gap-3 rounded-xl border-2 border-dashed px-6 py-8 text-center"
          >
            <span className="grid size-10 place-items-center rounded-full bg-muted text-muted-foreground">
              <Braces className="size-5" />
            </span>
            <div className="text-sm">
              {profile ? (
                <Mono>{profile.sample.name}</Mono>
              ) : (
                <>
                  <span className="font-medium">Drop a JSON file here</span>
                  <span className="text-muted-foreground"> or choose a file</span>
                </>
              )}
            </div>
            <div className="flex flex-wrap justify-center gap-2">
              <input
                ref={fileInput}
                type="file"
                accept=".json,.jsonl,.ndjson,.gz,.zip"
                aria-label="JSON sample file"
                className="hidden"
                onChange={(e) => onFile(e.target.files?.[0])}
              />
              <Button variant="outline" onClick={() => fileInput.current?.click()} disabled={busy !== null}>
                <Upload /> {profile ? "Choose another file" : "Choose file"}
              </Button>
              <Button variant="secondary" onClick={() => loadSample(() => api.createSynthetic("customer_export"))} disabled={busy !== null}>
                <Sparkles /> {busy === "upload" ? "Reading…" : "Use the synthetic customer sample"}
              </Button>
            </div>
            <p className="max-w-xl text-xs text-muted-foreground">
              The file can be of any size. For a file over {JSON_SAMPLE_BYTES / 1024 / 1024} MB, only its first part is read here. A .zip file
              can be up to 20 MB. Use synthetic data only.
            </p>
          </div>
        </CardContent>
      </Card>

      {profile && (
        <>
          <LoadedBeforeNote hits={loadedBefore} />
          <div className="grid grid-cols-2 gap-4 xl:grid-cols-4">
            <StatCard label="Records read" value={profile.rows.toLocaleString()} hint={LAYOUT[profile.layout] ?? profile.layout} icon={<ScanSearch />} />
            <StatCard label="Columns" value={allColumns.toLocaleString()} hint={`${profile.columns.length.toLocaleString()} in the record's own table`} icon={<Braces />} />
            <StatCard label="Lists that become tables" value={profile.child_tables.length} hint={firstFew(profile.child_tables.map((t) => t.name))} icon={<ListTree />} />
            <StatCard label="Key" value={profile.candidate_key.length} hint={profile.candidate_key.join(", ")} icon={<KeyRound />} />
          </div>

          <Card>
            <CardHeader>
              <div>
                <CardTitle>3. What PRISM found</CardTitle>
                <CardDescription>Correct these if they are wrong. PRISM then reads the sample again.</CardDescription>
              </div>
            </CardHeader>
            <CardContent className="grid gap-4 md:grid-cols-3">
              <label className="flex flex-col gap-1.5">
                <span className="text-xs font-medium text-muted-foreground">Where the records are</span>
                <NativeSelect
                  aria-label="Where the records are"
                  className="font-mono text-xs"
                  value={profile.records_path}
                  disabled={busy !== null || profile.places.length < 2}
                  onChange={(e) => read({ records_path: e.target.value })}
                >
                  {[...new Set([profile.records_path, ...profile.places])].sort().map((p) => (
                    <option key={p} value={p}>{p === "$" ? "The file itself" : p}</option>
                  ))}
                </NativeSelect>
              </label>
              {profile.keep && profile.kinds && (
                <label className="flex flex-col gap-1.5">
                  <span className="text-xs font-medium text-muted-foreground">Kind of record to load</span>
                  <NativeSelect
                    aria-label="Kind of record to load"
                    value={String(profile.keep.equals)}
                    disabled={busy !== null}
                    onChange={(e) => read({ ...choice, kind: e.target.value })}
                  >
                    {profile.kinds.kinds.map((k) => (
                      <option key={k.value} value={k.value}>{k.value} ({k.records.toLocaleString()} in the sample)</option>
                    ))}
                  </NativeSelect>
                  <span className="text-xs text-muted-foreground">Make another object for each other kind you need.</span>
                </label>
              )}
              {profile.values && (
                <div className="flex flex-col gap-1.5 text-sm">
                  <span className="text-xs font-medium text-muted-foreground">Several values for one attribute</span>
                  <span>
                    The value marked <Mono>{profile.values.winner_flag}</Mono> is taken as the winner.
                  </span>
                </div>
              )}
            </CardContent>
          </Card>

          {profile.lists.length > 0 && <ListChoices profile={profile} choice={choice} busy={busy !== null} onRead={read} />}

          {!profile.deleted_when && (
            <Callout tone="info" title="How does the file show a deleted record?">
              PRISM found no sign of one in this sample. If later files hold only changes, a missing record stays as it is. Set “A record is deleted
              when” in the editor, or deleted records will stay current.
            </Callout>
          )}
          {tooMany > 0 && (
            <Callout tone="warn" title={`${tooMany.toLocaleString()} more columns are not in the draft`}>
              A table can have up to {profile.max_columns.toLocaleString()} columns. So many often means that the field names are ids or dates. Check
              where the records are.
            </Callout>
          )}
          <ProfileTable title="Columns of the record" what="columns" note="Each value becomes a column. PRISM guessed the types from the sample." columns={profile.columns} keys={profile.candidate_key} />
          {profile.child_tables.map((t) => (
            <ProfileTable
              key={t.path}
              title={<>Table <Mono>{objectName || "object"}_{t.name}</Mono></>}
              what={`columns of ${t.name}`}
              note={childNote(t)}
              columns={t.columns}
              closed={profile.child_tables.length > MANY_TABLES}
              keys={t.columns.filter((c) => t.key.includes(c.name)).map((c) => c.header)}
            />
          ))}

          <Card className="mb-0 rounded-b-none">
            <CardHeader>
              <div>
                <CardTitle>4. Draft the spec</CardTitle>
                <CardDescription>Name the object. You can still change columns and tables in the editor before you publish.</CardDescription>
              </div>
            </CardHeader>
            <CardContent>
              <label className="flex max-w-md flex-col gap-1.5">
                <span className="text-xs font-medium text-muted-foreground">Object name</span>
                <Input className="font-mono text-xs" aria-label="Object name" aria-invalid={!nameOk || taken} value={objectName} onChange={(e) => setObjectName(e.target.value)} />
                {!nameOk && <span className="text-xs text-danger">Use lowercase letters, digits and underscores, such as customer_master.</span>}
                {taken && <span className="text-xs text-danger">This object already exists. Pick another name, or edit its spec.</span>}
              </label>
              {profile.child_tables.length === 0 && profile.rows < 5 && (
                <div className="mt-4">
                  <Callout tone="warn" title="The sample has very few records">
                    Give a sample with more records, so PRISM sees every column.
                  </Callout>
                </div>
              )}
            </CardContent>
          </Card>
          <ActionBar
            attached
            label="Draft the spec"
            working={busy === "draft" ? "Writing the draft" : null}
            workingNote="The editor opens when the draft is ready."
            error={draftError}
            status={!nameOk || taken ? "Give the object a free name first." : "The editor opens with the suggested columns and tables."}
          >
            <Button onClick={createDraft} disabled={busy !== null || !nameOk || taken}>
              <Wand2 /> {busy === "draft" ? "Drafting…" : "Draft and open the editor"}
            </Button>
          </ActionBar>
        </>
      )}
    </div>
  );
}

function ProfileTable({ title, what, note, columns, keys, closed = false }: { title: React.ReactNode; what: string; note: string; columns: ColumnProfile[]; keys: string[]; closed?: boolean }) {
  const { open, toggle } = useFold(what.replace("columns of ", ""), columns.length, closed);
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>{title}</CardTitle>
          <CardDescription>{note}</CardDescription>
        </div>
        {closed && <div className="ml-auto">{toggle}</div>}
      </CardHeader>
      {open && <LongList items={columns} text={(c) => `${c.name} ${c.header}`} what={what}>
        {(rows) => (
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Path in the record</TableHead>
                <TableHead>Column name</TableHead>
                <TableHead>Type</TableHead>
                <TableHead className="text-right">Blanks</TableHead>
                <TableHead>Examples</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {rows.map(({ item: c }) => (
                <TableRow key={c.header}>
                  <TableCell className="py-2 font-mono text-xs">{PLACES[c.header] ?? c.header}</TableCell>
                  <TableCell className="py-2 font-mono text-xs">
                    {c.name}{" "}
                    {keys.includes(c.header) && (
                      <Badge tone="good" className="ml-1">
                        <KeyRound /> Key
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="py-2">
                    <Badge tone="outline" className="font-mono">{c.type}</Badge>
                  </TableCell>
                  <TableCell className="py-2 text-right tabular-nums">
                    {c.nulls === 0 ? <span className="text-muted-foreground">0</span> : `${c.nulls} (${Math.round(c.null_rate * 100)}%)`}
                  </TableCell>
                  <TableCell className="max-w-72 truncate py-2 font-mono text-xs text-muted-foreground">{c.examples.join(" · ")}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </LongList>}
    </Card>
  );
}
