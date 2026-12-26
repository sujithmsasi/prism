// @vitest-environment jsdom
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { DomainPublishStatus, PublishPreview } from "../api";
import { ModelDomainRepoPanel, PublishDialog } from "./DomainRepoPublish";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const repo = {
  repo: "example-org/fin-aws", base_branch: "main", root: "prism", spec_path: "specs/{system}/{object}.yaml",
  job_path: "generated/jobs/{system}/{object}.json", infra_path: "generated/cloudformation/{system}/{object}.yaml",
  iac: "cloudformation" as const, lumen_version: "0.3.1", glue_version: "5.1", glue_workers: "x86" as const, branch_prefix: "prism/",
  deploy: "codepipeline" as const, include_workflow: true, include_checks: true, name: "default", default: true,
  systems: [] as string[],
};

function preview(adapter: string): PublishPreview {
  const glue = adapter === "glue_spark";
  return {
    domain: "finance_accounting", model: "settlement_entry", layer: "base", system: null, version: 2,
    digest: "sha256:" + "b".repeat(64), adapter, reason: glue ? "model: default runner glue_spark (Glue)" : "picked by Data engineer at publish",
    adapters: [
      { value: "glue_spark", label: "AWS Glue (one Spark job)", publishable: true },
      { value: "emr_serverless_spark", label: "EMR Serverless (a job run on the domain's application; no stack)", publishable: true },
    ],
    lumen_version: "0.3.1", lumen_source: "domain", lumen_default: "0.3.1", repo,
    links: [{ name: "default", repo: "example-org/fin-aws", default: true, systems: [] }],
    branch: "prism/finance_accounting/models/settlement_entry-v2",
    inputs: [{ alias: "sd", ref: "adyen_settlement_detail", kind: "object", read: "current", table: "datalake.fin_adyen_settlement_detail" }],
    phases: [{ name: "athena", steps: ["latest_txn"] }, { name: "spark", steps: ["txn_signed"] }],
    files: [
      { path: "prism/specs/_models/settlement_entry.yaml", kind: "model_spec", bootstrap: false, content: "model: settlement_entry\n", status: "new" },
      { path: "prism/generated/jobs/_models/settlement_entry.json", kind: "model_job", bootstrap: false, content: `{"contract": "prism-model/v1", "adapter": "${adapter}"}\n`, status: "new" },
      ...(glue ? [{ path: "prism/generated/cloudformation/_models/settlement_entry.yaml", kind: "infra" as const, bootstrap: false, content: "AWSTemplateFormatVersion: x\n", status: "new" as const }] : []),
    ],
    warnings: glue ? [] : ["EMR Serverless creates no stack in this repository"],
    repo_error: null, publishable: true, up_to_date: false, last: null,
  };
}

function wrap(node: React.ReactNode) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return render(<QueryClientProvider client={client}>{node}</QueryClientProvider>);
}

describe("Model publish (D129)", () => {
  it("previews the model job, switches the runner to EMR Serverless and opens the pull request", async () => {
    const urls: string[] = [];
    const bodies: string[] = [];
    const record = {
      version: 2, digest: "sha256:b", repo: "example-org/fin-aws", base_branch: "main", branch: "b", commit: "c1", number: 9,
      url: "https://github.example/pull/9", adapter: "emr_serverless_spark", reason: "picked", lumen_version: "0.3.1", files: [],
      opened_by: "Data engineer", opened_at: "2026-12-10T05:00:00+00:00",
    };
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
      const url = String(input);
      urls.push(url);
      if (init?.method === "POST") {
        bodies.push(String(init.body));
        const status: DomainPublishStatus = { configured: true, repo: "example-org/fin-aws", history: [record], error: null, latest: null };
        return new Response(JSON.stringify({ publish: record, status }));
      }
      return new Response(JSON.stringify(preview(url.includes("adapter=emr_serverless_spark") ? "emr_serverless_spark" : "glue_spark")));
    });
    wrap(<PublishDialog domain="finance_accounting" model="settlement_entry" onClose={() => {}} />);
    expect(await screen.findByText("prism/finance_accounting/models/settlement_entry-v2")).toBeTruthy();
    expect(urls[0]).toContain("/api/domains/finance_accounting/models/settlement_entry/domain-repo/preview");
    expect(screen.getByText("Model spec (base)")).toBeTruthy();
    expect(screen.getByText("sd: datalake.fin_adyen_settlement_detail")).toBeTruthy();
    expect(screen.getByText("latest_txn")).toBeTruthy();
    expect(screen.getByText("CloudFormation")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Runner"), { target: { value: "emr_serverless_spark" } });
    expect(await screen.findByText(/No stack: lumen-launch starts a job run/)).toBeTruthy();
    expect(screen.queryByText("CloudFormation")).toBeNull();
    expect(screen.getByText(/EMR Serverless creates no stack/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /Open pull request/ }));
    expect(await screen.findByText("Pull request #9 opened")).toBeTruthy();
    expect(urls.some((u) => u.endsWith("/models/settlement_entry/domain-repo/publish"))).toBe(true);
    expect(JSON.parse(bodies[0])).toEqual({ adapter: "emr_serverless_spark", link: null });
  });

  it("shows the panel with the model's LUMEN release and waits for a published version", async () => {
    vi.spyOn(globalThis, "fetch").mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/lumen-pin"))
        return new Response(JSON.stringify({ default: "0.3.1", override: null, effective: "0.3.1", source: "domain", set_by: null, set_at: null, repo: "example-org/fin-aws", known: ["0.3.1"] }));
      return new Response(JSON.stringify({ configured: true, repo: "example-org/fin-aws", history: [], latest: null, error: null }));
    });
    wrap(<ModelDomainRepoPanel domain="finance_accounting" model="draft_only" publishable={false} />);
    expect(await screen.findByText(/Publish the model first/)).toBeTruthy();
    expect((screen.getByRole("button", { name: /Publish to domain repo/ }) as HTMLButtonElement).disabled).toBe(true);
    expect(await screen.findByText("0.3.1")).toBeTruthy();
  });
});
