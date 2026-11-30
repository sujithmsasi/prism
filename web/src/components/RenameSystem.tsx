import { useState } from "react";
import { PencilLine } from "lucide-react";
import { api, type RenameCheck } from "@/api";
import { Callout } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { queryClient } from "@/queries";

const SNAKE = /^[a-z][a-z0-9_]*$/;

/** Inline rename panel for a source system (D75). Core moves everything; this only collects the new name. */
export function RenameSystem({
  domain,
  system,
  check,
  onCancel,
  onRenamed,
}: {
  domain: string;
  system: string;
  check: RenameCheck | undefined;
  onCancel: () => void;
  onRenamed: (newName: string) => void;
}) {
  const [name, setName] = useState(system);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const trimmed = name.trim();
  const valid = SNAKE.test(trimmed) && trimmed !== system;

  if (check && !check.allowed) {
    return (
      <Callout
        tone="info"
        icon={<PencilLine />}
        title="This source system cannot be renamed here"
        action={<Button variant="outline" size="sm" onClick={onCancel}>Close</Button>}
      >
        {check.reason}
      </Callout>
    );
  }

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      const res = await api.renameSystem(domain, system, trimmed);
      await queryClient.invalidateQueries();
      onRenamed(res.system);
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Callout
      tone="warn"
      icon={<PencilLine />}
      title={`Rename ${system}`}
      action={
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <Button size="sm" disabled={!valid || busy} onClick={submit}>
            {busy ? "Renaming…" : "Rename"}
          </Button>
        </div>
      }
    >
      <div className="space-y-2">
        <p>
          Moves the system's objects, their specs, local tables, landing folders and run history to the new name. The
          connection setting keeps its name. Spark tables are rebuilt on the next Spark run.
        </p>
        {check?.seeded && (
          <p>
            This system comes from the repo (specs/). The new name applies to this workspace only: the repo files are
            not changed, and Reset local data brings the repo name back.
          </p>
        )}
        <Input
          aria-label="New source system name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => e.key === "Enter" && valid && !busy && submit()}
          className="max-w-sm font-mono"
        />
        {!SNAKE.test(trimmed) && <p className="text-xs text-danger">Use snake_case: lowercase letters, digits, underscores.</p>}
        {error && <p className="text-xs text-danger">{error}</p>}
      </div>
    </Callout>
  );
}
