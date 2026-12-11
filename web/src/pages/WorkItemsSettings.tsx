// Settings > Jira and Confluence (D134): where requests read stories and pages. PRISM's agent is an MCP client of
// the organisation's Jira and Confluence MCP servers and calls only read tools; until those are set, a mock server
// answers with synthetic stories and pages.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Link2, Lock, PlugZap, Ticket } from "lucide-react";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, NativeSelect } from "@/components/ui/input";
import { requestsApi, type WorkItemService, type WorkItemsView } from "@/requestsApi";

type Service = "jira" | "confluence";
const NAMES: Record<Service, string> = { jira: "Jira", confluence: "Confluence" };

function ServiceCard({ service, view, editable }: { service: Service; view: WorkItemService; editable: boolean }) {
  const qc = useQueryClient();
  const [form, setForm] = useState({ mode: view.mode, server_url: view.server_url ?? "", auth: view.auth, token_env: view.token_env ?? "" });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [result, setResult] = useState<{ ok: boolean; message: string } | null>(null);
  const name = NAMES[service];
  const Icon = service === "jira" ? Ticket : Link2;

  const save = async () => {
    setBusy(true);
    setError(null);
    setResult(null);
    try {
      const next = await requestsApi.saveSettings({
        [service]: { mode: form.mode, server_url: form.server_url.trim() || null, auth: form.auth, token_env: form.token_env.trim() || null },
      });
      qc.setQueryData<WorkItemsView>(["settings", "work-items"], next);
      setResult({ ok: true, message: `${name} settings saved.` });
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const test = async () => {
    setBusy(true);
    setError(null);
    try {
      setResult(await requestsApi.testConnection(service));
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const mcp = form.mode === "mcp";

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          <Icon className="size-4 text-primary" /> {name}
          <Badge tone={view.mode === "mock" ? "muted" : "info"}>{view.mode === "mock" ? "Mock server" : "MCP server"}</Badge>
        </CardTitle>
        <CardDescription>
          {service === "jira"
            ? "Requests can start from a story; the agent reads its description and acceptance criteria."
            : "The agent reads linked pages as context, such as a glossary or data-handling rules."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid gap-3 md:grid-cols-2">
          <div className="space-y-1">
            <Label htmlFor={`${service}-mode`}>Source</Label>
            <NativeSelect id={`${service}-mode`} value={form.mode} disabled={!editable || busy} onChange={(e) => setForm({ ...form, mode: e.target.value as "mock" | "mcp" })}>
              <option value="mock">Mock server (synthetic items)</option>
              <option value="mcp">Organisation's MCP server</option>
            </NativeSelect>
          </div>
          <div className="space-y-1">
            <Label htmlFor={`${service}-url`}>MCP server URL</Label>
            <Input
              id={`${service}-url`}
              value={form.server_url}
              placeholder="https://…"
              disabled={!editable || busy || !mcp}
              onChange={(e) => setForm({ ...form, server_url: e.target.value })}
            />
          </div>
          <div className="space-y-1">
            <Label htmlFor={`${service}-auth`}>Sign-in</Label>
            <NativeSelect id={`${service}-auth`} value={form.auth} disabled={!editable || busy || !mcp} onChange={(e) => setForm({ ...form, auth: e.target.value as "oauth" | "token" })}>
              <option value="oauth">OAuth through the MCP server</option>
              <option value="token">Token in an environment variable</option>
            </NativeSelect>
          </div>
          <div className="space-y-1">
            <Label htmlFor={`${service}-token`}>Token variable</Label>
            <Input
              id={`${service}-token`}
              value={form.token_env}
              placeholder={`${service.toUpperCase()}_MCP_TOKEN`}
              disabled={!editable || busy || !mcp || form.auth !== "token"}
              onChange={(e) => setForm({ ...form, token_env: e.target.value })}
            />
            {view.token_env && (
              <p className="text-xs text-muted-foreground">
                <Mono className="text-xs">{view.token_env}</Mono> {view.token_set ? "is set" : "is not set in .env or the environment"}
              </p>
            )}
          </div>
        </div>
        <ErrorState error={error} stripStatus />
        {result && <Callout tone={result.ok ? "good" : "warn"} icon={result.ok ? <CheckCircle2 /> : <PlugZap />} title={result.message} />}
        <div className="flex gap-2">
          <Button onClick={save} disabled={!editable || busy}>
            Save
          </Button>
          <Button variant="outline" onClick={test} disabled={busy}>
            <PlugZap /> Test
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}

export function WorkItemsSettingsPage() {
  const view = useQuery({ queryKey: ["settings", "work-items"], queryFn: requestsApi.settings });
  if (view.error) return <ErrorState error={view.error} />;
  if (!view.data) return <PageSkeleton />;
  const v = view.data;
  return (
    <div className="max-w-5xl space-y-6">
      <PageHeader
        eyebrow="Settings"
        title="Jira and Confluence"
        description="Where requests read stories and pages. PRISM's agent is a client of your organisation's Jira and Confluence MCP servers and uses only their read tools; it never writes to Jira or Confluence."
      />
      <Callout tone="info" icon={<Ticket />} title="The mock server is on until a server URL and sign-in are set.">
        It answers with synthetic stories (FIN-101 to FIN-103) and two Confluence pages, so requests can be tried end to end. Tokens are never stored
        here: name the environment variable that holds one.
      </Callout>
      {!v.editable && (
        <Callout tone="warn" icon={<Lock />} title="Settings are read-only here">
          settings.ui_editable is false in config.yaml.
        </Callout>
      )}
      <ServiceCard service="jira" view={v.jira} editable={v.editable} />
      <ServiceCard service="confluence" view={v.confluence} editable={v.editable} />
    </div>
  );
}
