import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, KeyRound, Plug, RefreshCw, Webhook, XCircle } from "lucide-react";
import { api, type RestConnection, type RestConnectionDetails, type RestFlow } from "@/api";
import { Callout, ErrorState, Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, NativeSelect } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { plainError } from "@/format";

/** The connection of a REST API source system (D177): the address, the sign-in and how often PRISM may call. */

export interface RestForm {
  base_url: string;
  flow: string;
  auth: Record<string, string>;
  ca_bundle: string;
  perMinute: string;
}

const SECRETS = new Set(["value", "token", "password", "client_secret"]);
const LABELS: Record<string, string> = {
  name: "Key name",
  value: "Key",
  in: "Where the key goes",
  token: "Token",
  username: "User name",
  password: "Password",
  token_url: "Token address",
  client_id: "Client id",
  client_secret: "Client secret",
  scope: "Scope",
  audience: "Audience",
  client_auth: "How the client id is sent",
};
const PLACEHOLDERS: Record<string, string> = {
  name: "X-Api-Key",
  token_url: "https://api.example.com/oauth/token",
};
const CHOICES: Record<string, [string, string][]> = {
  in: [["header", "In a header"], ["query", "In the address"]],
  client_auth: [["basic_header", "In a header"], ["body", "In the body"]],
};

export const restKey = (domain: string, system: string) => ["domain", domain, "system", system, "rest"];

export function restForm(c: RestConnection | null): RestForm {
  const d = c?.is_demo ? null : c?.details;
  return {
    base_url: d?.base_url ?? "",
    flow: d?.flow ?? "oauth_client_credentials",
    auth: { ...d?.auth },
    ca_bundle: d?.ca_bundle ?? "",
    perMinute: String(c?.requests_per_minute ?? 60),
  };
}

const trimUrl = (url: string | undefined) => (url ?? "").trim().replace(/\/+$/, "");

/** Is this secret already saved, so a blank keeps it? Only while the server and the sign-in stay the same. */
function keeps(c: RestConnection | null, form: RestForm, field: string): boolean {
  const d = c?.details;
  if (!d || !SECRETS.has(field) || d.flow !== form.flow || trimUrl(form.base_url) !== trimUrl(d.base_url)) return false;
  if (field === "client_secret" && trimUrl(form.auth.token_url) !== trimUrl(d.auth.token_url)) return false;
  return !!d.set[field];
}

/** What the form still needs, in words. */
export function restMissing(form: RestForm, flows: RestFlow[], c: RestConnection | null): string[] {
  const needs = flows.find((f) => f.id === form.flow)?.needs ?? [];
  return [
    ...(form.base_url.trim() ? [] : ["API address"]),
    ...needs.filter((n) => !form.auth[n]?.trim() && !keeps(c, form, n)).map((n) => LABELS[n].toLowerCase()),
  ];
}

export function restDetails(form: RestForm, flows: RestFlow[]): RestConnectionDetails {
  const flow = flows.find((f) => f.id === form.flow);
  const used = [...(flow?.needs ?? []), ...(flow?.optional ?? [])];
  const auth = Object.fromEntries(used.filter((k) => form.auth[k]?.trim()).map((k) => [k, form.auth[k].trim()]));
  return { base_url: form.base_url.trim(), auth: { ...auth, flow: form.flow }, ...(form.ca_bundle.trim() ? { ca_bundle: form.ca_bundle.trim() } : {}) };
}

export function RestConnectionCard({ domain, system, title = "REST API connection" }: { domain: string; system: string; title?: string }) {
  const qc = useQueryClient();
  const conn = useQuery({ queryKey: [...restKey(domain, system), "connection"], queryFn: () => api.restConnection(domain, system) });
  const [form, setForm] = useState<RestForm | null>(null);
  const [path, setPath] = useState("");
  const test = useMutation({ mutationFn: (d: RestConnectionDetails | null) => api.testRestConnection(domain, system, d, path.trim()) });
  const done = () => {
    setForm(null);
    test.reset();
    qc.invalidateQueries({ queryKey: ["domain", domain] });
  };
  const save = useMutation({
    mutationFn: (f: RestForm) => api.saveRestConnection(domain, system, restDetails(f, conn.data?.flows ?? []), Number(f.perMinute) || null),
    onSuccess: done,
  });
  const demo = useMutation({ mutationFn: () => api.useRestDemo(domain, system), onSuccess: done });

  if (conn.error) return <ErrorState error={conn.error} />;
  if (!conn.data) return <Skeleton className="h-40" />;
  const c = conn.data;
  const editing = form ?? (c.configured ? null : restForm(null));
  const todo = editing ? restMissing(editing, c.flows, c) : [];
  const flow = c.flows.find((f) => f.id === (editing?.flow ?? c.details?.flow));
  const failed = save.error ?? demo.error ?? test.error;

  return (
    <Card>
      <CardHeader className="flex flex-row items-start justify-between gap-4">
        <div className="min-w-0">
          <CardTitle className="flex flex-wrap items-center gap-2">
            <Plug className="size-4 text-primary" /> {title}
            {c.configured ? <Badge tone="good">Set</Badge> : <Badge tone="warn">Not set</Badge>}
            {c.is_demo && <Badge tone="info">Demo API</Badge>}
          </CardTitle>
          <CardDescription>
            The address and sign-in for {system}. PRISM keeps them encrypted as <Mono className="text-xs">{c.connection_ref}</Mono> and never shows
            a key again. Specs hold only that name.
          </CardDescription>
        </div>
        {c.configured && !form && (
          <div className="flex shrink-0 flex-wrap justify-end gap-2">
            <Button variant="outline" size="sm" onClick={() => test.mutate(null)} disabled={test.isPending}>
              <RefreshCw className={test.isPending ? "animate-spin" : ""} /> Test connection
            </Button>
            <Button variant="outline" size="sm" onClick={() => setForm(restForm(c))}>
              <KeyRound /> Change
            </Button>
          </div>
        )}
      </CardHeader>
      <div className="space-y-3 px-5 pb-5">
        {c.error && <Callout tone="bad" icon={<XCircle />} title={plainError(c.error)} />}
        {c.details && !editing && (
          <div className="flex flex-wrap items-center gap-x-6 gap-y-1 text-sm">
            <span><span className="text-muted-foreground">Address </span><Mono>{c.details.base_url}</Mono></span>
            <span><span className="text-muted-foreground">Sign-in </span>{flow?.label}</span>
            <span><span className="text-muted-foreground">Calls a minute </span>{c.requests_per_minute}</span>
          </div>
        )}
        {editing && (
          <div className="space-y-3 rounded-lg border p-3">
            <div className="grid gap-3 md:grid-cols-2">
              <Text id="base_url" label="API address" placeholder="https://api.example.com" value={editing.base_url} onChange={(base_url) => setForm({ ...editing, base_url })} hint="The first part of every call. The path is set on each object." />
              <div className="space-y-1">
                <Label htmlFor="rest-flow">Sign-in</Label>
                <NativeSelect id="rest-flow" value={editing.flow} onChange={(e) => setForm({ ...editing, flow: e.target.value })}>
                  {c.flows.map((f) => (
                    <option key={f.id} value={f.id}>{f.label}</option>
                  ))}
                </NativeSelect>
                {flow && <p className="text-xs text-muted-foreground">{flow.hint}</p>}
              </div>
              {[...(flow?.needs ?? []), ...(flow?.optional ?? [])].map((name) => {
                const value = editing.auth[name] ?? "";
                const set = (v: string) => setForm({ ...editing, auth: { ...editing.auth, [name]: v } });
                return CHOICES[name] ? (
                  <div key={name} className="space-y-1">
                    <Label htmlFor={`rest-${name}`}>{LABELS[name]}</Label>
                    <NativeSelect id={`rest-${name}`} value={value || CHOICES[name][0][0]} onChange={(e) => set(e.target.value)}>
                      {CHOICES[name].map(([id, label]) => (
                        <option key={id} value={id}>{label}</option>
                      ))}
                    </NativeSelect>
                  </div>
                ) : (
                  <Text
                    key={name}
                    id={name}
                    label={`${LABELS[name]}${flow?.optional.includes(name) ? " (optional)" : ""}`}
                    secret={SECRETS.has(name)}
                    placeholder={keeps(c, editing, name) ? "Saved. Leave blank to keep it" : PLACEHOLDERS[name]}
                    value={value}
                    onChange={set}
                  />
                );
              })}
              <Text id="per-minute" label="Calls a minute" type="number" value={editing.perMinute} onChange={(perMinute) => setForm({ ...editing, perMinute })} hint="PRISM never calls more often than this. Ask the API's team for their limit." />
              <Text id="ca" label="Certificate file (optional)" placeholder="path to a .pem file on this machine" value={editing.ca_bundle} onChange={(ca_bundle) => setForm({ ...editing, ca_bundle })} hint="Only when the API uses your organisation's own certificate." />
              <Text id="test-path" label="Path to test (optional)" placeholder="/v1/booking-times" value={path} onChange={setPath} hint="Test reads this path once. Without it, only an OAuth sign-in can be tested." />
            </div>
            <div className="flex flex-wrap items-center gap-2 border-t pt-3">
              <Button variant="outline" onClick={() => test.mutate(restDetails(editing, c.flows))} disabled={todo.length > 0 || test.isPending}>
                {test.isPending ? "Testing…" : "Test"}
              </Button>
              <Button onClick={() => save.mutate(editing)} disabled={todo.length > 0 || save.isPending}>
                {save.isPending ? "Saving…" : "Save connection"}
              </Button>
              <Button variant="outline" onClick={() => demo.mutate()} disabled={demo.isPending}>
                <Webhook /> Use the demo API
              </Button>
              {form && c.configured && <Button variant="ghost" onClick={() => setForm(null)}>Cancel</Button>}
              {todo.length > 0 && <span className="text-xs text-muted-foreground">Still needed: {todo.join(", ")}</span>}
            </div>
          </div>
        )}
        {failed && <ErrorState error={failed} />}
        {test.data && <Callout tone={test.data.ok ? "good" : "bad"} icon={test.data.ok ? <CheckCircle2 /> : <XCircle />} title={test.data.message} />}
      </div>
    </Card>
  );
}

function Text({ id, label, hint, value, onChange, placeholder, secret = false, type = "text" }: { id: string; label: string; hint?: string; value: string; onChange: (v: string) => void; placeholder?: string; secret?: boolean; type?: string }) {
  return (
    <div className="space-y-1">
      <Label htmlFor={`rest-${id}`}>{label}</Label>
      <Input id={`rest-${id}`} type={secret ? "password" : type} autoComplete={secret ? "new-password" : "off"} value={value} placeholder={placeholder} onChange={(e) => onChange(e.target.value)} />
      {hint && <p className="text-xs text-muted-foreground">{hint}</p>}
    </div>
  );
}
