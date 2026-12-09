import { useState } from "react";
import { PencilLine, Plug } from "lucide-react";
import { api, type DomainSpec } from "@/api";
import { AddSourceSystem } from "@/components/AddSourceSystem";
import { RepoLinksEditor, type RepoLink } from "@/components/RepoLinksEditor";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, NativeSelect, Textarea } from "@/components/ui/input";
import { queryClient } from "@/queries";

const CLASSIFICATIONS = ["", "public", "internal", "confidential", "restricted"];

/** Edit an existing domain's details and add source systems to it (D77). Renaming or deleting a system is on its
 * own page. A repo domain's edits stay in this workspace until Reset local data, like D76. */
export function EditDomain({ domain, onClose }: { domain: DomainSpec; onClose: () => void }) {
  const [owner, setOwner] = useState(domain.owner);
  const [description, setDescription] = useState(domain.description ?? "");
  const [steward, setSteward] = useState(domain.steward ?? "");
  const [classification, setClassification] = useState<string>(domain.classification ?? "");
  const [tags, setTags] = useState((domain.tags ?? []).join(", "));
  const [repos, setRepos] = useState<RepoLink[]>(domain.repositories ?? []);
  const [adding, setAdding] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);

  const save = async () => {
    setBusy(true);
    setError(null);
    setSaved(false);
    try {
      await api.updateDomain(domain.domain, {
        owner: owner.trim(),
        description: description.trim() || null,
        steward: steward.trim() || null,
        classification: classification || null,
        tags: tags.split(",").map((t) => t.trim()).filter(Boolean),
        repositories: repos.filter((r) => (r.repo ?? "").trim()),
      });
      await queryClient.invalidateQueries();
      setSaved(true);
    } catch (e) {
      setError(e instanceof Error ? e.message.replace(/^\d+: /, "") : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="space-y-3">
      <Card className="border-primary/30">
        <CardHeader>
          <div>
            <CardTitle className="flex items-center gap-2">
              <PencilLine className="size-4 text-primary" /> Edit domain
            </CardTitle>
            <CardDescription>
              Change the domain's details, its repositories, or add source systems. Rename or delete a source system from its own page.
            </CardDescription>
          </div>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-4 md:grid-cols-2">
            <label className="flex flex-col gap-1.5">
              <span className="text-xs font-medium text-muted-foreground">Owner</span>
              <Input aria-label="Owner" value={owner} onChange={(e) => setOwner(e.target.value)} />
              <span className="text-xs text-muted-foreground">Accountable for the domain; new specs copy it as their owner.</span>
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-xs font-medium text-muted-foreground">Data steward (optional)</span>
              <Input aria-label="Data steward" value={steward} onChange={(e) => setSteward(e.target.value)} />
              <span className="text-xs text-muted-foreground">Answers questions about meaning and quality.</span>
            </label>
            <label className="flex flex-col gap-1.5 md:col-span-2">
              <span className="text-xs font-medium text-muted-foreground">Description</span>
              <Textarea aria-label="Description" rows={2} value={description} onChange={(e) => setDescription(e.target.value)} />
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-xs font-medium text-muted-foreground">Classification</span>
              <NativeSelect aria-label="Classification" value={classification} onChange={(e) => setClassification(e.target.value)}>
                {CLASSIFICATIONS.map((c) => (
                  <option key={c} value={c}>
                    {c || "Not set"}
                  </option>
                ))}
              </NativeSelect>
            </label>
            <label className="flex flex-col gap-1.5">
              <span className="text-xs font-medium text-muted-foreground">Tags (comma separated)</span>
              <Input aria-label="Tags" value={tags} onChange={(e) => setTags(e.target.value)} />
            </label>
          </div>
          <div className="space-y-2 border-t pt-4">
            <div>
              <div className="text-sm font-semibold">Repositories</div>
              <p className="text-xs text-muted-foreground">
                The domain's GitHub repositories for its AWS jobs. Publish to domain repo opens a pull request in the link for the
                object's source system, else in the default. PRISM never deploys; the repository does after merge.
              </p>
            </div>
            <RepoLinksEditor
              links={repos}
              systems={domain.source_systems.map((x) => x.name)}
              databaseSystems={domain.source_systems.filter((x) => x.methods.some((m) => m.connector === "jdbc")).map((x) => x.name)}
              salesforceSystems={domain.source_systems.filter((x) => x.methods.some((m) => m.connector === "salesforce")).map((x) => x.name)}
              onChange={setRepos}
            />
          </div>
          {error && <p className="text-sm text-danger">{error}</p>}
          {saved && <p className="text-sm text-success">Saved.</p>}
          <div className="flex flex-wrap gap-2">
            <Button disabled={!owner.trim() || busy} onClick={save}>
              {busy ? "Saving…" : "Save details"}
            </Button>
            <Button variant="outline" onClick={() => setAdding(true)} disabled={adding}>
              <Plug /> Add source system
            </Button>
            <Button variant="ghost" onClick={onClose} disabled={busy}>
              Close
            </Button>
          </div>
        </CardContent>
      </Card>
      {adding && <AddSourceSystem domain={domain.domain} onClose={() => setAdding(false)} />}
    </div>
  );
}
