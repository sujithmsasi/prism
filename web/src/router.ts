import { useEffect, useState } from "react";

// Hash routes keep the app servable as static files from FastAPI without server-side routing rules.
// The hierarchy is domain > source system > object (D42); list filters live in the query string.
export type Route =
  | { page: "home" }
  | { page: "domain"; domain: string }
  | { page: "system"; domain: string; system: string; tab: string; query: URLSearchParams }
  | { page: "object"; domain: string; object: string; tab: string }
  | { page: "edit"; domain: string; object: string; event: string | null }
  | { page: "onboard"; domain: string; type: string | null }
  | { page: "settings"; section: string }
  | { page: "new-domain" }
  | { page: "activity"; kind: string | null }
  | { page: "logs"; level: string | null; request: string | null; q: string | null }
  | { page: "models"; domain: string }
  | { page: "model"; domain: string; model: string };

export function parseRoute(hash: string): Route {
  const [path, query = ""] = hash.replace(/^#/, "").split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  const params = new URLSearchParams(query);
  if (parts[0] === "new-domain") return { page: "new-domain" };
  if (parts[0] === "activity") return { page: "activity", kind: params.get("kind") };
  if (parts[0] === "logs") {
    return { page: "logs", level: params.get("level"), request: params.get("request"), q: params.get("q") };
  }
  if (parts[0] === "settings") return { page: "settings", section: parts[1] ?? "llm" };
  if (parts[0] === "domains" && parts[1] && parts[2] === "sources" && parts[3]) {
    return { page: "system", domain: parts[1], system: parts[3], tab: parts[4] ?? "objects", query: params };
  }
  if (parts[0] === "domains" && parts[1]) return { page: "domain", domain: parts[1] };
  if (parts[0] === "onboard" && parts[1]) return { page: "onboard", domain: parts[1], type: params.get("type") };
  if (parts[0] === "models" && parts[1] && parts[2]) return { page: "model", domain: parts[1], model: parts[2] };
  if (parts[0] === "models" && parts[1]) return { page: "models", domain: parts[1] };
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
  newDomain: () => "#/new-domain",
  activity: (kind?: string) => `#/activity${kind ? `?kind=${kind}` : ""}`,
  logs: (params?: { level?: string | null; request?: string | null; q?: string | null }) => {
    const q = new URLSearchParams(Object.entries(params ?? {}).filter(([, v]) => v) as [string, string][]).toString();
    return `#/logs${q ? `?${q}` : ""}`;
  },
  domain: (d: string) => `#/domains/${d}`,
  system: (d: string, s: string, tab = "objects", params?: Record<string, string>) => {
    const q = new URLSearchParams(Object.entries(params ?? {}).filter(([, v]) => v)).toString();
    return `#/domains/${d}/sources/${s}${tab !== "objects" ? `/${tab}` : ""}${q ? `?${q}` : ""}`;
  },
  onboard: (d: string, type?: string) => `#/onboard/${d}${type ? `?type=${encodeURIComponent(type)}` : ""}`,
  object: (d: string, o: string, tab = "spec") => `#/objects/${d}/${o}/${tab}`,
  edit: (d: string, o: string, event?: string) =>
    `#/objects/${d}/${o}/edit${event ? `?event=${encodeURIComponent(event)}` : ""}`,
  settings: (section = "llm") => `#/settings/${section}`,
  models: (d: string) => `#/models/${d}`,
  model: (d: string, m: string) => `#/models/${d}/${m}`,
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
