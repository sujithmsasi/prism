// @vitest-environment node
// Wide content scrolls inside its own box instead of pushing the page past the window (D128).
import { readdirSync, readFileSync, statSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(__dirname);

function sources(dir: string): string[] {
  return readdirSync(dir).flatMap((name) => {
    const path = join(dir, name);
    if (statSync(path).isDirectory()) return sources(path);
    return /\.tsx$/.test(name) && !/\.test\.tsx$/.test(name) ? [path] : [];
  });
}

describe("grid columns shrink", () => {
  it("gives every grid one shrinkable column by default", () => {
    const css = readFileSync(join(SRC, "index.css"), "utf8");
    expect(css).toMatch(/\.grid\s*\{\s*grid-template-columns:\s*minmax\(0,\s*1fr\);\s*\}/);
  });

  it("writes fr tracks in arbitrary grid columns as minmax(0, …fr), so a wide table cannot widen them", () => {
    const bare: string[] = [];
    for (const file of sources(SRC)) {
      const text = readFileSync(file, "utf8");
      for (const m of text.matchAll(/grid-cols-\[([^\]]+)\]/g)) {
        const tracks = m[1].split("_");
        if (tracks.some((t) => /^[0-9.]+fr$/.test(t))) bare.push(`${file.slice(SRC.length + 1)}: ${m[0]}`);
      }
    }
    expect(bare).toEqual([]);
  });

  it("keeps the model Steps tab and the shared data table inside the page", () => {
    expect(readFileSync(join(SRC, "pages/ModelSteps.tsx"), "utf8")).toContain("lg:grid-cols-[18rem_minmax(0,1fr)]");
    expect(readFileSync(join(SRC, "components/DataTable.tsx"), "utf8")).toMatch(/max-w-full overflow-auto/);
  });
});
