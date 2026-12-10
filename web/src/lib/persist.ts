import { useEffect, useState } from "react";

/** Reads a value saved in this browser, or the fallback when there is none or storage is blocked. */
export function readPersisted<T>(key: string, fallback: T): T {
  try {
    const raw = window.localStorage.getItem(key);
    return raw === null ? fallback : (JSON.parse(raw) as T);
  } catch {
    return fallback;
  }
}

/** useState that survives a reload: layout choices such as page width or which panels are open. */
export function usePersisted<T>(key: string, fallback: T): [T, (v: T | ((prev: T) => T)) => void] {
  const [value, setValue] = useState<T>(() => readPersisted(key, fallback));
  useEffect(() => {
    try {
      window.localStorage.setItem(key, JSON.stringify(value));
    } catch {
      /* private window: keep it for this session only */
    }
  }, [key, value]);
  return [value, setValue];
}
