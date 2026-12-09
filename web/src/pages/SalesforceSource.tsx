import { useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Cloud, Download, KeyRound, Plug, Plus, RefreshCw, Search, Send, TriangleAlert, XCircle } from "lucide-react";
import { api, type SalesforceConnection, type SalesforceDetails, type SalesforceFlow, type SalesforceImportResult, type SalesforceObject } from "@/api";
import { Callout, EmptyState, ErrorState, Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { href } from "@/router";

const errText = (e: unknown) => (e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));

export type SfForm = Required<Pick<SalesforceDetails, "flow">> & SalesforceDetails;

const SECRET_FIELDS = new Set(["client_secret", "password", "security_token", "refresh_token", "private_key"]);
const LABELS: Record<string, string> = {
  instance_url: "instance URL",
  client_id: "consumer key",
  client_secret: "consumer secret",
  username: "username",
  password: "password",
  private_key: "private key",
  refresh_token: "refresh token",
};

export function emptySfForm(c: SalesforceConnection | null): SfForm {
  const d = c?.details;
  return { flow: d?.flow ?? "client_credentials", instance_url: d && !c?.is_demo ? d.instance_url : "", api_version: d?.api_version ?? "" };
}

/** Is this field already saved, so a blank keeps it? Only while the instance URL is unchanged. */
function saved(c: SalesforceConnection | null, form: SfForm, field: string): boolean {
  const d = c?.details;
  if (!d || c?.is_demo || (form.instance_url && form.instance_url.replace(/\/+$/, "") !== d.instance_url)) return false;
  if (field === "instance_url") return !!d.instance_url;
  if (field === "client_id") return !!d.client_id;
  if (field === "username") return !!d.username;
  if (field === "private_key") return !!(d.set.private_key || d.private_key_file);
  return !!d.set[field];
}

/** The fields the chosen flow still needs, in words. */
export function sfMissing(form: SfForm, flows: SalesforceFlow[], c: SalesforceConnection | null): string[] {
  const flow = flows.find((f) => f.id === form.flow);
  if (!flow) return ["sign-in flow"];
  return flow.needs
    .filter((n) => {
      const value = n === "private_key" ? form.private_key || form.private_key_file : form[n as keyof SfForm];
      return !(value && String(value).trim()) && !saved(c, form, n);
    })
    .map((n) => LABELS[n] ?? n.replace(/_/g, " "));
}

/** Only the fields typed in, so blanks keep the saved values on the server. */
export function sfPayload(form: SfForm): SalesforceDetails {
  return Object.fromEntries(Object.entries(form).filter(([, v]) => typeof v === "string" && v.trim() !== "")) as SalesforceDetails;
}

function SfFields({ form, onChange, c, flows }: { form: SfForm; onChange: (f: SfForm) => void; c: SalesforceConnection | null; flows: SalesforceFlow[] }) {
  const flow = flows.find((f) => f.id === form.flow);
  const set = (patch: Partial<SfForm>) => onChange({ ...form, ...patch });
  const needs = new Set(flow?.needs ?? []);
  const field = (name: keyof SfForm, label: string, opts: { placeholder?: string; hint?: string; optional?: boolean } = {}) => {
    const secret = SECRET_FIELDS.has(name);
    const keep = saved(c, form, name);
    return (
      <div className="space-y-1">
        <Label htmlFor={`sf-${name}`}>
          {label}
          {opts.optional && <span className="font-normal text-muted-foreground"> (optional)</span>}
        </Label>
        <Input
          id={`sf-${name}`}
          type={secret ? "password" : "text"}
          autoComplete={secret ? "new-password" : "off"}
          className={name === "instance_url" || name === "client_id" ? "font-mono text-xs" : undefined}
          value={form[name] ?? ""}
          onChange={(e) => set({ [name]: e.target.value } as Partial<SfForm>)}
          placeholder={keep ? (secret ? "Saved: leave blank to keep" : `Saved${name === "client_id" ? ` ${c?.details?.client_id ?? ""}` : ""}: leave blank to keep`) : opts.placeholder}
        />
        {opts.hint && <p className="text-xs text-muted-foreground">{opts.hint}</p>}
      </div>
    );
  };
  return (
    <div className="space-y-3">
      <div className="space-y-1">
        <Label htmlFor="sf-flow">Sign-in flow</Label>
        <NativeSelect id="sf-flow" value={form.flow} onChange={(e) => set({ flow: e.target.value as SfForm["flow"] })}>
          {flows.map((f) => (
            <option key={f.id} value={f.id}>
              {f.label}
              {f.recommended ? " (recommended)" : ""}
            </option>
          ))}
        </NativeSelect>
        {flow && <p className={`text-xs ${flow.retires ? "text-warning" : "text-muted-foreground"}`}>{flow.hint}</p>}
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        {field("instance_url", "Instance URL", {
          placeholder: "https://example.my.salesforce.com",
          hint: "The org's My Domain URL (a sandbox has .sandbox. in it). Token requests go to <URL>/services/oauth2/token.",
        })}
        {field("client_id", "Consumer key", { placeholder: "From the external client app", hint: "The app's OAuth client id." })}
        {(needs.has("client_secret") || form.flow === "refresh_token") &&
          field("client_secret", "Consumer secret", { optional: form.flow === "refresh_token" })}
        {needs.has("username") && field("username", "Username", { placeholder: "integration user", hint: "The integration user the app signs in as." })}
        {needs.has("password") && field("password", "Password")}
        {form.flow === "password" && field("security_token", "Security token", { optional: true, hint: "Appended to the password when the org asks for it." })}
        {needs.has("refresh_token") && field("refresh_token", "Refresh token", { hint: "Issued once through the web server flow." })}
      </div>
      {needs.has("private_key") && (
        <div className="grid gap-3 md:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor="sf-private_key">Private key (PEM)</Label>
            <Textarea
              id="sf-private_key"
              rows={3}
              className="font-mono text-xs"
              value={form.private_key ?? ""}
              onChange={(e) => set({ private_key: e.target.value })}
              placeholder={saved(c, form, "private_key") ? "Saved: leave blank to keep" : "-----BEGIN PRIVATE KEY-----"}
            />
            <p className="text-xs text-muted-foreground">Matches the certificate uploaded to the app. Or give a file path instead.</p>
          </div>
          <div className="space-y-3">
            {field("private_key_file", "Private key file", { optional: true, placeholder: "path to server.key on this machine" })}
            {field("audience", "Audience", { optional: true, placeholder: "https://login.salesforce.com", hint: "Defaults to test.salesforce.com for a sandbox URL." })}
          </div>
        </div>
      )}
      <div className="grid gap-3 md:grid-cols-2">
        {field("api_version", "API version", { optional: true, placeholder: c?.api_version ?? "", hint: "Blank uses the version set in config." })}
      </div>
    </div>
  );
}

export function SalesforceConnectionCard({ domain, system }: { domain: string; system: string }) {
  const qc = useQueryClient();
  const key = ["domain", domain, "system", system, "salesforce", "connection"];
  const conn = useQuery({ queryKey: key, queryFn: () => api.salesforceConnection(domain, system) });
  const [form, setForm] = useState<SfForm | null>(null);
  const test = useMutation({ mutationFn: (d: SalesforceDetails | null) => api.testSalesforceConnection(domain, system, d) });
  const done = () => {
    setForm(null);
    test.mutate(null);
    qc.invalidateQueries({ queryKey: ["domain", domain] });
  };
  const save = useMutation({ mutationFn: (f: SfForm) => api.saveSalesforceConnection(domain, system, sfPayload(f)), onSuccess: done });
  const demo = useMutation({ mutationFn: () => api.useSalesforceDemo(domain, system), onSuccess: done });

  if (conn.error) return <ErrorState error={conn.error} />;
  if (!conn.data) return <Skeleton className="h-40" />;
  const c = conn.data;
  const editing = form ?? (!c.configured ? emptySfForm(null) : null);
  const todo = editing ? sfMissing(editing, c.flows, c) : [];

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div>
          <CardTitle className="flex items-center gap-2">
            <Plug className="size-4 text-primary" /> Salesforce connection
            {c.configured ? <Badge tone="good">Configured</Badge> : <Badge tone="warn">Not set</Badge>}
            {c.is_demo && <Badge tone="info">Demo org</Badge>}
          </CardTitle>
          <CardDescription>
            Saved to <Mono className="text-xs">.env</Mono> as <Mono className="text-xs">{c.connection_ref}</Mono>; in AWS the Secrets Manager secret of the same name
            holds the same JSON. Specs and job configs only name it, and secrets are never shown again.
          </CardDescription>
        </div>
        <div className="flex shrink-0 flex-wrap justify-end gap-2">
          {c.configured && (
            <Button variant="outline" size="sm" onClick={() => test.mutate(null)} disabled={test.isPending}>
              <RefreshCw className={test.isPending ? "animate-spin" : ""} /> Test connection
            </Button>
          )}
          {c.configured && !form && (
            <Button variant="outline" size="sm" onClick={() => setForm(emptySfForm(c))}>
              <KeyRound /> Change
            </Button>
          )}
        </div>
      </CardHeader>
      <div className="space-y-3 px-5 pb-5">
        {c.error && <Callout tone="bad" icon={<XCircle />} title={c.error} />}
        {c.configured && c.details && (
          <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-sm">
            <span>
              <span className="text-muted-foreground">Org </span>
              <Mono>{c.details.instance_url}</Mono>
            </span>
            <span>
              <span className="text-muted-foreground">Sign-in </span>
              <Mono>
                {c.flow_label}
                {c.details.username ? ` as ${c.details.username}` : ""}
              </Mono>
            </span>
            <span>
              <span className="text-muted-foreground">API </span>
              <Mono>v{c.details.api_version || c.api_version}</Mono>
            </span>
            <span>
              <span className="text-muted-foreground">From </span>
              <Mono>{c.source === "env" ? `environment variable ${c.connection_ref}` : ".env file"}</Mono>
            </span>
          </div>
        )}
        {c.warning && <Callout tone="warn" icon={<TriangleAlert />} title={c.warning} />}
        {editing && (
          <div className="space-y-3 rounded-lg border p-3">
            <SfFields form={editing} onChange={(f) => { setForm(f); test.reset(); }} c={c} flows={c.flows} />
            <div className="flex flex-wrap items-center gap-2 border-t pt-3">
              <Button variant="outline" onClick={() => test.mutate(sfPayload(editing))} disabled={todo.length > 0 || test.isPending}>
                Test
              </Button>
              <Button onClick={() => save.mutate(editing)} disabled={todo.length > 0 || save.isPending}>
                Save connection
              </Button>
              <Button variant="outline" onClick={() => demo.mutate()} disabled={demo.isPending}>
                <Cloud /> Use the demo org
              </Button>
              {form && c.configured && (
                <Button variant="ghost" onClick={() => setForm(null)}>
                  Cancel
                </Button>
              )}
              {todo.length > 0 && <span className="text-xs text-muted-foreground">Still needed: {todo.join(", ")}</span>}
            </div>
          </div>
        )}
        {(save.error || demo.error) && <ErrorState error={new Error(errText(save.error ?? demo.error))} />}
        {test.data && (
          <Callout tone={test.data.ok ? "good" : "bad"} icon={test.data.ok ? <CheckCircle2 /> : <XCircle />} title={test.data.message}>
            {test.data.ok && test.data.instance_url && <>Instance: {test.data.instance_url}</>}
          </Callout>
        )}
      </div>
    </Card>
  );
}

const KINDS: { value: string; label: string; match: (o: SalesforceObject) => boolean }[] = [
  { value: "main", label: "Standard and custom", match: (o) => o.category === "standard" || o.category === "custom" },
  { value: "custom", label: "Custom only", match: (o) => o.category === "custom" },
  { value: "all", label: "All, with history and share", match: () => true },
];

export function filterSfObjects(objects: SalesforceObject[], q: string, kind: string, api: string): SalesforceObject[] {
  const needle = q.trim().toLowerCase();
  const match = KINDS.find((k) => k.value === kind)?.match ?? (() => true);
  return objects.filter(
    (o) => match(o) && (api !== "pubsub_api" || o.cdc) && (!needle || `${o.name} ${o.label}`.toLowerCase().includes(needle)),
  );
}

function ObjectStatus({ domain, o }: { domain: string; o: SalesforceObject }) {
  if (o.object)
    return (
      <a href={href.object(domain, o.object)}>
        <Badge tone="good">In PRISM · {o.object}</Badge>
      </a>
    );
  if (o.draft_id && o.draft_object)
    return (
      <a href={href.edit(domain, o.draft_object)}>
        <Badge tone="info">Draft · {o.draft_object}</Badge>
      </a>
    );
  return <Badge tone="outline">New</Badge>;
}

function ImportResults({ domain, results }: { domain: string; results: SalesforceImportResult[] }) {
  const failed = results.filter((r) => r.status === "error");
  return (
    <Callout
      tone={failed.length ? "warn" : "good"}
      icon={<Download />}
      title={`Imported ${results.filter((r) => r.status === "drafted" || r.status === "published").length} of ${results.length} objects`}
    >
      <ul className="mt-1 space-y-1">
        {results.map((r) => (
          <li key={r.name} className="flex flex-wrap items-center gap-2">
            <Mono className="text-xs">{r.name}</Mono>
            <span className="text-muted-foreground">→</span>
            {r.object && (
              <a href={r.status === "drafted" ? href.edit(domain, r.object) : href.object(domain, r.object)} className="font-mono text-xs">
                {r.object}
              </a>
            )}
            <span className="text-xs text-muted-foreground">{r.message}</span>
          </li>
        ))}
      </ul>
    </Callout>
  );
}

export function SalesforceObjectsCard({ domain, system }: { domain: string; system: string }) {
  const qc = useQueryClient();
  const conn = useQuery({ queryKey: ["domain", domain, "system", system, "salesforce", "connection"], queryFn: () => api.salesforceConnection(domain, system) });
  const configured = !!conn.data?.configured;
  const objects = useQuery({
    queryKey: ["domain", domain, "system", system, "salesforce", "objects"],
    queryFn: () => api.salesforceObjects(domain, system),
    enabled: configured,
    retry: false,
  });
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("main");
  const [apiChoice, setApiChoice] = useState("bulk_api");
  const run = useMutation({
    mutationFn: (opts: { publish?: boolean }) =>
      api.importSalesforceObjects(domain, system, [...selected].map((name) => ({ name, api: apiChoice })), opts),
    onSuccess: () => {
      setSelected(new Set());
      qc.invalidateQueries({ queryKey: ["domain", domain] });
    },
  });

  const all = objects.data?.objects ?? [];
  const visible = useMemo(() => filterSfObjects(all, q, kind, apiChoice), [all, q, kind, apiChoice]);
  const visibleNew = visible.filter((o) => !o.object && !o.draft_id);
  const allPicked = visibleNew.length > 0 && visibleNew.every((o) => selected.has(o.name));
  const toggle = (name: string) =>
    setSelected((s) => {
      const next = new Set(s);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  const toggleAll = () =>
    setSelected((s) => {
      const next = new Set(s);
      visibleNew.forEach((o) => (allPicked ? next.delete(o.name) : next.add(o.name)));
      return next;
    });
  const pickApi = (value: string) => {
    setApiChoice(value);
    if (value === "pubsub_api") setSelected((s) => new Set([...s].filter((n) => all.find((o) => o.name === n)?.cdc)));
  };

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div>
          <CardTitle className="flex items-center gap-2">
            <Cloud className="size-4 text-primary" /> Objects in the org
            {all.length > 0 && <Badge tone="muted">{all.length}</Badge>}
          </CardTitle>
          <CardDescription>
            Pick objects to import. Each one gets a drafted spec from its describe: typed columns, key Id, the SystemModstamp watermark and the delete modes the
            object supports, ready to review in the spec editor.
          </CardDescription>
        </div>
        {configured && (
          <Button variant="outline" size="sm" onClick={() => objects.refetch()} disabled={objects.isFetching}>
            <RefreshCw className={objects.isFetching ? "animate-spin" : ""} /> Refresh
          </Button>
        )}
      </CardHeader>
      {!configured ? (
        <div className="px-5 pb-5">
          <EmptyState title="No connection yet" icon={<Plug />}>
            Set the connection above, or use the demo org, to list the org's objects.
          </EmptyState>
        </div>
      ) : objects.error ? (
        <div className="px-5 pb-5">
          <ErrorState error={new Error(errText(objects.error))} />
        </div>
      ) : !objects.data ? (
        <div className="px-5 pb-5">
          <Skeleton className="h-48" />
        </div>
      ) : (
        <>
          <div className="flex flex-wrap items-center gap-2 border-y px-5 py-3">
            <div className="relative w-full max-w-xs">
              <Search className="pointer-events-none absolute left-2.5 top-2 size-4 text-muted-foreground" />
              <Input className="pl-8" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter objects" aria-label="Filter objects" />
            </div>
            <NativeSelect className="w-52" value={kind} onChange={(e) => setKind(e.target.value)} aria-label="Kind">
              {KINDS.map((k) => (
                <option key={k.value} value={k.value}>
                  {k.label}
                </option>
              ))}
            </NativeSelect>
            <NativeSelect className="w-52" value={apiChoice} onChange={(e) => pickApi(e.target.value)} aria-label="Import with">
              <option value="bulk_api">Import with Bulk API</option>
              <option value="pubsub_api">Import with Pub/Sub API</option>
              <option value="appflow">Import with AppFlow</option>
            </NativeSelect>
            <span className="text-xs text-muted-foreground">{all.filter((o) => !o.object && !o.draft_id).length} not in PRISM yet</span>
            <div className="ml-auto flex flex-wrap gap-2">
              <Button variant="outline" disabled={!selected.size || run.isPending} onClick={() => run.mutate({})}>
                <Plus /> Import {selected.size || ""} as drafts
              </Button>
              <Button disabled={!selected.size || run.isPending} onClick={() => run.mutate({ publish: true })}>
                <Send className={run.isPending ? "animate-pulse" : ""} /> {run.isPending ? "Importing…" : `Import and publish ${selected.size || ""}`}
              </Button>
            </div>
          </div>
          {apiChoice === "pubsub_api" && (
            <div className="border-b px-5 py-2 text-xs text-muted-foreground">
              Only objects with a change event channel are listed. Each one must also be selected for Change Data Capture in Salesforce Setup.
            </div>
          )}
          {apiChoice === "appflow" && (
            <div className="border-b px-5 py-2 text-xs text-muted-foreground">
              Each object gets a generated AppFlow flow that runs daily and copies changed records to landing. Publishing needs the AppFlow
              connection for this system on the domain's repository link (Edit domain).
            </div>
          )}
          {(run.data || run.error) && (
            <div className="border-b px-5 py-3">
              {run.error ? <ErrorState error={new Error(errText(run.error))} /> : run.data && <ImportResults domain={domain} results={run.data.results} />}
            </div>
          )}
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead className="w-10">
                  <Checkbox checked={allPicked} onChange={toggleAll} disabled={!visibleNew.length} aria-label="Select all new objects" />
                </TableHead>
                <TableHead>Object</TableHead>
                <TableHead>Kind</TableHead>
                <TableHead className="text-right">Records</TableHead>
                <TableHead>Change events</TableHead>
                <TableHead>In PRISM</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {visible.map((o) => {
                const canPick = !o.object && !o.draft_id;
                return (
                  <TableRow key={o.name} className={canPick ? "cursor-pointer" : undefined} onClick={() => canPick && toggle(o.name)}>
                    <TableCell onClick={(e) => e.stopPropagation()}>
                      <Checkbox checked={selected.has(o.name)} disabled={!canPick} onChange={() => toggle(o.name)} aria-label={`Select ${o.name}`} />
                    </TableCell>
                    <TableCell>
                      <div className="font-medium">{o.label}</div>
                      <Mono className="text-xs text-muted-foreground">{o.name}</Mono>
                    </TableCell>
                    <TableCell>
                      <Badge tone={o.category === "custom" ? "info" : "muted"}>{o.category}</Badge>
                    </TableCell>
                    <TableCell className="text-right tabular-nums">{o.rows == null ? "—" : o.rows.toLocaleString()}</TableCell>
                    <TableCell>{o.cdc ? <Badge tone="outline">CDC channel</Badge> : <span className="text-xs text-muted-foreground">none</span>}</TableCell>
                    <TableCell onClick={(e) => e.stopPropagation()}>
                      <ObjectStatus domain={domain} o={o} />
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
          {visible.length === 0 && (
            <div className="p-5">
              <EmptyState title="No objects match these filters" />
            </div>
          )}
        </>
      )}
    </Card>
  );
}

export function SalesforceTab({ domain, system }: { domain: string; system: string }) {
  return (
    <div className="space-y-4">
      <SalesforceConnectionCard domain={domain} system={system} />
      <SalesforceObjectsCard domain={domain} system={system} />
    </div>
  );
}
