// Recently opened objects, kept in this browser only (a convenience, not shared state).
import { useEffect, useState } from "react";

export interface RecentObject {
  domain: string;
  object: string;
  system?: string;
}

const KEY = "prism.recent-objects";
const MAX = 5;
const EVENT = "prism-recent-changed";

export function readRecent(): RecentObject[] {
  try {
    const parsed = JSON.parse(window.localStorage.getItem(KEY) ?? "[]");
    return Array.isArray(parsed) ? parsed.filter((r) => r && r.domain && r.object).slice(0, MAX) : [];
  } catch {
    return [];
  }
}

export function pushRecent(item: RecentObject): RecentObject[] {
  const next = [item, ...readRecent().filter((r) => !(r.domain === item.domain && r.object === item.object))].slice(0, MAX);
  try {
    window.localStorage.setItem(KEY, JSON.stringify(next));
    window.dispatchEvent(new Event(EVENT));
  } catch {
    /* storage blocked: the list just stays empty */
  }
  return next;
}

export function useRecent(domain: string | null): RecentObject[] {
  const [items, setItems] = useState(readRecent);
  useEffect(() => {
    const update = () => setItems(readRecent());
    window.addEventListener(EVENT, update);
    window.addEventListener("storage", update);
    return () => {
      window.removeEventListener(EVENT, update);
      window.removeEventListener("storage", update);
    };
  }, []);
  return domain ? items.filter((r) => r.domain === domain) : items;
}

/** Drop an object from the list, for example after it was renamed (D45). */
export function forgetRecent(domain: string, object: string): void {
  try {
    const next = readRecent().filter((r) => !(r.domain === domain && r.object === object));
    window.localStorage.setItem(KEY, JSON.stringify(next));
    window.dispatchEvent(new Event(EVENT));
  } catch {
    /* storage blocked */
  }
}
