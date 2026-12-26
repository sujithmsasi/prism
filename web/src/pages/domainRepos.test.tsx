// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { DomainPublishStatus, DomainReposView, PublishPreview } from "../api";
import { DomainRepoPanel, fileStatusLabel, ModelDomainRepoPanel, prState, PublishDialog } from "../components/DomainRepoPublish";
import {
  archiveHint,
  glueWorkerHint,
  lumenArchives,
  makeDefault,
  newLink,
  removeLink,
  type RepoLink,
  RepoLinksEditor,
  setAppflowConnection,
  setGlueConnection,
  toggleSystem,
} from "../components/RepoLinksEditor";
import { DomainReposPage, overviewRows } from "./DomainReposPage";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const defaults = {
  base_branch: "main", root: "", spec_path: "specs/{system}/{object}.yaml", job_path: "jobs/{system}/{object}.json",
  infra_path: "infra/{system}/{object}.yaml", iac: "cloudformation" as const, lumen_version: "0.1.0", glue_version: "5.1", glue_workers: "graviton" as const,
  branch_prefix: "prism/", deploy: "codepipeline" as const, include_workflow: true, include_checks: true, name: "default",
  default: true, systems: [] as string[],
};

const reposView: DomainReposView = {
  editable: true,
  domains: [
    { domain: "finance_accounting", repositories: [{ repo: "example-org/fin-aws", ...defaults }] },
    { domain: "hr", repositories: [] },
  ],
  defaults,
  iac_targets: ["cloudformation"],
  api_url: "https://api.github.com",
  token: { env_var: "PRISM_GITHUB_TOKEN", set: true, last4: "wxyz", source: ".env" },
};

const record = {
  version: 2, digest: "sha256:abc", repo: "example-org/fin-aws", base_branch: "main", branch: "prism/x-v2", commit: "c1",
  number: 7, url: "https://github.example/pull/7", adapter: "glue_spark", reason: "default", lumen_version: "0.1.0",
  files: [], opened_by: "Data engineer", opened_at: "2026-12-04T05:00:00+00:00",
};

const preview: PublishPreview = {
  domain: "finance_accounting", object: "adyen_settlement_detail", system: "adyen", version: 2, digest: "sha256:" + "a".repeat(64),
  adapter: "glue_spark", reason: "connector file_csv: no rule matched -> default glue_spark",
  adapters: [
    { value: "glue_spark", label: "AWS Glue (Spark)", publishable: true },
    { value: "emr_serverless_spark", label: "EMR Serverless (Spark streaming)", publishable: false },
  ],
  lumen_version: "0.1.0", repo: { repo: "example-org/fin-aws", ...defaults },
  links: [{ name: "default", repo: "example-org/fin-aws", default: true, systems: [] }], branch: "prism/finance_accounting/adyen/adyen_settlement_detail-v2",
  files: [
    { path: "specs/adyen/adyen_settlement_detail.yaml", kind: "spec", bootstrap: false, content: "spec_version: 2\n", status: "changed" },
    { path: "infra/adyen/adyen_settlement_detail.yaml", kind: "infra", bootstrap: false, content: "AWSTemplateFormatVersion: x\n", status: "new" },
    { path: ".github/workflows/prism-deploy.yml", kind: "workflow", bootstrap: true, content: "name: PRISM deploy\n", status: "kept" },
  ],
  warnings: [], repo_error: null, publishable: true, up_to_date: false, last: null,
};

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

function mockFetch(routes: (url: string, init?: RequestInit) => unknown) {
  return vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const body = routes(String(input), init);
    return new Response(JSON.stringify(body), { status: 200 });
  });
}

describe("helpers", () => {
  it("summarise pull request and deploy state", () => {
    expect(prState(null).text).toBe("Not published");
    const latest = { ...record, behind: false, current_version: 2 };
    expect(prState({ ...latest, state: "open", checks: { state: "failed", runs: [] } }).tone).toBe("bad");
    expect(prState({ ...latest, state: "open" }).text).toBe("Open · in review");
    expect(prState({ ...latest, state: "merged", deploy: { state: "running", runs: [] } }).text).toBe("Merged · deploying");
    expect(prState({ ...latest, state: "merged", deploy: { state: "passed", runs: [] } }).tone).toBe("good");
    expect(prState({ ...latest, state: "merged", deploy: { state: "external", runs: [] } }).text).toBe("Merged · deploys in CodePipeline");
    expect(fileStatusLabel("kept")).toBe("Repo keeps its own");
  });

  it("edit repository links: one default, a system in one link only", () => {
    let links = [newLink([])];
    expect(links[0]).toMatchObject({ name: "default", default: true, repo: "" });
    links = [...links, newLink(links)];
    expect(links[1]).toMatchObject({ name: "repo", default: false });
    links = toggleSystem(links, 1, "adyen");
    expect(links[1].systems).toEqual(["adyen"]);
    links = toggleSystem(links, 0, "adyen"); // moving a system takes it from the other link
    expect(links[0].systems).toEqual(["adyen"]);
    expect(links[1].systems).toEqual([]);
    links = makeDefault(links, 1);
    expect(links.map((l) => l.default)).toEqual([false, true]);
    expect(removeLink(links, 1)[0].default).toBe(true);
  });

  it("list domains without links in the overview", () => {
    expect(overviewRows(reposView).map((r) => [r.domain, r.link?.repo ?? null])).toEqual([
      ["finance_accounting", "example-org/fin-aws"],
      ["hr", null],
    ]);
  });
});

describe("DomainReposPage", () => {
  it("shows the token as set without its value, and every domain's links", async () => {
    mockFetch(() => reposView);
    wrap(<DomainReposPage />);
    expect(await screen.findByText(/example-org\/fin-aws/)).toBeTruthy();
    expect(screen.getByText(/ends in …wxyz/)).toBeTruthy();
    expect(screen.getByText("No repository linked")).toBeTruthy();
    expect(screen.getByText("CodePipeline")).toBeTruthy();
    expect(screen.getByText(/1 of 2 domains link a repository/)).toBeTruthy();
  });
});

describe("RepoLinksEditor", () => {
  it("adds a link and tests it with the unsaved values", async () => {
    const calls: { url: string; body: unknown }[] = [];
    mockFetch((url, init) => {
      calls.push({ url, body: init?.body ? JSON.parse(String(init.body)) : null });
      return { ok: true, steps: [{ name: "token", ok: true, detail: "GitHub token is set" }], message: "Ready to publish" };
    });
    const added: unknown[][] = [];
    const first = wrap(<RepoLinksEditor links={[]} systems={["adyen"]} onChange={(next) => added.push(next)} />);
    fireEvent.click(screen.getByRole("button", { name: /Link a repository/ }));
    expect(added[0]).toHaveLength(1);
    first.unmount();
    wrap(<RepoLinksEditor links={[{ ...newLink([]), repo: "example-org/fin-aws" }]} systems={["adyen"]} onChange={() => {}} />);
    expect(screen.getByText("Default")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^Test$/ }));
    expect(await screen.findByText(/GitHub token is set/)).toBeTruthy();
    expect(calls[0].url).toBe("/api/settings/domain-repos/test");
    expect((calls[0].body as { values: { repo: string } }).values.repo).toBe("example-org/fin-aws");
  });
});

describe("Publish to domain repo", () => {
  it("shows the files with their status and opens a pull request", async () => {
    const posted: string[] = [];
    const status: DomainPublishStatus = {
      configured: true, repo: "example-org/fin-aws", history: [record], error: null,
      latest: { ...record, state: "open", checks: { state: "running", runs: [] }, deploy: null, behind: false, current_version: 2 },
    };
    mockFetch((url, init) => {
      if (init?.method === "POST") {
        posted.push(url);
        return { publish: record, status };
      }
      return preview;
    });
    wrap(<PublishDialog domain="finance_accounting" object="adyen_settlement_detail" onClose={() => {}} />);
    expect(await screen.findByText(preview.branch)).toBeTruthy();
    expect(screen.getByText("Changed")).toBeTruthy();
    expect(screen.getByText("Repo keeps its own")).toBeTruthy();
    expect(screen.getByText("spec_version: 2")).toBeTruthy();
    fireEvent.click(screen.getByText("CloudFormation"));
    expect(screen.getByText("AWSTemplateFormatVersion: x")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Open pull request/ }));
    expect(await screen.findByText("Pull request #7 opened")).toBeTruthy();
    expect(posted[0]).toContain("/api/objects/finance_accounting/adyen_settlement_detail/domain-repo/publish");
  });

  it("offers Create first commit for an empty repository, then refreshes", async () => {
    let empty = true;
    const posted: string[] = [];
    mockFetch((url, init) => {
      if (init?.method === "POST") {
        posted.push(url);
        empty = false;
        return { commit: "c1", repo: "example-org/fin-aws", branch: "main" };
      }
      return empty
        ? { ...preview, repo_empty: true, publishable: false, repo_error: "example-org/fin-aws is empty: it has no commits yet" }
        : preview;
    });
    wrap(<PublishDialog domain="finance_accounting" object="adyen_settlement_detail" onClose={() => {}} />);
    expect(await screen.findByText("The repository is empty")).toBeTruthy();
    expect((screen.getByRole("button", { name: /Open pull request/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: /Create first commit/ }));
    expect(await screen.findByText("First commit created")).toBeTruthy();
    expect(posted[0]).toContain("/domain-repo/initialize");
    expect((screen.getByRole("button", { name: /Open pull request/ }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("warns before publishing when the token lacks the workflow scope", async () => {
    mockFetch(() => ({ ...preview, token_warning: "the classic token lacks the workflow scope (its scopes: repo)" }));
    wrap(<PublishDialog domain="finance_accounting" object="adyen_settlement_detail" onClose={() => {}} />);
    expect(await screen.findByText("GitHub will refuse this commit")).toBeTruthy();
    expect(screen.getByText(/lacks the workflow scope/)).toBeTruthy();
  });

  it("links a refused publish to its request in App logs", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (_input, init) =>
      init?.method === "POST"
        ? new Response(JSON.stringify({ detail: "GitHub refused to write to example-org/fin-aws", request_id: "r123" }), { status: 409 })
        : new Response(JSON.stringify(preview), { status: 200 }),
    );
    wrap(<PublishDialog domain="finance_accounting" object="adyen_settlement_detail" onClose={() => {}} />);
    expect(await screen.findByText(preview.branch)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Open pull request/ }));
    expect(await screen.findByText(/GitHub refused to write to example-org\/fin-aws/)).toBeTruthy();
    const link = screen.getByText(/request r123/).closest("a") as HTMLAnchorElement;
    expect(link.getAttribute("href")).toBe("#/logs?request=r123");
  });

  it("blocks publishing when the engine has no template", async () => {
    mockFetch(() => ({ ...preview, adapter: "emr_serverless_spark", publishable: false, refusal: "No template yet", warnings: ["No template yet", "Set the landing bucket"] }));
    wrap(<PublishDialog domain="finance_accounting" object="adyen_settlement_detail" onClose={() => {}} />);
    expect(await screen.findByText("No template yet")).toBeTruthy();
    expect(screen.getAllByText("This cannot be published")).toHaveLength(1);
    expect(screen.getAllByText("Check before publishing")).toHaveLength(1);
    expect((screen.getByRole("button", { name: /Open pull request/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows notes on a publishable job as checks, not as blocks", async () => {
    mockFetch(() => ({ ...preview, adapter: "appflow", publishable: true, warnings: ["Start the initial flow once"] }));
    wrap(<PublishDialog domain="finance_accounting" object="opportunity" onClose={() => {}} />);
    expect(await screen.findByText("Start the initial flow once")).toBeTruthy();
    expect(screen.getByText("Check before publishing")).toBeTruthy();
    expect(screen.queryByText("This cannot be published")).toBeNull();
  });

  it("panel points to settings when the domain has no repository", async () => {
    mockFetch(() => ({ configured: false, repo: null, history: [], latest: null, error: null }));
    wrap(<DomainRepoPanel domain="hr" object="x" />);
    expect(await screen.findByText(/hr links no GitHub repository yet/)).toBeTruthy();
  });

  it("panel shows the latest pull request and a newer spec version", async () => {
    mockFetch(() => ({
      configured: true, repo: "example-org/fin-aws", history: [record], error: null,
      latest: { ...record, state: "merged", merged_at: "2026-12-04T06:00:00Z", merged_by: "reviewer",
        deploy: { state: "passed", runs: [{ name: "deploy", status: "completed", conclusion: "success", url: null }] },
        behind: true, current_version: 3 },
    }));
    wrap(<DomainRepoPanel domain="finance_accounting" object="adyen_settlement_detail" />);
    expect(await screen.findByText("Merged · deployed")).toBeTruthy();
    expect(screen.getByText(/#7 · version 2/)).toBeTruthy();
    expect(screen.getByText(/The live spec is version 3/)).toBeTruthy();
  });

  it("panel says when a code list or a linked key has changed", async () => {
    mockFetch(() => ({
      configured: true, repo: "example-org/fin-aws", history: [record], error: null,
      latest: { ...record, state: "merged", merged_at: "2026-12-04T06:00:00Z", merged_by: "reviewer", deploy: null, behind: false, current_version: 2,
        changed_lists: ["transaction_type"], changed_links: ["payment_card_sk"] },
    }));
    wrap(<ModelDomainRepoPanel domain="finance_accounting" model="settlement_entry" publishable />);
    expect(await screen.findByText(/older values of the code list transaction_type/)).toBeTruthy();
    expect(screen.getByText(/payment_card_sk finds no rows/)).toBeTruthy();
  });
});

describe("RepoLinksEditor deploy mode", () => {
  it("defaults to CodePipeline and switches a link to GitHub Actions", () => {
    expect(newLink([])).toMatchObject({ deploy: "codepipeline", include_checks: true });
    const changes: RepoLink[][] = [];
    wrap(<RepoLinksEditor links={[{ ...newLink([]), repo: "example-org/fin-aws" }]} systems={[]} onChange={(n) => changes.push(n)} />);
    expect(screen.getByRole("button", { name: "AWS CodePipeline" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "GitHub Actions" }));
    expect(changes[0][0].deploy).toBe("github_actions");
    fireEvent.click(screen.getByLabelText("Repository 1 pull request checks"));
    expect(changes[1][0].include_checks).toBe(false);
  });
});

describe("RepoLinksEditor Glue version and workers (D135)", () => {
  it("defaults a new link to Glue 6.1 on Graviton and switches its workers to x86", () => {
    expect(newLink([])).toMatchObject({ glue_version: "6.1", glue_workers: "graviton" });
    const changes: RepoLink[][] = [];
    wrap(<RepoLinksEditor links={[{ ...newLink([]), repo: "example-org/fin-aws" }]} systems={[]} onChange={(n) => changes.push(n)} />);
    expect((screen.getByLabelText("Repository 1 Glue version") as HTMLInputElement).value).toBe("6.1");
    expect(screen.getByRole("button", { name: "Graviton (arm64)" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.click(screen.getByRole("button", { name: "x86" }));
    expect(changes[0][0].glue_workers).toBe("x86");
  });

  it("explains the workers for the link's Glue version", () => {
    expect(glueWorkerHint({ glue_version: "6.1", glue_workers: "graviton" })).toMatch(/arm64/);
    expect(glueWorkerHint({ glue_version: "6.1", glue_workers: "x86" })).toMatch(/x86/);
    expect(glueWorkerHint({ glue_version: "5.1", glue_workers: "graviton" })).toMatch(/Glue 6.0 or later/);
    expect(glueWorkerHint({ glue_version: "10.0" })).toMatch(/arm64/);
  });
});

describe("RepoLinksEditor landing archive (D93)", () => {
  it("archives from LUMEN 0.1.1", () => {
    expect(lumenArchives("0.1.0")).toBe(false);
    expect(lumenArchives("0.1.1")).toBe(true);
    expect(lumenArchives("0.1.1-rc1")).toBe(true);
    expect(lumenArchives("0.2.0")).toBe(true);
    expect(lumenArchives("1.0.0")).toBe(true);
    expect(lumenArchives("")).toBe(false);
  });

  it("explains where the value goes and when the pinned LUMEN ignores it", () => {
    expect(archiveHint({ lumen_version: "0.1.0" })).toMatch(/this link pins 0.1.0/);
    expect(archiveHint({ lumen_version: "0.1.1" })).not.toMatch(/pins/);
    expect(archiveHint({ deploy: "github_actions" })).toMatch(/ARCHIVE_URI/);
  });

  it("edits the archive location on a CodePipeline link and points GitHub Actions links to a variable", () => {
    expect(newLink([]).archive_uri).toBe("");
    const changes: RepoLink[][] = [];
    const link = { ...newLink([]), repo: "example-org/fin-aws" };
    const { rerender } = wrap(<RepoLinksEditor links={[link]} systems={[]} onChange={(n) => changes.push(n)} />);
    fireEvent.change(screen.getByLabelText("Repository 1 landing archive"), { target: { value: "s3://example-wh/archive" } });
    expect(changes[0][0].archive_uri).toBe("s3://example-wh/archive");
    expect(screen.getByText(/LUMEN moves files from 0.1.1; this link pins 0.1.0/)).toBeTruthy();
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <RepoLinksEditor links={[{ ...link, deploy: "github_actions" }]} systems={[]} onChange={() => {}} />
      </QueryClientProvider>,
    );
    expect((screen.getByLabelText("Repository 1 landing archive") as HTMLInputElement).disabled).toBe(true);
  });
});

describe("RepoLinksEditor Glue connections (D99)", () => {
  it("sets and clears one system's connection", () => {
    const link = setGlueConnection({ glue_connections: { erp: "dev-erp" } }, "aps", "${Environment}-aps");
    expect(link.glue_connections).toEqual({ erp: "dev-erp", aps: "${Environment}-aps" });
    expect(setGlueConnection(link, "aps", "  ").glue_connections).toEqual({ erp: "dev-erp" });
  });

  it("shows a field per database system only", () => {
    const changes: RepoLink[][] = [];
    const link = { ...newLink([]), repo: "example-org/fin-aws" };
    const { rerender } = wrap(
      <RepoLinksEditor links={[link]} systems={["adyen", "aps"]} databaseSystems={["aps"]} onChange={(n) => changes.push(n)} />,
    );
    expect(screen.queryByLabelText("Repository 1 Glue connection for adyen")).toBeNull();
    fireEvent.change(screen.getByLabelText("Repository 1 Glue connection for aps"), { target: { value: "${Environment}-aps" } });
    expect(changes[0][0].glue_connections).toEqual({ aps: "${Environment}-aps" });
    rerender(
      <QueryClientProvider client={new QueryClient()}>
        <RepoLinksEditor links={[link]} systems={["adyen"]} onChange={() => {}} />
      </QueryClientProvider>,
    );
    expect(screen.queryByText("Glue connections")).toBeNull();
  });
});

describe("RepoLinksEditor AppFlow connections (D112)", () => {
  it("sets and clears one Salesforce system's connection", () => {
    const link = setAppflowConnection({}, "crm", "${Environment}-salesforce");
    expect(link.appflow_connections).toEqual({ crm: "${Environment}-salesforce" });
    expect(setAppflowConnection(link, "crm", "").appflow_connections).toEqual({});
  });

  it("shows a field per Salesforce system only", () => {
    const changes: RepoLink[][] = [];
    const link = { ...newLink([]), repo: "example-org/fin-aws" };
    wrap(<RepoLinksEditor links={[link]} systems={["adyen", "crm"]} salesforceSystems={["crm"]} onChange={(n) => changes.push(n)} />);
    expect(screen.queryByLabelText("Repository 1 AppFlow connection for adyen")).toBeNull();
    fireEvent.change(screen.getByLabelText("Repository 1 AppFlow connection for crm"), { target: { value: "dev-crm" } });
    expect(changes[0][0].appflow_connections).toEqual({ crm: "dev-crm" });
  });
});
