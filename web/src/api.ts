// Types and calls for the PRISM API. The API (and core behind it) owns every rule; the UI only shows results.

export interface SourceSystem {
  name: string;
  connector: string;
  landing_location: string;
  description?: string | null;
}

export interface DomainSpec {
  domain: string;
  owner: string;
  description?: string | null;
  source_systems: SourceSystem[];
}

export interface DomainListItem extends DomainSpec {
  object_count: number;
  objects: string[];
}

export interface RunBrief {
  batch_id: string;
  file: string;
  status: string;
  message: string;
  started: string;
  finished: string;
  rows: Record<string, number>;
}

export interface TestSummary {
  total: number;
  passed: number;
  failed: number;
  warned: number;
}

export interface ObjectSummary {
  domain: string;
  object: string;
  description?: string | null;
  owner: string;
  system: string;
  connector: string;
  freshness_tier: string;
  load_mode: string;
  history: string;
  table_name: string;
  column_count: number;
  key: string[];
  spec_version: number;
  last_run: RunBrief | null;
  tests: TestSummary;
  open_alerts: number;
  base_rows: number;
}

export interface DomainOverview extends DomainSpec {
  objects: ObjectSummary[];
}

export interface Check {
  name: string;
  layer: string;
  passed: boolean;
  detail: string;
  samples: string[];
  blocking: boolean;
  status: "pass" | "FAIL" | "warn";
}

export interface Run extends RunBrief {
  checks: Check[];
  schema_change: { added: string[]; missing: string[]; reordered: boolean } | null;
}

export interface Column {
  name: string;
  source: string;
  type: string;
  required: boolean;
  pattern: string | null;
  time_zone_from: string | null;
  description: string | null;
}

export interface BusinessTest {
  name: string;
  rule: string;
  description: string | null;
  status: "active" | "to_confirm";
}

export interface ObjectSpec {
  spec_version: number;
  domain: string;
  object: string;
  description: string | null;
  owner: string;
  source: { system: string; connector: string; location: string; file_pattern: string; description: string | null };
  freshness_tier: string;
  load_mode: string;
  columns: Column[];
  key: string[];
  key_description: string | null;
  base: { history: string; dedupe: string; description: string | null };
  schema_change: string;
  tests: { generated: string[]; business: BusinessTest[] };
}

export interface SpecVersion {
  version: number;
  source: "repo" | "ui";
  published_at: string | null;
  approved_by: string | null;
  change: ChangeClass | null;
}

export type DraftStatus = "draft" | "approved" | "published" | "discarded";

export interface Draft {
  id: string;
  domain: string;
  object: string;
  base_version: number | null;
  spec: ObjectSpec;
  status: DraftStatus;
  source: string;
  source_event: string | null;
  valid: boolean;
  errors: FieldError[];
  change: ChangeClass | null;
  author: string;
  created: string;
  updated: string;
  approved_by: string | null;
  approved_at: string | null;
  published_version: number | null;
  published_at: string | null;
  yaml: string | null;
  live_yaml: string;
  drafter?: "rules" | "ai";
  ai?: AiDraftInfo | null;
}

/** What the AI drafter did for a draft; notice is set when it fell back to the rule-based draft. */
export interface AiDraftInfo {
  drafter: "rules" | "ai";
  provider: string;
  model: string;
  rationale: string[];
  notice: string | null;
  tries: number;
}

export interface AiStatus {
  provider: string;
  model: string;
  available: boolean;
  reason: string | null;
}

export interface ObjectDetail {
  summary: ObjectSummary;
  spec: ObjectSpec;
  yaml: string;
  versions: SpecVersion[];
  open_draft: Draft | null;
}

export interface SchemaEvent {
  object: string;
  file: string;
  batch_id: string;
  time: string;
  added: string[];
  missing: string[];
  decision: string;
  policy: string;
}

export interface DataPreview {
  layer: string;
  table: string;
  columns: string[];
  rows: Record<string, unknown>[];
  total: number;
}

export interface Sample {
  name: string;
  description: string;
}

export interface RunOption {
  value: string;
  label: string;
  hint: string;
}

export interface SampleFile {
  id: string;
  name: string;
  size: number;
  sha256: string;
  uploaded: string;
}

export interface ColumnProfile {
  header: string;
  name: string;
  type: string;
  nulls: number;
  null_rate: number;
  distinct: number;
  examples: string[];
  max_length: number;
  pattern: string | null;
}

export interface Profile {
  sample: SampleFile;
  rows: number;
  columns: ColumnProfile[];
  candidate_key: string[];
}

export interface FieldError {
  loc: string[];
  msg: string;
}

export interface ChangeClass {
  kind: "none" | "compatible" | "breaking";
  breaking: string[];
  compatible: string[];
}

export interface SpecPreview {
  valid: boolean;
  errors: FieldError[];
  yaml: string | null;
  change: ChangeClass | null;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
    } catch {
      /* keep statusText */
    }
    throw new Error(`${res.status}: ${detail}`);
  }
  return res.json() as Promise<T>;
}

const obj = (domain: string, name: string) => `/api/objects/${domain}/${name}`;

export const api = {
  domains: () => request<DomainListItem[]>("/api/domains"),
  health: () => request<{ status: string; engine: string }>("/api/health"),
  domain: (domain: string) => request<DomainOverview>(`/api/domains/${domain}`),
  object: (domain: string, name: string) => request<ObjectDetail>(obj(domain, name)),
  runs: (domain: string, name: string) => request<Run[]>(`${obj(domain, name)}/runs`),
  runNow: (domain: string, name: string, sample: string | null, force = false) =>
    request<{ results: Run[]; summary: ObjectSummary }>(`${obj(domain, name)}/runs`, {
      method: "POST",
      body: JSON.stringify({ sample, force }),
    }),
  schemaEvents: (domain: string, name: string) => request<SchemaEvent[]>(`${obj(domain, name)}/schema-events`),
  schemaEventDraft: (domain: string, name: string, batchId: string) =>
    request<{ spec: ObjectSpec; event: SchemaEvent }>(`${obj(domain, name)}/schema-events/${batchId}/draft`),
  data: (domain: string, name: string, layer: string) =>
    request<DataPreview>(`${obj(domain, name)}/data?layer=${layer}`),
  samples: () => request<Sample[]>("/api/samples"),
  startDraft: (domain: string, name: string, sourceEvent?: string | null) =>
    request<Draft>(`${obj(domain, name)}/drafts`, {
      method: "POST",
      body: JSON.stringify({ source_event: sourceEvent ?? null }),
    }),
  runOptions: (domain: string, name: string) => request<RunOption[]>(`${obj(domain, name)}/run-options`),
  uploadSample: async (file: File) => {
    const res = await fetch(`/api/samples/upload?filename=${encodeURIComponent(file.name)}`, {
      method: "POST",
      headers: { "Content-Type": "text/csv" },
      body: file,
    });
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new Error(`${res.status}: ${body.detail}`);
    }
    return (await res.json()) as SampleFile;
  },
  syntheticSamples: () => request<Sample[]>("/api/samples/synthetic"),
  createSynthetic: (name: string) => request<SampleFile>(`/api/samples/synthetic/${name}`, { method: "POST" }),
  profile: (sampleId: string) => request<Profile>(`/api/samples/${sampleId}/profile`),
  suggest: (domain: string, system: string, sampleId: string) =>
    request<{ object: string; file_pattern: string }>(
      `/api/onboard/suggest?domain=${domain}&system=${system}&sample_id=${sampleId}`,
    ),
  aiStatus: () => request<AiStatus>("/api/ai/status"),
  onboard: (body: { domain: string; system: string; object: string; sample_id: string; use_ai?: boolean }) =>
    request<Draft>("/api/onboard", { method: "POST", body: JSON.stringify(body) }),
  getDraft: (id: string) => request<Draft>(`/api/drafts/${id}`),
  saveDraft: (id: string, spec: ObjectSpec) =>
    request<Draft>(`/api/drafts/${id}`, { method: "PUT", body: JSON.stringify({ spec }) }),
  approveDraft: (id: string, confirmBreaking: boolean) =>
    request<Draft>(`/api/drafts/${id}/approve`, {
      method: "POST",
      body: JSON.stringify({ confirm_breaking: confirmBreaking }),
    }),
  publishDraft: (id: string) => request<Draft>(`/api/drafts/${id}/publish`, { method: "POST" }),
  discardDraft: (id: string) => request<Draft>(`/api/drafts/${id}`, { method: "DELETE" }),
  previewSpec: (spec: ObjectSpec, compareTo?: string) =>
    request<SpecPreview>("/api/spec/preview", {
      method: "POST",
      body: JSON.stringify({ spec, compare_to: compareTo ?? null }),
    }),
  reset: () => request<{ status: string }>("/api/local/reset", { method: "POST" }),
};
