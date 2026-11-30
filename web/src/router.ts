import { useEffect, useState } from "react";

// Hash routes keep the app servable as static files from FastAPI without server-side routing rules.
export type Route =
  | { page: "home" }
  | { page: "domain"; domain: string }
  | { page: "object"; domain: string; object: string; tab: string }
  | { page: "edit"; domain: string; object: string; event: string | null }
  | { page: "onboard"; domain: string };

export function parseRoute(hash: string): Route {
  const [path, query = ""] = hash.replace(/^#/, "").split("?");
  const parts = path.split("/").filter(Boolean).map(decodeURIComponent);
  if (parts[0] === "domains" && parts[1]) return { page: "domain", domain: parts[1] };
  if (parts[0] === "onboard" && parts[1]) return { page: "onboard", domain: parts[1] };
  if (parts[0] === "objects" && parts[1] && parts[2]) {
    if (parts[3] === "edit") {
      return { page: "edit", domain: parts[1], object: parts[2], event: new URLSearchParams(query).get("event") };
    }
    return { page: "object", domain: parts[1], object: parts[2], tab: parts[3] ?? "spec" };
  }
  return { page: "home" };
}

export const href = {
  domain: (d: string) => `#/domains/${d}`,
  onboard: (d: string) => `#/onboard/${d}`,
  object: (d: string, o: string, tab = "spec") => `#/objects/${d}/${o}/${tab}`,
  edit: (d: string, o: string, event?: string) =>
    `#/objects/${d}/${o}/edit${event ? `?event=${encodeURIComponent(event)}` : ""}`,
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
