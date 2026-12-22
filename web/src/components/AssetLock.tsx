// Asset locks (D171): who may change this ingestion object, model, run group or workflow, shown at the top of its
// page. Core refuses every change from anyone else; this card says why and what to do instead.
import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { History, LockKeyhole, LockKeyholeOpen, Send, UserRoundCog } from "lucide-react";
import { request } from "@/api";
import { Callout, ErrorState } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Input, NativeSelect } from "@/components/ui/input";
import { formatTime } from "@/format";
import { href } from "@/router";

export type AssetKind = "object" | "model" | "run_group" | "workflow";

export interface AssetLockInfo {
  kind: AssetKind;
  domain: string;
  name: string;
  /** Null while a request holds the lock and no engineer is named. */
  owner: string | null;
  reason: "new" | "request" | "opened";
  request: string | null;
  since: string;
  by: string;
  note?: string;
}

export interface LockEvent {
  event: "locked" | "released" | "handed_over";
  by: string;
  time: string;
  note?: string;
  owner?: string;
  previous?: string;
  request?: string;
}

export interface AssetLockView {
  enforced: boolean;
  published: boolean;
  lock: AssetLockInfo | null;
  can_edit: boolean;
  why: string | null;
  history: LockEvent[];
  can_open: boolean;
  can_hand_over: boolean;
  can_release: boolean;
  builders: string[];
  lead?: string;
}

const base = (d: string, kind: AssetKind, name: string) =>
  `/api/domains/${encodeURIComponent(d)}/locks/${kind}/${encodeURIComponent(name)}`;
const post = (body: unknown) => ({ method: "POST", body: JSON.stringify(body) });

export const locksApi = {
  get: (d: string, kind: AssetKind, name: string) => request<AssetLockView>(base(d, kind, name)),
  open: (d: string, kind: AssetKind, name: string, engineer: string, reason: string) =>
    request<AssetLockView>(`${base(d, kind, name)}/open`, post({ engineer, reason })),
  handOver: (d: string, kind: AssetKind, name: string, to: string) =>
    request<AssetLockView>(`${base(d, kind, name)}/hand-over`, post({ to })),
  release: (d: string, kind: AssetKind, name: string, reason: string) =>
    request<AssetLockView>(`${base(d, kind, name)}/release`, post({ reason })),
};

export const lockKey = (d: string, kind: AssetKind, name: string) => ["locks", d, kind, name];

const EVENT_TEXT: Record<LockEvent["event"], (e: LockEvent) => string> = {
  locked: (e) => `Locked to ${e.owner ?? e.request ?? "a request"}${e.request && e.owner ? ` for ${e.request}` : ""}`,
  handed_over: (e) => `Handed over from ${e.previous ?? "no one"} to ${e.owner ?? "no one"}`,
  released: () => "Lock released",
};

function PickAndSay({ label, main, people, reasonLabel, onSubmit }: {
  label: string;
  /** The next step for this person, so it shows as the main button. */
  main?: boolean;
  people?: string[];
  reasonLabel?: string;
  onSubmit: (person: string, reason: string) => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [person, setPerson] = useState(people?.[0] ?? "");
  const [reason, setReason] = useState("");
  if (!open) {
    return (
      <Button size="sm" variant={main ? "default" : "outline"} onClick={() => setOpen(true)}>
        {label}
      </Button>
    );
  }
  return (
    <div className="flex basis-full flex-wrap items-center gap-2">
      {people && (
        <NativeSelect aria-label={`${label}: who`} value={person} onChange={(e) => setPerson(e.target.value)} className="h-8 w-48">
          {people.map((p) => (
            <option key={p} value={p}>
              {p}
            </option>
          ))}
        </NativeSelect>
      )}
      {reasonLabel && (
        <Input className="h-8 min-w-64 flex-1" aria-label={reasonLabel} placeholder={reasonLabel} value={reason} onChange={(e) => setReason(e.target.value)} />
      )}
      <Button
        size="sm"
        disabled={(!!people && !person) || (!!reasonLabel && reason.trim().length < 5)}
        onClick={async () => {
          await onSubmit(person, reason.trim());
          setOpen(false);
          setReason("");
        }}
      >
        <Send /> {label}
      </Button>
      <Button size="sm" variant="ghost" onClick={() => setOpen(false)}>
        Cancel
      </Button>
    </div>
  );
}

/** The lock card for one asset. Shows nothing when locks are off (no roles). */
export function AssetLock({ domain, kind, name }: { domain: string; kind: AssetKind; name: string }) {
  const qc = useQueryClient();
  const key = lockKey(domain, kind, name);
  const view = useQuery({ queryKey: key, queryFn: () => locksApi.get(domain, kind, name), retry: false });
  const [error, setError] = useState<unknown>(null);
  const v = view.data;
  if (!v || !v.enforced) return null;
  const run = async (fn: () => Promise<AssetLockView>) => {
    setError(null);
    try {
      qc.setQueryData(key, await fn());
      void qc.invalidateQueries({ queryKey: ["locks", domain] });
    } catch (e) {
      setError(e);
    }
  };
  const lock = v.lock;
  const others = v.builders.filter((b) => b !== lock?.owner);
  // An asset is an ingestion object, a model, a run group or a workflow.
  const title = lock
    ? v.can_edit
      ? "You hold the lock. Only you can change it now."
      : `Locked: ${lock.owner ?? lock.request ?? "someone"} is changing it.`
    : v.can_edit
      ? "Not locked yet. When you save, it is locked to you until its first publish."
      : v.published
        ? "Published, so it is read-only."
        : "You cannot change it.";
  return (
    <section aria-label="Asset lock" className="space-y-2">
      <Callout
        tone={v.can_edit ? "info" : "warn"}
        icon={v.can_edit ? <LockKeyholeOpen /> : <LockKeyhole />}
        title={title}
        action={
          <div className="flex flex-wrap gap-2">
            {kind === "model" && !v.can_edit && !lock?.request && (
              <Button size="sm" variant="outline" asChild>
                <a href={href.requests(domain, { model: name })} className="hover:no-underline">
                  Ask for a change
                </a>
              </Button>
            )}
            {lock?.request && (
              <Button size="sm" variant="outline" asChild>
                <a href={href.request(domain, lock.request)} className="hover:no-underline">
                  Open {lock.request}
                </a>
              </Button>
            )}
          </div>
        }
      >
        {lock?.note && <div>Why: {lock.note}</div>}
        {!v.can_edit && v.why && <div>{v.why}</div>}
        <div className="mt-2 flex flex-wrap items-center gap-2">
          {v.can_open && (
            <PickAndSay
              label="Open for a change"
              main
              people={v.builders}
              reasonLabel="Why must it change?"
              onSubmit={(p, r) => run(() => locksApi.open(domain, kind, name, p, r))}
            />
          )}
          {v.can_hand_over && others.length > 0 && (
            <PickAndSay label="Hand over" people={others} onSubmit={(p) => run(() => locksApi.handOver(domain, kind, name, p))} />
          )}
          {v.can_release && (
            <PickAndSay
              label="Release the lock"
              reasonLabel={v.can_edit ? undefined : "Why does the lock go? (kept on the history)"}
              onSubmit={(_p, r) => run(() => locksApi.release(domain, kind, name, r))}
            />
          )}
        </div>
      </Callout>
      <ErrorState error={error} stripStatus />
      {v.history.length > 0 && (
        <details className="text-xs text-muted-foreground">
          <summary className="flex cursor-pointer items-center gap-1">
            <History className="size-3.5" /> Lock history
          </summary>
          <ul className="mt-1 space-y-0.5 pl-5">
            {v.history.map((e, i) => (
              <li key={`${e.time}-${i}`}>
                <UserRoundCog className="mr-1 inline size-3" />
                {formatTime(e.time)}: {EVENT_TEXT[e.event](e)} by {e.by}
                {e.note ? ` (${e.note})` : ""}
              </li>
            ))}
          </ul>
        </details>
      )}
    </section>
  );
}
