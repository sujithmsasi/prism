import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { CheckCircle2, Copy, Database, DatabaseZap, FileBox, Link2, PackageX } from "lucide-react";
import { api, type ConnectionPayload, type DbDetails, type DbType } from "@/api";
import { Mono } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Label, NativeSelect } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { cn } from "@/lib/utils";

/** Form state for one database connection (D53). "sample" is the local SQLite demo database. */
export interface ConnForm {
  mode: "sample" | "details" | "url";
  db_type: string;
  host: string;
  port: string;
  database: string;
  auth: string;
  username: string;
  password: string;
  options: Record<string, string>;
  url: string;
  password_set: boolean;
}

export const SAMPLE = "sample";

export function emptyForm(saved?: DbDetails | null, isSample = true): ConnForm {
  if (saved) {
    return {
      mode: "details", db_type: saved.db_type, host: saved.host, port: saved.port ? String(saved.port) : "", database: saved.database,
      auth: saved.auth, username: saved.username, password: "", options: { ...saved.options }, url: "", password_set: saved.password_set,
    };
  }
  return {
    mode: isSample ? "sample" : "details", db_type: "sqlserver", host: "", port: "", database: "", auth: "", username: "", password: "",
    options: {}, url: "", password_set: false,
  };
}

/** Switch database type: reset sign-in and options to that type's defaults, keep host and names. */
export function pickType(form: ConnForm, t: DbType): ConnForm {
  return {
    ...form, mode: "details", db_type: t.name, auth: t.auth[0]?.name ?? "", port: "", password: "", password_set: false,
    options: Object.fromEntries(t.options.filter((o) => o.default).map((o) => [o.name, o.default])),
  };
}

export function authOf(form: ConnForm, types: DbType[]) {
  const t = types.find((x) => x.name === form.db_type);
  return t?.auth.find((a) => a.name === form.auth) ?? t?.auth[0];
}

/** What is missing before the form can be tested or saved; empty means ready. */
export function missing(form: ConnForm, types: DbType[]): string[] {
  if (form.mode === "sample") return [];
  if (form.mode === "url") return form.url.trim() ? [] : ["connection URL"];
  const t = types.find((x) => x.name === form.db_type);
  if (!t) return ["database type"];
  if (t.file_based) return form.database.trim() ? [] : ["file path"];
  const a = authOf(form, types);
  const out: string[] = [];
  if (!form.host.trim()) out.push("host");
  if (t.name === "oracle" && !form.database.trim()) out.push("service name");
  if (a?.needs_user && !form.username.trim()) out.push("user name");
  if (a?.needs_password && !form.password && !form.password_set) out.push("password");
  return out;
}

export function toPayload(form: ConnForm, types: DbType[]): ConnectionPayload {
  if (form.mode === "sample") return { use_sample: true };
  if (form.mode === "url") return { url: form.url.trim() };
  const a = authOf(form, types);
  return {
    details: {
      db_type: form.db_type, host: form.host.trim(), port: form.port.trim() ? Number(form.port) : null, database: form.database.trim(),
      auth: a?.name ?? form.auth, username: a?.needs_user ? form.username.trim() : "", password: a?.needs_password ? form.password : "",
      options: form.options,
    },
  };
}

export function useDatabaseTypes() {
  return useQuery({ queryKey: ["connectors", "database-types"], queryFn: api.databaseTypes, staleTime: 60_000 });
}

function TypeCard({ active, onClick, icon, title, sub }: { active: boolean; onClick: () => void; icon: React.ReactNode; title: string; sub: React.ReactNode }) {
  return (
    <button
      type="button"
      onClick={onClick}
      aria-pressed={active}
      className={cn(
        "flex min-w-0 flex-col items-start gap-1 rounded-lg border bg-card px-3 py-2.5 text-left transition-colors hover:border-primary/50",
        active && "border-primary bg-info-soft ring-1 ring-primary/40",
      )}
    >
      <span className="flex items-center gap-2 text-sm font-medium [&_svg]:size-4 [&_svg]:text-primary">
        {icon}
        {title}
      </span>
      <span className="text-xs text-muted-foreground">{sub}</span>
    </button>
  );
}

function DriverPanel({ t }: { t: DbType }) {
  const [copied, setCopied] = useState(false);
  if (!t.install) return t.note ? <p className="text-xs text-muted-foreground">{t.note}</p> : null;
  return (
    <div className={cn("rounded-md border px-3 py-2 text-xs", t.installed ? "border-success/30 bg-success-soft" : "border-warning/30 bg-warning-soft")}>
      <div className="flex flex-wrap items-center gap-2">
        {t.installed ? <CheckCircle2 className="size-4 text-success" /> : <PackageX className="size-4 text-warning" />}
        <span className="font-medium">
          Python library <Mono className="text-xs">{t.package}</Mono> {t.installed ? "is installed" : "is not installed yet"}
        </span>
        {!t.installed && (
          <>
            <Mono className="rounded bg-card px-1.5 py-0.5 text-xs">{t.install}</Mono>
            <Button
              type="button"
              variant="ghost"
              size="sm"
              className="h-6 px-2"
              onClick={() => {
                navigator.clipboard?.writeText(t.install ?? "").catch(() => undefined);
                setCopied(true);
              }}
            >
              <Copy /> {copied ? "Copied" : "Copy"}
            </Button>
          </>
        )}
      </div>
      {t.note && <div className="mt-1 text-muted-foreground">{t.note}</div>}
      {!t.installed && <div className="mt-1 text-muted-foreground">Run it in PowerShell in the PRISM folder, no admin rights needed, then restart PRISM.</div>}
    </div>
  );
}

/** Database type cards, then the fields that type needs: host, port, database, sign-in, options. */
export function ConnectionFields({ form, onChange, allowSample = true }: { form: ConnForm; onChange: (f: ConnForm) => void; allowSample?: boolean }) {
  const types = useDatabaseTypes();
  if (!types.data) return <Skeleton className="h-40" />;
  const all = types.data;
  const t = all.find((x) => x.name === form.db_type);
  const a = authOf(form, all);
  const set = (patch: Partial<ConnForm>) => onChange({ ...form, ...patch });
  const id = (n: string) => `conn-${n}`;

  return (
    <div className="space-y-4">
      <div>
        <Label>Database type</Label>
        <div className="mt-1.5 grid grid-cols-2 gap-2 md:grid-cols-4">
          {allowSample && (
            <TypeCard
              active={form.mode === "sample"}
              onClick={() => set({ mode: "sample" })}
              icon={<DatabaseZap />}
              title="Sample database"
              sub="Synthetic finance tables, no server"
            />
          )}
          {all.map((x) => (
            <TypeCard
              key={x.name}
              active={form.mode === "details" && form.db_type === x.name}
              onClick={() => onChange(pickType(form, x))}
              icon={x.file_based ? <FileBox /> : <Database />}
              title={x.label}
              sub={
                x.install ? (
                  x.installed ? (
                    <span className="text-success">{x.package} installed</span>
                  ) : (
                    <span>needs {x.package}</span>
                  )
                ) : (
                  "built in"
                )
              }
            />
          ))}
        </div>
      </div>

      {form.mode === "details" && t && (
        <div className="space-y-3 rounded-lg border bg-muted/30 p-3">
          <DriverPanel t={t} />
          {t.file_based ? (
            <div className="space-y-1">
              <Label htmlFor={id("path")}>{t.database_label}</Label>
              <Input
                id={id("path")}
                className="font-mono"
                value={form.database}
                onChange={(e) => set({ database: e.target.value })}
                placeholder="data/finance.db (relative to the PRISM folder) or C:\path\to\file.db"
              />
            </div>
          ) : (
            <>
              <div className="grid gap-3 md:grid-cols-[minmax(0,1fr)_120px_minmax(0,1fr)]">
                <div className="space-y-1">
                  <Label htmlFor={id("host")}>Host</Label>
                  <Input
                    id={id("host")}
                    className="font-mono"
                    value={form.host}
                    onChange={(e) => set({ host: e.target.value })}
                    placeholder={t.name === "sqlserver" ? "server.example.internal or server\\INSTANCE" : "db.example.internal"}
                  />
                </div>
                <div className="space-y-1">
                  <Label htmlFor={id("port")}>Port</Label>
                  <Input id={id("port")} inputMode="numeric" className="font-mono" value={form.port} onChange={(e) => set({ port: e.target.value.replace(/\D/g, "") })} placeholder={t.default_port ? String(t.default_port) : ""} />
                </div>
                <div className="space-y-1">
                  <Label htmlFor={id("db")}>{t.database_label}</Label>
                  <Input id={id("db")} className="font-mono" value={form.database} onChange={(e) => set({ database: e.target.value })} />
                </div>
              </div>
              <div className="space-y-1">
                <Label htmlFor={id("auth")}>Sign-in</Label>
                <NativeSelect id={id("auth")} value={a?.name ?? ""} onChange={(e) => set({ auth: e.target.value })}>
                  {t.auth.map((m) => (
                    <option key={m.name} value={m.name}>
                      {m.label}
                    </option>
                  ))}
                </NativeSelect>
                {a?.hint && <p className="text-xs text-muted-foreground">{a.hint}</p>}
              </div>
              {(a?.needs_user || a?.needs_password) && (
                <div className="grid gap-3 md:grid-cols-2">
                  {a?.needs_user && (
                    <div className="space-y-1">
                      <Label htmlFor={id("user")}>User name</Label>
                      <Input id={id("user")} autoComplete="off" value={form.username} onChange={(e) => set({ username: e.target.value })} />
                    </div>
                  )}
                  {a?.needs_password && (
                    <div className="space-y-1">
                      <Label htmlFor={id("pw")}>Password</Label>
                      <Input
                        id={id("pw")}
                        type="password"
                        autoComplete="new-password"
                        value={form.password}
                        onChange={(e) => set({ password: e.target.value })}
                        placeholder={form.password_set ? "Saved. Leave blank to keep it" : ""}
                      />
                    </div>
                  )}
                </div>
              )}
              {t.options.length > 0 && (
                <div className="grid gap-3 md:grid-cols-3">
                  {t.options.map((o) => (
                    <div key={o.name} className="space-y-1">
                      <Label htmlFor={id(o.name)}>{o.label}</Label>
                      {o.choices.length ? (
                        <NativeSelect
                          id={id(o.name)}
                          value={form.options[o.name] ?? o.default}
                          onChange={(e) => set({ options: { ...form.options, [o.name]: e.target.value } })}
                        >
                          {o.choices.map((c) => (
                            <option key={c} value={c}>
                              {c}
                            </option>
                          ))}
                        </NativeSelect>
                      ) : (
                        <Input
                          id={id(o.name)}
                          className="font-mono"
                          value={form.options[o.name] ?? ""}
                          onChange={(e) => set({ options: { ...form.options, [o.name]: e.target.value } })}
                        />
                      )}
                      {o.hint && <p className="text-xs text-muted-foreground">{o.hint}</p>}
                    </div>
                  ))}
                </div>
              )}
            </>
          )}
          <p className="text-xs text-muted-foreground">
            Saved to <Mono className="text-xs">.env</Mono> on this machine only. Passwords are never shown again or written to a spec.
          </p>
        </div>
      )}

      {form.mode === "url" ? (
        <div className="space-y-1">
          <Label htmlFor={id("url")}>Connection URL</Label>
          <Input
            id={id("url")}
            type="password"
            autoComplete="off"
            className="font-mono"
            value={form.url}
            onChange={(e) => set({ url: e.target.value })}
            placeholder="odbc:DSN=finance;UID=reader;PWD=…  or  postgresql://user:pass@host:5432/db"
          />
          <button type="button" className="text-xs text-primary hover:underline" onClick={() => set({ mode: "details" })}>
            Back to the form
          </button>
        </div>
      ) : (
        <button type="button" className="inline-flex items-center gap-1 text-xs text-muted-foreground hover:text-primary" onClick={() => set({ mode: "url" })}>
          <Link2 className="size-3" /> Enter a connection URL instead (ODBC DSN or other drivers)
        </button>
      )}
    </div>
  );
}

export function TypeBadge({ dbType }: { dbType: string | undefined }) {
  const types = useDatabaseTypes();
  const t = types.data?.find((x) => x.name === dbType);
  return t ? <Badge tone="muted">{t.label}</Badge> : null;
}
