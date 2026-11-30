import { useState } from "react";
import { Trash2 } from "lucide-react";
import { api, type RenameCheck } from "@/api";
import { Callout } from "@/components/page";
import { Button } from "@/components/ui/button";
import { queryClient } from "@/queries";

/** Confirm panel for deleting a source system and its objects (D76). Core does the work. */
export function DeleteSystem({
  domain,
  system,
  check,
  onCancel,
  onDeleted,
}: {
  domain: string;
  system: string;
  check: RenameCheck | undefined;
  onCancel: () => void;
  onDeleted: () => void;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const allowed = check?.allowed !== false;
  const objects = check?.objects ?? [];

  const submit = async () => {
    setBusy(true);
    setError(null);
    try {
      await api.deleteSystem(domain, system);
      await queryClient.invalidateQueries();
      onDeleted();
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Callout
      tone="bad"
      icon={<Trash2 />}
      title={allowed ? `Delete ${system}?` : "This source system cannot be deleted yet"}
      action={
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={onCancel} disabled={busy}>
            {allowed ? "Cancel" : "Close"}
          </Button>
          {allowed && (
            <Button variant="destructive" size="sm" disabled={busy} onClick={submit}>
              {busy ? "Deleting…" : "Delete system"}
            </Button>
          )}
        </div>
      }
    >
      {allowed ? (
        <div className="space-y-1">
          <p>
            {objects.length > 0
              ? `Also deletes its ${objects.length} object${objects.length === 1 ? "" : "s"} (${objects.join(", ")}): specs, drafts, tables on the local and Spark engines, run records and load state. `
              : "It has no objects. "}
            Landed files are kept.
          </p>
          {check?.seeded && (
            <p>
              This system comes from the repo (specs/). It is removed from this workspace only: the repo files are not
              changed, and Reset local data brings it back.
            </p>
          )}
        </div>
      ) : (
        check?.reason
      )}
      {error && <div className="mt-1 text-danger">{error}</div>}
    </Callout>
  );
}
