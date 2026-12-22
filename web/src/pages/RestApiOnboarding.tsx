import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Check, CheckCircle2, CircleHelp, ClipboardList, Copy, FileJson, KeyRound, Play, Sparkles, Terminal, TriangleAlert, Upload, Wand2, XCircle } from "lucide-react";
import { api, type JsonChoices, type RestAnswer, type RestCurlAnswer, type RestSetting, type RestSource } from "@/api";
import { ActionBar } from "@/components/ActionBar";
import { MANY_TABLES } from "@/components/Fold";
import { ConnectorIcon, methodsLabel } from "@/components/health";
import { childNote, ListChoices, ProfileTable } from "@/components/JsonLists";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { RestSourceFields } from "@/components/RestSourceFields";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, NativeSelect, Textarea } from "@/components/ui/input";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { METHOD_NAME_HINT, methodOnlyName } from "@/workspace";
import { queryClient, useDomain } from "@/queries";
import { href } from "@/router";
import { AiDraftChoice, ChangeType, SNAKE, Stepper, ensureMethod, methodOf } from "./OnboardWizard";
import { RestConnectionCard, restKey } from "./RestApiSource";

/** New object from a REST API (D177): the connection, then a curl command or a sample answer fills in the settings,
 * Try it proves them with a few small calls, and the draft opens in the spec editor. */
export function RestApiOnboarding({ domain, system: initial = null }: { domain: string; system?: string | null }) {
  const dom = useDomain(domain);
  const [picked, setPicked] = useState<string | null>(initial);
  const [newSystem, setNewSystem] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);

  if (dom.error) return <ErrorState error={dom.error} />;
  if (!dom.data) return <PageSkeleton />;
  const systems = [...dom.data.source_systems].sort(
    (a, b) => Number(!methodOf(a, "rest_api")) - Number(!methodOf(b, "rest_api")) || a.name.localeCompare(b.name),
  );
  const sys = picked ?? systems.find((s) => methodOf(s, "rest_api"))?.name ?? "__new";
  const chosen = systems.find((s) => s.name === sys);
  const ready = !!methodOf(chosen, "rest_api");
  const nameOk = SNAKE.test(newSystem) && !methodOnlyName(newSystem);
  const add = async () => {
    setBusy(true);
    setError(null);
    try {
      if (chosen) await ensureMethod(domain, chosen, "rest_api");
      else setPicked((await api.addSourceSystem(domain, { name: newSystem, connector: "rest_api" })).name);
      await queryClient.invalidateQueries();
      setNewSystem("");
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow={<>Onboard a source object · {domain}{initial ? ` · ${initial}` : ""}</>}
        title="Onboard from a REST API"
        description="Give PRISM a curl command or a sample answer. PRISM works out the settings and tests them with a few small calls. Then it writes a draft spec for you to check."
      />
      <Stepper at={1} />
      <ChangeType domain={domain} label="REST API" system={initial} />
      <Card>
        <CardHeader>
          <div>
            <CardTitle>2. Source system</CardTitle>
            <CardDescription>The business system that owns the API. One system has one API address and sign-in.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="flex flex-wrap items-start gap-3">
            <NativeSelect aria-label="Source system" className="w-72" value={sys} onChange={(e) => setPicked(e.target.value)}>
              {systems.map((s) => (
                <option key={s.name} value={s.name}>{s.name} · {methodsLabel(s.methods)}</option>
              ))}
              <option value="__new">New source system…</option>
            </NativeSelect>
            {!chosen && (
              <div className="flex flex-col gap-1.5">
                <Input className="w-64 font-mono text-xs" aria-label="New system name" placeholder="bookings" value={newSystem} onChange={(e) => setNewSystem(e.target.value)} onKeyDown={(e) => e.key === "Enter" && nameOk && !busy && add()} />
                {methodOnlyName(newSystem) && <span className="max-w-64 text-xs text-danger">{METHOD_NAME_HINT}</span>}
              </div>
            )}
            {!ready && (
              <Button variant="outline" onClick={add} disabled={busy || (!chosen && !nameOk)}>
                <ConnectorIcon connector="rest_api" /> {busy ? "Adding…" : chosen ? `Add REST API to ${sys}` : "Add source system"}
              </Button>
            )}
          </div>
          {error != null && <ErrorState error={error} />}
        </CardContent>
      </Card>
      {ready && <RestObject key={sys} domain={domain} system={sys} taken={dom.data.objects.map((o) => o.object)} />}
    </div>
  );
}

/** Lists that are not a column of the record: they have their own table, or are left out. */
const notColumns = (answer: RestAnswer | null) => new Set((answer?.lists ?? []).filter((l) => l.choice !== "text").map((l) => l.path));

const STATUS: Record<RestSetting["status"], { label: string; tone: "good" | "info" | "warn" | "bad"; icon: typeof Check }> = {
  checked: { label: "Checked", tone: "good", icon: CheckCircle2 },
  sample: { label: "From the sample", tone: "info", icon: FileJson },
  unknown: { label: "Not known yet", tone: "warn", icon: CircleHelp },
  failed: { label: "Did not work", tone: "bad", icon: XCircle },
};

type Way = "curl" | "sample" | "form";
const WAYS: { id: Way; label: string; icon: typeof Check }[] = [
  { id: "curl", label: "Paste a curl command", icon: Terminal },
  { id: "sample", label: "Paste a sample answer", icon: FileJson },
  { id: "form", label: "Fill in the form", icon: ClipboardList },
];

function RestObject({ domain, system, taken }: { domain: string; system: string; taken: string[] }) {
  const conn = useQuery({ queryKey: [...restKey(domain, system), "connection"], queryFn: () => api.restConnection(domain, system) });
  const ai = useQuery({ queryKey: ["ai-status"], queryFn: api.aiStatus });
  const [way, setWay] = useState<Way>("curl");
  const [curl, setCurl] = useState("");
  const [sample, setSample] = useState("");
  const [read, setRead] = useState<RestCurlAnswer | null>(null);
  const [source, setSource] = useState<RestSource>({});
  const [answer, setAnswer] = useState<RestAnswer | null>(null);
  const [edited, setEdited] = useState(false); // a setting was edited after the last answer
  const [checkedWith, setCheckedWith] = useState<string | null>(null); // the connection of the last answer
  const [key, setKey] = useState<string[] | null>(null);
  const [name, setName] = useState("");
  const [lists, setLists] = useState<JsonChoices["lists"]>(); // the person's choices; the rest is as PRISM suggests
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<{ at: string; error: unknown } | null>(null);
  const file = useRef<HTMLInputElement>(null);

  const connection = JSON.stringify(conn.data?.details ?? null);
  const changed = edited || (!!answer && checkedWith !== connection);
  const run = async (what: string, work: () => Promise<void>) => {
    setBusy(what);
    setError(null);
    try {
      await work();
    } catch (e) {
      setError({ at: what, error: e });
    } finally {
      setBusy(null);
    }
  };
  /** Keep what the server found: the filled-in form, the fields and, the first time, a name for the object. */
  const adopt = async (a: RestAnswer) => {
    if (lists && a.sample_id) a = { ...a, ...(await api.restLists(domain, system, { sample_id: a.sample_id, lists, key: key ?? [], time_zone: a.source.time_zone })) };
    setSource(a.source);
    setEdited(false);
    setCheckedWith(connection);
    // A call that failed has no records: the fields read before stay on the page.
    setAnswer((old) => (a.profile ? a : old ? { ...old, ok: a.ok, message: a.message, settings: a.settings, calls: a.calls } : a));
    if (a.object && !name) setName(a.object);
  };
  const readCurl = () =>
    run("curl", async () => {
      const r = await api.readRestCurl(domain, system, curl);
      setRead(r);
      setCurl(r.clean); // the key is saved on the connection, so it does not stay on the screen
      setSource(r.source);
      setAnswer(null);
      setKey(null);
      setLists(undefined);
      queryClient.setQueryData([...restKey(domain, system), "connection"], r.connection);
    });
  const readSample = () => run("sample", async () => await adopt(await api.readRestSample(domain, system, [sample], source)));
  const tryIt = () => run("try", async () => await adopt(await api.tryRest(domain, system, source, key, answer?.sample_id ?? null)));
  const chooseLists = (next: JsonChoices["lists"]) =>
    run("lists", async () => {
      const found = await api.restLists(domain, system, { sample_id: answer?.sample_id ?? "", lists: next ?? {}, key: keyColumns, time_zone: source.time_zone });
      setLists(next);
      setAnswer((old) => old && { ...old, ...found });
    });
  const edit = (patch: RestSource) => {
    setSource((s) => ({ ...s, ...patch }));
    setEdited(true);
  };

  const columns = Object.entries(answer?.columns ?? {}).filter(([path]) => !notColumns(answer).has(path)).map(([path, column]) => ({ name: column, source: path }));
  const hidden = [...notColumns(answer)].map((p) => answer?.columns[p]); // a list with a table cannot be in the key
  const keyColumns = (key ?? (answer?.profile?.candidate_key ?? []).map((p) => answer?.columns[p] ?? p)).filter((k) => !hidden.includes(k));
  const nameTaken = taken.includes(name);
  const nameOk = SNAKE.test(name) && !nameTaken;
  const hasPath = !!source.request?.path?.trim();
  const canDraft = !!answer?.sample_id && nameOk && hasPath && keyColumns.length > 0;
  const draft = (useAi: boolean) =>
    run(useAi ? "ai" : "rules", async () => {
      await api.draftRest(domain, system, { object: name, source, sample_id: answer?.sample_id ?? "", key: keyColumns, use_ai: useAi, lists });
      await queryClient.invalidateQueries();
      window.location.hash = href.edit(domain, name);
    });
  const upload = async (f: File | undefined) => {
    if (f) setSample(await f.text());
    if (file.current) file.current.value = "";
  };
  const showForm = way === "form" || !!read || !!answer;

  return (
    <>
      <RestConnectionCard domain={domain} system={system} title="3. Connection" />

      <Card>
        <CardHeader>
          <div>
            <CardTitle>4. Show PRISM the call</CardTitle>
            <CardDescription>Pick what you have. PRISM fills in the settings below, and you can change any of them.</CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-3">
          <div className="inline-flex flex-wrap rounded-lg border bg-muted/40 p-0.5" role="group" aria-label="How to describe the call">
            {WAYS.map((w) => (
              <button
                key={w.id}
                type="button"
                aria-pressed={way === w.id}
                onClick={() => setWay(w.id)}
                className={`inline-flex cursor-pointer items-center gap-1.5 rounded-md px-3 py-1.5 text-sm font-medium [&_svg]:size-4 ${way === w.id ? "bg-card text-foreground shadow-xs" : "text-muted-foreground hover:text-foreground"}`}
              >
                <w.icon /> {w.label}
              </button>
            ))}
          </div>
          {way === "curl" && (
            <div className="space-y-2">
              <Textarea rows={4} aria-label="curl command" className="font-mono text-xs" placeholder={"curl 'https://api.example.com/v1/booking-times?page=1' -H 'X-Api-Key: …'"} value={curl} onChange={(e) => setCurl(e.target.value)} />
              <p className="text-xs text-muted-foreground">
                PRISM reads this as text and never runs it. A key in it is saved on the connection and hidden here. Take the command from the API's
                own page or from its team. Do not copy one with your browser's cookie.
              </p>
              <div className="flex flex-wrap gap-2">
                <Button onClick={readCurl} disabled={!curl.trim() || busy !== null}>
                  <Terminal /> {busy === "curl" ? "Reading…" : "Read the command"}
                </Button>
                {conn.data && (conn.data.is_demo || !conn.data.configured) && (
                  <Button variant="outline" onClick={() => setCurl(conn.data.demo_curl)}>
                    <Sparkles /> Use a demo command
                  </Button>
                )}
              </div>
              {read && read.notes.length > 0 && (
                <Callout tone="info" icon={<CircleHelp />} title="PRISM read the command">
                  <ul className="list-disc pl-4">{read.notes.map((n) => <li key={n}>{n}</li>)}</ul>
                </Callout>
              )}
            </div>
          )}
          {way === "sample" && (
            <div className="space-y-2">
              <Textarea rows={8} aria-label="Sample answer" className="font-mono text-xs" placeholder={'{"data": [{"id": "BT-1", "updated_at": "2026-05-01T10:00:00Z"}], "next": null}'} value={sample} onChange={(e) => setSample(e.target.value)} />
              <p className="text-xs text-muted-foreground">Paste one whole JSON answer, up to 20 MB. Use made-up or masked values. Never paste real personal or payment data.</p>
              <div className="flex flex-wrap gap-2">
                <Button onClick={readSample} disabled={!sample.trim() || busy !== null}>
                  <FileJson /> {busy === "sample" ? "Reading…" : "Read the sample"}
                </Button>
                <input ref={file} type="file" accept=".json,application/json" className="hidden" aria-label="Sample file" onChange={(e) => upload(e.target.files?.[0])} />
                <Button variant="outline" onClick={() => file.current?.click()}><Upload /> Choose a file</Button>
              </div>
            </div>
          )}
          {error && ["curl", "sample"].includes(error.at) && <ErrorState error={error.error} />}
        </CardContent>
      </Card>

      {showForm && (
        <Card>
          <CardHeader>
            <div>
              <CardTitle>5. Settings</CardTitle>
              <CardDescription>Try it makes up to about six small calls and shows what works. It loads nothing.</CardDescription>
            </div>
            <Button onClick={tryIt} disabled={!hasPath || busy !== null || !conn.data?.configured}>
              <Play /> {busy === "try" ? "Trying…" : answer ? "Try it again" : "Try it"}
            </Button>
          </CardHeader>
          <CardContent className="space-y-4">
            {!conn.data?.configured && <p className="text-xs text-muted-foreground">Save the connection first, then use Try it.</p>}
            {error?.at === "try" && <ErrorState error={error.error} />}
            {answer && <Checks answer={answer} changed={changed} />}
            {/* An edit made while PRISM reads would be lost when the answer fills in the form. */}
            <fieldset disabled={busy !== null} className="min-w-0">
              <RestSourceFields source={source} columns={columns} onChange={edit} />
            </fieldset>
          </CardContent>
        </Card>
      )}

      {answer?.profile && (
        <>
          <Fields answer={answer} keyColumns={keyColumns} onKey={(k) => { setKey(k); setEdited(true); }} />
          {(answer.lists ?? []).length > 0 && <ListChoices lists={answer.lists} choices={lists} busy={busy !== null} onChange={chooseLists} />}
          {error?.at === "lists" && <ErrorState error={error.error} />}
          {(answer.child_tables ?? []).map((t) => (
            <ProfileTable
              key={t.path}
              title={<>Table <Mono>{name || "object"}_{t.name}</Mono></>}
              what={`columns of ${t.name}`}
              note={childNote(t)}
              columns={t.columns}
              closed={answer.child_tables.length > MANY_TABLES}
              keys={t.columns.filter((c) => t.key.includes(c.name)).map((c) => c.header)}
            />
          ))}
          <Card className="mb-0 rounded-b-none">
            <CardHeader>
              <div>
                <CardTitle>7. Draft the spec</CardTitle>
                <CardDescription>Name the object. You check the draft in the editor before anything is published.</CardDescription>
              </div>
            </CardHeader>
            <CardContent className="space-y-4">
              <label className="flex max-w-md flex-col gap-1.5">
                <span className="text-xs font-medium text-muted-foreground">Object name</span>
                <Input className="font-mono text-xs" aria-invalid={!nameOk} value={name} onChange={(e) => setName(e.target.value)} />
                {!SNAKE.test(name) && <span className="text-xs text-danger">Use small letters, numbers and underscores.</span>}
                {nameTaken && <span className="text-xs text-danger">This object already exists. Pick another name.</span>}
              </label>
              <AiDraftChoice status={ai.data} />
            </CardContent>
          </Card>
          <ActionBar
            attached
            label="Draft the spec"
            working={busy === "ai" ? "Drafting with AI" : busy === "rules" ? "Writing the draft" : null}
            workingNote="The editor opens when the draft is ready."
            error={error && ["ai", "rules"].includes(error.at) ? error.error : null}
            status={
              !hasPath ? "Fill in the path first." : !keyColumns.length ? "Pick a key first." : !nameOk ? "Give the object a free name first." : changed ? "You changed a setting. Try it again, or tick it yourself before you approve." : "Pick how to write the draft."
            }
          >
            <Button variant="outline" onClick={() => draft(false)} disabled={busy !== null || !canDraft}><Wand2 /> Rule-based draft</Button>
            <Button onClick={() => draft(true)} disabled={busy !== null || !canDraft}><Sparkles /> Draft with AI and open the editor</Button>
          </ActionBar>
        </>
      )}
    </>
  );
}

/** Each setting with what PRISM knows about it, and the questions to send to the API's team. */
export function Checks({ answer, changed }: { answer: RestAnswer; changed: boolean }) {
  const [copied, setCopied] = useState(false);
  const copy = async () => {
    try {
      await navigator.clipboard.writeText(answer.questions.map((q, i) => `${i + 1}. ${q}`).join("\n"));
      setCopied(true);
    } catch {
      setCopied(false); // the browser blocked it: the questions are on the page to select
    }
  };
  return (
    <div className="space-y-3">
      {changed && <Callout tone="warn" icon={<TriangleAlert />} title="A setting or the connection changed after this check. Try it again to be sure." />}
      {answer.message && <Callout tone="bad" icon={<XCircle />} title={answer.message} />}
      <ul className="divide-y rounded-lg border" aria-label="What PRISM knows">
        {answer.settings.map((s) => {
          const look = STATUS[s.status];
          return (
            <li key={s.id} className="flex flex-wrap items-start gap-x-3 gap-y-1 px-3 py-2 text-sm">
              <span className="w-32 shrink-0 font-medium">{s.label}</span>
              <Badge tone={look.tone} className="shrink-0"><look.icon /> {look.label}</Badge>
              <span className="min-w-0 flex-1 basis-64 text-muted-foreground [overflow-wrap:anywhere]">{s.note}</span>
            </li>
          );
        })}
      </ul>
      {answer.questions.length > 0 && (
        <Callout
          tone="info"
          icon={<CircleHelp />}
          title="Ask the API's team"
          action={<Button variant="outline" size="sm" onClick={copy}>{copied ? <Check /> : <Copy />} {copied ? "Copied" : "Copy questions"}</Button>}
        >
          <ol className="list-decimal pl-4">{answer.questions.map((q) => <li key={q}>{q}</li>)}</ol>
        </Callout>
      )}
    </div>
  );
}

function Fields({ answer, keyColumns, onKey }: { answer: RestAnswer; keyColumns: string[]; onKey: (key: string[]) => void }) {
  const profile = answer.profile;
  if (!profile) return null;
  const gone = notColumns(answer);
  const fields = profile.columns.filter((c) => !gone.has(c.header));
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle>6. Fields</CardTitle>
          <CardDescription>
            {fields.length} fields in {answer.records.toLocaleString()} records.{gone.size > 0 && " Lists with their own table are shown below."}
          </CardDescription>
        </div>
      </CardHeader>
      <Table>
        <TableHeader>
          <TableRow className="hover:bg-transparent">
            <TableHead className="w-12"><KeyRound className="size-3.5" aria-label="Key" /></TableHead>
            <TableHead>Field</TableHead>
            <TableHead>Column name</TableHead>
            <TableHead>Type</TableHead>
            <TableHead className="text-right">Blanks</TableHead>
            <TableHead>Examples</TableHead>
          </TableRow>
        </TableHeader>
        <TableBody>
          {fields.map((c) => {
            const column = answer.columns[c.header] ?? c.name;
            const on = keyColumns.includes(column);
            return (
              <TableRow key={c.header}>
                <TableCell>
                  <Checkbox aria-label={`${column} is in the key`} checked={on} onChange={() => onKey(on ? keyColumns.filter((k) => k !== column) : [...keyColumns, column])} />
                </TableCell>
                <TableCell><Mono className="text-xs">{c.header}</Mono></TableCell>
                <TableCell className="font-mono text-xs">{column}</TableCell>
                <TableCell><Badge tone="outline" className="font-mono">{c.type}</Badge></TableCell>
                <TableCell className="text-right tabular-nums">{c.nulls}</TableCell>
                <TableCell className="max-w-72 truncate font-mono text-xs text-muted-foreground">{c.examples.join(" · ")}</TableCell>
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </Card>
  );
}
