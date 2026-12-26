import { useEffect, useState } from "react";

// Hash routes keep the app servable as static files from FastAPI without server-side routing rules.
// The hierarchy is domain > source system > object (D42); list filters live in the query string.
export type Route =
  | { page: "home" }
  | { page: "tour" }
  | { page: "domain"; domain: string }
  | { page: "system"; domain: string; system: string; tab: string; query: URLSearchParams }
  | { page: "object"; domain: string; object: string; tab: string }
  | { page: "edit"; domain: string; object: string; event: string | null }
  | { page: "onboard"; domain: string; type: string | null; system: string | null }
  | { page: "settings"; section: string }
  | { page: "new-domain" }
  | { page: "activity"; kind: string | null }
  | { page: "logs"; level: string | null; request: string | null; q: string | null }
  | { page: "ai-use"; feature: string | null; request: string | null }
  | { page: "knowledge"; note: string | null; fresh: boolean }
  | { page: "models"; domain: string; layer: string | null }
  | { page: "model"; domain: string; model: string; layer: string | null; prompt: string | null }
  | { page: "model-import"; domain: string }
  | { page: "workflows"; domain: string }
  | { page: "workflow"; domain: string; workflow: string }
  | { page: "run-groups"; domain: string }
  | { page: "run-group"; domain: string; group: string; tab: string; run: string | null }
  | { page: "run-group-edit"; domain: string; group: string; add: string[] }
  | { page: "query"; domain: string; params: QueryParams }
  | { page: "register"; domain: string }
  | { page: "day-check"; domain: string }
  | { page: "lineage"; domain: string; table: string | null; column: string | null }
  | { page: "glossary"; domain: string; table: string | null; terms: boolean; term: string | null }
  | { page: "code-lists"; domain: string; list: string | null }
  | { page: "requests"; domain: string; model: string | null; story: string | null }
  | { page: "request"; domain: string; id: string };

/** Model names are snake_case, so a leading underscore never clashes with one (D116). */
const IMPORT_SEGMENT = "_import";

/** What the query page opens with (D102): a starter for an object, run or model, a saved query, or SQL. */
export interface QueryParams {
  object: string | null;
  model: string | null;
  batch: string | null;
  layer: string | null;
  saved: string | null;
  sql: string | null;
}

export function parseRoute(hash: string): Route {
  const [path, query = ""] = hash.replace(/^#/, "").split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  const params = new URLSearchParams(query);
  if (parts[0] === "tour") return { page: "tour" };
  if (parts[0] === "new-domain") return { page: "new-domain" };
  if (parts[0] === "activity") return { page: "activity", kind: params.get("kind") };
  if (parts[0] === "logs") {
    return { page: "logs", level: params.get("level"), request: params.get("request"), q: params.get("q") };
  }
  if (parts[0] === "ai-use") return { page: "ai-use", feature: params.get("feature"), request: params.get("request") };
  if (parts[0] === "knowledge") return { page: "knowledge", note: params.get("note"), fresh: parts[1] === "new" };
  if (parts[0] === "settings") return { page: "settings", section: parts[1] ?? "llm" };
  if (parts[0] === "domains" && parts[1] && parts[2] === "sources" && parts[3]) {
    return { page: "system", domain: parts[1], system: parts[3], tab: parts[4] ?? "objects", query: params };
  }
  if (parts[0] === "domains" && parts[1]) return { page: "domain", domain: parts[1] };
  if (parts[0] === "onboard" && parts[1]) {
    return { page: "onboard", domain: parts[1], type: params.get("type"), system: params.get("system") };
  }
  if (parts[0] === "run-groups" && parts[1] && parts[2]) {
    const add = (params.get("add") ?? "").split(",").filter(Boolean);
    if (parts[2] === "new" || parts[3] === "edit") return { page: "run-group-edit", domain: parts[1], group: parts[2], add };
    return { page: "run-group", domain: parts[1], group: parts[2], tab: parts[3] ?? "members", run: params.get("run") };
  }
  if (parts[0] === "run-groups" && parts[1]) return { page: "run-groups", domain: parts[1] };
  if (parts[0] === "day-check" && parts[1]) return { page: "day-check", domain: parts[1] };
  if (parts[0] === "register" && parts[1]) return { page: "register", domain: parts[1] };
  if (parts[0] === "lineage" && parts[1]) {
    return { page: "lineage", domain: parts[1], table: params.get("table"), column: params.get("column") };
  }
  if (parts[0] === "glossary" && parts[1]) {
    return { page: "glossary", domain: parts[1], table: params.get("table"), terms: parts[2] === "terms", term: params.get("term") };
  }
  if (parts[0] === "code-lists" && parts[1]) return { page: "code-lists", domain: parts[1], list: parts[2] ?? null };
  if (parts[0] === "query" && parts[1]) {
    const get = (k: string) => params.get(k) || null;
    return {
      page: "query",
      domain: parts[1],
      params: { object: get("object"), model: get("model"), batch: get("batch"), layer: get("layer"), saved: get("saved"), sql: get("sql") },
    };
  }
  if (parts[0] === "requests" && parts[1] && parts[2]) return { page: "request", domain: parts[1], id: parts[2] };
  if (parts[0] === "requests" && parts[1]) {
    return { page: "requests", domain: parts[1], model: params.get("model"), story: params.get("story") };
  }
  if (parts[0] === "workflows" && parts[1] && parts[2]) return { page: "workflow", domain: parts[1], workflow: parts[2] };
  if (parts[0] === "workflows" && parts[1]) return { page: "workflows", domain: parts[1] };
  if (parts[0] === "models" && parts[1] && parts[2] === IMPORT_SEGMENT) return { page: "model-import", domain: parts[1] };
  if (parts[0] === "models" && parts[1] && parts[2]) {
    return { page: "model", domain: parts[1], model: parts[2], layer: params.get("layer"), prompt: params.get("prompt") };
  }
  if (parts[0] === "models" && parts[1]) return { page: "models", domain: parts[1], layer: params.get("layer") };
  if (parts[0] === "objects" && parts[1] && parts[2]) {
    if (parts[3] === "edit") {
      return { page: "edit", domain: parts[1], object: parts[2], event: params.get("event") };
    }
    return { page: "object", domain: parts[1], object: parts[2], tab: parts[3] ?? "spec" };
  }
  return { page: "home" };
}

/** The domain a route belongs to, if any. */
export function routeDomain(route: Route): string | null {
  return "domain" in route ? route.domain : null;
}

export const href = {
  home: () => "#/",
  /** Starts the guided tour (D200); works as a link to share. */
  tour: () => "#/tour",
  newDomain: () => "#/new-domain",
  activity: (kind?: string) => `#/activity${kind ? `?kind=${kind}` : ""}`,
  /** The knowledge notes (D225): the list, one note, or the form for a new one. */
  knowledge: (note?: string | null) => `#/knowledge${note ? `?${new URLSearchParams({ note })}` : ""}`,
  newNote: () => "#/knowledge/new",
  logs: (params?: { level?: string | null; request?: string | null; q?: string | null }) => {
    const q = new URLSearchParams(Object.entries(params ?? {}).filter(([, v]) => v) as [string, string][]).toString();
    return `#/logs${q ? `?${q}` : ""}`;
  },
  /** AI use (D145): the AI action log, optionally for one part of PRISM or one request ("domain/REQ-1"). */
  aiUse: (params?: { feature?: string | null; request?: string | null }) => {
    const q = new URLSearchParams(Object.entries(params ?? {}).filter(([, v]) => v) as [string, string][]).toString();
    return `#/ai-use${q ? `?${q}` : ""}`;
  },
  domain: (d: string) => `#/domains/${d}`,
  system: (d: string, s: string, tab = "objects", params?: Record<string, string>) => {
    const q = new URLSearchParams(Object.entries(params ?? {}).filter(([, v]) => v)).toString();
    return `#/domains/${d}/sources/${s}${tab !== "objects" ? `/${tab}` : ""}${q ? `?${q}` : ""}`;
  },
  /** Onboarding, optionally for one source system (New object on the system page, D104). */
  onboard: (d: string, type?: string | null, system?: string | null) => {
    const q = new URLSearchParams(Object.entries({ type: type ?? "", system: system ?? "" }).filter(([, v]) => v)).toString();
    return `#/onboard/${d}${q ? `?${q}` : ""}`;
  },
  object: (d: string, o: string, tab = "spec") => `#/objects/${d}/${o}/${tab}`,
  edit: (d: string, o: string, event?: string) =>
    `#/objects/${d}/${o}/edit${event ? `?event=${encodeURIComponent(event)}` : ""}`,
  settings: (section = "llm") => `#/settings/${section}`,
  /** The Models list, optionally for one layer (base, master, mart; D132). */
  models: (d: string, layer?: string | null) => `#/models/${d}${layer ? `?layer=${layer}` : ""}`,
  /** A model; a new one can start on a layer and with the text for the agent (D132). */
  model: (d: string, m: string, start?: { layer?: string | null; prompt?: string | null }) => {
    const q = new URLSearchParams(Object.entries(start ?? {}).filter(([, v]) => v) as [string, string][]).toString();
    return `#/models/${d}/${m}${q ? `?${q}` : ""}`;
  },
  modelImport: (d: string) => `#/models/${d}/${IMPORT_SEGMENT}`,
  /** Requests of a domain (D134); `model` starts a change to that model, `story` starts from a Jira key. */
  requests: (d: string, start?: { model?: string | null; story?: string | null }) => {
    const q = new URLSearchParams(Object.entries(start ?? {}).filter(([, v]) => v) as [string, string][]).toString();
    return `#/requests/${d}${q ? `?${q}` : ""}`;
  },
  request: (d: string, id: string) => `#/requests/${d}/${id}`,
  workflows: (d: string) => `#/workflows/${d}`,
  workflow: (d: string, w: string) => `#/workflows/${d}/${w}`,
  runGroups: (d: string) => `#/run-groups/${d}`,
  dayCheck: (d: string) => `#/day-check/${d}`,
  register: (d: string) => `#/register/${d}`,
  /** The lineage map (D193), or one table of it, or one column. */
  lineage: (d: string, table?: string | null, column?: string | null) => {
    const q = new URLSearchParams(Object.entries({ table: table ?? "", column: column ?? "" }).filter(([, v]) => v)).toString();
    return `#/lineage/${d}${q ? `?${q}` : ""}`;
  },
  /** The glossary (D195): its tables, or the column rules of one table. */
  glossary: (d: string, table?: string | null) => `#/glossary/${d}${table ? `?${new URLSearchParams({ table })}` : ""}`,
  terms: (d: string, term?: string | null) => `#/glossary/${d}/terms${term ? `?${new URLSearchParams({ term })}` : ""}`,
  /** The code lists (D218), or one of them. */
  codeLists: (d: string, list?: string | null) => `#/code-lists/${d}${list ? `/${list}` : ""}`,
  query: (d: string, params?: Partial<QueryParams>) => {
    const q = new URLSearchParams(Object.entries(params ?? {}).filter(([, v]) => v) as [string, string][]).toString();
    return `#/query/${d}${q ? `?${q}` : ""}`;
  },
  runGroup: (d: string, g: string, tab = "members", run?: string) =>
    `#/run-groups/${d}/${g}${tab !== "members" ? `/${tab}` : ""}${run ? `?run=${encodeURIComponent(run)}` : ""}`,
  editRunGroup: (d: string, g: string, add: string[] = []) =>
    `#/run-groups/${d}/${g === "new" ? "new" : `${g}/edit`}${add.length ? `?add=${add.map(encodeURIComponent).join(",")}` : ""}`,
};

export function useRoute(): Route {
  const [route, setRoute] = useState(() => parseRoute(window.location.hash));
  useEffect(() => {
    const onChange = () => setRoute(parseRoute(window.location.hash));
    window.addEventListener("hashchange", onChange);
    return () => window.removeEventListener("hashchange", onChange);
  }, []);
  return route;
}
