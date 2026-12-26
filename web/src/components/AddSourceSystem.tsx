import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Plug } from "lucide-react";
import { api } from "@/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, NativeSelect } from "@/components/ui/input";
import { AddDatabaseSource } from "@/pages/DatabaseSource";
import { queryClient } from "@/queries";
import { href } from "@/router";
import { METHOD_NAME_HINT, methodOnlyName } from "@/workspace";

const SNAKE = /^[a-z][a-z0-9_]*$/;

/** Add a source system of any type to a domain (D77). The system is the business system; the type is how it is
 * ingested. A database (JDBC) system needs its connection, so it gets the database form. */
export function AddSourceSystem({
  domain,
  onClose,
  onAdded,
  initialType = "file",
}: {
  domain: string;
  onClose: () => void;
  onAdded?: (system: string) => void;
  initialType?: string;
}) {
  const types = useQuery({ queryKey: ["source-types"], queryFn: api.sourceTypes });
  const [typeId, setTypeId] = useState(initialType);
  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const type = types.data?.find((t) => t.id === typeId);
  const trimmed = name.trim();
  const methodName = methodOnlyName(trimmed);
  const valid = SNAKE.test(trimmed) && !methodName;

  const picker = (
    <label className="flex flex-col gap-1.5">
      <span className="text-xs font-medium text-muted-foreground">Source type (how the data arrives)</span>
      <NativeSelect aria-label="Source type" value={typeId} onChange={(e) => setTypeId(e.target.value)}>
        {(types.data ?? []).map((t) => (
          <option key={t.id} value={t.id}>
            {t.label}
          </option>
        ))}
      </NativeSelect>
      {type && <span className="text-xs text-muted-foreground">{type.hint}</span>}
    </label>
  );

  if (typeId === "jdbc") {
    return (
      <div className="space-y-3">
        <Card className="border-primary/30">
          <CardContent className="max-w-sm pt-6">{picker}</CardContent>
        </Card>
        <AddDatabaseSource domain={domain} onClose={onClose} />
      </div>
    );
  }

  const where = !type
    ? ""
    : type.connector === "file_csv" || type.connector === "file_json" || type.connector === "cdc"
      ? `Files land in landing/${domain}/${trimmed || "system"}/`
      : `Connection secret: PRISM_${(trimmed || "system").toUpperCase()}_URL (set it in .env)`;

  const submit = async () => {
    if (!type) return;
    setBusy(true);
    setError(null);
    try {
      const s = await api.addSourceSystem(domain, {
        name: trimmed,
        connector: type.connector,
        cdc_tool: type.cdc_tool ?? null,
        description: description.trim() || undefined,
      });
      await queryClient.invalidateQueries();
      if (onAdded) onAdded(s.name);
      else window.location.hash = href.system(domain, s.name);
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <Card className="border-primary/30">
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2">
            <Plug className="size-4 text-primary" /> Add a source system
          </CardTitle>
          <CardDescription>
            Name the business system (for example erp_core or bank_gateway) and pick how its data arrives. Objects are
            onboarded into it afterwards.
          </CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-4">
        <div className="grid gap-4 md:grid-cols-3">
          {picker}
          <label className="flex flex-col gap-1.5">
            <span className="text-xs font-medium text-muted-foreground">Source system name</span>
            <Input
              aria-label="Source system name"
              className="font-mono text-xs"
              placeholder="bank_gateway"
              value={name}
              onChange={(e) => setName(e.target.value)}
              onKeyDown={(e) => e.key === "Enter" && valid && !busy && submit()}
            />
            <span className={methodName || (trimmed && !SNAKE.test(trimmed)) ? "text-xs text-danger" : "text-xs text-muted-foreground"}>
              {methodName ? METHOD_NAME_HINT : trimmed && !SNAKE.test(trimmed) ? "Use snake_case: lowercase letters, digits, underscores." : where}
            </span>
          </label>
          <label className="flex flex-col gap-1.5">
            <span className="text-xs font-medium text-muted-foreground">Description (optional)</span>
            <Input aria-label="Description" value={description} onChange={(e) => setDescription(e.target.value)} />
          </label>
        </div>
        {error && <p className="text-sm text-danger">{error}</p>}
        <div className="flex gap-2">
          <Button disabled={!valid || !type || busy} onClick={submit}>
            {busy ? "Adding…" : "Add source system"}
          </Button>
          <Button variant="outline" onClick={onClose} disabled={busy}>
            Cancel
          </Button>
        </div>
      </CardContent>
    </Card>
  );
}
