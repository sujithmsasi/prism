import { useEffect, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Cloud, Download, ExternalLink, KeyRound, LogIn, Plug, Plus, RefreshCw, Search, Send, TriangleAlert, XCircle } from "lucide-react";
import { api, type ObjectSummary, type SalesforceConnection, type SalesforceDetails, type SalesforceFlow, type SalesforceImportResult, type SalesforceObject, type SalesforceSignInStatus } from "@/api";
import { Callout, EmptyState, ErrorState, Mono } from "@/components/page";
import { HEALTH, HealthDot } from "@/components/health";
import { RunStatusBadge } from "@/components/status";
import { formatTime } from "@/format";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, Label, NativeSelect, Textarea } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { href } from "@/router";
import { cn } from "@/lib/utils";
import { useSourceSystem } from "@/queries";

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
  return { flow: d?.flow ?? "refresh_token", instance_url: d && !c?.is_demo ? d.instance_url : "", api_version: d?.api_version ?? "" };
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
  // Sign in with Salesforce needs only the URL: the consumer key comes from config and the refresh token from the
  // login window. A pasted refresh token is checked by the server.
  if (isSignIn(form)) return form.instance_url?.trim() ? [] : ["instance URL"];
  return flow.needs
    .filter((n) => {
      const value = n === "private_key" ? form.private_key || form.private_key_file : form[n as keyof SfForm];
      return !(value && String(value).trim()) && !saved(c, form, n);
    })
    .map((n) => LABELS[n] ?? n.replace(/_/g, " "));
}

/** Sign in with Salesforce in a login window: the refresh_token flow with no refresh token pasted (D111). */
export function isSignIn(form: SfForm): boolean {
  return form.flow === "refresh_token" && !form.refresh_token?.trim();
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
      {form.flow === "refresh_token" ? (
        <div className="space-y-3">
          <div className="grid gap-3 md:grid-cols-2">
            {field("instance_url", "Instance URL", {
              placeholder: "https://example.my.salesforce.com",
              hint: "The org's My Domain URL, or https://login.salesforce.com (https://test.salesforce.com for a sandbox). Type mock://demo-org to try it without an org.",
            })}
          </div>
          <details className="rounded-md border px-3 py-2 text-sm" open={!!(form.client_id || form.client_secret || form.refresh_token)}>
            <summary className="cursor-pointer text-muted-foreground">Advanced: another app, or paste a refresh token</summary>
            <div className="mt-3 grid gap-3 md:grid-cols-2">
              {field("client_id", "Consumer key", { optional: true, placeholder: "Blank: the key in config", hint: "Only when this org's app for PRISM is not the one in config." })}
              {field("client_secret", "Consumer secret", { optional: true, hint: "With the consumer key above, only when that app requires its secret." })}
              {field("refresh_token", "Refresh token", { optional: true, hint: "Paste one issued elsewhere instead of signing in." })}
            </div>
          </details>
        </div>
      ) : (
      <div className="grid gap-3 md:grid-cols-2">
        {field("instance_url", "Instance URL", {
          placeholder: "https://example.my.salesforce.com",
          hint: "The org's My Domain URL (a sandbox has .sandbox. in it). Token requests go to <URL>/services/oauth2/token.",
        })}
        {field("client_id", "Consumer key", { placeholder: "From the external client app", hint: "The app's OAuth client id." })}
        {needs.has("client_secret") && field("client_secret", "Consumer secret")}
        {needs.has("username") && field("username", "Username", { placeholder: "integration user", hint: "The integration user the app signs in as." })}
        {needs.has("password") && field("password", "Password")}
        {form.flow === "password" && field("security_token", "Security token", { optional: true, hint: "Appended to the password when the org asks for it." })}
      </div>
      )}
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

/** This app's own origin, or the same port on localhost: the Salesforce callback is always on localhost (D119)
 * while the PRISM tab may be open on 127.0.0.1. */
export function sameApp(origin: string, here: Location | URL = window.location): boolean {
  if (origin === here.origin) return true;
  try {
    const o = new URL(origin);
    const loop = (h: string) => h === "localhost" || h === "127.0.0.1" || h === "[::1]";
    return o.protocol === here.protocol && o.port === here.port && loop(o.hostname) && loop(here.hostname);
  } catch {
    return false;
  }
}

type SignIn = { status: "idle" | "waiting" | "done" | "failed"; message?: string | null; url?: string; blocked?: boolean };

/** Sign in with Salesforce (D111): open the org's login page in a window, then wait for the callback page to post
 * back (or for the status poll to see it finish). The window is opened before the request so pop-up blockers allow it. */
/** Query keys for one of a system's Salesforce connections (D124); the default keeps the keys it always had. */
export const sfKey = (domain: string, system: string, connection = "default") => [
  "domain",
  domain,
  "system",
  system,
  "salesforce",
  ...(connection !== "default" ? ["conn", connection] : []),
];

export function useSalesforceSignIn(domain: string, system: string, onDone: () => void, connection = "default") {
  const [state, setState] = useState<SignIn>({ status: "idle" });
  const cleanup = useRef<() => void>(() => {});
  useEffect(() => () => cleanup.current(), []);

  const finish = (r: SalesforceSignInStatus) => {
    if (r.status === "pending") return;
    cleanup.current();
    setState({ status: r.status === "done" ? "done" : "failed", message: r.message });
    if (r.status === "done") onDone();
  };

  const start = async (instance_url: string, client_id?: string, client_secret?: string) => {
    cleanup.current();
    const popup = window.open("", "prism-salesforce-sign-in", "popup,width=520,height=720");
    setState({ status: "waiting" });
    let s;
    try {
      s = await api.startSalesforceSignIn(
        domain,
        system,
        {
          instance_url: instance_url.trim(),
          client_id: client_id?.trim() || undefined,
          client_secret: client_secret?.trim() || undefined,
        },
        connection,
      );
    } catch (e) {
      popup?.close();
      setState({ status: "failed", message: errText(e) });
      return;
    }
    if (popup) popup.location.href = s.authorize_url;
    setState({ status: "waiting", url: s.authorize_url, blocked: !popup });
    const state = s.state;
    const onMessage = (e: MessageEvent) => {
      if (sameApp(e.origin) && e.data?.type === "prism-salesforce-sign-in" && e.data.state === state) {
        api.salesforceSignInStatus(state).then(finish, () => {});
      }
    };
    window.addEventListener("message", onMessage);
    const timer = window.setInterval(() => {
      api.salesforceSignInStatus(state).then(finish, () => {});
    }, 1500);
    cleanup.current = () => {
      window.removeEventListener("message", onMessage);
      window.clearInterval(timer);
      cleanup.current = () => {};
    };
  };

  const cancel = () => {
    cleanup.current();
    setState({ status: "idle" });
  };
  return { state, start, cancel };
}

export function SalesforceConnectionCard({ domain, system, connection = "default" }: { domain: string; system: string; connection?: string }) {
  const qc = useQueryClient();
  const key = [...sfKey(domain, system, connection), "connection"];
  const conn = useQuery({ queryKey: key, queryFn: () => api.salesforceConnection(domain, system, connection) });
  const [form, setForm] = useState<SfForm | null>(null);
  const test = useMutation({ mutationFn: (d: SalesforceDetails | null) => api.testSalesforceConnection(domain, system, d, connection) });
  const done = () => {
    setForm(null);
    test.mutate(null);
    qc.invalidateQueries({ queryKey: ["domain", domain] });
  };
  const save = useMutation({ mutationFn: (f: SfForm) => api.saveSalesforceConnection(domain, system, sfPayload(f), connection), onSuccess: done });
  const demo = useMutation({ mutationFn: () => api.useSalesforceDemo(domain, system, connection), onSuccess: done });
  const signIn = useSalesforceSignIn(domain, system, done, connection);
  const draft = form ?? (conn.data && !conn.data.configured ? emptySfForm(null) : null);
  const signingIn = !!draft && isSignIn(draft);
  const setup = useQuery({
    queryKey: [...key, "sign-in"],
    queryFn: () => api.salesforceSignInSetup(domain, system, connection),
    enabled: !!conn.data && signingIn,
  });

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
            Kept encrypted in PRISM as <Mono className="text-xs">{c.connection_ref}</Mono>, with the key outside the repo
            {c.key_location ? <> (<Mono className="text-xs">{c.key_location}</Mono>)</> : null}. In AWS the deployment puts the same JSON in the
            Secrets Manager secret of the same name; PRISM never writes to AWS. Specs and job configs only name it, and secrets are never shown again.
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
              <Mono>{c.source === "store" ? "PRISM's encrypted store" : c.source === "env" ? `environment variable ${c.connection_ref}` : ".env file"}</Mono>
            </span>
          </div>
        )}
        {c.warning && <Callout tone="warn" icon={<TriangleAlert />} title={c.warning} />}
        {editing && (
          <div className="space-y-3 rounded-lg border p-3">
            <SfFields form={editing} onChange={(f) => { setForm(f); test.reset(); }} c={c} flows={c.flows} />
            {isSignIn(editing) && setup.data && editing.instance_url?.trim() !== c.demo_url && (
              <Callout
                tone={setup.data.configured ? "info" : "warn"}
                icon={setup.data.configured ? <LogIn /> : <TriangleAlert />}
                title={setup.data.configured ? `Signs in with the org's app for PRISM (consumer key ${setup.data.client_id})` : "No consumer key in config yet"}
              >
                {!setup.data.configured && (
                  <>A Salesforce admin creates one external client app for PRISM in the org. Put its consumer key in <Mono className="text-xs">config.yaml</Mono> as{" "}
                    <Mono className="text-xs">salesforce.oauth.client_id</Mono>, or enter it under Advanced. </>
                )}
                The app's callback URL must include <Mono className="text-xs">{setup.data.callback_url}</Mono>
              </Callout>
            )}
            {isSignIn(editing) && setup.data?.callback_warning && editing.instance_url?.trim() !== c.demo_url && (
              <Callout tone="warn" icon={<TriangleAlert />} title={setup.data.callback_warning} />
            )}
            {signIn.state.status === "waiting" && (
              <Callout tone="info" icon={<LogIn />} title="Finish signing in to Salesforce in the window that opened">
                This page updates when you are done.{" "}
                {signIn.state.url && (
                  <a className="inline-flex items-center gap-1 text-primary underline" href={signIn.state.url} target="prism-salesforce-sign-in" rel="opener">
                    {signIn.state.blocked ? "The window was blocked: open the login page" : "Open the login page again"} <ExternalLink className="size-3" />
                  </a>
                )}
              </Callout>
            )}
            {signIn.state.status === "failed" && <Callout tone="bad" icon={<XCircle />} title={signIn.state.message ?? "The sign-in did not finish"} />}
            <div className="flex flex-wrap items-center gap-2 border-t pt-3">
              {isSignIn(editing) ? (
                <>
                  <Button onClick={() => signIn.start(editing.instance_url ?? "", editing.client_id, editing.client_secret)} disabled={todo.length > 0 || signIn.state.status === "waiting"}>
                    <LogIn /> Sign in with Salesforce
                  </Button>
                  {signIn.state.status === "waiting" && (
                    <Button variant="ghost" onClick={signIn.cancel}>
                      Stop waiting
                    </Button>
                  )}
                </>
              ) : (
                <>
                  <Button variant="outline" onClick={() => test.mutate(sfPayload(editing))} disabled={todo.length > 0 || test.isPending}>
                    Test
                  </Button>
                  <Button onClick={() => save.mutate(editing)} disabled={todo.length > 0 || save.isPending}>
                    Save connection
                  </Button>
                </>
              )}
              <Button variant="outline" onClick={() => demo.mutate()} disabled={demo.isPending}>
                <Cloud /> Use the demo org
              </Button>
              {form && c.configured && (
                <Button variant="ghost" onClick={() => { signIn.cancel(); setForm(null); }}>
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

/** The PRISM object name an import derives from a Salesforce API name: Invoice_Line__c -> invoice_line, LeadStatus -> lead_status. */
export function sfObjectName(name: string): string {
  const out = name
    .replace(/__c$/, "")
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .replace(/[^0-9a-zA-Z]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase()
    .replace(/_+/g, "_");
  return !out ? "column" : /^[a-z]/.test(out) ? out : `col_${out}`;
}

/** Objects per page on Connection and objects: an org lists well over a thousand. */
export const SF_PAGE_SIZE = 50;

/** One page of the filtered objects; a page past the end shows the last one. */
export function sfPage<T>(items: T[], page: number, size = SF_PAGE_SIZE): { items: T[]; page: number; pages: number; from: number; to: number } {
  const pages = Math.max(1, Math.ceil(items.length / size));
  const at = Math.min(Math.max(page, 0), pages - 1);
  const from = at * size;
  return { items: items.slice(from, from + size), page: at, pages, from: items.length ? from + 1 : 0, to: Math.min(from + size, items.length) };
}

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

export const SF_API_LABEL: Record<string, string> = {
  bulk_api: "Bulk API 2.0",
  rest_api: "REST API",
  pubsub_api: "Pub/Sub API",
  appflow: "AppFlow",
};

/** How an object is pulled, in words (D124); a Pub/Sub API object reads change events after its first full pull (D121). */
export function sfExtractLabel(extract: string | null | undefined, api?: string | null): string {
  if (api === "pubsub_api") return "Change events";
  return extract === "incremental" ? "Changes since last pull" : "Full every run";
}

/** The objects already onboarded from this connection, as a table: object, Salesforce object, API, health, last run (D126). */
export function InPrismObjects({ domain, objects }: { domain: string; objects: ObjectSummary[] }) {
  const [q, setQ] = useState("");
  const needle = q.trim().toLowerCase();
  const rows = [...objects]
    .filter((o) => !needle || `${o.object} ${o.source?.sobject ?? ""}`.toLowerCase().includes(needle))
    .sort((a, b) => a.object.localeCompare(b.object));
  return (
    <div className="overflow-hidden rounded-lg border" data-testid="sf-in-prism">
      <div className="flex flex-wrap items-center gap-2 border-b bg-muted/30 px-3 py-2">
        <span className="text-sm font-medium">In PRISM from this system</span>
        <Badge tone="muted">{objects.length}</Badge>
        {objects.length > 8 && (
          <div className="relative ml-auto w-full max-w-60">
            <Search className="pointer-events-none absolute left-2 top-1.5 size-3.5 text-muted-foreground" />
            <Input className="h-7 pl-7 text-xs" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Filter" aria-label="Filter objects in PRISM" />
          </div>
        )}
      </div>
      {objects.length === 0 ? (
        <div className="px-3 py-3 text-xs text-muted-foreground">No objects yet: browse the org and import some.</div>
      ) : (
        <Table>
          <TableHeader>
            <TableRow className="hover:bg-transparent">
              <TableHead>Object</TableHead>
              <TableHead>Salesforce object</TableHead>
              <TableHead>API</TableHead>
              <TableHead>Extract</TableHead>
              <TableHead>Health</TableHead>
              <TableHead>Last run</TableHead>
              <TableHead className="text-right">Rows in datalake</TableHead>
              <TableHead className="w-px" />
            </TableRow>
          </TableHeader>
          <TableBody>
            {rows.map((o) => {
              const health = HEALTH[o.health ?? "never_run"];
              return (
                <TableRow key={o.object}>
                  <TableCell className="py-2">
                    <a href={href.object(domain, o.object)} className="font-mono text-[13px] font-medium">
                      {o.object}
                    </a>
                    {o.open_draft && (
                      <Badge tone="warn" className="ml-2">
                        draft
                      </Badge>
                    )}
                  </TableCell>
                  <TableCell className="py-2">
                    <Mono className="text-xs text-muted-foreground">{o.source?.sobject ?? "—"}</Mono>
                  </TableCell>
                  <TableCell className="py-2 text-xs">{SF_API_LABEL[o.source?.api ?? ""] ?? o.source?.api ?? "—"}</TableCell>
                  <TableCell className="py-2 text-xs text-muted-foreground">{sfExtractLabel(o.source?.extract, o.source?.api)}</TableCell>
                  <TableCell className="py-2">
                    <span className="inline-flex items-center gap-1.5 text-xs">
                      <HealthDot health={o.health} /> {health.label}
                    </span>
                  </TableCell>
                  <TableCell className="py-2">
                    {o.last_run ? (
                      <span className="inline-flex flex-wrap items-center gap-x-2 gap-y-0.5">
                        <RunStatusBadge status={o.last_run.status} />
                        <span className="text-xs text-muted-foreground">{formatTime(o.last_run.finished ?? o.last_run.started)}</span>
                      </span>
                    ) : (
                      <span className="text-xs text-muted-foreground">Never</span>
                    )}
                  </TableCell>
                  <TableCell className="py-2 text-right text-xs tabular-nums">{o.datalake_rows == null ? "—" : o.datalake_rows.toLocaleString()}</TableCell>
                  <TableCell className="py-2">
                    <div className="flex justify-end gap-1">
                      <Button asChild variant="ghost" size="sm" className="h-7">
                        <a href={href.object(domain, o.object)} className="hover:no-underline" aria-label={`Open ${o.object}`}>
                          Open
                        </a>
                      </Button>
                      <Button asChild variant="ghost" size="sm" className="h-7">
                        <a href={href.edit(domain, o.object)} className="hover:no-underline" aria-label={`Edit the spec of ${o.object}`}>
                          Edit spec
                        </a>
                      </Button>
                    </div>
                  </TableCell>
                </TableRow>
              );
            })}
            {rows.length === 0 && (
              <TableRow className="hover:bg-transparent">
                <TableCell colSpan={8} className="py-3 text-center text-xs text-muted-foreground">
                  No object matches the filter.
                </TableCell>
              </TableRow>
            )}
          </TableBody>
        </Table>
      )}
    </div>
  );
}

export function SalesforceObjectsCard({ domain, system, connection = "default" }: { domain: string; system: string; connection?: string }) {
  const qc = useQueryClient();
  const conn = useQuery({ queryKey: [...sfKey(domain, system, connection), "connection"], queryFn: () => api.salesforceConnection(domain, system, connection) });
  const configured = !!conn.data?.configured;
  // The org can list well over a thousand objects: read them only when asked, then keep them for the session (D124).
  const [browse, setBrowse] = useState(false);
  const objects = useQuery({
    queryKey: [...sfKey(domain, system, connection), "objects"],
    queryFn: () => api.salesforceObjects(domain, system, connection),
    enabled: configured && browse,
    retry: false,
    staleTime: Infinity,
  });
  const page_ = useSourceSystem(domain, system);
  const inPrism = (page_.data?.objects ?? []).filter((o) => o.connector === "salesforce" && (o.source?.connection || "default") === connection);
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [q, setQ] = useState("");
  const [kind, setKind] = useState("main");
  const [apiChoice, setApiChoice] = useState("bulk_api");
  const [page, setPage] = useState(0);
  useEffect(() => setPage(0), [q, kind, apiChoice]);
  const run = useMutation({
    mutationFn: (opts: { publish?: boolean }) =>
      api.importSalesforceObjects(domain, system, [...selected].map((name) => ({ name, api: apiChoice })), { ...opts, connection }),
    onSuccess: () => {
      setSelected(new Set());
      qc.invalidateQueries({ queryKey: ["domain", domain] });
    },
  });

  const all = objects.data?.objects ?? [];
  const visible = useMemo(() => filterSfObjects(all, q, kind, apiChoice), [all, q, kind, apiChoice]);
  const shown = sfPage(visible, page);
  const visibleNew = shown.items.filter((o) => !o.object && !o.draft_id);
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
            Pick objects to import. PRISM writes a draft spec for each one from what Salesforce reports. It fills in the columns and types,
            the key Id, SystemModstamp to find changes, and how deletes work. Review it in the spec editor.
          </CardDescription>
        </div>
        {configured && objects.data && (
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
      ) : !objects.data && !objects.isFetching ? (
        <div className="space-y-3 border-t px-5 py-4">
          <form
            className="flex flex-wrap items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              setBrowse(true);
            }}
          >
            <div className="relative w-full max-w-xs">
              <Search className="pointer-events-none absolute left-2.5 top-2 size-4 text-muted-foreground" />
              <Input className="pl-8" value={q} onChange={(e) => setQ(e.target.value)} placeholder="Search the org's objects" aria-label="Search the org's objects" />
            </div>
            <Button type="submit" variant="outline" size="sm">
              <Cloud /> Browse the org's objects
            </Button>
            <span className="text-xs text-muted-foreground">Read from the org once, then kept while PRISM is open.</span>
          </form>
          <InPrismObjects domain={domain} objects={inPrism} />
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
              <option value="rest_api">Import with REST API</option>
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
          {(apiChoice === "bulk_api" || apiChoice === "rest_api") && (
            <div className="border-b px-5 py-2 text-xs text-muted-foreground">
              Run now pulls each object's records from this org with the {apiChoice === "bulk_api" ? "Bulk API 2.0 (a query job, best for large objects)" : "REST API (query pages, best for small objects)"}, then only the records changed since the last pull.
            </div>
          )}
          {apiChoice === "pubsub_api" && (
            <div className="border-b px-5 py-2 text-xs text-muted-foreground">
              Only objects with a change event channel are listed. Each one must also be selected for Change Data Capture in Salesforce Setup. Run now pulls
              the whole object once, then listens to the channel for a few minutes (needs <code>pip install -e ".[salesforce-pubsub]"</code>).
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
                  <Checkbox checked={allPicked} onChange={toggleAll} disabled={!visibleNew.length} aria-label="Select all new objects on this page" />
                </TableHead>
                <TableHead>Object</TableHead>
                <TableHead>Kind</TableHead>
                <TableHead className="text-right" title="Salesforce's cached record count, refreshed at intervals; it can be far off. Import counts each object exactly.">Records (approx.)</TableHead>
                <TableHead>Change events</TableHead>
                <TableHead>In PRISM</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {shown.items.map((o) => {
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
          {visible.length === 0 ? (
            <div className="p-5">
              <EmptyState title="No objects match these filters" />
            </div>
          ) : (
            <div className="flex items-center justify-between border-t px-5 py-3 text-xs text-muted-foreground">
              <span>
                {shown.from.toLocaleString()}–{shown.to.toLocaleString()} of {visible.length.toLocaleString()}
                {selected.size ? ` · ${selected.size} selected` : ""}
              </span>
              <div className="flex items-center gap-2">
                <Button variant="outline" size="sm" disabled={shown.page === 0} onClick={() => setPage(shown.page - 1)}>
                  Previous
                </Button>
                <span>
                  Page {shown.page + 1} of {shown.pages}
                </span>
                <Button variant="outline" size="sm" disabled={shown.page >= shown.pages - 1} onClick={() => setPage(shown.page + 1)}>
                  Next
                </Button>
              </div>
            </div>
          )}
        </>
      )}
    </Card>
  );
}

/** The system's Salesforce connections (D124): the default, then named ones for other orgs, each signed in on its own. */
export function SalesforceConnections({ domain, system, current, onPick }: { domain: string; system: string; current: string; onPick: (name: string) => void }) {
  const qc = useQueryClient();
  const list = useQuery({ queryKey: [...sfKey(domain, system), "connections"], queryFn: () => api.salesforceConnections(domain, system) });
  const [adding, setAdding] = useState(false);
  const [name, setName] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["domain", domain] });
  const add = useMutation({
    mutationFn: () => api.addSalesforceConnection(domain, system, name.trim()),
    onSuccess: () => {
      onPick(name.trim());
      setName("");
      setAdding(false);
      refresh();
    },
  });
  const remove = useMutation({
    mutationFn: (n: string) => api.removeSalesforceConnection(domain, system, n),
    onSuccess: () => {
      onPick("default");
      refresh();
    },
  });
  const conns = Array.isArray(list.data) ? list.data : [];
  if (conns.length <= 1 && !adding) {
    return (
      <div className="flex items-center justify-between gap-3 text-xs text-muted-foreground">
        <span>One Salesforce connection. A second org in this system gets a named connection of its own.</span>
        <Button variant="ghost" size="sm" onClick={() => setAdding(true)}>
          <Plus /> Add a connection
        </Button>
      </div>
    );
  }
  return (
    <Card>
      <div className="flex flex-wrap items-center gap-2 px-5 py-3">
        <span className="mr-1 text-xs font-medium text-muted-foreground">Connections</span>
        {conns.map((c) => (
          <button
            key={c.name}
            type="button"
            onClick={() => onPick(c.name)}
            aria-pressed={c.name === current}
            className={cn(
              "flex items-center gap-1.5 rounded-full border px-3 py-1 text-xs font-medium",
              c.name === current ? "border-primary/50 bg-info-soft text-primary" : "text-muted-foreground hover:bg-muted",
            )}
            title={c.connection_ref}
          >
            {c.configured ? <CheckCircle2 className="size-3.5 text-success" /> : <XCircle className="size-3.5" />}
            {c.name}
          </button>
        ))}
        {adding ? (
          <form
            className="flex items-center gap-2"
            onSubmit={(e) => {
              e.preventDefault();
              add.mutate();
            }}
          >
            <Input className="h-8 w-44 font-mono text-xs" aria-label="New connection name" placeholder="service_org" value={name} onChange={(e) => setName(e.target.value)} autoFocus />
            <Button type="submit" size="sm" disabled={!/^[a-z][a-z0-9_]*$/.test(name.trim()) || add.isPending}>
              Add
            </Button>
            <Button type="button" variant="ghost" size="sm" onClick={() => setAdding(false)}>
              Cancel
            </Button>
          </form>
        ) : (
          <Button variant="ghost" size="sm" onClick={() => setAdding(true)}>
            <Plus /> Add a connection
          </Button>
        )}
        {current !== "default" && (
          <Button variant="ghost" size="sm" className="ml-auto" onClick={() => remove.mutate(current)} disabled={remove.isPending}>
            Remove {current}
          </Button>
        )}
      </div>
      {(add.error || remove.error) && (
        <div className="border-t px-5 py-2 text-xs text-danger">{errText(add.error ?? remove.error)}</div>
      )}
    </Card>
  );
}

export function SalesforceTab({ domain, system }: { domain: string; system: string }) {
  const [connection, setConnection] = useState("default");
  return (
    <div className="space-y-4">
      <SalesforceConnections domain={domain} system={system} current={connection} onPick={setConnection} />
      <SalesforceConnectionCard key={`c-${connection}`} domain={domain} system={system} connection={connection} />
      <SalesforceObjectsCard key={`o-${connection}`} domain={domain} system={system} connection={connection} />
    </div>
  );
}
