// Types and calls for the PRISM API. The API (and core behind it) owns every rule; the UI only shows results.

/** One way a source system delivers data, with the settings that depend on it (D104). */
export interface SystemMethod {
  connector: string;
  cdc_tool?: "qlik" | "aws_dms" | null;
  landing_location?: string | null;
  connection_ref?: string | null;
  /** salesforce: more named connections besides the default connection_ref, one per org (D124). */
  connections?: { name: string; connection_ref: string; description?: string | null }[] | null;
}

/** A Salesforce connection of a system (D124): "default" is the method's own connection_ref. */
export interface SalesforceConnectionRef {
  name: string;
  connection_ref: string;
  description: string | null;
  configured: boolean;
}

/** The query string that picks a named Salesforce connection; the default needs none. */
export const connQuery = (connection?: string | null) =>
  connection && connection !== "default" ? `?connection=${encodeURIComponent(connection)}` : "";

/** A business system (D57) and the methods it delivers data by (D104). */
export interface SourceSystem {
  name: string;
  methods: SystemMethod[];
  owner?: string | null;
  description?: string | null;
}

/** A method on the system page: its key (file_csv, jdbc, cdc_qlik, cdc_aws_dms...), objects using it, and whether
 * the system lists it (a hand-written spec can use a method the system does not list). */
export interface SystemMethodView extends SystemMethod {
  method: string;
  object_count: number;
  configured: boolean;
}

export interface DomainSpec {
  domain: string;
  owner: string;
  description?: string | null;
  steward?: string | null;
  classification?: "public" | "internal" | "confidential" | "restricted" | null;
  tags?: string[];
  source_systems: SourceSystem[];
  repositories?: DomainRepository[];
}

export interface DomainDetails {
  owner: string;
  description?: string | null;
  steward?: string | null;
  classification?: string | null;
  tags?: string[];
  /** Left out keeps the domain's repository links (D86). */
  repositories?: Partial<DomainRepository>[];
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
  /** The engine that loaded it: local_iceberg or spark_iceberg (D64). */
  engine?: string;
}

export interface LogLine {
  time: string;
  level: "info" | "warn" | "error" | "spark";
  text: string;
}

export interface EngineOption {
  value: "local" | "spark";
  label: string;
  available: boolean;
  reason: string;
  default: boolean;
  detail?: string;
}

export interface TestSummary {
  total: number;
  passed: number;
  failed: number;
  warned: number;
}

/** A table's own refresh on its spec (D183); blank values use the standard of its speed. */
export interface Refresh {
  every: string | null;
  allowed_delay: string | null;
}

/** The refresh a table really has: its own values, else the standard of its speed (D183). */
export interface EffectiveRefresh {
  speed: string | null;
  every: string | null;
  every_from: "spec" | "standard" | null;
  allowed_delay: string | null;
  allowed_delay_from: "spec" | "standard" | null;
}

export type FreshnessStandards = Record<string, { every: string | null; allowed_delay: string | null; slowest: string | null }>;

export interface RegisterUser {
  model: string;
  layer: string;
}

/** One table of the register (D183). `feeds` are the masters and marts it reaches, through other models too. */
export interface RegisterTable extends EffectiveRefresh {
  kind: "object" | "child_table" | "base_copy" | "model";
  name: string;
  parent?: string;
  table: string;
  layer: string;
  description?: string | null;
  system: string | null;
  owner: string | null;
  owner_from: "spec" | "domain" | null;
  used_by: RegisterUser[];
  feeds: RegisterUser[];
  day_check: { word: DayWord; date: string } | null;
  flags: { code: string; kind: "speed" | "details"; message: string }[];
}

// Lineage (D193) ----------------------------------------------------------------------------------

export type LineageLayer = "source" | "staging" | "datalake" | "base_copy" | "base" | "master" | "mart";
export type ValueKind = "copy" | "rename" | "cast" | "transform" | "aggregate" | "system";
export type RowKind = "filter" | "join_key" | "group_by" | "order";

export interface LineageTable {
  id: string;
  name: string;
  layer: LineageLayer;
  kind: "source" | "object" | "child_table" | "base_copy" | "model";
  /** The object that a source, staging or datalake table belongs to. */
  object: string | null;
  system: string | null;
  status: "published" | "draft";
  description: string | null;
  /** Why PRISM cannot follow the SQL of this model. */
  problem: string | null;
  column_count: number;
}

export interface LineageColumn {
  name: string;
  type: string | null;
  description: string | null;
  /** PRISM adds this column. */
  system: boolean;
  classification: string | null;
  /** The SQL that makes the value, first to last. */
  made_by: { step: string; sql: string }[];
  /** Why PRISM cannot say where the column comes from. */
  unknown: string | null;
}

export interface LineageEnd {
  table: string;
  column: string;
  kind: ValueKind;
}

/** A column that decides which rows the `target` table has. */
export interface LineageRule {
  table: string;
  column: string;
  kind: RowKind;
  target: string;
  condition: string;
}

export interface LineageLink {
  source: string;
  target: string;
}

export interface LineageMapData {
  tables: LineageTable[];
  links: LineageLink[];
}

export interface LineageOverview {
  domain: string;
  tables: (LineageTable & { columns: string[] })[];
  links: LineageLink[];
}

export interface TableLineage {
  table: LineageTable;
  columns: (LineageColumn & { from: LineageEnd[]; used_by: LineageEnd[]; decides: LineageRule[] })[];
  rules: LineageRule[];
  map: LineageMapData;
}

export interface ColumnLineage {
  table: string;
  column: string;
  tables: (LineageTable & { columns: LineageColumn[] })[];
  edges: { source: LineageEnd; target: LineageEnd; kind: ValueKind }[];
  decides: LineageRule[];
}

/** A column that a changed spec takes away, renames or gives another type, and the models that use it (D193). */
export interface ColumnImpact {
  table: string;
  column: string;
  change: "removed" | "renamed" | "type";
  to: string | null;
  models: { model: string; layer: string; status: string; columns: string[]; rows: RowKind[] }[];
  /** Models that read the table with SQL that PRISM cannot follow. */
  unclear: string[];
}

// Knowledge notes (D225) --------------------------------------------------------------------------

export type NoteKind = "industry" | "company" | "learned" | "technology";
export type NoteStatus = "draft" | "approved" | "retired";
export interface NoteAbout { systems: string[]; objects: string[]; columns: string[] }
export interface NoteSource { title: string | null; link: string | null; read_on: string | null }

/** One note without its text, as the list shows it. */
export interface NoteRow {
  id: string;
  area: string;
  title: string;
  kind: NoteKind;
  applies_to: NoteAbout;
  terms: string[];
  source: NoteSource;
  status: NoteStatus;
  written_by: string | null;
  written_at: string | null;
  approved_by: string | null;
  approved_at: string | null;
  check_again_after: string | null;
  retired_by: string | null;
  retired_at: string | null;
  retire_reason: string | null;
  hash: string;
  check_again: boolean;
  change_waiting: boolean;
}

export type Note = Omit<NoteRow, "change_waiting"> & { text: string };

/** The note in use (approved or retired), and the draft that waits for approval. */
export interface NoteView { id: string; note: Note | null; draft: Note | null }

export interface KnowledgeOverview {
  notes: NoteRow[];
  counts: Record<NoteStatus, number>;
  kinds: NoteKind[];
  areas: string[];
  unreadable: string[];
  limits: { title: number; text: number };
  folder: { path: string; kept: boolean };
  starter: { area: string; title: string; notes: number; added: number }[];
}

export interface NoteValues {
  title: string;
  area?: string;
  kind: NoteKind;
  text: string;
  applies_to: NoteAbout;
  terms: string[];
  source: NoteSource;
}

export interface NoteHit { id: string; title: string; status: NoteStatus; excerpt: string }

// Business glossary (D195) ------------------------------------------------------------------------

export type GlossaryRuleName = "description" | "classification" | "cde" | "level" | "term" | "calculation";

/** One rule of a column. `by` says where the value comes from; `checked`: a person or the spec stands behind it. */
export interface GlossaryRule<T = string> {
  value: T | null;
  by: "person" | "spec" | "inherited" | "agent" | "prism" | null;
  checked: boolean;
  reason: string | null;
  stale: boolean;
  who: string | null;
  source: { table: string; column: string } | null;
}

export type GlossaryRules = { [K in Exclude<GlossaryRuleName, "cde">]: GlossaryRule } & { cde: GlossaryRule<boolean> };

export interface GlossaryTableRow {
  id: string;
  name: string;
  layer: LineageLayer;
  kind: string;
  status: string;
  description: string | null;
  problem: string | null;
  columns: number;
  described: number;
  cdes: number;
  drafts: number;
  to_check: number;
}

export type TermStatus = "draft" | "checked" | "in_catalogue" | "retired";

export interface NameProblem {
  rule: string;
  message: string;
}

export interface GlossaryTerm {
  id: string;
  name: string;
  definition: string | null;
  example: string | null;
  synonyms: string[];
  owner: string | null;
  steward: string | null;
  classification: string | null;
  taxonomy: string | null;
  links: string[];
  status: TermStatus;
  was_in_catalogue?: boolean;
  by: "person" | "agent";
  who: string | null;
  reason: string | null;
  used_by: { table: string; name: string; layer: LineageLayer; column: string }[];
  problems: NameProblem[];
  highest: string | null;
}

export interface GlossaryOverview {
  domain: string;
  tables: GlossaryTableRow[];
  terms: GlossaryTerm[];
  labels: string[];
  levels: string[];
}

export interface GlossaryColumn {
  name: string;
  type: string | null;
  system: boolean;
  kind: "same" | "worked_out" | "unknown" | "own" | "system";
  unknown: string | null;
  key: boolean;
  inputs: { table: string; name: string; column: string; kind: ValueKind }[];
  rules: GlossaryRules;
  to_check: { rule: GlossaryRuleName; message: string }[];
  calculation_needed: boolean;
}

export type GlossaryDetails = Record<"master_layer" | "data_owner" | "technical_stewards" | "business_stewards" | "data_science_lead", string | null>;

export interface GlossaryTable {
  table: LineageTable;
  columns: GlossaryColumn[];
  details: GlossaryDetails;
  in_sheet: boolean;
  labels: string[];
  sensitive_labels: string[];
  levels: string[];
  terms: { id: string; name: string; status: TermStatus }[];
  drafted?: { columns: string[]; drafter: "ai" | "rules" | null; notice: string | null };
}

export type GlossaryChanges = Partial<Record<GlossaryRuleName, string | boolean | null>>;
export type TermValues = Partial<Pick<GlossaryTerm, "name" | "definition" | "example" | "synonyms" | "owner" | "steward" | "classification" | "taxonomy" | "links" | "status">>;

export interface NameCheck {
  name: string;
  problems: NameProblem[];
  better: string | null;
}

export type DayWord = "same" | "different" | "behind" | "source_moved" | "not_checked";

/** One number of the end of day check (D204), as text so that a long decimal stays exact. */
export interface DayCheckLine {
  line: string; // "rows", the column of a total, or the name of a model's line
  group: string | null;
  source: string;
  target: string;
  difference: string;
  word: DayWord;
  // Of a model only (D209): the input that is compared, and the SQL of both sides
  input?: string;
  source_sql?: string;
  target_sql?: string;
  tolerance?: number;
}

export interface DayCheckTable {
  kind: "object" | "model";
  layer: string;
  name: string;
  table: string;
  system: string | null;
  word: DayWord | null; // null: no check for this day yet
  reason: string;
  moved: number;
  keys: { only_source: string[]; only_target: string[]; more_source: number; more_target: number } | null;
  lines: DayCheckLine[];
  engine: string | null;
  checked_at: string | null;
  history: { date: string; word: DayWord | null }[];
}

export interface DayCheck {
  domain: string;
  business_date: string;
  suggested_date: string;
  tables: DayCheckTable[];
  summary: Record<DayWord | "no_check", number>;
  checked_at: string | null;
}

export interface Register {
  domain: string;
  domain_owner: string | null;
  tables: RegisterTable[];
  summary: { tables: number; speeds: Record<string, number>; to_check_speed: number; to_check_details: number };
  draft_models: string[];
}

export interface ObjectSummary {
  domain: string;
  object: string;
  description?: string | null;
  owner: string;
  system: string;
  connector: string;
  method?: string; // connector, with the CDC tool for cdc objects: cdc_qlik, cdc_aws_dms (D104)
  freshness_tier: string;
  refresh?: EffectiveRefresh;
  load_mode: string;
  history: string;
  base_enabled?: boolean; // false: the object keeps no 1:1 base table (D71)
  table_name: string;
  column_count: number;
  key: string[];
  spec_version: number;
  last_run: RunBrief | null;
  tests: TestSummary;
  open_alerts: number;
  open_draft?: boolean;
  health?: Health;
  source?: Record<string, string | null>;
  group?: string | null;
  tags?: string[];
  runnable?: boolean;
  base_rows: number;
  datalake_rows?: number;
  /** JSON objects: the lists inside a record that have their own table (D178). */
  child_tables?: ChildTableSummary[];
}

export interface ChildTableSummary {
  name: string;
  object: string;
  path: string;
  description: string | null;
  key: string[];
  column_count: number;
  table_name: string;
  datalake_rows: number;
}

/** How a JSON file was split, and what changed in each table (D178). */
export interface JsonRun {
  layout: string;
  records: number;
  changed: number;
  unchanged: number;
  left_out: number;
  left_out_why?: string;
  parts: number;
  megabytes: number;
  split_seconds: number;
  tables: { ref: string; table: string; new: number; changed: number; unchanged: number; closed: number }[];
}

/** Worst first; drives the health dots (D42). */
export type Health = "failed" | "schema_change" | "draft" | "healthy" | "never_run";

export interface SystemCard extends Omit<SourceSystem, "methods"> {
  methods: SystemMethodView[];
  object_count: number;
  health: Health;
  last_run: RunBrief | null;
  failed: number;
  schema_changes: number;
  open_drafts: number;
  groups: string[];
  freshness_tiers: string[];
}

export interface AttentionItem {
  object: string;
  system: string | null;
  kind: "run_failed" | "tests_failed" | "schema_change" | "draft";
  severity: "bad" | "warn" | "info";
  message: string;
  time: string | null;
  draft_id?: string;
  new_object?: boolean;
}

export interface DomainPage extends DomainSpec {
  kpis: {
    objects: number;
    healthy: number;
    failed: number;
    never_run: number;
    schema_changes: number;
    open_drafts: number;
    base_rows: number;
    datalake_rows?: number;
  };
  systems: SystemCard[];
  needs_attention: AttentionItem[];
}

export interface SidebarObject {
  name: string;
  health: Health;
}

export interface SidebarData {
  domain: string;
  systems: (Pick<SystemCard, "name" | "methods" | "object_count" | "health"> & {
    /** The system's objects by name, for the side menu's tree (D157); absent from older servers. */
    objects?: SidebarObject[];
  })[];
  /** Models per layer (D132); absent from older servers. */
  models?: { base: number; master: number; mart: number; total: number };
  /** Requests not yet live (D134); absent from older servers. */
  requests_open?: number;
}

export interface SourceSystemPage {
  domain: string;
  domain_owner: string;
  system: SystemCard;
  objects: ObjectSummary[];
  drafts: AttentionItem[];
  runs: (RunBrief & { object: string })[];
  /** Whether the UI can rename this system, and why not (D75). */
  rename?: RenameCheck;
  delete?: RenameCheck;
}

export interface SearchHit {
  kind: "domain" | "system" | "object" | "column";
  domain: string;
  system?: string;
  object?: string;
  column?: string;
  label: string;
  detail?: string | null;
}

export interface SettingField {
  value: string | number | null;
  effective: string | number | null;
  source: string;
  env_var: string | null;
  locked: boolean;
}

export type LlmFieldName =
  | "provider" | "model_id" | "region" | "aws_profile" | "effort" | "timeout_seconds" | "bedrock_api"
  | "light_model_id" | "light_steps";

export type ConnectionState = "not_set_up" | "sso_expired" | "connected" | "failed" | "untested";

export interface SsoSession {
  state: "signed_in" | "expired" | "not_signed_in";
  expires_at: string | null;
  seconds_left: number;
}

export interface ConnectionStatus {
  state: ConnectionState;
  provider: string;
  model: string;
  profile: string | null;
  message: string | null;
  session?: SsoSession | null;
  tested_at?: string;
}

export interface LlmSettingsView {
  editable: boolean;
  fields: Record<LlmFieldName, SettingField>;
  defaults: {
    model_id: Record<string, string>;
    effort: string;
    timeout_seconds: number;
    light_model_id?: Record<string, string>;
    light_steps?: string;
  };
  /** The AI steps, for choosing which ones use the small model. */
  steps?: { id: string; label: string }[];
  options: { provider: string[]; effort: string[]; bedrock_api: string[]; regions: string[] };
  api_key: { env_var: string; set: boolean; last4: string | null; source: string | null; file_last4?: string | null };
  aws_profile_env: string;
  aws_cli: boolean;
  last_test: { time: string; ok: boolean; provider: string; model: string; latency_ms: number | null; message: string } | null;
  status: ConnectionStatus;
}

export interface AwsProfile {
  name: string;
  kind: "sso" | "static" | "other";
  region: string | null;
  sso_session: string | null;
  sso_region: string | null;
  account: string | null;
  role_name: string | null;
  has_start_url: boolean;
  session: SsoSession | null;
}

export interface TestStep {
  name: "sdk" | "credentials" | "call";
  ok: boolean;
  detail: string;
  action?: "sso_login";
  command?: string;
}

export interface TestResult {
  ok: boolean;
  provider: string;
  model: string;
  steps: TestStep[];
  latency_ms: number | null;
  time: string;
  message: string | null;
}

export interface SsoJob {
  id: string;
  profile: string;
  state: "running" | "succeeded" | "failed" | "cli_missing";
  output: string[];
  code: string | null;
  url: string | null;
  command: string;
  message: string | null;
  install_url?: string;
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
  /** The run group run this run belonged to (D91). */
  run_group?: { group: string; group_run_id: string };
  spec_version?: number | null;
  /** Set when the file was loaded before and this run reprocessed it (D44). */
  reprocessed_from?: string | null;
  schema_change: { added: string[]; missing: string[]; reordered: boolean } | null;
  /** The earlier published spec version whose columns the file had (D106). */
  layout_version?: number | null;
  /** Spec columns the file lacked, loaded blank (D106). */
  blank_columns?: string[];
  json?: JsonRun;
  /** REST API objects with tables for lists: what changed in each table (D179). */
  rest_api?: { window: string; pages: number; records: number; tables?: JsonRun["tables"] };
  /** On the last result of Run now: the live marts that ran after it (D211). */
  live_marts?: LiveMartRun[];
  /** When the rows came to staging, for a batch that waited there before the datalake took it (D212). */
  staged?: string | null;
}

/** The rows of an object that wait in staging, and whether a load can stop there (D212). */
export interface WaitingRows {
  can_wait: boolean;
  reason: string | null;
  rows: number;
  since: string | null;
  batches: { batch_id: string; file: string; rows: number; etl_business_date: string; staged_at: string }[];
}

export interface Column {
  name: string;
  source: string;
  type: string;
  required: boolean;
  pattern: string | null;
  time_zone_from: string | null;
  description: string | null;
  /** Sensitivity label from the scheme in config; decides what the AI sees of this column's values (D154). */
  classification?: string | null;
  /** JSON files and REST APIs: which value to take when the path holds a list (D178). */
  pick?: "winner" | "first" | "all" | "count" | "json" | null;
  /** Loaded to staging and left out of the datalake and base (D182). */
  staging_only?: boolean;
}

/** A column PRISM adds to its tables, the same for every source type (D182). */
export interface StandardColumn {
  id: string;
  name: string;
  /** The name PRISM starts with. */
  standard_name: string;
  group: "key" | "load" | "history" | "audit";
  type: string;
  meaning: string;
  layers: ("staging" | "datalake" | "base")[];
  /** Before the source columns; the others come after them. */
  first: boolean;
  /** Only in tables that keep history, in child tables, or in the Spark engine's tables. */
  only: "history" | "child" | "spark" | null;
  can_rename: boolean;
  /** Names it had before. */
  earlier: string[];
  used_in: { kind: "model" | "query"; domain: string; name: string }[];
}

export interface StandardsView {
  editable: boolean;
  columns: StandardColumn[];
}

/** A list inside a JSON record, kept as its own table: one row per item (D178). */
export interface ChildTable {
  name: string;
  path: string;
  description: string | null;
  columns: Column[];
  key: string[];
}

export interface JsonMatch {
  path: string;
  equals: string | string[];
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
  source: SpecSource;
  group?: string | null;
  tags?: string[];
  freshness_tier: string;
  refresh?: Refresh | null;
  load_mode: string;
  columns: Column[];
  key: string[];
  key_description: string | null;
  child_tables?: ChildTable[];
  day_check?: { totals: string[]; by?: string | null } | null;
  datalake?: {
    history: string;
    effective_date?: string | null;
    effective_date_column?: string | null;
    effective_date_pattern?: string | null;
    effective_date_format?: string | null;
    /** Also list the keys and columns each load changed (D187). */
    change_list?: boolean;
    /** Iceberg format of the tables a load merges into; left out: 2 (D198). */
    table_format?: 2 | 3;
    description: string | null;
  };
  // enabled: also keep a 1:1 base table of the datalake's current rows; onboarding leaves it off (D71).
  base: { enabled?: boolean; history: string; dedupe: string; description: string | null };
  schema_change: string;
  tests: { generated: string[]; business: BusinessTest[] };
}

/** What one load changed in the object's table and its child tables (D187). */
export interface ChangeListLoad {
  batch_id: string;
  time: string;
  tables: {
    object: string;
    table: string;
    /** The load could not list its changes one by one, such as a first load. */
    all: boolean;
    new: number;
    changed: number;
    gone: number;
    columns: { name: string; rows: number }[];
  }[];
}

export interface ChangeList {
  /** Whether the published spec asks for it. */
  on: boolean;
  exists: boolean;
  engine: "local" | "spark";
  days: number;
  /** How many loads there are; `loads` has the newest of them. */
  total_loads: number;
  loads: ChangeListLoad[];
}

export type Connector = "file_csv" | "file_json" | "jdbc" | "cdc" | "kafka" | "salesforce" | "rest_api";

/** A choice on the onboarding wizard's first step (D53). Only file and jdbc run in the prototype. */
export interface SourceType {
  id: string;
  label: string;
  connector: Connector;
  cdc_tool?: "qlik" | "aws_dms";
  runs: boolean;
  hint: string;
  options?: { id: string; label: string; hint: string; runs?: boolean }[];
}

/** A filter an AppFlow flow applies at the source (D112). */
export interface AppFlowFilter {
  column: string;
  operator: "equal_to" | "not_equal_to" | "greater_than" | "greater_than_or_equal_to" | "less_than" | "less_than_or_equal_to" | "between" | "contains";
  value: string;
  value_to?: string | null;
}

/** How an Amazon AppFlow flow copies a Salesforce object to landing (D112). */
export interface AppFlowOptions {
  flow?: "generated" | "existing";
  trigger?: "scheduled" | "on_demand";
  schedule?: string | null;
  schedule_offset_minutes?: number;
  data_transfer_api?: "bulkv2" | "rest";
  file_type?: "csv" | "parquet";
  initial_load?: "full_flow" | "last_30_days";
  initial_from?: string | null;
  filters?: AppFlowFilter[];
  landing_prefix?: string | null;
  deactivate_after_failures?: number | null;
  description?: string | null;
}

/** The source block: which fields apply depends on the connector (D41). */
export interface SpecSource {
  system: string;
  connector: Connector | string;
  description: string | null;
  location?: string;
  file_pattern?: string;
  // JSON files (D178): where the records are, how a winning value is marked, which records to load
  records_path?: string;
  values?: { winner_flag: string; value_field: string } | null;
  keep?: JsonMatch | null;
  deleted_when?: JsonMatch | null;
  updated_column?: string | null;
  source_schema?: string;
  source_table?: string;
  extract?: string;
  watermark_column?: string | null;
  op_column?: string;
  op_values?: { insert: string; update: string; delete: string; before_image?: string | null };
  sequence_column?: string;
  timestamp_column?: string | null;
  header_prefix?: string | null;
  // AWS DMS files (D98): Parquet or CSV, CSV without a header row, LOAD* full-load files without Op
  file_format?: "csv" | "parquet" | null;
  csv_header?: boolean | null;
  full_load_pattern?: string | null;
  topic?: string;
  value_format?: string;
  start_from?: string;
  api?: string;
  sobject?: string;
  /** salesforce: one of the system's named connections (D124); blank is the default. */
  connection?: string | null;
  flow_name?: string | null;
  channel?: string | null;
  // Salesforce: query_all, key_compare, none (D107, D110, D112, D120). REST API: flag, full_compare, none (D177).
  deletes?: "query_all" | "key_compare" | "flag" | "full_compare" | "none" | null;
  appflow?: AppFlowOptions | null; // api appflow (D112)
  // REST API objects (D177): each column's source is a JSON path in a record
  request?: RestRequestSettings;
  response?: { records_path?: string; total_path?: string | null };
  paging?: RestPagingSettings;
  window?: RestWindowSettings | null;
  initial_from?: string | null;
  time_zone?: string;
  recheck?: { every: "daily" | "weekly" | "monthly"; days: number } | null;
}

export type RestValue = string | number | boolean;

export interface RestRequestSettings {
  method?: "GET" | "POST";
  path?: string;
  params?: Record<string, RestValue>;
  headers?: Record<string, string>;
}

export interface RestPagingSettings {
  style?: "none" | "page_number" | "offset" | "cursor" | "next_link" | "link_header";
  param?: string | null;
  next_path?: string | null;
  next_header?: string | null;
  size_param?: string | null;
  size?: number | null;
  first_page?: number;
  more_path?: string | null;
}

export interface RestWindowSettings {
  kind?: "changed_since" | "date_range";
  from_param?: string;
  to_param?: string | null;
  format?: string;
  days_back?: number;
  days_ahead?: number;
  date_column?: string | null;
}

/** The source settings of a REST API object while it is being onboarded: any of them may still be blank. */
export type RestSource = Pick<
  SpecSource,
  "request" | "response" | "paging" | "window" | "watermark_column" | "initial_from" | "deletes" | "deleted_when" | "time_zone" | "recheck"
> & { extract?: string };

export interface RestFlow {
  id: "none" | "api_key" | "bearer_token" | "basic" | "oauth_client_credentials";
  label: string;
  needs: string[];
  optional: string[];
  hint: string;
}

/** The connection form's values; a blank secret keeps the saved one while the server is the same (D177). */
export interface RestConnectionDetails {
  base_url: string;
  auth: { flow: string } & Record<string, string>;
  ca_bundle?: string;
}

export interface RestConnection {
  system: string;
  connection_ref: string;
  configured: boolean;
  source: string | null;
  error: string | null;
  is_demo: boolean;
  details: { base_url: string; flow: RestFlow["id"]; auth: Record<string, string>; ca_bundle: string; set: Record<string, boolean> } | null;
  flows: RestFlow[];
  demo_url: string;
  demo_curl: string;
  requests_per_minute: number;
  key_location: string | null;
}

export interface RestSetting {
  id: string;
  label: string;
  status: "checked" | "sample" | "unknown" | "failed";
  note: string;
  question: string | null;
}

/** What a sample answer or Try it told PRISM. `source` is the form with what was found filled in. */
export interface RestAnswer {
  ok: boolean;
  message: string | null;
  sample_id: string | null;
  profile: Profile | null;
  source: RestSource;
  /** JSON path of a field -> the column name the draft gives it */
  columns: Record<string, string>;
  /** The lists inside a record, and the tables they give (D179). */
  lists: JsonList[];
  child_tables: ProfiledTable[];
  settings: RestSetting[];
  questions: string[];
  records: number;
  calls: number;
  object: string | null;
}

export interface RestCurlAnswer {
  clean: string;
  notes: string[];
  connection_saved: boolean;
  source: RestSource;
  connection: RestConnection;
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
  /** What to check before approving an AI draft (D153); null for other drafts. */
  review?: ReviewItem[] | null;
}

/** What the AI drafter did for a draft; notice is set when it fell back to the rule-based draft. */
export interface AiDraftInfo {
  drafter: "rules" | "ai";
  provider: string;
  model: string;
  rationale: string[];
  notice: string | null;
  tries: number;
  /** How sure the AI draft is (D153); missing on drafts made before it existed. */
  confidence?: AiConfidence | null;
  /** Columns whose values the AI saw masked (shape only) or not at all (D154). */
  guard?: GuardReport;
}

/** How far to trust an AI suggestion (D153): PRISM's own checks set the level; low needs a close look. */
export interface AiConfidence {
  level: "high" | "medium" | "low";
  reasons: string[];
  needs_review: boolean;
}

/** One thing a person checks before accepting an AI suggestion (D153). changed: differs from the live spec. */
export interface ReviewItem {
  id: string;
  label: string;
  text: string;
  changed?: boolean;
}

/** What the sensitive-data guard did for one AI answer: column names only, never values (D154). */
export interface GuardReport {
  masked: string[];
  hidden: string[];
}

export type SensitiveAction = "keep" | "mask" | "hide";

/** The sensitivity labels in use, lowest first, and what the AI gets for each (D154). */
export interface SensitiveScheme {
  source: "default" | "config";
  unlabelled: string;
  labels: { label: string; ai: SensitiveAction }[];
  names: Record<string, string[]>;
  values: Record<string, string>;
  problem: string | null;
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
  /** Whether the UI can rename this object, and why not (D45). */
  rename?: RenameCheck;
  /** Whether the UI can delete this object, and why not (D72). */
  delete?: RenameCheck;
  /** The run group this object runs in, if any (D91). */
  run_group?: string | null;
}

export interface RenameCheck {
  allowed: boolean;
  reason: string | null;
  /** Defined in the repo (specs/): the change applies to this workspace only, until Reset local data (D76). */
  seeded?: boolean;
  /** Delete system: the objects deleted with it. */
  objects?: string[];
}

export interface RenameResult {
  domain: string;
  old: string;
  object: string;
  tables_renamed: string[];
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
  /** What the flag offers while pending (D106): a draft for new columns, Load with blanks, Dismiss. */
  actions?: { review: boolean; load_with_blanks: boolean; dismiss: boolean };
  /** Why Load with blanks is not offered (a key or required column, the file left landing). */
  actions_note?: string;
  resolved_in_batch?: string;
  /** REST API (D177): the records loaded all the same, and how many had each new field. */
  loaded?: boolean;
  counts?: Record<string, number>;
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
  /** Asks for a from and a to date, sent as `<value>:<from>..<to>` (D177). */
  range?: boolean;
}

/** A jdbc source system's connection, without the URL itself (D49). */
export interface DbConnection {
  system: string;
  connection_ref: string;
  configured: boolean;
  source: ".env" | "env" | null;
  label: string | null;
  is_sample: boolean;
  sample_url: string;
  details: DbDetails | null;
  drivers: { name: string; label: string }[];
  local: boolean;
}

/** Saved connection fields, without the password (D55). */
export interface DbDetails {
  db_type: string;
  host: string;
  port: number | null;
  database: string;
  auth: string;
  username: string;
  password_set: boolean;
  options: Record<string, string>;
}

export interface DbAuthMethod {
  name: string;
  label: string;
  needs_user: boolean;
  needs_password: boolean;
  hint: string;
}

export interface DbType {
  name: string;
  label: string;
  package: string;
  install: string | null;
  installed: boolean;
  default_port: number | null;
  database_label: string;
  note: string;
  file_based: boolean;
  auth: DbAuthMethod[];
  options: { name: string; label: string; default: string; choices: string[]; hint: string }[];
}

/** What a connection form sends: typed fields, a raw URL, or the sample database. */
export interface ConnectionPayload {
  url?: string | null;
  details?: {
    db_type: string;
    host: string;
    port: number | null;
    database: string;
    auth: string;
    username: string;
    password: string;
    options: Record<string, string>;
  } | null;
  use_sample?: boolean;
}

export interface DbConnectionTest {
  ok: boolean;
  message: string;
  label: string | null;
  tables: number;
  schemas?: string[];
}

export interface DbTable {
  schema: string;
  table: string;
  kind: string;
  columns: number;
  primary_key: string[];
  rows: number;
  object: string | null;
  draft_id: string | null;
  draft_object: string | null;
}

export interface TableImportResult {
  schema: string;
  table: string;
  status: "drafted" | "published" | "exists" | "error";
  message: string;
  object?: string;
  draft_id?: string;
  run?: Run | null;
}

/** A Salesforce sign-in flow the connection form offers (D110). */
export interface SalesforceFlow {
  id: "client_credentials" | "jwt_bearer" | "refresh_token" | "password";
  label: string;
  recommended: boolean;
  needs: string[];
  hint: string;
  retires?: string;
  sign_in?: boolean;
}

/** Sign in with Salesforce (D111): whether config has the app's consumer key, and the callback URL to put on it. */
export interface SalesforceSignInSetup {
  configured: boolean;
  client_id: string;
  callback_url: string;
  callback_warning?: string | null;
  scope: string;
}

export interface SalesforceSignInStart {
  state: string;
  authorize_url: string;
  callback_url: string;
  expires_in: number;
}

export interface SalesforceSignInStatus {
  status: "pending" | "done" | "failed" | "unknown";
  message: string | null;
  username?: string | null;
}

/** A Salesforce method's connection, without any secret: only whether each one is set (D110). */
export interface SalesforceConnection {
  system: string;
  connection_ref: string;
  configured: boolean;
  source: "store" | ".env" | "env" | null;
  error: string | null;
  is_demo: boolean;
  details: {
    flow: SalesforceFlow["id"];
    instance_url: string;
    client_id: string;
    username: string;
    audience: string;
    api_version: string;
    private_key_file: string;
    set: Record<string, boolean>;
  } | null;
  flow_label: string | null;
  warning: string | null;
  flows: SalesforceFlow[];
  api_version: string;
  demo_url: string;
  key_location?: string;
}

/** What the Salesforce connection form sends; a blank secret keeps the saved one. */
export type SalesforceDetails = Partial<Record<
  "flow" | "instance_url" | "client_id" | "client_secret" | "username" | "password" | "security_token" | "private_key"
  | "private_key_file" | "refresh_token" | "audience" | "api_version",
  string
>>;

export interface SalesforceTest {
  ok: boolean;
  message: string;
  objects: number;
  instance_url?: string;
  api_version?: string;
  warning: string | null;
}

export interface SalesforceObject {
  name: string;
  label: string;
  custom: boolean;
  category: "standard" | "custom" | "history" | "share" | "feed";
  replicateable: boolean;
  cdc: boolean;
  rows: number | null;
  object: string | null;
  draft_id: string | null;
  draft_object: string | null;
}

export interface SalesforceImportResult {
  name: string;
  api: string;
  status: "drafted" | "published" | "exists" | "error";
  message: string;
  object?: string;
  draft_id?: string;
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

/** What becomes of a list in a JSON record: its own table, one column with its JSON text, or nothing (D178). */
export type ListChoice = "table" | "text" | "leave_out";
/** A person's choices when a JSON sample is read again. In `lists`, * is any list without its own choice. */
export interface JsonChoices {
  records_path?: string | null;
  kind?: string | null;
  lists?: Record<string, ListChoice>;
}
export interface JsonList {
  path: string;
  choice: ListChoice;
  suggested: ListChoice;
  objects: boolean; // every item has named fields
  items: number;
  records: number;
  most_items: number;
}

/** The table a list gives, as found in a sample. */
export interface ProfiledTable {
  name: string;
  path: string;
  key: string[];
  columns: ColumnProfile[];
  items: number;
  records: number;
  most_items: number;
  more_columns: number;
}

/** What a JSON sample holds (D178). */
export interface JsonProfile extends Profile {
  format: "json";
  layout: string;
  cut_off: boolean;
  records_path: string;
  places: string[];
  values: { winner_flag: string; value_field: string } | null;
  kinds: { path: string; kinds: { value: string; records: number }[] } | null;
  keep: JsonMatch | null;
  deleted_when: JsonMatch | null;
  updated_column: string | null;
  child_tables: ProfiledTable[];
  lists: JsonList[];
  more_columns: number;
  max_columns: number;
}

/** A JSON file can be far bigger than a sample needs to be: its first part shows the columns (D178). */
export const JSON_SAMPLE_BYTES = 8 * 1024 * 1024;
export const isJsonName = (name: string) => /\.(json|jsonl|ndjson)(\.gz)?$/i.test(name);

/** An object that already loaded a file with the sample's content (D130). */
export interface LoadedBefore {
  domain: string;
  object: string;
  batch_id: string | null;
  file: string | null;
  time: string | null;
}

export interface OnboardSuggestion {
  object: string;
  file_pattern: string;
  loaded_before?: LoadedBefore[];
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
  /** New columns whose header is in no file PRISM has (D190); left out when the spec is not valid. */
  unseen?: { name: string; source: string }[];
  /** The models that use a column this change takes away, renames or gives another type (D193). */
  impact?: ColumnImpact[];
}


// Models: base and master built from several objects (D50 to D52) --------------------------------

export interface ModelInput {
  ref: string;
  alias: string;
  kind: "object" | "model";
  /** live: a mart works this model out again from the newest rows (D211). */
  read?: "current" | "history" | "changes" | "live";
  filter?: string | null;
  /** The rows of the model that a change here touches (D192): key column -> column here, or a SELECT. */
  touches?: Record<string, string> | string | null;
  on_change?: "build" | "ignore";
}

/** What PRISM works out from a model's SQL for `rebuild: changed` (D192). */
export interface ChangedRowsOption {
  alias: string;
  ref: string;
  kind: "object" | "model";
  touches: Record<string, string> | string | null;
  /** Why each run reads the whole input, or null when it is filtered. */
  read_in_full: string | null;
  change_list: boolean;
}

export interface ChangedRowsOptions {
  possible: boolean;
  reason: string | null;
  full_every: string;
  limit: number;
  inputs: ChangedRowsOption[];
}

/** The last result of Check changed rows. `current` is false once the model or an input was edited. */
export interface ChangedCheck {
  passed: boolean;
  current?: boolean;
  at: string;
  rounds: number;
  error: string | null;
  inputs: {
    alias: string | null;
    ref: string;
    status: "passed" | "failed" | "left_out";
    message: string;
    reached?: number;
    rows: { key: Record<string, unknown>; problem: string }[];
  }[];
}

/** Which rows a run built, and why (D192). */
export interface BuiltRows {
  mode: "all" | "changed";
  rows: number;
  of: number;
  reason?: string;
  inputs?: { ref: string; alias: string; rows: number }[];
  corrected?: number;
  ignored?: string[];
}

// Multi-step models (D94, D115) ------------------------------------------------------------------

export type StepType = "latest_per_key" | "derive" | "join" | "pivot" | "aggregate" | "union" | "sql";

export interface ColumnExpr {
  name: string;
  expr: string;
  description?: string | null;
}

export interface StepMeasure {
  name: string;
  expr?: string | null;
  list_distinct?: string | null;
  where?: string | null;
  description?: string | null;
}

export interface StepJoin {
  input: string;
  how: "left" | "inner";
  on: { left: string; right: string }[];
  within?: { column: string; from: string; to: string } | null;
}

export type StepKeep = "none" | "cache" | "persist" | "checkpoint" | "table";

/** Spark hints for one step (D156): they change how Spark runs it, never its rows. */
export interface StepHints {
  broadcast?: string[];
  repartition?: { by?: string[]; partitions?: number | null } | null;
  coalesce?: number | null;
}

/** One step of a multi-step model; which fields apply depends on its type. */
export interface ModelStep {
  name: string;
  type: StepType;
  description?: string | null;
  when?: string | null;
  checkpoint?: boolean;
  compute?: "spark" | "athena";
  /** How Spark keeps the step's rows for later steps (D156). */
  keep?: StepKeep;
  storage?: "memory" | "memory_and_disk" | "disk" | null;
  hints?: StepHints | null;
  from?: string;
  partition_by?: string[];
  order_by?: string[];
  filter?: string | null;
  filters?: string[];
  columns?: ColumnExpr[];
  drop?: string[];
  primary?: string;
  joins?: StepJoin[];
  group_by?: string[];
  pivot_column?: string;
  values?: Record<string, string>;
  measures?: StepMeasure[];
  inputs?: string[];
  distinct?: boolean;
  sql?: string;
}

export interface ModelParam {
  name: string;
  type: "string" | "integer" | "decimal" | "date" | "boolean";
  default?: string | number | boolean | null;
  description?: string | null;
}

export interface ModelLoad {
  pattern: "merge" | "full" | "append";
  change_detection: "record_hash" | "none";
  when_no_rows: "skip" | "succeed_empty" | "fail";
  delete_missing: boolean;
  publish: "wap" | "direct";
  rebuild?: "all" | "changed";
  full_every?: string | null;
  /** Iceberg format of the model's table; left out: 2 (D198). */
  table_format?: 2 | 3;
  /** A mart that reads an input live runs after each load of an object behind it (D211). */
  run_after_load?: boolean;
}

/** How new the numbers of a live mart are, and what it follows (D211). `loaded`: the end of the last load that its run read. */
export interface LiveAbout {
  follows: { model: string; layer: string | null }[];
  /** Objects whose rows cannot wait in staging, so the mart has them after the datalake load (D212). */
  datalake_only?: string[];
  after_load: boolean;
  data_up_to: string | null;
  /** `waiting`: how many of its rows were still in staging (D212). */
  sources: { ref: string; loaded: string | null; waiting?: number }[];
  slow: string | null;
}

/** A live mart that ran after a load. */
export interface LiveMartRun {
  model: string;
  status: "passed" | "failed" | "skipped";
  message: string;
}

/** What a person needs before choosing Iceberg format 3 (D198). `now`: the newest format its tables have on Spark. */
export interface TableFormatInfo {
  warning: string[];
  tables: Record<string, number>;
  now: number | null;
  athena_models: string[];
}

export interface StepPreview {
  name: string;
  type: StepType;
  rows: number | null;
  columns: string[];
  sample: Record<string, unknown>[];
  warnings: { kind: string; input?: string; message: string }[];
  error?: string;
  unused?: boolean;
  /** How the step's rows are kept, and where keeping them would help Spark (D156). */
  keep?: StepKeep;
  suggestions?: { keep: StepKeep; message: string }[];
}

export interface JoinKey {
  left: string;
  right: string;
}

export interface ModelJoin {
  input: string;
  how: "left" | "inner";
  on: JoinKey[];
}

export interface TargetColumn {
  name: string;
  expr: string;
  description?: string | null;
}

export interface ModelMapping {
  primary: string;
  joins: ModelJoin[];
  filters: string[];
  columns: TargetColumn[];
}

export interface ModelRule {
  name: string;
  rule: string;
  description?: string | null;
  status: "active" | "to_confirm";
}

export interface OutputColumn {
  name: string;
  type: string;
  description?: string | null;
}

/** Two numbers of a model that must be the same at the end of the day (D209). */
export interface CheckLine {
  name: string;
  input: string; // alias
  input_value: string;
  table_value: string;
  input_where?: string | null;
  by?: { input: string; table: string } | null;
  tolerance?: number;
}

export interface ProposedLine {
  line: CheckLine;
  /** Values in the SQL that the data does not have. `used`: the value PRISM wrote in the line instead. */
  codes: { column: string; value: string; found: string[]; used: string | null }[];
  notes: string[];
}

export interface CheckProposal {
  lines: ProposedLine[];
  left_out: { column: string; reason: string }[];
}

export interface ModelSpec {
  spec_version?: number;
  domain: string;
  model: string;
  layer: "base" | "master" | "mart";
  description?: string | null;
  owner: string;
  freshness_tier?: string | null; // blank: not chosen yet (D183)
  refresh?: Refresh | null;
  inputs: ModelInput[];
  build: {
    mode: "mapping" | "sql" | "steps";
    mapping?: ModelMapping | null;
    sql?: string | null;
    steps?: ModelStep[];
    output?: string | null;
  };
  key: string[];
  /** Only for a master: gold keeps no history, transaction always does, component can (D214). */
  master_type?: "gold" | "transaction" | "component" | null;
  /** scd1: only the latest row of each key. scd2: old versions stay in the table too (D214). */
  history?: string;
  versions?: { starts?: string; not_for?: string[]; new_logic?: "correct" | "new_version" } | null;
  /** The name of a column with one number for each row, made from the key columns (D216). */
  surrogate_key?: string | null;
  surrogate_key_type?: "number" | "text";
  links?: ModelLink[];
  /** Columns with the standard value of a source code (D218). */
  codes?: CodeColumn[];
  params?: ModelParam[];
  load?: ModelLoad | null;
  table?: { partition_by: string[]; options: Record<string, string> } | null;
  tests: { generated: string[]; business: ModelRule[]; examples?: ModelExample[] };
  day_check?: { lines: CheckLine[] } | null;
  columns?: OutputColumn[];
  agent?: { skill?: string | null; prompt?: string | null; requirements: string[]; rationale: string[] } | null;
}

/** The surrogate key of a row in another model, in a column of this one (D216). */
export interface ModelLink {
  model: string;
  column: string;
  /** Key column there -> column here. */
  on: Record<string, string>;
  /** A time column of this model: the link then also names the version of that time. */
  as_of?: string | null;
  no_match?: "warn" | "fail";
}

/** A column that a code list of the domain fills (D218). */
export interface CodeColumn {
  column: string;
  list: string;
  system: string;
  from_column: string;
  gives?: "value" | "meaning";
}

export interface CodeValue { value: string; meaning: string; codes: Record<string, string[]> }

export interface CodeListBrief {
  list: string;
  description: string | null;
  status: "draft" | "published" | "unreadable";
  values: number;
  codes: number;
  systems: string[];
  /** The source systems of the published copy; null when there is none yet. */
  published: string[] | null;
  problem?: string;
}

export interface CodeChange { system: string; code: string; value: string; before?: string }

export interface CodeListDetail extends Omit<CodeListBrief, "published"> {
  spec: { list: string; description?: string | null; values: CodeValue[] };
  versions: { version: number; published_by: string | null; published_at: string }[];
  used_by: { model: string; layer: string; columns: { column: string; system: string }[]; checks_changed_rows: boolean }[];
  in_repo: boolean;
  has_published: boolean;
  /** Only for a draft: what its publish changes. */
  difference: { new: CodeChange[]; gone: CodeChange[]; changed: CodeChange[] } | null;
  /** Models that read a source system for which the draft has no codes. */
  missing: string[];
}

/** What the form offers for the surrogate key and the links (D216). */
export interface LinkOptions {
  surrogate_key: string;
  models: { model: string; layer: string; surrogate_key: string | null; keeps_history: boolean; on: Record<string, string>; fits: Record<string, string[]> }[];
}

/** Fill history (D217): what it will do, or why it cannot, and how far it is. */
export interface FillPlan {
  why: string | null;
  earliest: string | null; // the first day on which the datalake has all inputs
  first: string | null;
  every: "day" | "month";
  builds: number;
  seconds: number | null; // a guess from the last run
  engine: string;
  notes: string[];
  first_build: string | null;
  every_day: boolean; // a value of the run goes into the rows, so no day is left out
}
export interface FillProgress {
  running: { done: number; builds: number; day: string | null; stopping: boolean } | null;
}

/** A model's table now, and the columns that PRISM proposes to leave out of the versions (D214). */
export interface HistoryAbout {
  readers: string[];
  keeps: boolean;
  rows: number;
  old: number;
  not_for: string[];
  /** Columns that the day of the run has a part in: a person decides. */
  maybe?: string[];
}

// Workflows (D94, D117) ---------------------------------------------------------------------------

export type WorkflowNodeType = "object" | "run_group" | "model" | "wait" | "gate" | "branch" | "notify" | "external_job" | "publish";

export interface WorkflowNode {
  name: string;
  description?: string | null;
  after?: string[];
  when?: string | null;
  run_on?: "success" | "any_finish";
  params?: Record<string, unknown>;
  timeout_minutes?: number | null;
  retries?: { max_attempts: number; backoff_minutes: number } | null;
  object?: string | null;
  run_group?: string | null;
  model?: string | null;
  wait?: { object?: string | null; model?: string | null; for: "business_date" | "any_data" } | null;
  gate?: { node: string; stop_on: "fail" | "warn" } | null;
  branch?: { when?: string | null; then?: string[]; otherwise?: string[] | null }[] | null;
  notify?: { channel: string; message: string } | null;
  external_job?: { name: string; arguments: Record<string, string> } | null;
  publish?: boolean | null;
}

export interface WorkflowSpec {
  spec_version?: number;
  workflow: string;
  domain: string;
  description?: string | null;
  owner?: string | null;
  enabled: boolean;
  trigger: { type: "schedule" | "on_inputs" | "manual"; schedule?: string | null; wait_limit_minutes?: number | null };
  publish: "per_model" | "at_end";
  params: ModelParam[];
  defaults: { retries: { max_attempts: number; backoff_minutes: number }; timeout_minutes: number };
  failure_policy: "continue" | "stop_dependents" | "stop_all";
  nodes: WorkflowNode[];
}

export interface WorkflowAnalysis {
  problems: string[];
  notes: string[];
  derived: Record<string, string[]>;
  external_inputs: { node: string; kind: string; ref: string }[];
  order: string[];
  levels: Record<string, number>;
  dependencies: Record<string, string[]>;
}

export interface WorkflowNodeRun {
  name: string;
  type: WorkflowNodeType;
  target: string | null;
  status: "succeeded" | "partial" | "failed" | "skipped" | "no_input";
  reason?: string;
  message?: string;
  rows_read?: number | null;
  rows_written?: number | null;
  chosen?: string[];
  duration_minutes: number;
  started: string;
  finished: string;
}

export interface WorkflowRun {
  run_id: string;
  workflow: string;
  business_date: string;
  engine: string;
  status: "succeeded" | "partial" | "failed";
  message: string;
  started: string;
  finished: string;
  start_at?: string | null;
  nodes: WorkflowNodeRun[];
  log?: LogLine[];
}

export interface WorkflowListItem {
  workflow: string;
  description?: string | null;
  status: "draft" | "published" | "baseline";
  enabled: boolean;
  trigger: WorkflowSpec["trigger"];
  nodes: number;
  types: WorkflowNodeType[];
  last_run: Pick<WorkflowRun, "run_id" | "status" | "business_date" | "started" | "finished" | "message"> | null;
}

export interface WorkflowDetail {
  spec: WorkflowSpec;
  status: "draft" | "published" | "baseline";
  yaml: string;
  analysis: WorkflowAnalysis;
  runs: WorkflowRun[];
  has_published: boolean;
  versions?: { version: number; published_by: string; published_at: string; digest: string; nodes: number }[];
}

export type WorkflowPreview = { ok: boolean; errors: ModelFieldError[]; yaml?: string } & Partial<WorkflowAnalysis>;

// Import an existing job (D116) -------------------------------------------------------------------

export interface ImportFinding {
  kind: string;
  line: number | null;
  found: string;
  replaced_by?: string;
  question?: string;
}

export interface ImportAnalysis {
  script_kind: "python" | "sql";
  statements: number;
  spec: ModelSpec;
  steps: ModelStep[];
  output: string;
  tables: { table: string; ref: string | null; kind: "object" | "model" | null; alias: string }[];
  unmapped: string[];
  replaced: ImportFinding[];
  questions: ImportFinding[];
  errors: ModelFieldError[];
  load: ModelLoad;
  key: string[];
  ready: boolean;
  source?: ImportSource | null;
}

export interface ImportRequest {
  script: string;
  model?: string | null;
  layer: string;
  mapping?: Record<string, string>;
  key?: string[];
  source?: ImportSource | null;
  arguments?: JobArgument[];
}

// Where Import existing job reads a script from (D118)
export type ImportSource =
  | { kind: "glue_job"; name: string; region: string; profile: string | null; script_location: string; glue_version: string | null;
      worker_type: string | null; workers: number | null; last_modified: string | null }
  | { kind: "repo_file"; repo: string; branch: string; path: string; commit: string };

export interface JobArgument {
  name: string;
  value: string;
  masked: boolean;
}

export interface GlueJobSummary {
  name: string;
  description: string;
  kind: string;
  script_location: string;
  glue_version: string | null;
  worker_type: string | null;
  workers: number | null;
  last_modified: string | null;
}

export interface FetchedScript {
  script: string;
  filename: string;
  source: ImportSource;
  arguments: JobArgument[];
}

export interface ModelRun {
  run_id: string;
  started: string;
  finished: string;
  status: "passed" | "failed" | "skipped";
  message: string;
  table: string;
  rows_out: number;
  spec_status: string;
  counts?: { inserted: number; updated: number; unchanged: number; deleted: number };
  audit?: { status: "passed" | "failed"; checks: number; failed: string[] };
  built?: BuiltRows;
  steps?: { name: string; type: StepType; rows: number | null }[];
  params?: Record<string, unknown>;
  inputs: { alias: string; ref: string; rows: number; source: string; missing_columns?: string[] }[];
  tests: { name: string; status: string; message: string }[];
  engine?: string;
  log?: LogLine[];
}

export interface ModelListItem {
  model: string;
  layer: string;
  description?: string | null;
  status: "draft" | "published" | "baseline";
  inputs: string[];
  mode: string;
  key: string[];
  last_run: ModelRun | null;
}

export interface ModelDetail {
  spec: ModelSpec;
  status: "draft" | "published" | "baseline";
  yaml: string;
  sql: string;
  runs: ModelRun[];
  has_published: boolean;
  /** Set while a request is changing the model: it publishes through that request only. */
  publish_blocked?: string | null;
  changed_check?: ChangedCheck | null;
  target_columns: OutputColumn[];
  build_error: string | null;
  /** The model before its SQL or mapping was replaced, kept so it can be brought back (D197). */
  earlier?: ModelSpec | null;
  /** Only for a live mart (D211). */
  live?: LiveAbout;
}

// The SQL of a model as parts, for the Visual tab and its flow diagram (D197) ------------------------

export interface SqlSource {
  /** A block id, or `input:<alias>`; blank for a table this model does not name as an input. */
  id: string | null;
  name: string;
  alias: string;
}

export interface SqlCondition {
  text: string;
  left?: string;
  right?: string;
}

export interface SqlPart {
  id: string;
  from: SqlSource | null;
  joins: (SqlSource & { how: string; on: SqlCondition[]; using: string[] })[];
  filters: SqlCondition[];
  columns: { name: string | null; expr: string; kind: "copy" | "cast" | "transform" | "aggregate" | "all" }[];
  rest: { what: string; text: string }[];
}

export interface SqlBlockView {
  id: string;
  name: string;
  reads: { id: string; role: "from" | "join" | "stack" | "check" }[];
  /** Between the parts, such as UNION ALL. Blank for a block of one part. */
  stacked_by: string[];
  parts: SqlPart[];
  rest: { what: string; text: string }[];
}

export interface SqlParts {
  sql: string;
  blocks: SqlBlockView[];
  problem: string | null;
  build_error: string | null;
}

/** What the page showed at that place, so core can refuse an edit made on an older view. */
type Was = (string | null)[];

/** One change to a part. `join` is the number of the join; without it, the condition is a filter. */
export type SqlEdit = { part: string } & (
  | { op: "set_column"; index: number; was: Was; name?: string; expr?: string }
  | { op: "add_column"; name: string; expr: string }
  | { op: "remove_column"; index: number; was: Was }
  | { op: "set_condition"; join?: number; index: number; side?: "left" | "right"; was: Was; text: string }
  | { op: "add_condition"; join?: number; text: string }
  | { op: "remove_condition"; join?: number; index: number; was: Was }
  | { op: "set_join"; index: number; was: Was; how: "left" | "inner" }
);

/** What a reviewer sees when they click a catalog name in a request (D160). */
export interface CatalogCard {
  ref: string;
  found: boolean;
  closest?: string[];
  kind?: "object" | "model";
  system?: string;
  connector?: string;
  description?: string;
  key?: string[];
  data?: string;
  table?: string;
  columns?: { name: string; type: string; description?: string | null }[];
  column?: { name: string; found: boolean; closest: string[] };
  loads?: { engine: string; status: string; time: string | null; file: string | null; rows: Record<string, number> }[];
  sample?: { engine: string; layer: string; columns: string[]; rows: Record<string, unknown>[]; total: number; masked: string[] } | null;
}

export interface PickableInput {
  ref: string;
  kind: "object" | "model";
  system: string;
  connector: string;
  group?: string | null;
  description?: string | null;
  key: string[];
  columns: { name: string; type: string; description?: string | null }[];
  data: string;
  /** A model whose table keeps old versions too (D214). */
  keeps_history?: boolean;
}

export interface ModelTestResult {
  name: string;
  kind: "generated" | "business" | "example";
  status: "passed" | "failed" | "warned" | "error";
  failed_rows: number;
  message: string;
  rule?: string;
  /** What a worked example tests, in words. */
  description?: string | null;
  samples: Record<string, unknown>[];
  /** Columns the check uses and the table does not have (D201). */
  missing_columns?: string[];
  /** Columns a worked example gives and its inputs do not have, as alias.column (D202). */
  missing_inputs?: string[];
  /** A failed worked example: its wrong, missing and extra rows (D173, D203). */
  compare?: ExampleCompare[];
  /** The columns the worked example tests. */
  tested_columns?: string[];
  /** How many rows are wrong, missing or extra. `compare` holds the first ones. */
  compare_rows?: number;
}

/** An expected row of a worked example beside the row the model gave. */
export interface ExampleCompare {
  /** Null: the example does not expect this row. */
  expected: Record<string, unknown> | null;
  /** Null: the model gave no row like it. */
  closest: Record<string, unknown> | null;
  differs: { column: string; expected: unknown; actual: unknown }[];
  same: number;
}

export type ModelExample = { name: string; description?: string | null; inputs?: Record<string, Record<string, unknown>[]>; expect?: Record<string, unknown>[] };

/** An old check and what the agent makes of it. `after` is null when it can only be removed (D202). */
export type CheckRewrite = {
  name: string;
  /** What takes the place of each missing column. Empty: nothing does. */
  columns: Record<string, string[]>;
  how: string;
  confidence: AiConfidence;
  /** Ticked when the page first shows it. */
  pick: boolean;
  result?: { status: ModelTestResult["status"]; message: string };
} & ({ kind: "business"; before: ModelRule; after: ModelRule | null } | { kind: "example"; before: ModelExample; after: ModelExample | null });

export interface CheckRewrites {
  items: CheckRewrite[];
  /** Checks with no usable answer. */
  left: { kind: "business" | "example"; name: string; why: string }[];
  notice: string | null;
  model: string | null;
}

export interface ModelFieldError {
  path: string;
  message: string;
}

export interface ModelPreview {
  ok: boolean;
  errors: ModelFieldError[];
  error: string | null;
  sql?: string;
  /** missing_columns: spec columns the input's datalake does not have yet; they read blank (D158). */
  inputs?: { alias: string; ref: string; kind: string; rows: number; source: string; columns: string[]; missing_columns?: string[] }[];
  columns?: { name: string; type: string }[];
  target_columns?: OutputColumn[];
  rows?: Record<string, unknown>[];
  row_count?: number;
  warnings?: { kind: string; input?: string; message: string; step?: string; columns?: string[] }[];
  tests?: ModelTestResult[];
  yaml?: string;
  engine?: string;
  engine_sql?: string | null;
  steps?: StepPreview[];
  params?: Record<string, unknown>;
}

export interface ModelSkill {
  name: string;
  title: string;
  layers: string[];
  description: string;
  instructions: string;
}

export interface ModelAgentResult {
  spec: ModelSpec;
  drafter: "ai" | "rules";
  notice: string | null;
  preview: ModelPreview;
  tries: number;
  model: string;
  provider: string;
}

/** "?a=1&b=2" from the values that are set, or "" when none is. */
export function query(params: Record<string, string | number | null | undefined>): string {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) if (v) q.set(k, String(v));
  const s = q.toString();
  return s ? `?${s}` : "";
}

// Domain repositories and Publish to domain repo (D86) ---------------------------------------------------------

export interface DomainRepoConfig {
  repo: string;
  base_branch: string;
  root: string;
  spec_path: string;
  job_path: string;
  infra_path: string;
  iac: "cloudformation";
  lumen_version: string;
  glue_version: string;
  /** Glue worker architecture on Glue 6.0 and later (D135); older versions run x86. */
  glue_workers: "graviton" | "x86";
  branch_prefix: string;
  /** How the repository deploys after merge (D87). */
  deploy: "codepipeline" | "github_actions";
  include_workflow: boolean;
  /** Add the pull request checks workflow (GitHub Actions, no AWS access). */
  include_checks: boolean;
  /** Where LUMEN moves loaded landing files (D93): fills ArchiveUri in the repository's parameter file. */
  archive_uri?: string;
  /** Database source system -> the AWS Glue connection its Glue jobs attach (D99); ${Environment} allowed. */
  glue_connections?: Record<string, string>;
  /** Salesforce source system -> the AppFlow connector profile its generated flows read with (D112). */
  appflow_connections?: Record<string, string>;
}

/** A GitHub repository linked on a domain (D86): one is the default, others take the systems they list. */
export interface DomainRepository extends DomainRepoConfig {
  name: string;
  default: boolean;
  systems: string[];
}

export interface DomainReposView {
  editable: boolean;
  domains: { domain: string; repositories: DomainRepository[] }[];
  defaults: Omit<DomainRepository, "repo">;
  iac_targets: string[];
  api_url: string;
  token: { env_var: string; set: boolean; last4: string | null; source: string | null };
}

export interface RepoTestResult {
  ok: boolean;
  steps: { name: string; ok: boolean; detail: string }[];
  message: string | null;
}

export type BundleFileStatus = "new" | "changed" | "unchanged" | "kept" | "unknown";

export interface BundleFile {
  path: string;
  kind:
    | "spec"
    | "group_spec"
    | "model_spec"
    | "job"
    | "group_job"
    | "model_job"
    | "infra"
    | "lock"
    | "workflow"
    | "buildspec"
    | "parameters"
    | "checks"
    | "check_script";
  bootstrap: boolean;
  content: string;
  status: BundleFileStatus;
  /** Why a bootstrap file is updated or left alone (D91). */
  note?: string | null;
}

export interface DomainPublishRecord {
  version: number;
  digest: string;
  link?: string;
  repo: string;
  base_branch: string;
  branch: string;
  commit: string;
  number: number;
  url: string | null;
  adapter: string;
  reason: string;
  lumen_version: string;
  lumen_source?: "job" | "domain";
  files: string[];
  deploy_mode?: "codepipeline" | "github_actions";
  opened_by: string;
  opened_at: string;
}

export interface PublishPreview {
  domain: string;
  object?: string;
  /** Set for a run group's preview (D91), which has members instead of one object. */
  group?: string;
  members?: { object: string; system: string; version: number }[];
  /** Set for a model's preview (D129): its layer, inputs as the job reads them, and an Athena phase if any. */
  model?: string;
  layer?: string;
  inputs?: { alias: string; ref: string; kind: "object" | "model"; read: string; table: string }[];
  phases?: { name: string; steps: string[] }[] | null;
  system: string | null;
  version: number;
  digest: string;
  adapter: string;
  reason: string;
  /** Which of the warnings stops the publish; the others are things to check. */
  refusal?: string | null;
  adapters: { value: string; label: string; publishable: boolean }[];
  lumen_version: string;
  /** "job": the job's own LUMEN pin; "domain": the repository link's default (D96). */
  lumen_source?: "job" | "domain";
  lumen_default?: string;
  repo: DomainRepository;
  links: { name: string; repo: string; default: boolean; systems: string[] }[];
  branch: string;
  files: BundleFile[];
  warnings: string[];
  repo_error: string | null;
  /** The repository has no commits yet: Create first commit gives it one (D89). */
  repo_empty?: boolean;
  /** GitHub will refuse the commit: it adds a workflow file and the classic token lacks the workflow scope (D89). */
  token_warning?: string | null;
  publishable: boolean;
  up_to_date: boolean;
  last: DomainPublishRecord | null;
}

/** The LUMEN release one job runs on (D96): the link's default, or the job's own pin. */
export interface LumenPin {
  default: string | null;
  override: string | null;
  effective: string | null;
  source: "job" | "domain";
  set_by: string | null;
  set_at: string | null;
  repo: string | null;
  /** Releases to pick from: LUMEN's own, and any already in use in this domain. */
  known: string[];
  /** The newest LUMEN release PRISM knows (D186); absent from older servers. */
  latest?: string | null;
}

/** The LUMEN releases PRISM knows, and where it read them (D186). */
export interface LumenReleases {
  editable: boolean;
  /** Where LUMEN is published, as saved: owner/name, s3://bucket/prefix or a folder. Blank when not set. */
  location: string;
  /** True while PRISM looks in the background. */
  looking: boolean;
  from: string | null;
  kind: "github" | "s3" | "folder" | "built_in";
  checked_at: string | null;
  error: string | null;
  latest: string | null;
  releases: {
    version: string;
    status: "current" | "supported" | "deprecated" | "yanked";
    released_at: string | null;
    summary: string;
    changes: { kind: string; text: string }[];
    breaking: boolean;
  }[];
  /** Repository links that use an older release. */
  behind: { domain: string; link: string; version: string }[];
}

/** How an object's Lambda staging job starts (D113): the orchestrator invokes it, or a new landing file does. */
export type JobStartMode = "orchestrator" | "file_arrival";

export interface JobStart {
  start: JobStartMode;
  default: JobStartMode;
  /** False for sources whose job reads no landing files (JDBC, streams): the row is not shown. */
  applies: boolean;
  set_by: string | null;
  set_at: string | null;
  options: { value: JobStartMode; label: string }[];
  /** Minutes between two runs of the datalake step in AWS (D213). Null: it runs right after staging. */
  datalake_every: number | null;
  /** Why the rows of this object cannot wait in staging. Null when they can. */
  datalake_waits: string | null;
  /** The published live marts that read this object. */
  live_marts: string[];
}

export type AppLogLevel = "DEBUG" | "INFO" | "WARNING" | "ERROR";

/** One app log record (D89): masked message and traceback, UTC time, the request it belongs to. */
export interface AppLogLine {
  seq: number;
  time: string;
  level: AppLogLevel;
  logger: string;
  request_id: string | null;
  message: string;
  exc: string | null;
}

export interface AppLogTail {
  lines: AppLogLine[];
  next: number;
  reset: boolean;
  trimmed?: boolean;
  active: boolean;
  server_level: AppLogLevel | string;
}

/** Sums over AI calls (D145): tokens, cache share, estimated cost and what became of the answers. */
export interface AiTotals {
  calls: number;
  failed: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  /** Share of prompt tokens read from the cache, 0 to 1. */
  cache_share: number;
  /** Estimated US dollars at list prices; null when no model price is known. */
  cost_usd: number | null;
  /** False when some calls used a model with no known price. */
  cost_complete: boolean;
  latency_ms: number;
  used: number;
  retried: number;
  dropped: number;
  accepted: number;
  sent_back: number;
  /** Calls where the sensitive-data guard masked, hid or replaced something (D154). */
  guarded?: number;
  /** Bedrock limits (D163): tokens counted against the limit on the invoke endpoint (output x burndown), the
   * calls that had a known rate, the Bedrock calls, the largest hold at a call's start, answers cut short. */
  quota_tokens?: number | null;
  quota_calls?: number;
  /** Invoke-endpoint calls whose model has no known burndown rate. */
  quota_unknown?: number;
  bedrock_calls?: number;
  reserved_max?: number | null;
  cut_short?: number;
}

/** One AI call in the AI action log; no prompt or reply text is kept. */
export interface AiCall {
  id: string;
  time: string;
  feature?: string;
  request?: string;
  stage?: string;
  provider: string;
  model: string;
  status: "ok" | "error";
  error: string | null;
  latency_ms: number;
  input_tokens: number;
  output_tokens: number;
  cache_read_tokens: number;
  cache_write_tokens: number;
  cost_usd: number | null;
  result: "used" | "retried" | "dropped" | null;
  reason: string | null;
  outcome: "accepted" | "sent back" | null;
  outcome_by: string | null;
  /** What the sensitive-data guard did on this call (D154); names only. */
  masked_columns?: string[];
  hidden_columns?: string[];
  replaced_values?: number;
  /** Bedrock limits (D163): the endpoint (invoke or mantle), the call's output limit, the tokens held when it
   * started, the tokens counted against the limit and the burndown rate used. */
  endpoint?: string | null;
  max_tokens?: number | null;
  reserved_tokens?: number | null;
  quota_tokens?: number | null;
  burndown?: number | null;
  stop_reason?: string | null;
}

export interface AiUse {
  totals: AiTotals;
  features: (AiTotals & { feature: string })[];
  calls: AiCall[];
  file: string | null;
}

/** One check of an eval case (D166): 0 to 1, with its weight; a gate that fails makes the case 0. */
export interface EvalCheck {
  name: string;
  score: number;
  weight: number;
  detail: string;
  gate: boolean;
}

export interface EvalCase {
  id: string;
  feature: string;
  title: string;
  score: number;
  min_score: number;
  status: "pass" | "below floor";
  previous: number | null;
  change: number | null;
  worse: boolean;
  checks: EvalCheck[];
  usage?: { calls: number; cost_usd: number | null };
}

/** One run of the golden set: stand-in AI (stub) or the real provider (live). */
export interface EvalRun {
  id: string;
  time: string;
  mode: "stub" | "live";
  provider: string;
  model: string;
  commit: string | null;
  score: number;
  result: "PASS" | "WORSE" | "FAIL";
  cases: EvalCase[];
  below_floor: string[];
  worse: string[];
  prompts_changed: string[];
  compared_with: { id: string; time: string; model: string } | null;
  usage?: { calls: number; cost_usd: number | null };
}

export interface AiEvals {
  runs: EvalRun[];
  cases: number;
  file: string;
  features: Record<string, string>;
  tolerance: number;
}

export interface LoggingView {
  level: AppLogLevel;
  source: string;
  locked: boolean;
  env_var: string;
  levels: AppLogLevel[];
  file: string;
  files: string[];
  max_mb: number;
  backups: number;
  active: boolean;
}

export interface CheckSummary {
  /** external: the deploy happens in AWS CodePipeline, which reports nothing back to GitHub (D87). */
  state: "none" | "running" | "passed" | "failed" | "external";
  runs: { name: string; status: string; conclusion: string | null; url: string | null }[];
}

export interface DomainPublishStatus {
  configured: boolean;
  repo: string | null;
  history: DomainPublishRecord[];
  latest:
    | (DomainPublishRecord & {
        state?: "open" | "closed" | "merged" | "unknown";
        title?: string;
        merged_at?: string | null;
        merged_by?: string | null;
        checks?: CheckSummary | null;
        deploy?: CheckSummary | null;
        behind: boolean;
        current_version: number;
        /** Code lists of a model that changed after this publish */
        changed_lists?: string[];
        /** Links whose job looks for the old keys of the other model */
        changed_links?: string[];
      })
    | null;
  error: string | null;
}

/** A failed API call. `requestId` finds the server's log lines for it on the App logs page (D89). */
export class ApiError extends Error {
  status: number;
  requestId: string | null;
  constructor(status: number, detail: string, requestId: string | null) {
    super(`${status}: ${detail}`);
    this.name = "ApiError";
    this.status = status;
    this.requestId = requestId;
  }
}

/** The request id of an error from the API, if it has one. */
export function requestIdOf(error: unknown): string | null {
  return error instanceof ApiError ? error.requestId : null;
}

export async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    ...init,
    headers: { "Content-Type": "application/json", ...(init?.headers ?? {}) },
  });
  if (!res.ok) {
    let detail = res.statusText;
    let requestId = res.headers?.get?.("X-Request-ID") ?? null;
    try {
      const body = await res.json();
      detail = typeof body.detail === "string" ? body.detail : JSON.stringify(body.detail);
      if (typeof body.request_id === "string") requestId = body.request_id;
    } catch {
      /* keep statusText */
    }
    throw new ApiError(res.status, detail, requestId);
  }
  return res.json() as Promise<T>;
}

// Run groups (D80, D91) ------------------------------------------------------------------------------------------

export type RunGroupTrigger = "schedule" | "on_inputs" | "manual";
export type FailurePolicy = "continue" | "stop_dependents" | "stop_all";

export interface RunGroupSpec {
  spec_version?: number;
  name: string;
  domain?: string;
  description?: string | null;
  owner?: string | null;
  enabled: boolean;
  trigger: RunGroupTrigger;
  schedule?: string | null;
  wait_limit_minutes?: number | null;
  max_parallel: number;
  failure_policy: FailurePolicy;
  job_fails_on: "partial" | "failed";
  member_timeout_minutes: number;
  budget: { max_members: number; max_minutes: number };
  members: { object: string; after: string[] }[];
}

export interface RunGroupCandidate {
  object: string;
  system: string;
  connector: string;
  description?: string | null;
  freshness_tier?: string | null;
  runnable_locally: boolean;
  datalake_rows: number;
  size: { class: "small" | "medium" | "large" | "unknown"; basis: string; rows: number | null };
  last_run: { status: string; started: string; minutes: number | null } | null;
  eligible: boolean;
  reason: string | null;
  run_group: string | null;
  missing?: boolean;
  after?: string[];
}

export interface RunGroupPlan {
  order: string[];
  member_minutes: Record<string, number | null>;
  sequential_minutes: number | null;
  parallel_minutes: number | null;
  budget_minutes: number;
  over_budget: boolean;
  unknown: string[];
  warnings: string[];
  runs_saved_per_trigger: number;
}

export type GroupRunStatus = "succeeded" | "partial" | "failed" | "no_input";
export type MemberRunStatus =
  | "succeeded"
  | "skipped"
  | "no_input"
  | "failed"
  | "skipped_dependency"
  | "not_started"
  | "not_runnable_locally";

export interface GroupRunMember {
  object: string;
  system?: string;
  position: number;
  status: MemberRunStatus;
  reason?: string;
  message: string;
  batch_ids: string[];
  rows: Record<string, number>;
  files: number;
  started: string | null;
  finished: string | null;
  minutes: number | null;
  input: string | null;
}

export interface GroupRun {
  group_run_id: string;
  group: string;
  spec_version: number;
  spec_status: string;
  engine: string;
  etl_business_date: string;
  run_type: string;
  failure_policy: FailurePolicy;
  max_parallel: number;
  started: string;
  finished: string | null;
  started_by: string;
  status: GroupRunStatus;
  job_result: "succeeded" | "failed";
  counts: { total: number; ok: number; failed: number } & Record<string, number>;
  members: GroupRunMember[];
  live_marts?: LiveMartRun[];
}

export interface RunGroupSummary {
  name: string;
  description?: string | null;
  owner?: string | null;
  status: "draft" | "published" | "baseline";
  enabled: boolean;
  version: number;
  trigger: RunGroupTrigger;
  schedule?: string | null;
  wait_limit_minutes?: number | null;
  max_parallel: number;
  failure_policy: FailurePolicy;
  members: string[];
  last_run: Pick<GroupRun, "group_run_id" | "status" | "started" | "finished" | "engine" | "counts" | "etl_business_date"> | null;
}

export interface RunGroupDetail extends RunGroupSummary {
  spec: RunGroupSpec;
  yaml: string;
  has_published: boolean;
  baseline: boolean;
  live_version: number | null;
  versions: { version: number; published_by: string; published_at: string; digest: string; members: number }[];
  member_details: RunGroupCandidate[];
  problems: string[];
  plan: RunGroupPlan;
  runs: GroupRun[];
}

export interface RunGroupPreview {
  valid: boolean;
  errors: { path: string; message: string }[];
  problems: string[];
  plan: RunGroupPlan | null;
  yaml: string | null;
}

export interface GroupMemberOptions {
  object: string;
  system: string | null;
  connector?: string;
  runnable: boolean;
  options: { value: string; label: string; hint?: string }[];
  default: string | null;
  reason: string | null;
}

const obj = (domain: string, name: string) => `/api/objects/${domain}/${name}`;
const rg = (d: string, g: string) => `/api/domains/${d}/run-groups/${g}`;
const md = (d: string, m: string) => `/api/domains/${d}/models/${m}`;
const sys = (d: string, s: string) => `/api/domains/${d}/systems/${s}`;

export const api = {
  models: (domain: string) => request<ModelListItem[]>(`/api/domains/${domain}/models`),
  modelInputs: (domain: string) =>
    request<{ objects: PickableInput[]; models: PickableInput[] }>(`/api/domains/${domain}/model-inputs`),
  /** A table or column named in a request, for the reviewer to check (D160). */
  catalogCard: (domain: string, ref: string, column?: string | null) =>
    request<CatalogCard>(
      `/api/domains/${domain}/catalog-card/${encodeURIComponent(ref)}${column ? `?column=${encodeURIComponent(column)}` : ""}`,
    ),
  modelSkills: () => request<ModelSkill[]>("/api/model-skills"),
  model: (domain: string, model: string) => request<ModelDetail>(`/api/domains/${domain}/models/${model}`),
  /** keepVersions: the person has seen who reads the table that starts to keep old versions (D214). */
  saveModel: (domain: string, model: string, spec: ModelSpec, earlier?: ModelSpec | null, keepVersions?: boolean) =>
    request<ModelDetail>(`/api/domains/${domain}/models/${model}`, {
      method: "PUT",
      body: JSON.stringify({ spec, ...(earlier ? { earlier } : {}), ...(keepVersions ? { keep_versions: true } : {}) }),
    }),
  keepHistory: (domain: string, spec: ModelSpec) =>
    request<HistoryAbout>(`/api/domains/${domain}/models/keep-history`, { method: "POST", body: JSON.stringify({ spec }) }),
  linkOptions: (domain: string, spec: ModelSpec) =>
    request<LinkOptions>(`/api/domains/${domain}/models/link-options`, { method: "POST", body: JSON.stringify({ spec }) }),
  versionsOfRow: (domain: string, model: string, keyHash: string, engine?: string) =>
    request<{ columns: string[]; history: string[]; rows: Record<string, unknown>[] }>(
      `/api/domains/${domain}/models/${model}/versions-of-row${query({ key_hash: keyHash, engine })}`,
    ),
  fillPlan: (domain: string, model: string, engine: string, first: string, every: string) =>
    request<FillPlan>(`/api/domains/${domain}/models/${model}/fill-history${query({ engine, first: first || undefined, every })}`),
  fillProgress: (domain: string, model: string) =>
    request<FillProgress>(`/api/domains/${domain}/models/${model}/fill-history/progress`),
  fillStart: (domain: string, model: string, engine: string, first: string, every: string) =>
    request<FillProgress>(`/api/domains/${domain}/models/${model}/fill-history`, {
      method: "POST", body: JSON.stringify({ engine, first: first || null, every }),
    }),
  fillStop: (domain: string, model: string) =>
    request<FillProgress>(`/api/domains/${domain}/models/${model}/fill-history`, { method: "DELETE" }),
  sqlParts: (domain: string, spec: Pick<ModelSpec, "inputs" | "build" | "params">, edit?: SqlEdit) =>
    request<SqlParts>(`/api/domains/${domain}/models/sql-parts`, { method: "POST", body: JSON.stringify({ spec, edit: edit ?? null }) }),
  changedRows: (domain: string, spec: ModelSpec) =>
    request<ChangedRowsOptions>(`/api/domains/${domain}/models/changed-rows`, { method: "POST", body: JSON.stringify({ spec }) }),
  dayCheckLines: (domain: string, spec: ModelSpec) =>
    request<CheckProposal>(`/api/domains/${domain}/models/day-check-lines`, { method: "POST", body: JSON.stringify({ spec }) }),
  makeLiveMart: (domain: string, model: string, ask: { name: string; key: string[]; values: string[]; where: string | null }) =>
    request<ModelDetail>(`/api/domains/${domain}/models/${model}/live`, { method: "POST", body: JSON.stringify(ask) }),
  checkChangedRows: (domain: string, model: string) =>
    request<ChangedCheck>(`/api/domains/${domain}/models/${model}/check-changed`, { method: "POST" }),
  publishModel: (domain: string, model: string) =>
    request<ModelDetail>(`/api/domains/${domain}/models/${model}/publish`, { method: "POST" }),
  deleteModel: (domain: string, model: string) =>
    request<{ model: string; deleted: boolean; hidden_in_workspace: boolean }>(`/api/domains/${domain}/models/${model}`, { method: "DELETE" }),
  discardModelDraft: (domain: string, model: string) =>
    request<{ detail: ModelDetail | null }>(`/api/domains/${domain}/models/${model}/draft`, { method: "DELETE" }),
  runModel: (domain: string, model: string, engine?: string, logId?: string, businessDate?: string, allRows?: boolean) =>
    request<ModelRun>(
      `/api/domains/${domain}/models/${model}/run${query({ engine, log_id: logId, business_date: businessDate || undefined, all_rows: allRows ? "true" : undefined })}`,
      { method: "POST" },
    ),
  modelData: (domain: string, model: string, engine?: string) =>
    request<Omit<DataPreview, "layer"> & { engine?: string; old_versions?: number | null }>(
      `/api/domains/${domain}/models/${model}/data${query({ engine })}`,
    ),
  formatSql: (sql: string) =>
    request<{ sql: string }>("/api/models/format-sql", { method: "POST", body: JSON.stringify({ sql }) }),
  previewModel: (domain: string, spec: ModelSpec, engine?: string, logId?: string, params?: Record<string, string>) =>
    request<ModelPreview>(`/api/domains/${domain}/models/preview`, {
      method: "POST",
      body: JSON.stringify({ spec, engine: engine ?? null, log_id: logId ?? null, params: params ?? null }),
    }),
  rewriteChecks: (domain: string, spec: ModelSpec, params?: Record<string, string>) =>
    request<CheckRewrites>(`/api/domains/${domain}/models/rewrite-checks`, { method: "POST", body: JSON.stringify({ spec, params: params ?? null }) }),
  workflows: (domain: string) => request<WorkflowListItem[]>(`/api/domains/${domain}/workflows`),
  workflow: (domain: string, name: string) => request<WorkflowDetail>(`/api/domains/${domain}/workflows/${name}`),
  previewWorkflow: (domain: string, spec: WorkflowSpec) =>
    request<WorkflowPreview>(`/api/domains/${domain}/workflows/preview`, { method: "POST", body: JSON.stringify({ spec }) }),
  renameWorkflowNode: (domain: string, spec: WorkflowSpec, from: string, to: string) =>
    request<{ spec: WorkflowSpec }>(`/api/domains/${domain}/workflows/rename-node`, {
      method: "POST",
      body: JSON.stringify({ spec, old: from, new: to }),
    }),
  saveWorkflow: (domain: string, name: string, spec: WorkflowSpec) =>
    request<WorkflowDetail>(`/api/domains/${domain}/workflows/${name}`, { method: "PUT", body: JSON.stringify({ spec }) }),
  publishWorkflow: (domain: string, name: string) =>
    request<WorkflowDetail>(`/api/domains/${domain}/workflows/${name}/publish`, { method: "POST" }),
  runWorkflow: (domain: string, name: string, body: { engine?: string; business_date?: string | null; ignore_waits?: boolean; start_at?: string | null; log_id?: string }) =>
    request<WorkflowRun>(`/api/domains/${domain}/workflows/${name}/run`, { method: "POST", body: JSON.stringify(body) }),
  glueJobs: (domain: string, profile: string, region: string, search = "") =>
    request<{ region: string; profile: string | null; jobs: GlueJobSummary[]; truncated: boolean }>(
      `/api/domains/${domain}/models/import/glue-jobs?${new URLSearchParams({ ...(profile ? { profile } : {}), ...(region ? { region } : {}), search })}`,
    ),
  glueJob: (domain: string, body: { profile: string | null; region: string | null; name: string }) =>
    request<FetchedScript>(`/api/domains/${domain}/models/import/glue-job`, { method: "POST", body: JSON.stringify(body) }),
  repoScripts: (domain: string, repo: string, search = "") =>
    request<{ repo: string; branch: string; commit: string; files: string[]; truncated: boolean }>(
      `/api/domains/${domain}/models/import/repo-files?${new URLSearchParams({ repo, search })}`,
    ),
  repoScript: (domain: string, body: { repo: string; path: string }) =>
    request<FetchedScript>(`/api/domains/${domain}/models/import/repo-file`, { method: "POST", body: JSON.stringify(body) }),
  analyseImport: (domain: string, body: ImportRequest) =>
    request<ImportAnalysis>(`/api/domains/${domain}/models/import/analyse`, { method: "POST", body: JSON.stringify(body) }),
  importDraft: (domain: string, body: ImportRequest) =>
    request<ModelDetail>(`/api/domains/${domain}/models/import/draft`, { method: "POST", body: JSON.stringify(body) }),
  suggestModel: (domain: string, body: { model: string; layer: string; inputs: Partial<ModelInput>[] }) =>
    request<{ spec: ModelSpec; notes: string[] }>(`/api/domains/${domain}/models/suggest`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  agentDraft: (
    domain: string,
    body: { model: string; layer: string; inputs: Partial<ModelInput>[]; skill: string; prompt: string },
  ) => request<ModelAgentResult>(`/api/domains/${domain}/models/agent`, { method: "POST", body: JSON.stringify(body) }),
  domains: () => request<DomainListItem[]>("/api/domains"),
  health: () => request<{ status: string; engine: string }>("/api/health"),
  domain: (domain: string) => request<DomainOverview>(`/api/domains/${domain}`),
  object: (domain: string, name: string) => request<ObjectDetail>(obj(domain, name)),
  runs: (domain: string, name: string) => request<Run[]>(`${obj(domain, name)}/runs`),
  waiting: (domain: string, name: string, engine: string) => request<WaitingRows>(`${obj(domain, name)}/waiting?engine=${engine}`),
  loadWaiting: (domain: string, name: string, engine: string | null, logId: string | null) =>
    request<{ results: Run[]; summary: ObjectSummary }>(`${obj(domain, name)}/waiting/load`, {
      method: "POST",
      body: JSON.stringify({ engine, log_id: logId }),
    }),
  runNow: (
    domain: string,
    name: string,
    sample: string | null,
    force = false,
    businessDate: string | null = null,
    engine: string | null = null,
    logId: string | null = null,
    to: "staging" | null = null,
  ) =>
    request<{ results: Run[]; summary: ObjectSummary }>(`${obj(domain, name)}/runs`, {
      method: "POST",
      // business_date: the run's etl_business_date; left out, the server uses today (UTC).
      // engine: local or spark (D64); left out, the server's default (local).
      body: JSON.stringify({
        sample,
        force,
        ...(businessDate ? { business_date: businessDate } : {}),
        ...(engine ? { engine } : {}),
        ...(logId ? { log_id: logId } : {}),
        ...(to ? { to } : {}),
      }),
    }),
  runLogLive: (logId: string, after: number) =>
    request<{ lines: LogLine[]; next: number; done: boolean; failed?: boolean; known: boolean }>(
      `/api/run-logs/${logId}?after=${after}`,
    ),
  runLogSaved: (domain: string, name: string, batchId: string) =>
    request<{ batch_id: string; lines: LogLine[]; saved: boolean }>(`${obj(domain, name)}/runs/${batchId}/log`),
  engines: () => request<EngineOption[]>("/api/engines"),
  renameSystem: (domain: string, system: string, newName: string) =>
    request<{ system: string; objects: string[] }>(`/api/domains/${domain}/systems/${system}/rename`, {
      method: "POST",
      body: JSON.stringify({ new_name: newName }),
    }),
  deleteSystem: (domain: string, system: string) =>
    request<{ system: string; objects: string[]; seeded: boolean }>(`/api/domains/${domain}/systems/${system}`, {
      method: "DELETE",
    }),
  deleteObject: (domain: string, name: string) =>
    request<{ object: string; tables_dropped: Record<string, string[]>; drafts_discarded: number }>(obj(domain, name), {
      method: "DELETE",
    }),
  renameObject: (domain: string, name: string, newName: string) =>
    request<RenameResult>(`${obj(domain, name)}/rename`, {
      method: "POST",
      body: JSON.stringify({ new_name: newName }),
    }),
  schemaEvents: (domain: string, name: string) => request<SchemaEvent[]>(`${obj(domain, name)}/schema-events`),
  loadWithBlanks: (domain: string, name: string, batchId: string) =>
    request<Run>(`${obj(domain, name)}/schema-events/${batchId}/load-with-blanks`, { method: "POST" }),
  dismissSchemaEvent: (domain: string, name: string, batchId: string) =>
    request<SchemaEvent>(`${obj(domain, name)}/schema-events/${batchId}/dismiss`, { method: "POST" }),
  schemaEventDraft: (domain: string, name: string, batchId: string) =>
    request<{ spec: ObjectSpec; event: SchemaEvent }>(`${obj(domain, name)}/schema-events/${batchId}/draft`),
  data: (domain: string, name: string, layer: string, engine = "local") =>
    request<DataPreview>(`${obj(domain, name)}/data?layer=${layer}&engine=${engine}`),
  /** Rows of the object's own table and of its child tables, by table name, for one layer and engine. */
  rowCounts: (domain: string, name: string, layer: string, engine = "local") =>
    request<{ rows: Record<string, number> }>(`${obj(domain, name)}/row-counts?layer=${layer}&engine=${engine}`),
  changes: (domain: string, name: string, engine: string) => request<ChangeList>(`${obj(domain, name)}/changes?engine=${engine}`),
  tableFormat: (domain: string, kind: "object" | "model", name: string) =>
    request<TableFormatInfo>(`/api/domains/${encodeURIComponent(domain)}/table-format/${kind}/${encodeURIComponent(name)}`),
  samples: () => request<Sample[]>("/api/samples"),
  startDraft: (domain: string, name: string, sourceEvent?: string | null) =>
    request<Draft>(`${obj(domain, name)}/drafts`, {
      method: "POST",
      body: JSON.stringify({ source_event: sourceEvent ?? null }),
    }),
  runOptions: (domain: string, name: string) => request<RunOption[]>(`${obj(domain, name)}/run-options`),
  /** firstPart: send only the start of a large JSON file, enough to find its columns. */
  uploadSample: async (file: File, firstPart = false) => {
    const partial = firstPart && isJsonName(file.name) && file.size > JSON_SAMPLE_BYTES;
    const res = await fetch(`/api/samples/upload?filename=${encodeURIComponent(file.name)}${partial ? "&partial=true" : ""}`, {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: partial ? file.slice(0, JSON_SAMPLE_BYTES) : file,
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
  jsonProfile: (sampleId: string, choice: JsonChoices = {}) =>
    request<JsonProfile>(`/api/samples/${sampleId}/json-profile`, { method: "POST", body: JSON.stringify(choice) }),
  /** Every list in the object's data, each with the table it would give (D178). */
  jsonLists: (draftId: string, choice: { records_path?: string | null; kind?: string | null }) => {
    const q = new URLSearchParams();
    if (choice.records_path) q.set("records_path", choice.records_path);
    if (choice.kind) q.set("kind", choice.kind);
    return request<{ file: string; lists: (JsonList & { table: ChildTable })[] }>(`/api/drafts/${draftId}/json-lists?${q}`);
  },
  suggest: (domain: string, system: string, sampleId: string) =>
    request<OnboardSuggestion>(
      `/api/onboard/suggest?domain=${domain}&system=${system}&sample_id=${sampleId}`,
    ),
  aiStatus: () => request<AiStatus>("/api/ai/status"),
  updateDomain: (d: string, body: DomainDetails) =>
    request<DomainSpec & { origin: string }>(`/api/domains/${encodeURIComponent(d)}`, { method: "PUT", body: JSON.stringify(body) }),
  sourceTypes: () => request<SourceType[]>("/api/source-types"),
  addSourceSystem: (d: string, body: { name: string; connector: string; cdc_tool?: string | null; description?: string }) =>
    request<SourceSystem>(`/api/domains/${encodeURIComponent(d)}/source-systems`, { method: "POST", body: JSON.stringify(body) }),
  addSystemMethod: (d: string, system: string, body: { connector: string; cdc_tool?: string | null }) =>
    request<SourceSystem>(`/api/domains/${encodeURIComponent(d)}/source-systems/${encodeURIComponent(system)}/methods`, {
      method: "POST",
      body: JSON.stringify(body),
    }),
  onboardConnector: (body: {
    domain: string;
    system: string;
    object: string;
    source: Record<string, string | AppFlowOptions>;
    columns?: string[];
    key?: string[];
    sample_id?: string | null;
  }) => request<Draft>("/api/onboard/connector", { method: "POST", body: JSON.stringify(body) }),
  onboard: (body: { domain: string; system: string; object: string; sample_id: string; use_ai?: boolean } & JsonChoices) =>
    request<Draft>("/api/onboard", { method: "POST", body: JSON.stringify(body) }),
  getDraft: (id: string) => request<Draft>(`/api/drafts/${id}`),
  saveDraft: (id: string, spec: ObjectSpec) =>
    request<Draft>(`/api/drafts/${id}`, { method: "PUT", body: JSON.stringify({ spec }) }),
  approveDraft: (id: string, confirmBreaking: boolean, checked?: string[], confirmUnseen = false) =>
    request<Draft>(`/api/drafts/${id}/approve`, {
      method: "POST",
      body: JSON.stringify({ confirm_breaking: confirmBreaking, checked: checked ?? null, ...(confirmUnseen ? { confirm_unseen: true } : {}) }),
    }),
  publishDraft: (id: string) => request<Draft>(`/api/drafts/${id}/publish`, { method: "POST" }),
  discardDraft: (id: string) => request<Draft>(`/api/drafts/${id}`, { method: "DELETE" }),
  previewSpec: (spec: ObjectSpec, compareTo?: string) =>
    request<SpecPreview>("/api/spec/preview", {
      method: "POST",
      body: JSON.stringify({ spec, compare_to: compareTo ?? null }),
    }),
  reset: () => request<{ status: string; left?: string[] }>("/api/local/reset", { method: "POST" }),
  domainPage: (domain: string) => request<DomainPage>(`/api/domains/${domain}/page`),
  freshnessStandards: () => request<FreshnessStandards>("/api/freshness/standards"),
  lineage: (domain: string) => request<LineageOverview>(`/api/domains/${domain}/lineage`),
  lineageTable: (domain: string, table: string) =>
    request<TableLineage>(`/api/domains/${domain}/lineage/table?${new URLSearchParams({ table })}`),
  lineageColumn: (domain: string, table: string, column: string) =>
    request<ColumnLineage>(`/api/domains/${domain}/lineage/column?${new URLSearchParams({ table, column })}`),
  lineageExportUrl: (domain: string, format: "csv" | "json") => `/api/domains/${domain}/lineage/export?format=${format}`,
  knowledge: () => request<KnowledgeOverview>("/api/knowledge"),
  knowledgeNote: (id: string) => request<NoteView>(`/api/knowledge/note?${new URLSearchParams({ id })}`),
  saveKnowledgeNote: (values: NoteValues, id?: string | null) =>
    request<NoteView>("/api/knowledge/note", { method: "PUT", body: JSON.stringify({ id: id ?? null, values }) }),
  /** `seen` is the hash of the draft on the page. PRISM refuses when the draft changed after that. */
  approveKnowledgeNote: (id: string, seen: string) =>
    request<NoteView>("/api/knowledge/approve", { method: "POST", body: JSON.stringify({ id, seen }) }),
  retireKnowledgeNote: (id: string, reason: string) =>
    request<NoteView>("/api/knowledge/retire", { method: "POST", body: JSON.stringify({ id, reason }) }),
  discardKnowledgeDraft: (id: string) =>
    request<NoteView>(`/api/knowledge/draft?${new URLSearchParams({ id })}`, { method: "DELETE" }),
  searchKnowledge: (q: string) =>
    request<NoteHit[]>(`/api/knowledge/search?${new URLSearchParams({ q, every_state: "true", limit: "50" })}`),
  addStarterNotes: (area: string) =>
    request<KnowledgeOverview>("/api/knowledge/starter", { method: "POST", body: JSON.stringify({ area }) }),
  glossary: (domain: string) => request<GlossaryOverview>(`/api/domains/${domain}/glossary`),
  glossaryTable: (domain: string, table: string) =>
    request<GlossaryTable>(`/api/domains/${domain}/glossary/table?${new URLSearchParams({ table })}`),
  saveGlossaryColumn: (domain: string, table: string, column: string, changes: GlossaryChanges) =>
    request<GlossaryTable>(`/api/domains/${domain}/glossary/column`, { method: "PUT", body: JSON.stringify({ table, column, changes }) }),
  saveGlossaryTable: (domain: string, table: string, values: Partial<GlossaryDetails>) =>
    request<GlossaryTable>(`/api/domains/${domain}/glossary/table`, { method: "PUT", body: JSON.stringify({ table, values }) }),
  draftGlossary: (domain: string, table: string) =>
    request<GlossaryTable>(`/api/domains/${domain}/glossary/draft`, { method: "POST", body: JSON.stringify({ table }) }),
  acceptGlossary: (domain: string, table: string, columns?: string[], still_right?: boolean) =>
    request<GlossaryTable>(`/api/domains/${domain}/glossary/accept`, { method: "POST", body: JSON.stringify({ table, columns, still_right }) }),
  checkTermName: (domain: string, name: string, term?: string) =>
    request<NameCheck>(`/api/domains/${domain}/glossary/check-name`, { method: "POST", body: JSON.stringify({ name, term }) }),
  saveTerm: (domain: string, values: TermValues, term?: string) =>
    request<GlossaryTerm>(`/api/domains/${domain}/glossary/term`, { method: "PUT", body: JSON.stringify({ term, values }) }),
  deleteTerm: (domain: string, term: string) =>
    request<{ deleted: boolean }>(`/api/domains/${domain}/glossary/term?${new URLSearchParams({ term })}`, { method: "DELETE" }),
  glossaryExportUrl: (domain: string, table?: string) =>
    `/api/domains/${domain}/glossary/export${table ? `?${new URLSearchParams({ table })}` : ""}`,
  register: (domain: string) => request<Register>(`/api/domains/${domain}/register`),
  registerExportUrl: (domain: string, format: "csv" | "json") => `/api/domains/${domain}/register/export?format=${format}`,
  dayCheck: (domain: string, date: string | null) => request<DayCheck>(`/api/domains/${domain}/day-check${date ? `?date=${date}` : ""}`),
  runDayCheck: (domain: string, date: string, tables?: string[]) =>
    request<DayCheck>(`/api/domains/${domain}/day-check`, { method: "POST", body: JSON.stringify({ business_date: date || null, tables: tables ?? null }) }),
  dayCheckExportUrl: (domain: string, format: "csv" | "json", date: string) =>
    `/api/domains/${domain}/day-check/export?${new URLSearchParams({ format, ...(date ? { date } : {}) })}`,
  codeLists: (domain: string) => request<CodeListBrief[]>(`/api/domains/${domain}/code-lists`),
  codeList: (domain: string, list: string) => request<CodeListDetail>(`/api/domains/${domain}/code-lists/${list}`),
  saveCodeList: (domain: string, list: string, body: { description: string | null; values: CodeValue[] }) =>
    request<CodeListDetail>(`/api/domains/${domain}/code-lists/${list}`, { method: "PUT", body: JSON.stringify(body) }),
  publishCodeList: (domain: string, list: string) => request<CodeListDetail>(`/api/domains/${domain}/code-lists/${list}/publish`, { method: "POST" }),
  discardCodeList: (domain: string, list: string) =>
    request<{ detail: CodeListDetail | null }>(`/api/domains/${domain}/code-lists/${list}/draft`, { method: "DELETE" }),
  deleteCodeList: (domain: string, list: string) => request<{ deleted: boolean }>(`/api/domains/${domain}/code-lists/${list}`, { method: "DELETE" }),
  readCodesFromExcel: (domain: string, file: File) =>
    request<{ values: CodeValue[] }>(`/api/domains/${domain}/code-lists/read-excel`, { method: "POST", headers: { "Content-Type": "application/octet-stream" }, body: file }),
  codeListExcelUrl: (domain: string, list: string) => `/api/domains/${domain}/code-lists/${list}/excel`,
  sidebar: (domain: string) => request<SidebarData>(`/api/domains/${domain}/sidebar`),
  sourceSystem: (domain: string, system: string) => request<SourceSystemPage>(`/api/domains/${domain}/systems/${system}`),
  search: (q: string) => request<SearchHit[]>(`/api/search?q=${encodeURIComponent(q)}`),
  standards: () => request<StandardsView>("/api/settings/standards"),
  saveStandards: (values: Record<string, string>) =>
    request<StandardsView>("/api/settings/standards", { method: "PUT", body: JSON.stringify({ values }) }),
  llmSettings: () => request<LlmSettingsView>("/api/settings/llm"),
  saveLlmSettings: (values: Partial<Record<LlmFieldName, string | number | null>>) =>
    request<LlmSettingsView>("/api/settings/llm", { method: "PUT", body: JSON.stringify({ values }) }),
  resetLlmSetting: (field: LlmFieldName) => request<LlmSettingsView>(`/api/settings/llm/${field}`, { method: "DELETE" }),
  saveApiKey: (apiKey: string | null) =>
    request<LlmSettingsView>("/api/settings/llm/api-key", { method: "PUT", body: JSON.stringify({ api_key: apiKey }) }),
  llmStatus: () => request<ConnectionStatus>("/api/settings/llm/status"),
  testLlm: (values?: Partial<Record<LlmFieldName, string | number | null>>) =>
    request<TestResult>("/api/settings/llm/test", { method: "POST", body: JSON.stringify({ values: values ?? null }) }),
  awsProfiles: () =>
    request<{ profiles: AwsProfile[]; aws_cli: boolean; install_url: string }>("/api/settings/llm/aws-profiles"),
  ssoLogin: (profile: string) =>
    request<SsoJob>("/api/settings/llm/sso-login", { method: "POST", body: JSON.stringify({ profile }) }),
  ssoJob: (id: string) => request<SsoJob>(`/api/settings/llm/sso-login/${id}`),
  connection: (d: string, s: string) => request<DbConnection>(`${sys(d, s)}/connection`),
  saveConnection: (d: string, s: string, payload: ConnectionPayload) =>
    request<DbConnection>(`${sys(d, s)}/connection`, {
      method: "PUT",
      body: JSON.stringify({ url: payload.url ?? null, details: payload.details ?? null }),
    }),
  useSampleDb: (d: string, s: string) => request<DbConnection>(`${sys(d, s)}/connection/sample`, { method: "POST" }),
  testConnection: (d: string, s: string, payload?: ConnectionPayload | null) =>
    request<DbConnectionTest>(`${sys(d, s)}/connection/test`, {
      method: "POST",
      body: JSON.stringify({ url: payload?.url || null, details: payload?.details ?? null }),
    }),
  databaseTypes: () => request<DbType[]>("/api/connectors/database-types"),
  testNewConnection: (payload: ConnectionPayload) =>
    request<DbConnectionTest>("/api/connectors/test", {
      method: "POST",
      body: JSON.stringify({ url: payload.url || null, details: payload.details ?? null }),
    }),
  sampleChanges: (d: string, s: string) =>
    request<{ tables: number; updated: number; inserted: number }>(`${sys(d, s)}/connection/sample-changes`, { method: "POST" }),
  tables: (d: string, s: string) => request<{ system: string; label: string; tables: DbTable[] }>(`${sys(d, s)}/tables`),
  importTables: (d: string, s: string, tables: { schema: string; table: string }[], opts: { publish?: boolean; run?: boolean }) =>
    request<{ results: TableImportResult[] }>(`${sys(d, s)}/import`, {
      method: "POST",
      body: JSON.stringify({ tables, publish: !!opts.publish, run: !!opts.run }),
    }),
  salesforceConnection: (d: string, s: string, c?: string | null) =>
    request<SalesforceConnection>(`${sys(d, s)}/salesforce/connection${connQuery(c)}`),
  saveSalesforceConnection: (d: string, s: string, details: SalesforceDetails | null, c?: string | null) =>
    request<SalesforceConnection>(`${sys(d, s)}/salesforce/connection${connQuery(c)}`, { method: "PUT", body: JSON.stringify({ details }) }),
  useSalesforceDemo: (d: string, s: string, c?: string | null) =>
    request<SalesforceConnection>(`${sys(d, s)}/salesforce/connection/demo${connQuery(c)}`, { method: "POST" }),
  testSalesforceConnection: (d: string, s: string, details?: SalesforceDetails | null, c?: string | null) =>
    request<SalesforceTest>(`${sys(d, s)}/salesforce/connection/test${connQuery(c)}`, { method: "POST", body: JSON.stringify({ details: details ?? null }) }),
  salesforceObjects: (d: string, s: string, c?: string | null) =>
    request<{ system: string; instance_url: string; api_version: string; is_demo: boolean; objects: SalesforceObject[] }>(
      `${sys(d, s)}/salesforce/objects${connQuery(c)}`,
    ),
  // REST API sources (D177)
  restConnection: (d: string, s: string) => request<RestConnection>(`${sys(d, s)}/rest/connection`),
  saveRestConnection: (d: string, s: string, details: RestConnectionDetails | null, requests_per_minute?: number | null) =>
    request<RestConnection>(`${sys(d, s)}/rest/connection`, {
      method: "PUT",
      body: JSON.stringify({ details, requests_per_minute: requests_per_minute ?? null }),
    }),
  useRestDemo: (d: string, s: string) => request<RestConnection>(`${sys(d, s)}/rest/connection/demo`, { method: "POST" }),
  testRestConnection: (d: string, s: string, details: RestConnectionDetails | null, path = "") =>
    request<{ ok: boolean; message: string }>(`${sys(d, s)}/rest/connection/test`, { method: "POST", body: JSON.stringify({ details, path }) }),
  readRestCurl: (d: string, s: string, text: string) =>
    request<RestCurlAnswer>(`${sys(d, s)}/rest/curl`, { method: "POST", body: JSON.stringify({ text }) }),
  readRestSample: (d: string, s: string, texts: string[], source: RestSource) =>
    request<RestAnswer>(`${sys(d, s)}/rest/sample`, { method: "POST", body: JSON.stringify({ texts, source }) }),
  tryRest: (d: string, s: string, source: RestSource, key: string[] | null, sampleId: string | null = null) =>
    request<RestAnswer>(`${sys(d, s)}/rest/try`, { method: "POST", body: JSON.stringify({ source, key, sample_id: sampleId }) }),
  draftRest: (d: string, s: string, body: { object: string; source: RestSource; sample_id: string; key: string[]; use_ai: boolean; lists?: JsonChoices["lists"] }) =>
    request<Draft>(`${sys(d, s)}/rest/draft`, { method: "POST", body: JSON.stringify(body) }),
  /** What each list in the sample becomes, with the person's choices. The API is not called (D179). */
  restLists: (d: string, s: string, body: { sample_id: string; lists: JsonChoices["lists"]; key: string[]; time_zone?: string }) =>
    request<Pick<RestAnswer, "lists" | "child_tables">>(`${sys(d, s)}/rest/lists`, { method: "POST", body: JSON.stringify(body) }),
  salesforceConnections: (d: string, s: string) => request<SalesforceConnectionRef[]>(`${sys(d, s)}/salesforce/connections`),
  addSalesforceConnection: (d: string, s: string, name: string, description?: string) =>
    request<SourceSystem>(`${sys(d, s)}/salesforce/connections`, { method: "POST", body: JSON.stringify({ name, description: description || null }) }),
  removeSalesforceConnection: (d: string, s: string, name: string) =>
    request<SourceSystem>(`${sys(d, s)}/salesforce/connections/${encodeURIComponent(name)}`, { method: "DELETE" }),
  salesforceSignInSetup: (d: string, s: string, c?: string | null) => request<SalesforceSignInSetup>(`${sys(d, s)}/salesforce/sign-in${connQuery(c)}`),
  startSalesforceSignIn: (d: string, s: string, body: { instance_url: string; client_id?: string; client_secret?: string }, c?: string | null) =>
    request<SalesforceSignInStart>(`${sys(d, s)}/salesforce/sign-in${connQuery(c)}`, { method: "POST", body: JSON.stringify(body) }),
  salesforceSignInStatus: (state: string) =>
    request<SalesforceSignInStatus>(`/api/salesforce/oauth/status/${encodeURIComponent(state)}`),
  importSalesforceObjects: (
    d: string,
    s: string,
    objects: { name: string; api: string; object?: string; extract?: "incremental" | "full" }[],
    opts: { publish?: boolean; connection?: string | null },
  ) =>
    request<{ results: SalesforceImportResult[] }>(`${sys(d, s)}/salesforce/import${connQuery(opts.connection)}`, {
      method: "POST",
      body: JSON.stringify({ objects, publish: !!opts.publish }),
    }),
  addSystem: (d: string, body: { name: string; description?: string } & ConnectionPayload) =>
    request<DbConnection>(`/api/domains/${d}/systems`, { method: "POST", body: JSON.stringify(body) }),
  domainRepos: () => request<DomainReposView>("/api/settings/domain-repos"),
  lumenReleases: () => request<LumenReleases>("/api/settings/lumen-releases"),
  saveLumenLocation: (location: string) =>
    request<LumenReleases>("/api/settings/lumen-releases", { method: "PUT", body: JSON.stringify({ values: { location } }) }),
  lookForLumenReleases: () => request<LumenReleases>("/api/settings/lumen-releases/look", { method: "POST" }),
  saveGithubToken: (token: string | null) =>
    request<DomainReposView>("/api/settings/domain-repos/token", { method: "PUT", body: JSON.stringify({ token }) }),
  testDomainRepo: (values: Partial<DomainRepository>) =>
    request<RepoTestResult>("/api/settings/domain-repos/test", { method: "POST", body: JSON.stringify({ values }) }),
  initializeDomainRepo: (d: string, o: string, link?: string | null) =>
    request<{ commit: string; repo: string; branch: string }>(`${obj(d, o)}/domain-repo/initialize`, {
      method: "POST",
      body: JSON.stringify({ link: link || null }),
    }),
  initializeGroupDomainRepo: (d: string, g: string, link?: string | null) =>
    request<{ commit: string; repo: string; branch: string }>(`${rg(d, g)}/domain-repo/initialize`, {
      method: "POST",
      body: JSON.stringify({ link: link || null }),
    }),
  appLogs: (p: { after?: number; level?: string; q?: string; request_id?: string; logger?: string; limit?: number }) =>
    request<AppLogTail>(`/api/logs${query(p)}`),
  sensitiveData: () => request<SensitiveScheme>("/api/sensitive-data"),
  aiUse: (p: { request?: string | null; feature?: string | null; limit?: number } = {}) =>
    request<AiUse>(`/api/ai-use${query(p)}`),
  aiEvals: () => request<AiEvals>("/api/ai-evals"),
  loggingSettings: () => request<LoggingView>("/api/settings/logging"),
  saveLogLevel: (level: string | null) =>
    request<LoggingView>("/api/settings/logging", { method: "PUT", body: JSON.stringify({ level }) }),
  clientLog: (entry: { level?: string; message: string; detail?: string | null; url?: string | null }) =>
    request<{ logged: boolean }>("/api/logs/client", { method: "POST", body: JSON.stringify(entry) }),
  publishPreview: (d: string, o: string, adapter?: string | null, link?: string | null) =>
    request<PublishPreview>(`${obj(d, o)}/domain-repo/preview${query({ adapter, link })}`),
  publishToDomainRepo: (d: string, o: string, adapter?: string | null, link?: string | null) =>
    request<{ publish: DomainPublishRecord; status: DomainPublishStatus }>(`${obj(d, o)}/domain-repo/publish`, {
      method: "POST",
      body: JSON.stringify({ adapter: adapter || null, link: link || null }),
    }),
  domainRepoStatus: (d: string, o: string) => request<DomainPublishStatus>(`${obj(d, o)}/domain-repo/status`),
  objectLumenPin: (d: string, o: string) => request<LumenPin>(`${obj(d, o)}/lumen-pin`),
  saveObjectLumenPin: (d: string, o: string, version: string | null) =>
    request<LumenPin>(`${obj(d, o)}/lumen-pin`, { method: "PUT", body: JSON.stringify({ version }) }),
  objectJobStart: (d: string, o: string) => request<JobStart>(`${obj(d, o)}/job-start`),
  saveObjectJobStart: (d: string, o: string, changes: { start?: JobStartMode; datalake_every?: number | null }) =>
    request<JobStart>(`${obj(d, o)}/job-start`, { method: "PUT", body: JSON.stringify(changes) }),
  groupLumenPin: (d: string, g: string) => request<LumenPin>(`${rg(d, g)}/lumen-pin`),
  saveGroupLumenPin: (d: string, g: string, version: string | null) =>
    request<LumenPin>(`${rg(d, g)}/lumen-pin`, { method: "PUT", body: JSON.stringify({ version }) }),

  runGroups: (d: string) => request<RunGroupSummary[]>(`/api/domains/${d}/run-groups`),
  runGroup: (d: string, g: string) => request<RunGroupDetail>(rg(d, g)),
  runGroupCandidates: (d: string, group?: string | null) =>
    request<RunGroupCandidate[]>(`/api/domains/${d}/run-groups-candidates${query({ group })}`),
  previewRunGroup: (d: string, spec: Partial<RunGroupSpec>) =>
    request<RunGroupPreview>(`/api/domains/${d}/run-groups-preview`, { method: "POST", body: JSON.stringify({ spec }) }),
  saveRunGroup: (d: string, g: string, spec: Partial<RunGroupSpec>) =>
    request<RunGroupDetail>(rg(d, g), { method: "PUT", body: JSON.stringify({ spec }) }),
  publishRunGroup: (d: string, g: string) => request<RunGroupDetail>(`${rg(d, g)}/publish`, { method: "POST" }),
  discardRunGroupDraft: (d: string, g: string) =>
    request<{ detail: RunGroupDetail | null }>(`${rg(d, g)}/draft`, { method: "DELETE" }),
  deleteRunGroup: (d: string, g: string) => request<{ deleted: string }>(rg(d, g), { method: "DELETE" }),
  runGroupOptions: (d: string, g: string) => request<GroupMemberOptions[]>(`${rg(d, g)}/run-options`),
  runGroupNow: (
    d: string,
    g: string,
    body: { engine?: string | null; business_date?: string | null; force?: boolean; inputs?: Record<string, string>; only?: string[] | null; log_id?: string | null },
  ) => request<{ run: GroupRun; group: RunGroupDetail }>(`${rg(d, g)}/runs`, { method: "POST", body: JSON.stringify(body) }),
  groupPublishPreview: (d: string, g: string, link?: string | null) =>
    request<PublishPreview>(`${rg(d, g)}/domain-repo/preview${query({ link })}`),
  groupPublishToDomainRepo: (d: string, g: string, link?: string | null) =>
    request<{ publish: DomainPublishRecord; status: DomainPublishStatus }>(`${rg(d, g)}/domain-repo/publish`, {
      method: "POST",
      body: JSON.stringify({ link: link || null }),
    }),
  groupDomainRepoStatus: (d: string, g: string) => request<DomainPublishStatus>(`${rg(d, g)}/domain-repo/status`),

  // Model publish (D129): the runner (Glue or EMR Serverless) is picked at publish, never in the spec.
  modelPublishPreview: (d: string, m: string, adapter?: string | null, link?: string | null) =>
    request<PublishPreview>(`${md(d, m)}/domain-repo/preview${query({ adapter, link })}`),
  modelPublishToDomainRepo: (d: string, m: string, adapter?: string | null, link?: string | null) =>
    request<{ publish: DomainPublishRecord; status: DomainPublishStatus }>(`${md(d, m)}/domain-repo/publish`, {
      method: "POST",
      body: JSON.stringify({ adapter: adapter || null, link: link || null }),
    }),
  initializeModelDomainRepo: (d: string, m: string, link?: string | null) =>
    request<{ commit: string; repo: string; branch: string }>(`${md(d, m)}/domain-repo/initialize`, {
      method: "POST",
      body: JSON.stringify({ link: link || null }),
    }),
  modelDomainRepoStatus: (d: string, m: string) => request<DomainPublishStatus>(`${md(d, m)}/domain-repo/status`),
  modelLumenPin: (d: string, m: string) => request<LumenPin>(`${md(d, m)}/lumen-pin`),
  saveModelLumenPin: (d: string, m: string, version: string | null) =>
    request<LumenPin>(`${md(d, m)}/lumen-pin`, { method: "PUT", body: JSON.stringify({ version }) }),
};

// Assistant (D100) ------------------------------------------------------------------------------------------------

/** The page the person is on, sent with each question so the assistant knows what "this" means. */
export interface AssistantContext {
  page: string;
  domain?: string;
  object?: string;
  system?: string;
  model?: string;
  group?: string;
  tab?: string;
  section?: string;
  /** On the query page: the SQL in the editor (D102). */
  sql?: string;
}

export interface AssistantMessage {
  role: "user" | "assistant";
  content: string;
}

export interface AssistantStep {
  tool: string;
  label: string;
  target: string | null;
  ok: boolean;
}

export interface AssistantProposal {
  id: string;
  domain: string;
  object: string;
  title: string;
  reason: string | null;
  yaml: string;
  diff: string;
  change: { kind: "none" | "compatible" | "breaking"; breaking: string[]; compatible: string[] };
  confidence?: AiConfidence | null;
  /** What to check before saving it as a draft (D153). */
  review?: ReviewItem[];
}

export interface AssistantLink {
  label: string;
  href: string;
}

export interface AssistantReply {
  reply: string;
  mode: "ai" | "offline";
  notice: string | null;
  model: { provider: string; model: string };
  steps: AssistantStep[];
  proposals: AssistantProposal[];
  links: AssistantLink[];
  /** Requirement checks the assistant ran with read-only queries (D102). */
  checks?: AssistantCheck[];
  /** Columns the assistant's tools masked or hid before the AI saw them (D154). */
  guard?: GuardReport;
}

export interface AssistantCheck {
  id: string;
  domain: string;
  requirement: string | null;
  sql: string;
  expect: "no_rows" | "some_rows" | "row_count";
  count: number | null;
  status: "passed" | "failed";
  rows: number;
  detail: string;
  sample: Record<string, unknown>[];
  href: string | null;
}

export const assistantApi = {
  suggestions: (page: string) =>
    request<{ prompts: string[] }>(`/api/assistant/suggestions?page=${encodeURIComponent(page)}`),
  chat: (messages: AssistantMessage[], context: AssistantContext) =>
    request<AssistantReply>("/api/assistant/chat", { method: "POST", body: JSON.stringify({ messages, context }) }),
  saveProposal: (p: Pick<AssistantProposal, "domain" | "object" | "yaml">, checked: string[] = []) =>
    request<Draft>("/api/assistant/proposals/draft", {
      method: "POST",
      body: JSON.stringify({ domain: p.domain, object: p.object, spec_yaml: p.yaml, checked }),
    }),
};

// Query panel (D102) -----------------------------------------------------------------------------------------------

export interface QueryTable {
  name: string;
  layer: string;
  table: string;
  kind: "object" | "model";
  ref: string;
  system: string;
  exists: boolean;
  rows: number | null;
  columns: { name: string; type: string }[];
  snapshot_id: number | null;
  updated: string | null;
  /** Only for a table that keeps old versions: the condition that leaves them out (D214). */
  latest_only?: string;
}

export interface QueryTables {
  domain: string;
  engine: string;
  tables: QueryTable[];
  limits: number[];
  default_limit: number;
  max_limit: number;
  timeout_s: number;
}

export interface QueryResult {
  sql: string;
  engine: string;
  limit: number;
  columns: { name: string; type: string }[];
  rows: Record<string, unknown>[];
  row_count: number;
  truncated: boolean;
  total: number | null;
  elapsed_ms: number;
  tables: { name: string; rows: number; snapshot_id: number | null }[];
}

export type QueryScopeKind = "object" | "model" | "domain";

export interface SavedQuery {
  id: string;
  name: string;
  sql: string;
  description: string | null;
  scope: { kind: QueryScopeKind; ref: string };
  created: string;
  updated: string;
  created_by?: string | null;
  updated_by?: string | null;
}

export interface SavedQueryBody {
  name: string;
  sql: string;
  kind: QueryScopeKind;
  ref?: string | null;
  description?: string | null;
}

const qd = (d: string) => `/api/domains/${encodeURIComponent(d)}`;
const qs = (params: Record<string, string | null | undefined>) => {
  const q = new URLSearchParams(Object.entries(params).filter(([, v]) => v) as [string, string][]).toString();
  return q ? `?${q}` : "";
};

export const queryApi = {
  tables: (d: string, engine?: string) => request<QueryTables>(`${qd(d)}/query/tables${qs({ engine })}`),
  starter: (d: string, p: { object?: string | null; model?: string | null; batch_id?: string | null; layer?: string | null }) =>
    request<{ sql: string; table: string | null; scope: { kind: QueryScopeKind; ref: string } }>(`${qd(d)}/query/starter${qs(p)}`),
  run: (d: string, sql: string, limit: number, engine?: string) =>
    request<QueryResult>(`${qd(d)}/query`, { method: "POST", body: JSON.stringify({ sql, limit, engine }) }),
  saved: (d: string, kind?: QueryScopeKind, ref?: string) =>
    request<SavedQuery[]>(`${qd(d)}/saved-queries${qs({ kind, ref })}`),
  save: (d: string, body: SavedQueryBody) =>
    request<SavedQuery>(`${qd(d)}/saved-queries`, { method: "POST", body: JSON.stringify(body) }),
  update: (d: string, id: string, body: SavedQueryBody) =>
    request<SavedQuery>(`${qd(d)}/saved-queries/${encodeURIComponent(id)}`, { method: "PUT", body: JSON.stringify(body) }),
  remove: (d: string, id: string) =>
    request<{ deleted: string }>(`${qd(d)}/saved-queries/${encodeURIComponent(id)}`, { method: "DELETE" }),
};
