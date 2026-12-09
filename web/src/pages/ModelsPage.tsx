import { FileInput, Layers, Plus, Sparkles } from "lucide-react";
import { EmptyState, ErrorState, Mono, PageHeader, PageSkeleton } from "@/components/page";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { formatTime } from "@/format";
import { useModels } from "@/queries";
import { href } from "@/router";

export const MODEL_STATUS: Record<string, { label: string; tone: "good" | "warn" | "muted" | "info" }> = {
  draft: { label: "Draft", tone: "warn" },
  published: { label: "Published", tone: "good" },
  baseline: { label: "In repo", tone: "info" },
};

/** Base and master models of a domain (D50). Onboarding ends at the datalake; models are built here. */
export function ModelsPage({ domain }: { domain: string }) {
  const models = useModels(domain);
  if (models.isLoading) return <PageSkeleton />;
  return (
    <div className="space-y-6">
      <PageHeader
        eyebrow="Models"
        title="Base and master models"
        description="A model joins one or more catalog objects into a base or master table. Design it visually, in SQL, or ask the agent, then preview it on the objects' test data and run it locally."
        actions={
          <>
            <Button variant="outline" asChild>
              <a href={href.modelImport(domain)} className="hover:no-underline" title="Turn an existing PySpark or SQL job into a draft multi-step model">
                <FileInput /> Import existing job
              </a>
            </Button>
            <Button asChild>
              <a href={href.model(domain, "new")} className="hover:no-underline">
                <Plus /> New model
              </a>
            </Button>
          </>
        }
      />
      <ErrorState error={models.error} />
      {models.data && models.data.length === 0 && (
        <EmptyState title="No models yet" icon={<Layers />}>
          Pick the source objects a base table needs and define how they join.
        </EmptyState>
      )}
      {models.data && models.data.length > 0 && (
        <Card className="overflow-hidden p-0">
          <Table>
            <TableHeader>
              <TableRow className="hover:bg-transparent">
                <TableHead>Model</TableHead>
                <TableHead>Layer</TableHead>
                <TableHead>Inputs</TableHead>
                <TableHead>Built with</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Last run</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {models.data.map((m) => (
                <TableRow key={m.model} className="cursor-pointer" onClick={() => (window.location.hash = href.model(domain, m.model))}>
                  <TableCell className="max-w-80">
                    <a href={href.model(domain, m.model)} className="font-mono text-[13px] font-medium text-foreground hover:text-primary">
                      {m.model}
                    </a>
                    {m.description && <div className="mt-0.5 line-clamp-1 text-xs text-muted-foreground">{m.description}</div>}
                  </TableCell>
                  <TableCell>
                    <Badge tone="outline" className="capitalize">{m.layer}</Badge>
                  </TableCell>
                  <TableCell className="max-w-72">
                    <div className="flex flex-wrap gap-1">
                      {m.inputs.map((i) => (
                        <Mono key={i} className="rounded bg-muted px-1.5 py-0.5 text-xs">{i}</Mono>
                      ))}
                    </div>
                  </TableCell>
                  <TableCell className="text-sm">{m.mode === "sql" ? "SQL" : "Visual mapping"}</TableCell>
                  <TableCell>
                    <Badge tone={MODEL_STATUS[m.status]?.tone ?? "muted"}>{MODEL_STATUS[m.status]?.label ?? m.status}</Badge>
                  </TableCell>
                  <TableCell>
                    {m.last_run ? (
                      <>
                        <Badge tone={m.last_run.status === "passed" ? "good" : "bad"}>{m.last_run.status}</Badge>
                        <div className="mt-1 text-xs text-muted-foreground">
                          {m.last_run.rows_out} rows · {formatTime(m.last_run.finished)}
                        </div>
                      </>
                    ) : (
                      <span className="text-xs text-muted-foreground">Never run</span>
                    )}
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </Card>
      )}
      <p className="flex items-center gap-1.5 text-xs text-muted-foreground">
        <Sparkles className="size-3.5" /> Inputs with no loaded data use a seeded synthetic sample made from their spec, so every
        object can be modelled before its connector runs.
      </p>
    </div>
  );
}
