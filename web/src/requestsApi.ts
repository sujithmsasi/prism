// Requests (D134): building or changing a model from a requirement, stage by stage, with the request agent.
import { request, type AiConfidence, type AiTotals, type ExampleCompare, type ReviewItem } from "@/api";

export type RequestStage = "capture" | "intent_review" | "spec" | "plan" | "build" | "verify" | "review" | "live";
export type ActorKind = "agent" | "person";

export interface RequestListItem {
  id: string;
  title: string;
  stage: RequestStage;
  stage_title: string;
  created: string;
  created_by: string;
  updated: string | null;
  model: string | null;
  model_name: string | null;
  layer: string | null;
  /** The new model a request built (a change request names its model in model). */
  built_model?: string | null;
  open_questions: number;
  open_flags: number;
  jira: string | null;
  /** Set once the request went live: the model version it published. */
  live?: { model: string; version: number | null; by: string; time: string } | null;
  /** Hidden from the list; every file is kept. */
  archived?: boolean;
  /** The person named on the current stage (D152); null when anyone allowed may act. */
  waiting_for?: string | null;
  /** The request type (D170): new_asset, change, minor_fix or emergency. */
  type?: RequestType | null;
  /** An Emergency went live before Review: a lead reviews it by the due date. */
  late_review?: LateReview | null;
}

export type RequestType = "new_asset" | "change" | "minor_fix" | "emergency";
export const REQUEST_TYPE_LABEL: Record<RequestType, string> = { new_asset: "New asset", change: "Change", minor_fix: "Minor fix", emergency: "Emergency" };
export interface LateReview {
  due: string;
  done: { by: string; time: string; note: string; late: boolean } | null;
}

/** Someone who can be named on a stage. The list comes from PRISM's sign-in users now, the company directory later. */
export interface Person {
  id: string;
  name: string;
  role: string;
}

/** Who is named on the current hand-off stage and who can take the next one (D152). */
export interface AssignView {
  source: string;
  current: { stage: RequestStage; title: string; choices: Person[]; user?: string; by?: string; time?: string } | null;
  next: { stage: RequestStage; title: string; choices: Person[]; default: string | null } | null;
  /** The people list could not be read (for example the company directory is not set up). */
  error: string | null;
  roles: Record<string, string>;
}

/** What deleting a request removes and keeps, for the confirm box. A Live request is archived instead. */
export interface DeletePlan {
  id: string;
  stage: RequestStage;
  allowed: boolean;
  reason: string | null;
  model_draft: { model: string; new: boolean } | null;
  removes: string[];
  keeps: string[];
}

export interface RequestMessage {
  id: number;
  role: ActorKind;
  author: string;
  time: string;
  text: string;
  notice?: string | null;
  drafter?: "ai" | "rules" | null;
  kind?: string;
}

export interface RequestSource {
  id: number;
  kind: "text" | "upload" | "jira" | "confluence";
  ref: string | null;
  name: string;
  text: string;
  added_by: string;
  time: string;
  summary?: string;
  acceptance_criteria?: string[];
  provenance?: { service: string; server: string; tool: string };
}

export interface RequestQuestion {
  id: string;
  topic: string | null;
  text: string;
  options: string[];
  why: string;
  answer: string | null;
  answered_by: string | null;
  time: string | null;
}

export interface FileVersion {
  version: number;
  author: string;
  actor_kind: ActorKind;
  time: string;
  note: string;
  drafter: "ai" | "rules" | null;
}

export interface RequestFlag {
  id: string;
  kind: string;
  /** The stage whose acceptance the flag blocks (spec when absent, from older requests). */
  stage?: RequestStage;
  severity: "high" | "medium";
  text: string;
  resolved_by: string | null;
  resolution: string | null;
  resolved_time: string | null;
  /** PRISM closed it: a person fixed it in the saved model (D207). */
  closed?: boolean;
  /** A change queued for the next rebuild; "Send queued changes to Build" sends every queued change at once. */
  change?: string | null;
  /** A model check that only warns: its name and the model it is on, so the page can link to it. */
  rule?: string | null;
  model?: string | null;
  /** What the agent or the rules would change, in one sentence; one click queues it as the change. */
  suggestion?: string | null;
  /** The decision came over from the last time this point was raised. */
  carried?: boolean;
  /** A change asked on this point went to the agent with the last redraft; the point came back from the rules. */
  sent?: boolean;
  /** A later review round raised this point for the first time. */
  new?: boolean;
  /** The flag of the last review round whose asked change this finding is about, and what the build did with it. */
  asked_before?: string | null;
  asked_result?: string | null;
  /** Checks the agent added in this build, decided together as one point. */
  rules?: string[];
  /** A setting PRISM can change itself (a check that should stop the run, missing key checks): using the suggestion
   * makes the change at once, with no rebuild (D168). */
  fix?: { kind: string; [key: string]: unknown } | null;
  /** The stage where this point was decided first; Review shows the Build decision instead of asking again (D168). */
  decided_in?: RequestStage | null;
  /** PRISM tried to make the setting change and could not; using the suggestion again queues it for Build. */
  fix_error?: string | null;
}

/** A review round that ended with changes sent to Build; the next Review is round + 1. */
export interface ReviewRound {
  round: number;
  time: string;
  by: string;
  changes: string[];
  flags: RequestFlag[];
}

export interface TimelineEvent {
  time: string;
  actor: string;
  actor_kind: ActorKind;
  event: string;
  detail: string;
}

export interface Acceptance {
  by: string;
  time: string;
  version: number;
  self_accepted: boolean;
}

export type FileName = "intent" | "spec" | "plan" | "build" | "test-record" | "review";

export interface CheckResult {
  id: string;
  text: string;
  how: "test" | "sql" | "person";
  check: string;
  status: "passed" | "failed" | "not_observed";
  message: string;
  by?: string;
  failed_rows?: number;
  samples?: Record<string, unknown>[];
  /** For a line waiting on a person: what to look at. */
  hint?: string;
  /** Set when a person turned the line into a check query or gave it its own check. */
  automated_by?: string;
  /** Card number check: values that look like card numbers, by column. */
  card_hits?: Record<string, number>;
  /** Personal column check: values without a mask, by column. */
  personal_open?: Record<string, number>;
  /** A worked example expects these columns and the output has none of them. */
  missing_columns?: string[];
  /** A failing worked example: its wrong, missing and extra rows (D173, D203). */
  compare?: ExampleCompare[];
  /** The columns the worked example tests (D203). */
  tested_columns?: string[];
  /** How many rows are wrong, missing or extra. `compare` holds the first ones. */
  compare_rows?: number;
  /** It passes, but only on example rows the agent wrote and no person has read yet (D162). */
  agent_only?: string[];
  /** The rows of those examples, so a person can read them in place. */
  agent_examples?: AgentExample[];
  /** The build read sample rows for an input, so this result is not about real data (D164). */
  on_sample?: boolean;
  /** What the line gave on the sample rows, when it waits because of them. */
  sample_result?: "failed";
}

/** Where one model input's rows came from in a build. "synthetic" means sample rows: nothing loaded yet. */
export interface InputSource {
  alias: string;
  ref?: string;
  rows: number | null;
  source: string | null;
}

/** A worked example the agent wrote: input rows per input and the output rows they must give. */
export interface AgentExample {
  name: string;
  description?: string | null;
  inputs: Record<string, Record<string, unknown>[]>;
  expect: Record<string, unknown>[];
  match: "contains" | "exact";
}

/** One way to fix a failed line, in plain words, before anything changes. */
export interface FixOption {
  id: string;
  title: string;
  /** check: the check changes and Verify runs again. model: back to Build with a note. */
  kind: "check" | "model";
  steps: string[];
  recommended: boolean;
  warning?: string | null;
  also_fixes: string[];
  /** Why this option cannot be picked now (the AI is not working). */
  blocked?: string | null;
  /** How sure this fix is, and what to check before picking it (D153). */
  confidence?: AiConfidence | null;
  checks?: ReviewItem[];
}

export interface FixPlan {
  line: string;
  problem: string;
  /** One finding per line, shown as bullets under the problem. */
  findings?: string[];
  /** Why the AI agent cannot change the model now, if it cannot. */
  ai_down?: string | null;
  options: FixOption[];
  time: string;
}

export interface CheckRun {
  status: "passed" | "failed" | "error";
  message: string;
  failed_rows?: number;
  samples?: Record<string, unknown>[];
}

/** Help for a line a person checks: what to look at, a check query and its result, and a note to accept. */
export interface CheckSuggestion {
  line: string;
  help: string;
  query: string | null;
  why: string | null;
  drafter: "ai" | "rules";
  notice: string | null;
  result: CheckRun | null;
  note: string | null;
  inputs: string[];
  /** The new build's name in a check query, and the version live now (none for a new model). */
  new?: string;
  published?: string | null;
  time: string;
}

export interface BuildTest {
  name: string;
  /** model test | model rule | model rule from this request | request check | SQL check | person */
  kind: string;
  covers: string[];
  why: string;
  runs: string;
  check: string;
  /** warned: a rule still to confirm found rows, or the model produced none. */
  status: CheckResult["status"] | "warned" | null;
  /** Examples only: who wrote the rows, and the person who read the agent's rows (D162). */
  written_by?: "agent" | "person" | null;
  read_by?: string | null;
  /** Another request wrote this example for its own lines: it runs here as a model test only (D173). */
  earlier?: boolean;
  request?: string | null;
}

export interface ChangeReport {
  model: string;
  time?: string;
  new?: boolean;
  error: string | null;
  spec_diff?: string[];
  sql_diff?: string[];
  inputs?: { alias: string; rows: number; source: string | null }[];
  before?: { rows: number; columns: { name: string; type: string }[] } | null;
  after?: { rows: number; columns: { name: string; type: string }[] };
  before_error?: string;
  rows?: { compared: boolean; reason?: string; added?: number; removed?: number; changed?: number; unchanged?: number;
    changed_columns?: { name: string; rows: number }[] } | null;
  columns?: { added: string[]; removed: string[]; type_changed: { name: string; before: string; after: string }[] };
  key_change?: { before: string[]; after: string[] };
  impact?: { downstream: { kind: string; name: string; uses_removed: string[]; uses_changed: string[] }[]; note: string };
  checks?: CheckResult[];
  tests: BuildTest[];
  /** Inputs with no loaded rows on either engine: the build read sample rows for them (D164). */
  sample_inputs?: string[];
}

export interface BuildChange {
  /** The number of the review point (F24) or the Verify line (A3) it came from; none for a person's own words (D208). */
  id?: string | null;
  /** What the point is about. */
  problem?: string | null;
  /** The fix that was asked for. */
  change: string;
  /** yes: made; already: no edit needed; no: not made; unknown: the agent did not say. */
  done: "yes" | "already" | "no" | "unknown";
  how: string;
}

export interface BuildRecord {
  ok: boolean;
  model: string;
  drafter: "ai" | "rules" | null;
  notice: string | null;
  /** Why the AI could not be used for this build, so the rules made it instead. */
  ai_down?: string | null;
  /** The AI did answer, but PRISM could not use the answer (too long, or declined): the connection works (D208). */
  ai_answered?: boolean;
  /** The AI gave no usable answer, and the SQL is as it was (D207). */
  sql_kept?: boolean;
  /** The agent changed how the model is built; the model before it can be brought back on the model page (D207). */
  kept_earlier?: boolean;
  /** The kept model is one a person saved; a second agent build does not replace it (D207). */
  kept_person?: boolean;
  /** A person changed the model on the model page after this agent build (D207). */
  edited?: boolean;
  /** What the agent did with each change it was asked for in this build. */
  changes?: BuildChange[];
  error: string | null;
  time: string;
  /** What the build changed, who reads the model, and every test with its result. */
  report?: ChangeReport;
}

export interface VerifyRecord {
  ok: boolean;
  error: string | null;
  row_count: number;
  /** Inputs with no loaded rows on either engine: the build read sample rows for them (D164). */
  sample_inputs?: string[];
  inputs?: InputSource[];
  columns: string[];
  results: CheckResult[];
  time: string;
  model: string;
}

export interface LiveRecord {
  model: string;
  by: string;
  time: string;
  version: number | null;
  pull_request: { number: number; url: string | null; repo: string; by: string; time: string } | null;
  /** High findings a person went past at approval. */
  overrides?: string[];
}

export interface RequestOverride {
  id: string;
  text: string;
  by: string;
  reason: string;
}

/** Whether a Live request can be rolled back, and to which version (D147). */
export interface RollbackPlan {
  id: string;
  model: string | null;
  from_version: number | null;
  to_version: number | null;
  allowed: boolean;
  reason: string | null;
}

/** An action running on a request now (D172): only one runs at a time. */
export interface RequestWork {
  action: string;
  label: string;
  by: string;
  since: string;
}

export interface ChangeRequest {
  id: string;
  domain: string;
  title: string;
  stage: RequestStage;
  created: string;
  created_by: string;
  updated: string;
  model: string | null;
  model_name: string | null;
  layer: string | null;
  inputs: string[];
  drafter?: "ai" | "rules";
  messages: RequestMessage[];
  sources: RequestSource[];
  questions: RequestQuestion[];
  assumptions: { id: string; text: string }[];
  files: Partial<Record<FileName, FileVersion[]>>;
  current: Partial<Record<FileName, string | null>>;
  accepted: Partial<Record<FileName, Acceptance>>;
  build?: BuildRecord;
  verify?: VerifyRecord;
  review?: { drafter: string; summary: string; findings: { severity: string; text: string }[]; model: string };
  live?: LiveRecord;
  /** This request puts back an earlier version of the model (D147). */
  rollback?: { of: string; model: string; from_version: number | null; to_version: number; reason: string } | null;
  /** The request that rolls this one back, once started. */
  rolled_back_by?: string | null;
  /** Seconds spent in each stage so far. */
  durations?: Partial<Record<RequestStage, number>>;
  /** The person who started the request and everyone who built it (D167); none of them can approve it. */
  authors?: string[];
  /** Plan, Build or Verify with no engineer named: it waits until someone names one (D167). */
  needs_engineer?: boolean;
  /** Review is approved and the request waits for the named engineer to make it live (D169). */
  releasing?: boolean;
  approved?: { by: string; time: string; version: number } | null;
  /** Who is named per hand-off; engineer holds Plan, Build and Verify (D165). */
  assignees?: Record<string, { user: string; by: string; time: string }>;
  /** The signed-in person started or built this request: in Review they wait for another person. */
  viewer_is_author?: boolean;
  /** Someone else accepts this stage (intent and spec: not the starter; review: not an author), so it is locked for the viewer. */
  viewer_waits?: boolean;
  /** The person named on the current stage (D152): only they act on it. */
  waiting_for?: string | null;
  /** What PRISM is doing on this request right now, for example a build another page started (D172). */
  working?: RequestWork | null;
  /** The model on the model page (D207). changed: it has edits this request has not taken in. edited: a person
   *  changed it after the last agent build. */
  saved_model?: { changed: boolean; edited: boolean } | null;
  /** Sending the queued changes starts an agent build (PRISM does not make them all by itself). */
  queued_build?: boolean;
  assign?: AssignView;
  /** The viewer may change who the current stage is with (the person named, who named them, or an admin). */
  can_reassign?: boolean;
  /** Suggestions for lines a person checks, by line id. */
  suggestions?: Record<string, CheckSuggestion>;
  /** Fix with agent: the plan for a failed line, shown before anything changes. */
  fixes?: Record<string, FixPlan>;
  /** Model changes picked in Fix with agent, waiting for one rebuild. */
  queued_fixes?: Record<string, { title: string; note: string; by: string; time: string }>;
  /** High findings a person chose to go past, with their reason (shown beside Approve). */
  overrides?: RequestOverride[];
  review_rounds?: ReviewRound[];
  /** AI calls made for this request (D145): tokens, cache share and estimated cost. */
  ai_use?: AiTotals;
  /** A change request whose words describe another layer: the spec flags it and offers a new model. */
  target_hint?: { layer: string; model_name: string } | null;
  flags: RequestFlag[];
  timeline: TimelineEvent[];
  /** skipped: the request type leaves this step out (D170). */
  stages: { id: RequestStage; title: string; built: boolean; entered: string | null; skipped?: boolean }[];
  type?: RequestType | null;
  type_label?: string | null;
  late_review?: LateReview | null;
  /** Set when the type leaves out Review (an Emergency): days a lead has to review it after it is live (D170). */
  review_within_days?: number;
  can_accept: boolean;
  accept_block: string | null;
}

export interface WorkItemService {
  mode: "mock" | "mcp";
  server_url: string | null;
  auth: "oauth" | "token";
  token_env: string | null;
  token_set: boolean;
}

export interface WorkItemsView {
  editable: boolean;
  jira: WorkItemService;
  confluence: WorkItemService;
}

export interface StoryHit {
  key: string;
  summary: string;
  status: string;
}

const base = (d: string) => `/api/domains/${encodeURIComponent(d)}/requests`;
const one = (d: string, id: string) => `${base(d)}/${encodeURIComponent(id)}`;
const post = (body: unknown) => ({ method: "POST", body: JSON.stringify(body) });

export const requestsApi = {
  list: (d: string, model?: string | null) =>
    request<RequestListItem[]>(`${base(d)}${model ? `?model=${encodeURIComponent(model)}` : ""}`),
  create: (d: string, body: { text: string; model?: string | null; story?: string | null; layer?: string | null; type?: RequestType | null }) =>
    request<ChangeRequest>(base(d), post(body)),
  get: (d: string, id: string) => request<ChangeRequest>(one(d, id)),
  remove: (d: string, id: string, modelDraft: "keep" | "remove" = "keep") =>
    request<{ id: string; deleted: boolean }>(`${one(d, id)}?model_draft=${modelDraft}`, { method: "DELETE" }),
  deletePlan: (d: string, id: string) => request<DeletePlan>(`${one(d, id)}/delete-plan`),
  rollbackPlan: (d: string, id: string) => request<RollbackPlan>(`${one(d, id)}/rollback-plan`),
  rollback: (d: string, id: string, text: string) => request<ChangeRequest>(`${one(d, id)}/rollback`, post({ text })),
  archive: (d: string, id: string) => request<ChangeRequest>(`${one(d, id)}/archive`, post({})),
  message: (d: string, id: string, text: string) => request<ChangeRequest>(`${one(d, id)}/messages`, post({ text })),
  answer: (d: string, id: string, question: string, answer: string) =>
    request<ChangeRequest>(`${one(d, id)}/questions/${encodeURIComponent(question)}`, post({ answer })),
  addSource: (d: string, id: string, source: { kind: RequestSource["kind"]; name?: string; text?: string; ref?: string }) =>
    request<ChangeRequest>(`${one(d, id)}/sources`, post(source)),
  editFile: (d: string, id: string, file: FileName, content: string, note = "") =>
    request<ChangeRequest>(`${one(d, id)}/files/${file}`, { method: "PUT", body: JSON.stringify({ content, note }) }),
  fileVersion: (d: string, id: string, file: string, version: number) =>
    request<{ file: string; version: number; content: string }>(`${one(d, id)}/files/${file}/${version}`),
  /** assignee: who takes the next stage; "" names no one; left out keeps the default (D152). */
  submit: (d: string, id: string, assignee?: string) =>
    request<ChangeRequest>(`${one(d, id)}/submit`, assignee === undefined ? { method: "POST" } : post({ assignee })),
  accept: (d: string, id: string, assignee?: string) =>
    request<ChangeRequest>(`${one(d, id)}/accept`, assignee === undefined ? { method: "POST" } : post({ assignee })),
  assign: (d: string, id: string, user: string) => request<ChangeRequest>(`${one(d, id)}/assign`, post({ user })),
  sendBack: (d: string, id: string, text: string) => request<ChangeRequest>(`${one(d, id)}/send-back`, post({ text })),
  /** The engineer asks the steward to change what was agreed: back to Spec with the note (D165). */
  specChange: (d: string, id: string, text: string) => request<ChangeRequest>(`${one(d, id)}/spec-change`, post({ text })),
  /** A lead reviews an Emergency after it went live (D170). */
  lateReview: (d: string, id: string, text: string) => request<ChangeRequest>(`${one(d, id)}/late-review`, post({ text })),
  /** Take back a Review approval before the request goes live: back at Review with the approver (D169). */
  withdrawApproval: (d: string, id: string, text: string) => request<ChangeRequest>(`${one(d, id)}/withdraw-approval`, post({ text })),
  resolveFlag: (d: string, id: string, flag: string, text: string, change = false) =>
    request<ChangeRequest>(`${one(d, id)}/flags/${encodeURIComponent(flag)}/resolve`, post(change ? { text, change } : { text })),
  /** Use the agent's suggestion on one flag: a setting change is made now, any other change is queued (D168). */
  useSuggestion: (d: string, id: string, flag: string) =>
    request<ChangeRequest>(`${one(d, id)}/flags/${encodeURIComponent(flag)}/use`, { method: "POST" }),
  /** Use the agent's suggestion on every open flag of this stage that has one (D168). */
  useAll: (d: string, id: string) => request<ChangeRequest>(`${one(d, id)}/flags/use-all`, { method: "POST" }),
  reopenFlag: (d: string, id: string, flag: string) =>
    request<ChangeRequest>(`${one(d, id)}/flags/${encodeURIComponent(flag)}/reopen`, { method: "POST" }),
  confirmCheck: (d: string, id: string, check: string, result: "passed" | "failed", note: string) =>
    request<ChangeRequest>(`${one(d, id)}/checks/${encodeURIComponent(check)}`, post({ result, note })),
  draftStage: (d: string, id: string) => request<ChangeRequest>(`${one(d, id)}/draft`, { method: "POST" }),
  suggestCheck: (d: string, id: string, check: string) =>
    request<ChangeRequest>(`${one(d, id)}/checks/${encodeURIComponent(check)}/suggest`, { method: "POST" }),
  automateCheck: (d: string, id: string, check: string, sql: string) =>
    request<ChangeRequest>(`${one(d, id)}/checks/${encodeURIComponent(check)}/automate`, post({ sql })),
  manualCheck: (d: string, id: string, check: string) =>
    request<ChangeRequest>(`${one(d, id)}/checks/${encodeURIComponent(check)}/manual`, { method: "POST" }),
  fixPlan: (d: string, id: string, check: string) =>
    request<ChangeRequest>(`${one(d, id)}/checks/${encodeURIComponent(check)}/fix-plan`, { method: "POST" }),
  applyFix: (d: string, id: string, check: string, option: string, text?: string, checked: string[] = []) =>
    request<ChangeRequest>(`${one(d, id)}/checks/${encodeURIComponent(check)}/fix`, post({ option, text: text ?? null, checked })),
  unqueueFix: (d: string, id: string, check: string) =>
    request<ChangeRequest>(`${one(d, id)}/checks/${encodeURIComponent(check)}/fix/undo`, { method: "POST" }),
  tryCheck: (d: string, id: string, sql: string) => request<CheckRun>(`${one(d, id)}/check-query`, post({ sql })),
  newModel: (d: string, id: string) => request<ChangeRequest>(`${one(d, id)}/new-model`, { method: "POST" }),
  writeExamples: (d: string, id: string) => request<ChangeRequest>(`${one(d, id)}/examples`, { method: "POST" }),
  readExample: (d: string, id: string, example: string) =>
    request<ChangeRequest>(`${one(d, id)}/examples/${encodeURIComponent(example)}/read`, { method: "POST" }),
  refreshReport: (d: string, id: string) => request<ChangeRequest>(`${one(d, id)}/report`, { method: "POST" }),
  useModel: (d: string, id: string) => request<ChangeRequest>(`${one(d, id)}/use-model`, { method: "POST" }),
  rerunVerify: (d: string, id: string) => request<ChangeRequest>(`${one(d, id)}/verify`, { method: "POST" }),
  openPullRequest: (d: string, id: string) => request<ChangeRequest>(`${one(d, id)}/pull-request`, post({})),
  stories: (q: string) => request<StoryHit[]>(`/api/work-items/stories?q=${encodeURIComponent(q)}`),
  settings: () => request<WorkItemsView>("/api/settings/work-items"),
  saveSettings: (values: Partial<Record<"jira" | "confluence", Omit<WorkItemService, "token_set">>>) =>
    request<WorkItemsView>("/api/settings/work-items", { method: "PUT", body: JSON.stringify(values) }),
  testConnection: (service: "jira" | "confluence") =>
    request<{ ok: boolean; mode: string; message: string }>(`/api/settings/work-items/${service}/test`, { method: "POST" }),
};

/** A .md or .txt file's text, read in the browser (Word and PDF need a reader that is not installed). */
export async function readTextFile(file: File): Promise<string> {
  if (!/\.(md|markdown|txt)$/i.test(file.name)) throw new Error(`${file.name}: upload a .md or .txt file`);
  if (file.size > 200_000) throw new Error(`${file.name} is larger than 200 KB`);
  return file.text();
}
