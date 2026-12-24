// Settings > LLM connection (D40): how PRISM reaches Claude, Bedrock with AWS SSO first.
// The page never reads a secret back: the API key is write-only and AWS credentials stay in the AWS files.
import { useEffect, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import {
  CheckCircle2,
  CircleDashed,
  Cloud,
  ExternalLink,
  KeyRound,
  Loader2,
  Lock,
  LogIn,
  PlugZap,
  RotateCcw,
  Save,
  ShieldCheck,
  Sparkles,
  Terminal,
  XCircle,
} from "lucide-react";
import {
  api,
  type AwsProfile,
  type ConnectionStatus,
  type LlmFieldName,
  type LlmSettingsView,
  type SettingField,
  type SsoJob,
  type SsoSession,
  type TestResult,
} from "@/api";
import { aiPill } from "@/components/layout/AppShell";
import { Callout, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Checkbox, Input, NativeSelect } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { useAwsProfiles, useLlmSettings } from "@/queries";

type Form = Partial<Record<LlmFieldName, string>>;

const FIELDS: LlmFieldName[] = [
  "provider", "model_id", "region", "aws_profile", "effort", "timeout_seconds", "bedrock_api", "light_model_id", "light_steps",
];

/** The steps that use the small model: the saved choice, else what PRISM uses now. */
export function lightSteps(view: LlmSettingsView, form: Form): string[] {
  const raw = form.light_steps || String(view.fields.light_steps?.effective ?? view.defaults.light_steps ?? "");
  return raw === "none" ? [] : raw.split(",").map((x) => x.trim()).filter(Boolean);
}

/** Where a value comes from, in words a person can act on. */
export function sourceLabel(field: SettingField): string {
  if (field.source === "default") return "Default";
  if (field.source === "settings.local.yaml") return "Saved here";
  if (field.source.startsWith("env:")) return `Environment variable ${field.source.slice(4)}`;
  return field.source;
}

export function formFrom(view: LlmSettingsView): Form {
  const out: Form = {};
  for (const f of FIELDS) {
    const v = view.fields[f]?.value;
    out[f] = v === null || v === undefined ? "" : String(v);
  }
  if (!out.provider) out.provider = String(view.fields.provider.effective ?? "anthropic");
  return out;
}

/** Fields changed against what the page loaded; "" clears a saved value. */
export function changedValues(view: LlmSettingsView, form: Form): Partial<Record<LlmFieldName, string | null>> {
  const base = formFrom(view);
  const out: Partial<Record<LlmFieldName, string | null>> = {};
  for (const f of FIELDS) {
    if (!view.fields[f] || view.fields[f].locked) continue;
    if ((form[f] ?? "") !== (base[f] ?? "")) out[f] = form[f] ? form[f] : null;
  }
  return out;
}

export function sessionText(session: SsoSession | null | undefined): { text: string; tone: "good" | "warn" | "bad" | "muted" } {
  if (!session) return { text: "Not an SSO profile", tone: "muted" };
  if (session.state === "signed_in") {
    const h = Math.floor(session.seconds_left / 3600);
    const m = Math.floor((session.seconds_left % 3600) / 60);
    return { text: `Signed in, expires in ${h ? `${h} h ` : ""}${m} min`, tone: "good" };
  }
  if (session.state === "expired") return { text: "Session expired: sign in again", tone: "bad" };
  return { text: "Not signed in", tone: "warn" };
}

function FieldRow({
  label,
  field,
  hint,
  onReset,
  children,
}: {
  label: string;
  field?: SettingField;
  hint?: ReactNode;
  onReset?: () => void;
  children: ReactNode;
}) {
  return (
    <div className="grid gap-1.5">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs font-medium text-muted-foreground">{label}</span>
        {field && (
          <span className="flex items-center gap-2 text-[11px] text-muted-foreground">
            {field.locked && <Lock className="size-3" />}
            <span data-testid={`source-${label}`}>{sourceLabel(field)}</span>
            {onReset && field.source === "settings.local.yaml" && (
              <button type="button" onClick={onReset} className="inline-flex items-center gap-1 text-primary hover:underline">
                <RotateCcw className="size-3" /> Reset
              </button>
            )}
          </span>
        )}
      </div>
      {children}
      {field?.locked && <span className="text-[11px] text-muted-foreground">Set by {field.env_var}; change or unset it there, then restart.</span>}
      {hint && !field?.locked && <span className="text-[11px] text-muted-foreground">{hint}</span>}
    </div>
  );
}

function ProviderChoice({ value, onChange, disabled }: { value: string; onChange: (v: string) => void; disabled: boolean }) {
  const options = [
    { value: "bedrock", title: "Amazon Bedrock", body: "Sign in with an AWS profile (SSO). No API key needed.", icon: <Cloud /> },
    { value: "anthropic", title: "Anthropic API", body: "Use an API key from the Anthropic Console.", icon: <KeyRound /> },
  ];
  return (
    <div className="grid gap-3 sm:grid-cols-2" role="radiogroup" aria-label="Provider">
      {options.map((o) => (
        <button
          key={o.value}
          type="button"
          role="radio"
          aria-checked={value === o.value}
          disabled={disabled}
          onClick={() => onChange(o.value)}
          className={cn(
            "flex items-start gap-3 rounded-lg border p-3 text-left transition-colors [&_svg]:size-5",
            value === o.value ? "border-primary bg-info-soft ring-1 ring-primary" : "hover:bg-accent/60",
            disabled && "cursor-not-allowed opacity-60",
          )}
        >
          <span className={value === o.value ? "text-primary" : "text-muted-foreground"}>{o.icon}</span>
          <span>
            <span className="block text-sm font-medium">{o.title}</span>
            <span className="block text-xs text-muted-foreground">{o.body}</span>
          </span>
        </button>
      ))}
    </div>
  );
}

function StatusBadge({ status }: { status: ConnectionStatus }) {
  const pill = aiPill(status);
  return (
    <span className="inline-flex items-center gap-1.5 rounded-full border px-2.5 py-0.5 text-xs font-normal text-muted-foreground">
      <span className={cn("size-1.5 rounded-full", pill.dot)} /> {pill.label.replace("AI: ", "")}
    </span>
  );
}

export function TestSteps({ result }: { result: TestResult }) {
  const names = { sdk: "SDK installed", credentials: "Credentials found", call: "Model replied" };
  const all: ("sdk" | "credentials" | "call")[] = ["sdk", "credentials", "call"];
  return (
    <ol className="space-y-2">
      {all.map((n) => {
        const step = result.steps.find((s) => s.name === n);
        const Icon = !step ? CircleDashed : step.ok ? CheckCircle2 : XCircle;
        return (
          <li key={n} className="flex items-start gap-2.5 text-sm">
            <Icon className={cn("mt-0.5 size-4 shrink-0", !step ? "text-muted-foreground" : step.ok ? "text-success" : "text-danger")} />
            <div>
              <div className="font-medium">{names[n]}</div>
              {step && <div className="text-xs text-muted-foreground">{step.detail}</div>}
              {step?.command && <Mono className="mt-1 block text-xs">{step.command}</Mono>}
            </div>
          </li>
        );
      })}
    </ol>
  );
}

function SsoPanel({ profile, cli, installUrl, onSignedIn }: { profile: AwsProfile; cli: boolean; installUrl: string; onSignedIn: () => void }) {
  const [job, setJob] = useState<SsoJob | null>(null);
  const [error, setError] = useState<string | null>(null);
  const session = sessionText(profile.session);

  useEffect(() => {
    if (!job || job.state !== "running") return;
    const t = setInterval(async () => {
      try {
        const next = await api.ssoJob(job.id);
        setJob(next);
        if (next.state === "succeeded") onSignedIn();
      } catch (e) {
        setError(e instanceof Error ? e.message : String(e));
      }
    }, 1500);
    return () => clearInterval(t);
  }, [job, onSignedIn]);

  const start = async () => {
    setError(null);
    try {
      setJob(await api.ssoLogin(profile.name));
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    }
  };
  const command = `aws sso login --profile ${profile.name}`;

  return (
    <div className="space-y-3 rounded-lg border p-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-2 text-sm">
          <ShieldCheck className="size-4 text-muted-foreground" />
          <span className="font-medium">SSO session</span>
          <Badge tone={session.tone}>{session.text}</Badge>
        </div>
        {cli ? (
          <Button size="sm" variant={profile.session?.state === "signed_in" ? "outline" : "default"} onClick={start} disabled={job?.state === "running"}>
            {job?.state === "running" ? <Loader2 className="animate-spin" /> : <LogIn />}
            {job?.state === "running" ? "Waiting for the browser…" : "Sign in with SSO"}
          </Button>
        ) : null}
      </div>
      {!cli && (
        <div className="space-y-1.5 text-xs text-muted-foreground">
          <div className="flex items-center gap-1.5">
            <Terminal className="size-3.5" /> The AWS CLI was not found on this machine. Sign in from a terminal where it is installed:
          </div>
          <Mono className="block rounded bg-muted px-2 py-1.5 text-xs text-foreground">{command}</Mono>
          <a href={installUrl} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1">
            Install the AWS CLI <ExternalLink className="size-3" />
          </a>
        </div>
      )}
      {job && job.state !== "cli_missing" && (
        <div className="space-y-1 text-xs">
          {job.code && (
            <div>
              Confirm this code in the browser: <Mono className="rounded bg-muted px-1.5 py-0.5 text-sm font-semibold text-foreground">{job.code}</Mono>
            </div>
          )}
          {job.url && (
            <a href={job.url} target="_blank" rel="noreferrer" className="inline-flex items-center gap-1">
              Open the sign-in page <ExternalLink className="size-3" />
            </a>
          )}
          {job.message && <div className={job.state === "succeeded" ? "text-success" : "text-danger"}>{job.message}</div>}
        </div>
      )}
      {job?.state === "cli_missing" && <div className="text-xs text-danger">{job.message}</div>}
      {error && <div className="text-xs text-danger">{error}</div>}
    </div>
  );
}

export function SettingsPage() {
  const qc = useQueryClient();
  const view = useLlmSettings();
  const [form, setForm] = useState<Form | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [test, setTest] = useState<TestResult | null>(null);
  const provider = form?.provider ?? String(view.data?.fields.provider.effective ?? "anthropic");
  const profiles = useAwsProfiles(provider === "bedrock");

  useEffect(() => {
    if (view.data && form === null) setForm(formFrom(view.data));
  }, [view.data, form]);

  const changes = useMemo(() => (view.data && form ? changedValues(view.data, form) : {}), [view.data, form]);
  const dirty = Object.keys(changes).length > 0;

  if (view.error) return <ErrorState error={view.error} />;
  if (!view.data || !form) return <PageSkeleton />;
  const v = view.data;
  const f = v.fields;
  const editable = v.editable;
  const defaults = v.defaults.model_id;
  const profileList = profiles.data?.profiles ?? [];
  const profileName = form.aws_profile || String(f.aws_profile.effective ?? "");
  const profile = profileList.find((p) => p.name === profileName);

  const refresh = (next?: LlmSettingsView) => {
    if (next) {
      qc.setQueryData(["settings", "llm"], next);
      setForm(formFrom(next));
    }
    qc.invalidateQueries({ queryKey: ["settings"] });
  };

  const run = async (label: string, fn: () => Promise<void>) => {
    setBusy(label);
    setError(null);
    setSaved(false);
    try {
      await fn();
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(null);
    }
  };

  const set = (field: LlmFieldName, value: string) => setForm((cur) => ({ ...(cur ?? {}), [field]: value }));
  const switchProvider = (next: string) =>
    setForm((cur) => {
      const c = { ...(cur ?? {}) };
      const model = c.model_id || "";
      // A model id that is the other provider's default would not work here: use this provider's default.
      if (!model || Object.values(defaults).includes(model)) c.model_id = defaults[next] ?? "";
      c.provider = next;
      return c;
    });

  const save = () => run("save", async () => {
    refresh(await api.saveLlmSettings(changes));
    setSaved(true);
  });
  const resetField = (field: LlmFieldName) => run("reset", async () => refresh(await api.resetLlmSetting(field)));
  const saveKey = (value: string | null) =>
    run("key", async () => {
      refresh(await api.saveApiKey(value));
      setApiKey("");
    });
  const testNow = () =>
    run("test", async () => {
      const result = await api.testLlm(dirty ? (changes as Record<string, string | null>) : undefined);
      setTest(result);
      qc.invalidateQueries({ queryKey: ["settings", "llm"] });
    });

  return (
    <div className="max-w-5xl space-y-6">
      <PageHeader
        eyebrow="Settings"
        title={
          <>
            LLM connection <StatusBadge status={v.status} />
          </>
        }
        description="How PRISM reaches Claude for AI drafting. Saved to settings.local.yaml on this machine (gitignored); environment variables still win."
        actions={
          <>
            <Button variant="outline" onClick={testNow} disabled={busy !== null}>
              {busy === "test" ? <Loader2 className="animate-spin" /> : <PlugZap />} Test connection
            </Button>
            <Button onClick={save} disabled={!editable || !dirty || busy !== null}>
              {busy === "save" ? <Loader2 className="animate-spin" /> : <Save />} Save
            </Button>
          </>
        }
      />

      {!editable && (
        <Callout tone="info" icon={<Lock />} title="Read-only here">
          settings.ui_editable is false in config.yaml, so these settings are managed elsewhere.
        </Callout>
      )}
      {error && <ErrorState error={error} />}
      {saved && !error && (
        <Callout tone="good" icon={<CheckCircle2 />} title="Saved">
          The next AI call uses these settings; no restart needed. Test the connection to check them.
        </Callout>
      )}
      {v.status.state === "sso_expired" && (
        <Callout tone="warn" icon={<ShieldCheck />} title="AWS sign-in needed">
          {v.status.message}
        </Callout>
      )}

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Provider</CardTitle>
            <CardDescription>Bedrock is for organisations that reach Claude through AWS; Anthropic is for an API key.</CardDescription>
          </div>
          <span className="text-[11px] text-muted-foreground">{sourceLabel(f.provider)}</span>
        </CardHeader>
        <CardContent>
          <ProviderChoice value={provider} onChange={switchProvider} disabled={!editable || f.provider.locked} />
        </CardContent>
      </Card>

      {provider === "bedrock" ? (
        <Card>
          <CardHeader>
            <div>
              <CardTitle>AWS profile and region</CardTitle>
              <CardDescription>
                Pick a profile from your AWS config. PRISM stores only the profile name; credentials stay in the AWS files and SSO cache.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="space-y-5">
            <div className="grid gap-4 md:grid-cols-2">
              <FieldRow label="AWS profile" field={f.aws_profile} onReset={() => resetField("aws_profile")} hint={`Or set ${v.aws_profile_env} in .env`}>
                <Input
                  list="aws-profiles"
                  value={form.aws_profile ?? ""}
                  placeholder={profileList.length ? "Choose or type a profile" : "No profiles found: type a name"}
                  onChange={(e) => set("aws_profile", e.target.value)}
                  disabled={!editable || f.aws_profile.locked}
                  aria-label="AWS profile"
                />
                <datalist id="aws-profiles">
                  {profileList.map((p) => (
                    <option key={p.name} value={p.name}>
                      {p.kind === "sso" ? "SSO" : p.kind}
                    </option>
                  ))}
                </datalist>
              </FieldRow>
              <FieldRow
                label="Region"
                field={f.region}
                onReset={() => resetField("region")}
                hint={profile?.region ? `Leave empty to use the profile's region (${profile.region})` : "Required when the profile has no region"}
              >
                <Input
                  list="aws-regions"
                  value={form.region ?? ""}
                  placeholder={profile?.region ?? "eu-west-1"}
                  onChange={(e) => set("region", e.target.value)}
                  disabled={!editable || f.region.locked}
                  aria-label="Region"
                />
                <datalist id="aws-regions">
                  {v.options.regions.map((r) => (
                    <option key={r} value={r} />
                  ))}
                </datalist>
              </FieldRow>
            </div>

            {profileList.length > 0 && (
              <div className="flex flex-wrap gap-2">
                {profileList.map((p) => (
                  <button
                    key={p.name}
                    type="button"
                    disabled={!editable || f.aws_profile.locked}
                    onClick={() => set("aws_profile", p.name)}
                    className={cn(
                      "inline-flex items-center gap-1.5 rounded-full border px-2.5 py-1 text-xs",
                      p.name === profileName ? "border-primary bg-info-soft text-foreground" : "text-muted-foreground hover:bg-accent",
                    )}
                  >
                    <span className="font-mono">{p.name}</span>
                    {p.kind === "sso" && <Badge tone="info">SSO</Badge>}
                  </button>
                ))}
              </div>
            )}

            {profileName && !profile && profiles.data && (
              <Callout tone="warn" icon={<Terminal />} title={`Profile ${profileName} is not in your AWS config`}>
                Create it with <Mono className="text-xs">aws configure sso</Mono>, then pick it here.
              </Callout>
            )}
            {!profileName && profiles.data && profileList.length === 0 && (
              <Callout tone="info" icon={<Terminal />} title="No AWS profiles found on this machine">
                Run <Mono className="text-xs">aws configure sso</Mono> with your organisation's SSO start URL, then reload this page.
              </Callout>
            )}

            {profile && (
              <div className="grid gap-3 rounded-lg bg-muted/50 p-3 text-xs sm:grid-cols-4">
                <div>
                  <div className="text-muted-foreground">Kind</div>
                  <div className="font-medium">{profile.kind === "sso" ? "SSO" : profile.kind}</div>
                </div>
                <div>
                  <div className="text-muted-foreground">Profile region</div>
                  <div className="font-mono">{profile.region ?? "—"}</div>
                </div>
                <div>
                  <div className="text-muted-foreground">Account</div>
                  <div className="font-mono">{profile.account ?? "—"}</div>
                </div>
                <div>
                  <div className="text-muted-foreground">Role</div>
                  <div className="font-mono">{profile.role_name ?? "—"}</div>
                </div>
              </div>
            )}
            {profile?.kind === "sso" && (
              <SsoPanel
                profile={profile}
                cli={profiles.data?.aws_cli ?? false}
                installUrl={profiles.data?.install_url ?? ""}
                onSignedIn={() => qc.invalidateQueries({ queryKey: ["settings"] })}
              />
            )}
          </CardContent>
        </Card>
      ) : (
        <Card>
          <CardHeader>
            <div>
              <CardTitle>API key</CardTitle>
              <CardDescription>Written to .env as {v.api_key.env_var}. It is never shown again; only its last four characters.</CardDescription>
            </div>
            <Badge tone={v.api_key.set ? "good" : "warn"}>
              {v.api_key.set ? `Set, ends in …${v.api_key.last4 ?? ""}` : "Not set"}
            </Badge>
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="flex flex-col gap-2 sm:flex-row">
              <Input
                type="password"
                autoComplete="off"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder={v.api_key.set ? "Enter a new key to replace it" : "sk-ant-…"}
                disabled={!editable || v.api_key.source?.startsWith("env:")}
                aria-label="API key"
              />
              <Button onClick={() => saveKey(apiKey)} disabled={!editable || !apiKey.trim() || busy !== null}>
                <KeyRound /> Save key
              </Button>
              {v.api_key.set && v.api_key.source === ".env" && (
                <Button variant="outline" onClick={() => saveKey(null)} disabled={!editable || busy !== null}>
                  Remove
                </Button>
              )}
            </div>
            {v.api_key.source?.startsWith("env:") && <SystemKeyNote envVar={v.api_key.env_var} last4={v.api_key.last4} fileLast4={v.api_key.file_last4 ?? null} />}
            <div className="flex flex-wrap items-center gap-2">
              <Button variant="outline" size="sm" onClick={testNow} disabled={busy !== null}>
                {busy === "test" ? <Loader2 className="animate-spin" /> : <PlugZap />} Test connection
              </Button>
              <span className="text-xs text-muted-foreground">Sends one short message with this key to check that the AI answers.</span>
            </div>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <div>
            <CardTitle>Model</CardTitle>
            <CardDescription>
              {provider === "bedrock"
                ? "Bedrock model ids can differ by region and account (for example an inference profile id)."
                : "The Claude model used for drafting."}
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="grid gap-4 md:grid-cols-2">
          <FieldRow label="Model id" field={f.model_id} onReset={() => resetField("model_id")} hint={`Default: ${defaults[provider]}`}>
            <Input
              className="font-mono text-xs"
              value={form.model_id ?? ""}
              placeholder={defaults[provider]}
              onChange={(e) => set("model_id", e.target.value)}
              disabled={!editable || f.model_id.locked}
              aria-label="Model id"
            />
          </FieldRow>
          <FieldRow label="Effort" field={f.effort} onReset={() => resetField("effort")} hint="Low keeps the wizard's AI draft quick">
            <NativeSelect value={form.effort || "low"} onChange={(e) => set("effort", e.target.value)} disabled={!editable} aria-label="Effort">
              {v.options.effort.map((e) => (
                <option key={e} value={e}>{e}</option>
              ))}
            </NativeSelect>
          </FieldRow>
          <FieldRow label="Timeout (seconds)" field={f.timeout_seconds} onReset={() => resetField("timeout_seconds")} hint="For one AI answer. A long answer, such as a model build, can take up to twice this time">
            <Input
              type="number"
              min={5}
              max={900}
              value={form.timeout_seconds ?? ""}
              placeholder={String(v.defaults.timeout_seconds)}
              onChange={(e) => set("timeout_seconds", e.target.value)}
              disabled={!editable}
              aria-label="Timeout"
            />
          </FieldRow>
          {provider === "bedrock" && (
            <FieldRow label="Bedrock endpoint" field={f.bedrock_api} onReset={() => resetField("bedrock_api")} hint="Try InvokeModel if the model is not found">
              <NativeSelect value={form.bedrock_api || "mantle"} onChange={(e) => set("bedrock_api", e.target.value)} disabled={!editable} aria-label="Bedrock endpoint">
                <option value="mantle">Messages API endpoint</option>
                <option value="invoke">InvokeModel (bedrock-runtime)</option>
              </NativeSelect>
            </FieldRow>
          )}
        </CardContent>
      </Card>

      {f.light_model_id && f.light_steps && (
        <Card>
          <CardHeader>
            <div>
              <CardTitle>Small model for light steps</CardTitle>
              <CardDescription>
                Simple steps, such as suggested checks and the review, can use a smaller model. It costs much less
                and answers faster. If it fails, PRISM uses the main model for that step.
              </CardDescription>
            </div>
          </CardHeader>
          <CardContent className="grid gap-4 md:grid-cols-2">
            <FieldRow
              label="Small model id"
              field={f.light_model_id}
              onReset={() => resetField("light_model_id")}
              hint={`Default: ${v.defaults.light_model_id?.[provider] ?? ""}. Write none to use the main model for every step.`}
            >
              <Input
                className="font-mono text-xs"
                value={form.light_model_id ?? ""}
                placeholder={v.defaults.light_model_id?.[provider] ?? ""}
                onChange={(e) => set("light_model_id", e.target.value)}
                disabled={!editable || f.light_model_id.locked}
                aria-label="Small model id"
              />
            </FieldRow>
            <FieldRow label="Steps that use it" field={f.light_steps} onReset={() => resetField("light_steps")} hint="The other steps use the main model.">
              <div className="grid grid-cols-2 gap-1 text-sm">
                {(v.steps ?? []).map((step) => {
                  const picked = lightSteps(v, form);
                  const on = picked.includes(step.id);
                  return (
                    <label key={step.id} className="flex items-center gap-2">
                      <Checkbox
                        checked={on}
                        disabled={!editable}
                        aria-label={`Small model for ${step.label}`}
                        onChange={() => {
                          const next = on ? picked.filter((x) => x !== step.id) : [...picked, step.id];
                          set("light_steps", next.length ? next.join(",") : "none");
                        }}
                      />
                      {step.label}
                    </label>
                  );
                })}
              </div>
            </FieldRow>
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="flex items-center gap-2">
              <Sparkles className="size-4 text-primary" /> Connection test
            </CardTitle>
            <CardDescription>
              {dirty ? "Tests the values on this page before you save them." : "Checks the SDK, the credentials, then makes one small call."}
            </CardDescription>
          </div>
          <Button size="sm" variant="outline" onClick={testNow} disabled={busy !== null}>
            {busy === "test" ? <Loader2 className="animate-spin" /> : <PlugZap />} Test connection
          </Button>
        </CardHeader>
        <CardContent>
          {test ? (
            <TestSteps result={test} />
          ) : v.last_test ? (
            <div className="text-sm text-muted-foreground">
              Last test {v.last_test.ok ? "passed" : "failed"} at {new Date(v.last_test.time).toLocaleString()} ({v.last_test.provider} ·{" "}
              <Mono className="text-xs">{v.last_test.model}</Mono>){v.last_test.message && !v.last_test.ok ? `: ${v.last_test.message}` : ""}
            </div>
          ) : (
            <div className="text-sm text-muted-foreground">Not tested yet.</div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

/** The key in use comes from the computer's own environment variable, which wins over .env and this page. */
function SystemKeyNote({ envVar, last4, fileLast4 }: { envVar: string; last4: string | null; fileLast4: string | null }) {
  return (
    <div role="note" aria-label="Key from the system" className="space-y-1.5 rounded-md border border-warning/30 bg-warning-soft p-3 text-xs">
      <div className="font-medium">This key comes from your computer, not from this page.</div>
      <p>
        Your computer has an environment variable named <code>{envVar}</code>
        {last4 ? <> (the key ending …{last4})</> : null}. It always wins over the key saved here in the .env file
        {fileLast4 ? <> (the key ending …{fileLast4}, not used now)</> : null}. That is why the box is locked.
      </p>
      <p>To use a key from this page, remove the variable, then start PRISM again from a new terminal:</p>
      <ul className="list-disc space-y-0.5 pl-5">
        <li>
          Windows: open Start, search for <strong>Edit environment variables for your account</strong>, select <code>{envVar}</code> and press Delete. Or run in
          PowerShell: <code>[Environment]::SetEnvironmentVariable("{envVar}", $null, "User")</code>
        </li>
        <li>
          Mac or Linux: remove the <code>export {envVar}=…</code> line from your shell profile (for example ~/.zshrc), then run <code>unset {envVar}</code>
        </li>
      </ul>
      <p>Or put the right key in that variable instead. Then press Test connection.</p>
    </div>
  );
}
