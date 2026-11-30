import { useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ArrowRight, Boxes, KeyRound, Loader2, ShieldCheck, Sparkles, Workflow } from "lucide-react";
import { BRAND } from "@/brand";
import { Button } from "@/components/ui/button";
import { Input, Label } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { initials, ROLE_LABEL, useAuthConfig, workspaceApi, type User } from "@/workspace";

const FEATURES = [
  { icon: Workflow, title: "One spec per source object", text: "Ingestion, tests and loading from landing to base, all from one reviewed YAML spec." },
  { icon: ShieldCheck, title: "Checked before the lake", text: "Schema changes and failed tests stop a batch at staging, with a clear decision to make." },
  { icon: Sparkles, title: "AI drafts, people approve", text: "An agent drafts specs and rules from a sample; nothing runs until a person publishes it." },
];

function BrandMark({ className }: { className?: string }) {
  return (
    <span className={cn("grid place-items-center rounded-xl bg-gradient-to-br from-primary to-violet-500 text-white shadow-sm", className)}>
      <svg viewBox="0 0 24 24" className="size-1/2" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden>
        <path d="M12 3 3 19h18L12 3Z" strokeLinejoin="round" />
        <path d="M12 3v16" strokeLinecap="round" opacity=".6" />
      </svg>
    </span>
  );
}

function UserChip({ user, selected, onPick }: { user: User; selected: boolean; onPick: () => void }) {
  return (
    <button
      type="button"
      onClick={onPick}
      aria-pressed={selected}
      className={cn(
        "flex items-center gap-2.5 rounded-lg border bg-card px-2.5 py-2 text-left text-sm transition-colors hover:bg-accent/60",
        selected && "border-primary ring-2 ring-primary/20",
      )}
    >
      <span className="grid size-7 shrink-0 place-items-center rounded-full bg-muted text-[11px] font-semibold">{initials(user.name)}</span>
      <span className="min-w-0">
        <span className="block truncate font-medium leading-tight">{user.name}</span>
        <span className="block text-[11px] text-muted-foreground">{ROLE_LABEL[user.role]}</span>
      </span>
    </button>
  );
}

export function LoginPage() {
  const config = useAuthConfig();
  const qc = useQueryClient();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      await workspaceApi.login(username, password);
      await qc.resetQueries({ queryKey: ["auth", "me"] });
    } catch (err) {
      const msg = err instanceof Error ? err.message.replace(/^\d+: /, "") : String(err);
      setError(msg.includes("Failed to fetch") ? 'Cannot reach the PRISM API. Is "python -m prism serve" running?' : msg);
    } finally {
      setBusy(false);
    }
  };

  const users = config.data?.users ?? [];
  return (
    <div className="grid min-h-screen bg-background lg:grid-cols-[1.05fr_1fr]">
      <aside className="relative hidden overflow-hidden bg-gradient-to-br from-[#1e1b4b] via-[#312e81] to-[#4c1d95] p-12 text-white lg:flex lg:flex-col">
        <div className="pointer-events-none absolute -right-24 -top-24 size-96 rounded-full bg-violet-400/20 blur-3xl" />
        <div className="pointer-events-none absolute -bottom-32 -left-16 size-96 rounded-full bg-indigo-400/20 blur-3xl" />
        <div className="relative flex items-center gap-3">
          <BrandMark className="size-10" />
          <div>
            <div className="text-lg font-semibold tracking-wide">{BRAND.name}</div>
            <div className="text-xs text-white/70">{BRAND.expansion}</div>
          </div>
        </div>
        <div className="relative mt-auto max-w-lg space-y-8">
          <h2 className="text-3xl font-semibold leading-tight tracking-tight">
            {BRAND.tagline.lead} <span className="text-violet-200">{BRAND.tagline.highlight}</span>
          </h2>
          <ul className="space-y-5">
            {FEATURES.map((f) => (
              <li key={f.title} className="flex gap-3.5">
                <span className="grid size-9 shrink-0 place-items-center rounded-lg bg-white/10 ring-1 ring-white/15">
                  <f.icon className="size-4" />
                </span>
                <span>
                  <span className="block text-sm font-medium">{f.title}</span>
                  <span className="block text-sm text-white/70">{f.text}</span>
                </span>
              </li>
            ))}
          </ul>
        </div>
        <div className="relative mt-12 flex items-center gap-2 text-xs text-white/60">
          <Boxes className="size-3.5" /> Landing → staging → datalake → base, on Iceberg
        </div>
      </aside>

      <main className="flex items-center justify-center px-4 py-10 sm:px-8">
        <div className="w-full max-w-md space-y-7">
          <div className="flex items-center gap-3 lg:hidden">
            <BrandMark className="size-9" />
            <span className="leading-tight">
              <span className="block text-lg font-semibold">{BRAND.name}</span>
              <span className="block text-xs text-muted-foreground">{BRAND.expansion}</span>
            </span>
          </div>
          <div className="space-y-1.5">
            <h1 className="text-2xl font-semibold tracking-tight">Sign in</h1>
            <p className="text-sm text-muted-foreground">Welcome back. Sign in to manage domains, specs and pipeline runs.</p>
          </div>

          <form onSubmit={submit} className="space-y-4" aria-label="Sign in">
            {users.length > 0 && (
              <div className="space-y-1.5">
                <Label>Demo users</Label>
                <div className="grid grid-cols-2 gap-2">
                  {users.map((u) => (
                    <UserChip key={u.username} user={u} selected={username === u.username} onPick={() => setUsername(u.username)} />
                  ))}
                </div>
              </div>
            )}
            <div className="space-y-1.5">
              <Label htmlFor="username">Username</Label>
              <Input id="username" autoComplete="username" className="h-9" value={username} onChange={(e) => setUsername(e.target.value)} autoFocus />
            </div>
            <div className="space-y-1.5">
              <Label htmlFor="password">Password</Label>
              <Input
                id="password"
                type="password"
                autoComplete="current-password"
                className="h-9"
                value={password}
                onChange={(e) => setPassword(e.target.value)}
              />
              {config.data?.password_hint && (
                <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  <KeyRound className="size-3.5" /> Demo password: <code className="rounded bg-muted px-1 font-mono">{config.data.password_hint}</code>
                </p>
              )}
            </div>
            {error && (
              <div role="alert" className="rounded-md border border-danger/30 bg-danger-soft px-3 py-2 text-sm text-danger">
                {error}
              </div>
            )}
            <Button type="submit" className="w-full" disabled={busy || !username || !password}>
              {busy ? <Loader2 className="animate-spin" /> : <ArrowRight />} Sign in
            </Button>
          </form>

          <div className="flex items-center gap-3 text-xs text-muted-foreground">
            <span className="h-px flex-1 bg-border" /> or <span className="h-px flex-1 bg-border" />
          </div>
          <Button variant="outline" className="w-full" disabled title={config.data?.sso.message}>
            <ShieldCheck /> {config.data?.sso.label ?? "Single sign-on (SSO)"}
          </Button>
          <p className="-mt-4 text-center text-xs text-muted-foreground">{config.data?.sso.message ?? ""}</p>

          <p className="border-t pt-5 text-center text-xs text-muted-foreground">Demo environment · synthetic data only</p>
        </div>
      </main>
    </div>
  );
}
