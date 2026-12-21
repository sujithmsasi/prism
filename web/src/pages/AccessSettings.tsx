// Settings > Access (D169): who may do each request step, the directory groups PRISM proposes to the IS team, and
// where people come from. PRISM owns the roles and rules; IS owns the groups and who is in them. Until IS creates
// the real groups, a mock directory with made-up employee ids lets the rules be tried.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Download, KeyRound, ListChecks, Send, Users } from "lucide-react";
import { request } from "@/api";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Label, NativeSelect } from "@/components/ui/input";

export interface AccessGroup {
  name: string;
  role: string;
  role_label: string;
  domain: string | null;
  does: string;
  real_name: string | null;
  sent: string | null;
  seen: string | null;
  status: "Proposed" | "Sent to IS" | "Created" | "Active";
}

export interface AccessView {
  source: string;
  sources: { id: string; label: string }[];
  role_mode: boolean;
  roles: { id: string; label: string; does: string }[];
  policies: { step: string; who: string; blocked: string }[];
  areas: { area: string; approver_label: string; builder_label: string }[];
  groups: AccessGroup[];
  mock_users: { id: string; name: string; role_labels: string[]; groups: string[] }[];
  request_types: RequestTypeView[];
}

export interface RequestTypeView {
  id: string;
  label: string;
  use_for: string;
  enabled: boolean;
  steps: string[];
  steps_label: string;
  review_within_days?: number;
}

const put = (body: unknown) => ({ method: "PUT", body: JSON.stringify(body) });
export const accessApi = {
  view: () => request<AccessView>("/api/access"),
  setSource: (source: string) => request<AccessView>("/api/access/source", put({ source })),
  setRealName: (name: string, real_name: string) => request<AccessView>(`/api/access/groups/${encodeURIComponent(name)}`, put({ real_name })),
  markSent: (names: string[]) => request<AccessView>("/api/access/groups/sent", { method: "POST", body: JSON.stringify({ names }) }),
  csvHref: "/api/access/groups.csv",
  setRequestType: (key: string, values: Partial<Pick<RequestTypeView, "use_for" | "enabled" | "review_within_days">>) =>
    request<AccessView>(`/api/access/request-types/${encodeURIComponent(key)}`, put(values)),
};

/** One request type: what it is for, its steps, on or off, and the late Review days for Emergency (D170). */
function TypeRow({ t, busy, save }: { t: RequestTypeView; busy: boolean; save: (values: Parameters<typeof accessApi.setRequestType>[1]) => void }) {
  const [useFor, setUseFor] = useState(t.use_for);
  const [days, setDays] = useState(String(t.review_within_days ?? ""));
  const always = t.id === "new_asset" || t.id === "change";
  return (
    <tr className="border-t align-top" aria-label={`Request type ${t.label}`}>
      <td className="px-2 py-1.5 font-medium">{t.label}</td>
      <td className="px-2 py-1.5">
        <Input value={useFor} onChange={(e) => setUseFor(e.target.value)} aria-label={`What ${t.label} is for`} className="h-8 min-w-64" />
      </td>
      <td className="px-2 py-1.5 text-muted-foreground">{t.steps_label}</td>
      <td className="px-2 py-1.5">
        {t.review_within_days != null ? (
          <Input value={days} onChange={(e) => setDays(e.target.value)} inputMode="numeric" aria-label={`Review ${t.label} within days`} className="h-8 w-16" />
        ) : (
          "-"
        )}
      </td>
      <td className="px-2 py-1.5">
        <label className="inline-flex items-center gap-1 text-xs">
          <input type="checkbox" checked={t.enabled} disabled={busy || always} onChange={(e) => save({ enabled: e.target.checked })} aria-label={`${t.label} is on`} />
          {always ? "Always on" : t.enabled ? "On" : "Off"}
        </label>
      </td>
      <td className="px-2 py-1.5">
        <Button
          size="sm"
          variant="secondary"
          disabled={busy || (useFor.trim() === t.use_for && days === String(t.review_within_days ?? ""))}
          onClick={() => save({ use_for: useFor, ...(t.review_within_days != null ? { review_within_days: Number(days) } : {}) })}
        >
          Save
        </Button>
      </td>
    </tr>
  );
}

const STATUS_TONE: Record<AccessGroup["status"], "muted" | "info" | "warn" | "good"> = {
  Proposed: "muted",
  "Sent to IS": "warn",
  Created: "info",
  Active: "good",
};

function GroupRow({ g, busy, save }: { g: AccessGroup; busy: boolean; save: (name: string, real: string) => void }) {
  const [real, setReal] = useState(g.real_name ?? "");
  return (
    <tr className="border-t align-top" aria-label={`Group ${g.name}`}>
      <td className="px-2 py-1.5">
        <Mono className="text-xs">{g.name}</Mono>
      </td>
      <td className="px-2 py-1.5">{g.role_label}</td>
      <td className="px-2 py-1.5">{g.domain ?? "All domains"}</td>
      <td className="px-2 py-1.5">
        <div className="flex gap-1">
          <Input
            value={real}
            onChange={(e) => setReal(e.target.value)}
            placeholder="Name IS gave it"
            aria-label={`Real name for ${g.name}`}
            className="h-8 min-w-40"
          />
          <Button size="sm" variant="secondary" disabled={busy || real.trim() === (g.real_name ?? "")} onClick={() => save(g.name, real)}>
            Save
          </Button>
        </div>
      </td>
      <td className="px-2 py-1.5">
        <Badge tone={STATUS_TONE[g.status]}>{g.status}</Badge>
      </td>
    </tr>
  );
}

export function AccessSettingsPage() {
  const qc = useQueryClient();
  const view = useQuery({ queryKey: ["settings", "access"], queryFn: accessApi.view });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  if (view.error) return <ErrorState error={view.error} />;
  if (!view.data) return <PageSkeleton />;
  const v = view.data;
  const run = async (fn: () => Promise<AccessView>) => {
    setBusy(true);
    setError(null);
    try {
      qc.setQueryData<AccessView>(["settings", "access"], await fn());
    } catch (e) {
      setError(e);
    } finally {
      setBusy(false);
    }
  };
  const proposed = v.groups.filter((g) => g.status === "Proposed").map((g) => g.name);
  return (
    <div className="max-w-6xl space-y-6">
      <PageHeader
        eyebrow="Settings"
        title="Access"
        description="Who may do each step of a request. PRISM sets the roles and the rules. The IS team (the team that runs the company directory) creates the groups and adds the people."
      />
      <ErrorState error={error} />
      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Users className="size-4 text-primary" /> Where people come from
          </CardTitle>
          <CardDescription>
            With the mock directory or the company directory, each request step is open only to its role. With the PRISM sign-in users, the older rules
            stay.
          </CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-2">
          <div className="space-y-1">
            <Label htmlFor="access-source">People source</Label>
            <NativeSelect id="access-source" value={v.source} disabled={busy} onChange={(e) => run(() => accessApi.setSource(e.target.value))}>
              {v.sources.map((s) => (
                <option key={s.id} value={s.id}>
                  {s.label}
                </option>
              ))}
            </NativeSelect>
          </div>
          <Badge tone={v.role_mode ? "good" : "muted"}>{v.role_mode ? "Steps are locked to roles" : "Older rules"}</Badge>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <KeyRound className="size-4 text-primary" /> Roles and what they may do
          </CardTitle>
          <CardDescription>The same rules PRISM checks on every action. Nobody changes them here.</CardDescription>
        </CardHeader>
        <CardContent className="space-y-4 text-sm">
          <table className="w-full" aria-label="Roles">
            <tbody>
              {v.roles.map((r) => (
                <tr key={r.id} className="border-t">
                  <td className="w-60 px-2 py-1.5 font-medium">{r.label}</td>
                  <td className="px-2 py-1.5 text-muted-foreground">{r.does}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <table className="w-full" aria-label="Who may do each step">
            <thead>
              <tr className="text-left text-xs text-muted-foreground">
                <th className="px-2 py-1">Step</th>
                <th className="px-2 py-1">Who may do it</th>
                <th className="px-2 py-1">Who may not</th>
              </tr>
            </thead>
            <tbody>
              {v.policies.map((p) => (
                <tr key={p.step} className="border-t">
                  <td className="px-2 py-1.5 font-medium">{p.step}</td>
                  <td className="px-2 py-1.5">{p.who}</td>
                  <td className="px-2 py-1.5 text-muted-foreground">{p.blocked}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <table className="w-full" aria-label="Who approves and who builds">
            <thead>
              <tr className="text-left text-xs text-muted-foreground">
                <th className="px-2 py-1">Area</th>
                <th className="px-2 py-1">Accepts intent and spec, approves Review</th>
                <th className="px-2 py-1">Builds and makes it live</th>
              </tr>
            </thead>
            <tbody>
              {v.areas.map((a) => (
                <tr key={a.area} className="border-t">
                  <td className="px-2 py-1.5 font-medium">{a.area}</td>
                  <td className="px-2 py-1.5">{a.approver_label}</td>
                  <td className="px-2 py-1.5">{a.builder_label}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <ListChecks className="size-4 text-primary" /> Request types
          </CardTitle>
          <CardDescription>
            Set once, for everyone. The person who raises a request picks its type, and the type sets its steps. A Minor fix that changes the logic,
            keys or columns moves up to Change by itself.
          </CardDescription>
        </CardHeader>
        <CardContent className="overflow-x-auto text-sm">
          <table className="w-full" aria-label="Request types">
            <thead>
              <tr className="text-left text-xs text-muted-foreground">
                <th className="px-2 py-1">Type</th>
                <th className="px-2 py-1">Use it for</th>
                <th className="px-2 py-1">Steps</th>
                <th className="px-2 py-1">Review within days</th>
                <th className="px-2 py-1">On</th>
                <th className="px-2 py-1" />
              </tr>
            </thead>
            <tbody>
              {v.request_types.map((t) => (
                <TypeRow key={`${t.id}:${t.use_for}:${t.review_within_days ?? ""}`} t={t} busy={busy} save={(values) => run(() => accessApi.setRequestType(t.id, values))} />
              ))}
            </tbody>
          </table>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <Send className="size-4 text-primary" /> Groups for the IS team
          </CardTitle>
          <CardDescription>
            One group per role, and one per domain for the domain roles. Send the list to IS. When IS creates a group, type the name it gave here. A
            group shows Active once someone signs in with it.
          </CardDescription>
        </CardHeader>
        <CardContent className="space-y-3 text-sm">
          <div className="flex flex-wrap gap-2">
            <Button asChild variant="outline" size="sm">
              <a href={accessApi.csvHref} download>
                <Download /> Download for IS (CSV)
              </a>
            </Button>
            <Button size="sm" variant="secondary" disabled={busy || proposed.length === 0} onClick={() => run(() => accessApi.markSent(proposed))}>
              <Send /> Mark {proposed.length} as sent to IS
            </Button>
          </div>
          <div className="overflow-x-auto">
            <table className="w-full" aria-label="Groups">
              <thead>
                <tr className="text-left text-xs text-muted-foreground">
                  <th className="px-2 py-1">Group PRISM proposes</th>
                  <th className="px-2 py-1">Role</th>
                  <th className="px-2 py-1">Domain</th>
                  <th className="px-2 py-1">Real group name</th>
                  <th className="px-2 py-1">Status</th>
                </tr>
              </thead>
              <tbody>
                {v.groups.map((g) => (
                  <GroupRow key={`${g.name}:${g.real_name ?? ""}`} g={g} busy={busy} save={(name, real) => run(() => accessApi.setRealName(name, real))} />
                ))}
              </tbody>
            </table>
          </div>
        </CardContent>
      </Card>

      {v.source === "mock" && (
        <Card>
          <CardHeader>
            <CardTitle>Mock directory users</CardTitle>
            <CardDescription>Sign in with the employee id and the demo password. The ids are made up.</CardDescription>
          </CardHeader>
          <CardContent>
            <table className="w-full text-sm" aria-label="Mock users">
              <thead>
                <tr className="text-left text-xs text-muted-foreground">
                  <th className="px-2 py-1">Employee id</th>
                  <th className="px-2 py-1">Name</th>
                  <th className="px-2 py-1">Role</th>
                </tr>
              </thead>
              <tbody>
                {v.mock_users.map((u) => (
                  <tr key={u.id} className="border-t">
                    <td className="px-2 py-1.5">
                      <Mono className="text-xs">{u.id}</Mono>
                    </td>
                    <td className="px-2 py-1.5">{u.name}</td>
                    <td className="px-2 py-1.5">{u.role_labels.join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </CardContent>
        </Card>
      )}
      {!v.role_mode && (
        <Callout tone="info" icon={<Users />} title="Roles are not locked yet">
          Pick the mock directory above to try the rules with the mock users.
        </Callout>
      )}
    </div>
  );
}
