// Sign-in (D47), domain onboarding (D46) and the activity log (D48): types, calls and query hooks.
// Kept apart from api.ts so the catalog calls stay in one place and this slice stays easy to review.
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { request, type FieldError, type Health, type SystemMethod, type DomainRepository } from "./api";

export type Role =
  | "admin" | "engineer" | "steward" | "viewer"
  // Roles from directory groups (D169).
  | "governance_lead" | "product_owner" | "de_lead" | "ds_lead" | "data_scientist";

export interface User {
  username: string;
  name: string;
  role: Role;
  role_description: string;
}

export interface AuthConfig {
  enabled: boolean;
  enforce_api: boolean;
  users: User[];
  password_hint: string | null;
  sso: { available: boolean; label: string; message: string };
}

export type Classification = "public" | "internal" | "confidential" | "restricted";

/** A source system row of the New domain wizard: its first method in the flat form the API accepts. More methods
 * are added from the source system page (D104). */
export interface SystemDraft extends SystemMethod {
  name: string;
  owner?: string | null;
  description?: string | null;
}

export interface NewDomain {
  domain: string;
  owner: string;
  description?: string;
  steward?: string;
  classification?: Classification | "";
  tags: string[];
  source_systems: SystemDraft[];
  repositories?: Partial<DomainRepository>[];
}

export interface DomainPreview {
  valid: boolean;
  errors: FieldError[];
  yaml: string | null;
}

export interface DomainCard {
  domain: string;
  owner: string;
  description?: string | null;
  steward?: string | null;
  classification?: Classification | null;
  tags: string[];
  origin: "repo" | "local";
  health: Health;
  kpis: { objects: number; healthy: number; failed: number; never_run: number; schema_changes: number; open_drafts: number; base_rows: number; datalake_rows?: number };
  systems: { name: string; methods: SystemMethod[]; object_count: number }[];
  needs_attention: number;
}

export interface ActivityItem {
  time: string | null;
  kind: string;
  actor: string;
  message: string;
  domain?: string;
  object?: string;
  status?: string;
  table?: string;
  role?: string;
}

/** Thrown for a 401 so the gate can show the sign-in page instead of an error. */
export class NotSignedIn extends Error {}

export const workspaceApi = {
  authConfig: () => request<AuthConfig>("/api/auth/config"),
  me: async () => {
    try {
      return await request<{ enabled: boolean; user: User | null }>("/api/auth/me");
    } catch (e) {
      if (e instanceof Error && e.message.startsWith("401")) throw new NotSignedIn(e.message);
      throw e;
    }
  },
  login: (username: string, password: string) =>
    request<{ user: User }>("/api/auth/login", { method: "POST", body: JSON.stringify({ username, password }) }),
  logout: () => request<{ status: string }>("/api/auth/logout", { method: "POST" }),
  portfolio: () => request<DomainCard[]>("/api/portfolio"),
  previewDomain: (spec: NewDomain) =>
    request<DomainPreview>("/api/domains/preview", { method: "POST", body: JSON.stringify({ spec }) }),
  createDomain: (spec: NewDomain) =>
    request<NewDomain & { origin: string }>("/api/domains", { method: "POST", body: JSON.stringify({ spec }) }),
  deleteDomain: (domain: string) => request<{ deleted: string }>(`/api/domains/${domain}`, { method: "DELETE" }),
  activity: (kind?: string) => request<ActivityItem[]>(`/api/activity?limit=200${kind ? `&kind=${kind}` : ""}`),
};

export const useAuthConfig = () => useQuery({ queryKey: ["auth", "config"], queryFn: workspaceApi.authConfig, staleTime: Infinity });
export const useMe = () =>
  useQuery({ queryKey: ["auth", "me"], queryFn: workspaceApi.me, retry: false, staleTime: 60_000 });
export const usePortfolio = () => useQuery({ queryKey: ["portfolio"], queryFn: workspaceApi.portfolio });
export const useActivity = (kind?: string) =>
  useQuery({ queryKey: ["activity", kind ?? "all"], queryFn: () => workspaceApi.activity(kind), refetchInterval: 15_000 });

export function useSignOut() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: workspaceApi.logout,
    onSettled: () => qc.resetQueries({ queryKey: ["auth", "me"] }),
  });
}

/** Two-letter initials for the avatar. */
export function initials(name: string): string {
  const parts = name.trim().split(/\s+/).filter(Boolean);
  if (parts.length === 0) return "?";
  return (parts.length === 1 ? parts[0].slice(0, 2) : parts[0][0] + parts[parts.length - 1][0]).toUpperCase();
}

const SNAKE = /^[a-z][a-z0-9_]*$/;

/** Turn free text into a snake_case name suggestion: "Treasury & Cash" -> "treasury_cash". */
export function toSnake(text: string): string {
  return text
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .replace(/^(\d)/, "d_$1");
}

// Words that say how data arrives, not which business system it comes from (D57; same list as the server).
const METHOD_WORDS = new Set([
  "jdbc", "odbc", "cdc", "csv", "file", "files", "extract", "extracts", "feed", "feeds", "system", "systems",
  "source", "sources", "kafka", "topic", "stream", "salesforce", "api", "rest", "http", "sftp", "ftp", "db", "database",
  "qlik", "dms", "appflow", "bulk", "pubsub", "upload", "uploads", "landing", "load", "data", "sql",
]);

/** True when a source system name only describes the ingestion method (jdbc_extract, cdc_feed, csv_files). */
export function methodOnlyName(name: string): boolean {
  const parts = name.split("_").filter((p) => p && !/^\d+$/.test(p));
  return parts.length > 0 && parts.every((p) => METHOD_WORDS.has(p));
}

export const METHOD_NAME_HINT = "Name the business system (for example erp_core), not how its data arrives. Pick the method separately";

/** Client-side checks for the domain form, so mistakes show before the server preview. */
export function domainFormErrors(d: NewDomain): Record<string, string> {
  const errors: Record<string, string> = {};
  if (!d.domain) errors.domain = "Required";
  else if (!SNAKE.test(d.domain)) errors.domain = "Use snake_case: lowercase letters, digits and underscores";
  if (!d.owner.trim()) errors.owner = "Every domain needs an accountable owner";
  const names = d.source_systems.map((s) => s.name);
  d.source_systems.forEach((s, i) => {
    if (!s.name) errors[`system.${i}`] = "Name the source system";
    else if (!SNAKE.test(s.name)) errors[`system.${i}`] = "Use snake_case";
    else if (names.indexOf(s.name) !== i) errors[`system.${i}`] = "Names must be unique";
    else if (methodOnlyName(s.name)) errors[`system.${i}`] = METHOD_NAME_HINT;
  });
  return errors;
}

export const CLASSIFICATIONS: { value: Classification; label: string; hint: string }[] = [
  { value: "public", label: "Public", hint: "Can be shared outside the organisation" },
  { value: "internal", label: "Internal", hint: "Everyone in the organisation" },
  { value: "confidential", label: "Confidential", hint: "Named teams only" },
  { value: "restricted", label: "Restricted", hint: "Personal or regulated data; strict access" },
];

export const ROLE_LABEL: Record<Role, string> = {
  admin: "Admin",
  engineer: "Engineer",
  steward: "Steward",
  viewer: "Viewer",
  governance_lead: "Data governance lead",
  product_owner: "Product owner",
  de_lead: "Data engineering technical lead",
  ds_lead: "Data science lead",
  data_scientist: "Data scientist",
};
