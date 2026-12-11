// @vitest-environment node
// Theme tokens (D137): both themes define the same tokens, text stays readable, borders stay visible.
import { readFileSync } from "node:fs";
import { join } from "node:path";
import { describe, expect, it } from "vitest";

const SRC = join(__dirname);
const css = readFileSync(join(SRC, "index.css"), "utf8");

function block(selector: string): Record<string, string> {
  const start = css.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`no ${selector} block`);
  const body = css.slice(start, css.indexOf("}", start));
  return Object.fromEntries([...body.matchAll(/--([\w-]+):\s*([^;]+);/g)].map((m) => [m[1], m[2].trim()]));
}

const light = block(":root");
const dark = block(".dark");
const sidebarLight = { ...light, ...block(".sidebar-scope") };
const sidebarDark = { ...dark, ...block(".sidebar-scope"), ...block(".dark .sidebar-scope") };

/** oklch(L C h) to linear sRGB, clamped. */
function rgb(value: string): [number, number, number] {
  const m = value.match(/oklch\(([\d.]+)\s+([\d.]+)\s+([\d.]+)/);
  if (!m) throw new Error(`not an oklch colour: ${value}`);
  const [L, C, h] = m.slice(1).map(Number);
  const a = C * Math.cos((h * Math.PI) / 180);
  const b = C * Math.sin((h * Math.PI) / 180);
  const l = (L + 0.3963377774 * a + 0.2158037573 * b) ** 3;
  const mm = (L - 0.1055613458 * a - 0.0638541728 * b) ** 3;
  const s = (L - 0.0894841775 * a - 1.291485548 * b) ** 3;
  const clamp = (x: number) => Math.min(1, Math.max(0, x));
  return [
    clamp(4.0767416621 * l - 3.3077115913 * mm + 0.2309699292 * s),
    clamp(-1.2684380046 * l + 2.6097574011 * mm - 0.3413193965 * s),
    clamp(-0.0041960863 * l - 0.7034186147 * mm + 1.707614701 * s),
  ];
}

function contrast(tokens: Record<string, string>, fg: string, bg: string): number {
  const resolve = (name: string): string => {
    const v = tokens[name];
    const ref = v?.match(/^var\(--([\w-]+)\)$/);
    return ref ? resolve(ref[1]) : v;
  };
  const lum = (v: string) => {
    const [r, g, b] = rgb(v);
    return 0.2126 * r + 0.7152 * g + 0.0722 * b;
  };
  const [x, y] = [lum(resolve(fg)), lum(resolve(bg))];
  return (Math.max(x, y) + 0.05) / (Math.min(x, y) + 0.05);
}

const TEXT_PAIRS: [string, string][] = [
  ["foreground", "background"],
  ["foreground", "card"],
  ["muted-foreground", "card"],
  ["muted-foreground", "background"],
  ["primary", "card"],
  ["primary-foreground", "primary"],
  ["primary", "info-soft"],
  ["success", "success-soft"],
  ["warning", "warning-soft"],
  ["danger", "danger-soft"],
  ["table-head-foreground", "table-head"],
  ["kpi-1", "card"],
  ["kpi-2", "card"],
  ["kpi-3", "card"],
  ["kpi-4", "card"],
  ["kpi-5", "card"],
];

describe("theme tokens", () => {
  it("defines every light token in dark mode too", () => {
    expect(Object.keys(dark).sort()).toEqual(Object.keys(light).sort());
  });

  it.each([
    ["light", light],
    ["dark", dark],
  ])("keeps text at WCAG AA contrast in %s", (_, tokens) => {
    const low = TEXT_PAIRS.filter(([fg, bg]) => contrast(tokens, fg, bg) < 4.5).map(([fg, bg]) => `${fg} on ${bg}`);
    expect(low).toEqual([]);
  });

  it("keeps card borders visible against the card and cards apart from the page in light", () => {
    expect(contrast(light, "border", "card")).toBeGreaterThanOrEqual(1.35);
    expect(contrast(light, "card", "background")).toBeGreaterThanOrEqual(1.05);
  });

  it.each([
    ["light", sidebarLight],
    ["dark", sidebarDark],
  ])("keeps sidebar text readable in %s", (_, tokens) => {
    expect(contrast(tokens, "foreground", "sidebar")).toBeGreaterThanOrEqual(7);
    expect(contrast(tokens, "muted-foreground", "sidebar")).toBeGreaterThanOrEqual(4.5);
    expect(contrast(tokens, "primary", "sidebar")).toBeGreaterThanOrEqual(4.5);
    expect(contrast(tokens, "accent-foreground", "accent")).toBeGreaterThanOrEqual(7);
  });
});

describe("shared components use the theme", () => {
  const read = (path: string) => readFileSync(join(SRC, path), "utf8");

  it("gives every badge tone a border", () => {
    expect(read("components/ui/badge.tsx")).not.toContain("border-transparent");
  });

  it("draws cards with the card shadow and tables with the table header tokens", () => {
    expect(read("components/ui/card.tsx")).toContain("shadow-card");
    expect(read("components/ui/table.tsx")).toContain("bg-table-head");
  });

  it("lines table edges up with the card header padding", () => {
    expect(read("components/ui/card.tsx")).toContain("px-5");
    expect(read("components/ui/table.tsx").match(/first:pl-5 last:pr-5/g)).toHaveLength(2);
  });

  it("gives KPI tiles an accent per position, a tone override and a corner circle (D138)", () => {
    expect(read("components/page.tsx")).toContain('className="stat-card');
    for (const n of [2, 3, 4, 5]) expect(css).toContain(`.stat-card:nth-child(5n + ${n}) { --stat: var(--kpi-${n}); }`);
    for (const tone of ["good", "warn", "bad"]) expect(css).toContain(`.stat-card[data-tone="${tone}"]`);
    expect(css).toMatch(/\.stat-card::before\s*\{[^}]*border-radius: 9999px/);
  });

  it("puts both sidebars (wide and phone) in the sidebar scope", () => {
    expect(read("components/layout/AppShell.tsx").match(/<aside className="sidebar-scope /g)).toHaveLength(2);
  });
});
