// What the assistant is told about the page (D100): only the route's names, never page data. Core looks the rest up.
import type { AssistantContext } from "@/api";
import { humanize } from "@/format";
import type { Route } from "@/router";

export function routeContext(route: Route): AssistantContext {
  switch (route.page) {
    case "object":
      return { page: "object", domain: route.domain, object: route.object, tab: route.tab };
    case "edit":
      return { page: "edit", domain: route.domain, object: route.object };
    case "system":
      return { page: "system", domain: route.domain, system: route.system, tab: route.tab };
    case "model":
      return { page: "model", domain: route.domain, model: route.model };
    case "run-group":
      return { page: "run-group", domain: route.domain, group: route.group, tab: route.tab };
    case "run-group-edit":
      return { page: "run-group", domain: route.domain, group: route.group };
    case "settings":
      return { page: "settings", section: route.section };
    case "query": {
      const ctx: AssistantContext = { page: "query", domain: route.domain };
      if (route.params.object) ctx.object = route.params.object;
      if (route.params.model) ctx.model = route.params.model;
      return ctx;
    }
    case "domain":
    case "onboard":
    case "models":
    case "run-groups":
    case "register":
      return { page: route.page, domain: route.domain };
    default:
      return { page: route.page };
  }
}

const PAGE_NAMES: Record<string, string> = {
  home: "All domains",
  "new-domain": "New domain",
  activity: "Activity log",
  logs: "App logs",
  settings: "Settings",
  onboard: "Onboarding",
  models: "Models",
  "run-groups": "Run groups",
  query: "Query data",
  register: "Table register",
};

// The query page's editor SQL, read when a question is sent so the assistant sees the query being worked on.
let editorSql: string | null = null;
export function setQueryEditorSql(sql: string | null) {
  editorSql = sql;
}
export function withEditorSql(ctx: AssistantContext): AssistantContext {
  return ctx.page === "query" && editorSql?.trim() ? { ...ctx, sql: editorSql.slice(0, 4000) } : ctx;
}

/** A short label for the context chip, such as "adyen_settlement_detail · Runs". */
export function contextLabel(ctx: AssistantContext): string {
  const name = ctx.object ?? ctx.model ?? ctx.group ?? ctx.system;
  if (name) {
    if (ctx.page === "query") return `${name} · Query data`;
    const tab = ctx.page === "edit" ? "Edit spec" : ctx.tab && ctx.tab !== "objects" && ctx.tab !== "members" ? humanize(ctx.tab) : null;
    return tab ? `${name} · ${tab}` : name;
  }
  const page = PAGE_NAMES[ctx.page] ?? humanize(ctx.page);
  if (ctx.page === "domain" && ctx.domain) return ctx.domain;
  return ctx.domain ? `${ctx.domain} · ${page}` : page;
}
