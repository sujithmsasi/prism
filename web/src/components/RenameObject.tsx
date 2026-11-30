import { useState } from "react";
import { PencilLine } from "lucide-react";
import type { RenameCheck } from "@/api";
import { Callout } from "@/components/page";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { forgetRecent } from "@/lib/recent";
import { useRenameObject } from "@/queries";

const SNAKE = /^[a-z][a-z0-9_]*$/;

/** Inline rename panel (D45). Core does the rename; this only collects the new name. */
export function RenameObject({
  domain,
  object,
  check,
  onCancel,
  onRenamed,
}: {
  domain: string;
  object: string;
  check: RenameCheck | undefined;
  onCancel: () => void;
  onRenamed: (newName: string) => void;
}) {
  const [name, setName] = useState(object);
  const rename = useRenameObject(domain, object);
  const trimmed = name.trim();
  const valid = SNAKE.test(trimmed) && trimmed !== object;
  const submit = () =>
    rename.mutate(trimmed, {
      onSuccess: (res) => {
        forgetRecent(domain, object);
        onRenamed(res.object);
      },
    });

  if (check && !check.allowed) {
    return (
      <Callout
        tone="info"
        icon={<PencilLine />}
        title="This object cannot be renamed here"
        action={<Button variant="outline" size="sm" onClick={onCancel}>Close</Button>}
      >
        {check.reason}
      </Callout>
    );
  }

  const error = rename.error instanceof Error ? rename.error.message.replace(/^\d+: /, "") : null;
  return (
    <Callout
      tone="warn"
      icon={<PencilLine />}
      title={`Rename ${object}`}
      action={
        <div className="flex gap-2">
          <Button variant="outline" size="sm" onClick={onCancel} disabled={rename.isPending}>
            Cancel
          </Button>
          <Button
            size="sm"
            disabled={!valid || rename.isPending}
            onClick={submit}
          >
            {rename.isPending ? "Renaming…" : "Rename"}
          </Button>
        </div>
      }
    >
      <div className="space-y-2">
        <p>
          Moves the published versions, open drafts, tables and run history to the new name. Links to the old name stop
          working.
        </p>
        <Input
          aria-label="New object name"
          value={name}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter" && valid) submit();
          }}
          className="max-w-sm font-mono"
          autoFocus
        />
        {trimmed && !SNAKE.test(trimmed) && (
          <p className="text-danger">Use snake_case: lowercase letters, digits and underscores, starting with a letter.</p>
        )}
        {error && <p className="text-danger">{error}</p>}
      </div>
    </Callout>
  );
}
