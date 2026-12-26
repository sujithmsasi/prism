// Says that a newer LUMEN release is out (D186). It only tells: a domain or a job changes its release by hand.
import type { LumenReleases } from "@/api";
import { useLumenReleases } from "@/queries";
import { href } from "@/router";

/** Release numbers in order: negative when a is older than b. */
export function compareReleases(a: string, b: string): number {
  const parts = (v: string) => (/^(\d+)\.(\d+)\.(\d+)/.exec(v.trim()) ?? [0, 0, 0, 0]).slice(1).map(Number);
  const [x, y] = [parts(a), parts(b)];
  return x[0] - y[0] || x[1] - y[1] || x[2] - y[2];
}

/** The latest release, when this one is older than it. */
export function newerRelease(version: string | null | undefined, latest: string | null | undefined): string | null {
  return version && latest && compareReleases(version, latest) < 0 ? latest : null;
}

export function useLatestLumen(): string | null {
  return useLumenReleases().data?.latest ?? null;
}

/** "0.3.0 is out" beside an older release, with a link to what it brings. Nothing when it is the latest. */
export function NewerRelease({ version, latest }: { version: string | null | undefined; latest: string | null | undefined }) {
  const newer = newerRelease(version, latest);
  if (!newer) return null;
  return (
    <a href={href.settings("lumen")} className="whitespace-nowrap rounded-md bg-info-soft px-1.5 py-0.5 font-sans text-xs font-medium text-primary">
      {newer} is out
    </a>
  );
}

/** Where the list came from, in a few words. */
export function sourceText(v: Pick<LumenReleases, "kind" | "from">): string {
  return v.kind === "built_in" ? "This list came with PRISM" : `Read from ${v.from}`;
}
