// @vitest-environment jsdom
// The Skill list on the "Ask the agent" tab, and what it shows about the chosen skill (D223).
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { useState } from "react";
import type { ModelSkill, ModelSpec } from "../api";
import { ModelDesigner } from "./ModelDesigner";
import { SkillPicker, canTakeExample, skillsFor } from "./SkillPicker";
import { emptySpec } from "./modelEdit";

beforeEach(() => {
  // The list opens in a layer of its own, which asks the browser for things jsdom does not have.
  Element.prototype.scrollIntoView = vi.fn();
  Element.prototype.hasPointerCapture = vi.fn(() => false);
  Element.prototype.releasePointerCapture = vi.fn();
  vi.stubGlobal("ResizeObserver", class { observe() {} unobserve() {} disconnect() {} });
});

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const skill = (name: string, title: string, layers: string[], more: Partial<ModelSkill> = {}): ModelSkill => ({
  name, title, layers, description: `${title} in one line.`, use_when: `Use ${title} when it fits.`, needs: `${title} needs a table.`,
  gives: [`${title} gives one row.`, `${title} gives a check.`], example: `Example of ${title}.`, min_inputs: 1, order: 10,
  instructions: `Told to the agent for ${name}.`, ...more,
});

const SKILLS: ModelSkill[] = [
  skill("conform_and_join", "Conform and join", ["base"]),
  skill("master_golden_record", "Master golden record", ["master"]),
  skill("star_schema", "Star schema for reporting", ["mart"]),
  skill("reconcile", "Reconcile two sources", ["base", "master"], { min_inputs: 2 }),
  skill("stack_sources", "Stack similar sources", ["base", "master"], { min_inputs: 2 }),
  skill("period_summary", "Totals by day or month", ["mart"]),
];

const list = () => screen.getByRole("combobox", { name: "Skill" });
const about = () => screen.getByRole("region", { name: /^About the skill/ });

/** Opens the list and returns its options. */
async function options() {
  await act(async () => {
    fireEvent.keyDown(list(), { key: "Enter" });
  });
  return within(await screen.findByRole("listbox")).getAllByRole("option");
}

async function choose(title: string) {
  const option = (await options()).find((o) => o.textContent?.startsWith(title));
  if (!option) throw new Error(`no skill ${title} in the list`);
  await act(async () => {
    fireEvent.keyDown(option, { key: "Enter" });
  });
}

function Picker({ layer, tables = 1, start = "conform_and_join" }: { layer: string; tables?: number; start?: string }) {
  const [value, setValue] = useState(start);
  const [used, setUsed] = useState("");
  return (
    <>
      <SkillPicker skills={skillsFor(SKILLS, layer)} value={value} onChange={setValue} layer={layer} tables={tables} onUseExample={setUsed} />
      <output aria-label="chosen">{value}</output>
      <output aria-label="used">{used}</output>
    </>
  );
}

describe("the Skill list", () => {
  it("is one list with the skills of the layer, each with its one line (A1, A6)", async () => {
    render(<Picker layer="base" />);
    expect(list().textContent).toContain("Conform and join");
    expect(screen.getByText(/^3 skills for a base table\./)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Reconcile two sources/ })).toBeNull(); // no cards any more
    const shown = (await options()).map((o) => o.textContent);
    expect(shown).toEqual([
      "Conform and joinConform and join in one line.",
      "Reconcile two sourcesReconcile two sources in one line.",
      "Stack similar sourcesStack similar sources in one line.",
    ]);
  });

  it("lists only the skills of a master or a mart table (A6)", async () => {
    const { unmount } = render(<Picker layer="master" start="master_golden_record" />);
    expect((await options()).map((o) => o.textContent?.split(" in one line")[0].slice(0, 12))).toEqual(["Master golde", "Reconcile tw", "Stack simila"]);
    unmount();
    render(<Picker layer="mart" start="star_schema" />);
    expect(screen.getByText(/^two skills for a mart table\./)).toBeTruthy();
    expect((await options()).length).toBe(2);
  });

  it("shows when to use the chosen skill, what it needs, what it gives and an example (A2)", async () => {
    render(<Picker layer="base" tables={2} />);
    expect(within(about()).getByText("Use Conform and join when it fits.")).toBeTruthy();
    await choose("Stack similar sources");
    expect(screen.getByLabelText("chosen").textContent).toBe("stack_sources");
    const box = within(about());
    expect(box.getByText("Stack similar sources in one line.")).toBeTruthy();
    expect(box.getByText("Use it when").nextElementSibling?.textContent).toBe("Use Stack similar sources when it fits.");
    expect(box.getByText("It needs").nextElementSibling?.textContent).toBe("Stack similar sources needs a table.");
    expect(within(box.getByText("What you get").parentElement as HTMLElement).getAllByRole("listitem").map((li) => li.textContent))
      .toEqual(["Stack similar sources gives one row.", "Stack similar sources gives a check."]);
    expect(box.getByText("“Example of Stack similar sources.”")).toBeTruthy();
    expect(box.queryByText(/Conform and join/)).toBeNull();
    expect(box.queryByRole("alert")).toBeNull();
    expect(box.queryByText(/This skill needs/)).toBeNull(); // two tables are chosen
  });

  it("gives the example to the page when asked (A3)", () => {
    render(<Picker layer="base" />);
    fireEvent.click(screen.getByRole("button", { name: "Use this example" }));
    expect(screen.getByLabelText("used").textContent).toBe("Example of Conform and join.");
  });

  it("says when the model has fewer tables than the skill needs (A5)", async () => {
    render(<Picker layer="base" tables={1} />);
    expect(screen.queryByText(/This skill needs/)).toBeNull();
    await choose("Reconcile two sources");
    expect(within(about()).getByText("This skill needs two tables or more")).toBeTruthy();
    expect(within(about()).getByText(/^You chose one table\. Go back to Inputs/)).toBeTruthy();
  });

  it("says nothing about tables before any is chosen", async () => {
    render(<Picker layer="base" tables={0} start="reconcile" />);
    expect(screen.queryByText(/This skill needs/)).toBeNull();
  });

  it("keeps what the agent is told behind one line, as paragraphs that the page wraps", () => {
    const told = "Build one table\nfrom the inputs.\n\nAdd a rule.";
    render(<SkillPicker skills={[skill("conform_and_join", "Conform and join", ["base"], { instructions: told })]} value="conform_and_join" onChange={() => {}} layer="base" tables={1} />);
    const fold = screen.getByText("Show what the agent is told").closest("details") as HTMLDetailsElement;
    expect(fold.open).toBe(false);
    expect(within(fold).getByText("Build one table from the inputs.").tagName).toBe("P");
    expect(within(fold).getByText("Add a rule.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Use this example" })).toBeNull(); // the page did not offer it
  });

  it("shows a column name of the skill text in code letters, without the marks around it", () => {
    const one = skill("stack_sources", "Stack similar sources", ["base"], { gives: ["A `source_system` column that says where each row came from."], example: "Keep the newest row by `updated_at`." });
    render(<SkillPicker skills={[one]} value="stack_sources" onChange={() => {}} layer="base" tables={2} />);
    expect(screen.getByText("source_system").className).toContain("font-mono");
    expect(screen.getByText("updated_at").className).toContain("font-mono");
    expect(about().textContent).toContain("A source_system column that says where each row came from.");
    expect(about().textContent).not.toContain("`");
  });

  it("gives the example without the marks around a name, because the box shows plain text", () => {
    const one = skill("latest_record", "Latest record per key", ["base"], { example: "Keep the newest row by `updated_at`." });
    const used = vi.fn();
    render(<SkillPicker skills={[one]} value="latest_record" onChange={() => {}} layer="base" tables={1} onUseExample={used} />);
    fireEvent.click(screen.getByRole("button", { name: "Use this example" }));
    expect(used).toHaveBeenCalledWith("Keep the newest row by updated_at.");
    expect(canTakeExample("Keep the newest row by updated_at.", [one])).toBe(true);
  });

  it("offers the example only while the box has none of the person's words", () => {
    expect(canTakeExample("", SKILLS)).toBe(true);
    expect(canTakeExample("  ", SKILLS)).toBe(true);
    expect(canTakeExample("Example of Reconcile two sources.", SKILLS)).toBe(true); // an example put there before
    expect(canTakeExample("One row per payout.", SKILLS)).toBe(false);
  });
});

// On the model page --------------------------------------------------------------------------------

type Call = { url: string; method: string; body: { skill?: string; prompt?: string; layer?: string } };

function open(spec: ModelSpec) {
  const calls: Call[] = [];
  vi.spyOn(globalThis, "fetch").mockImplementation(async (input, init) => {
    const url = String(input);
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : {} });
    const reply = (value: unknown, status = 200) => new Response(JSON.stringify(value), { status });
    const detail = { status: "draft", yaml: "", sql: "", runs: [], has_published: false, target_columns: [], build_error: null };
    if (url.endsWith("/models/agent")) return reply({}, 500);
    if (url.endsWith("/models/m1")) return reply({ ...detail, spec, earlier: null });
    if (url.endsWith("/model-inputs")) return reply({ objects: [], models: [] });
    if (url.endsWith("/model-skills")) return reply(SKILLS);
    if (url.endsWith("/engines")) return reply([]);
    if (url.endsWith("/llm/status")) return reply({ state: "not_set_up" });
    return reply({}, 404);
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><ModelDesigner domain="d" model="m1" /></QueryClientProvider>);
  return calls;
}

function model(over: Partial<ModelSpec> = {}): ModelSpec {
  return {
    ...emptySpec("d"), model: "m1", key: ["id"], build: { mode: "sql", sql: "SELECT a.id FROM a", mapping: null },
    inputs: [{ ref: "table_a", alias: "a", kind: "object" }], ...over,
  };
}

async function askTheAgent() {
  fireEvent.click(await screen.findByRole("button", { name: /Agent drafts, you review/ }));
  fireEvent.mouseDown(screen.getByRole("tab", { name: /Ask the agent/ }));
  await screen.findByRole("combobox", { name: "Skill" });
}

const promptBox = () => screen.getByLabelText("Prompt for the agent") as HTMLTextAreaElement;

describe("the Skill list on the model page", () => {
  it("says what is wrong when the skills cannot be read", async () => {
    open(model());
    vi.mocked(globalThis.fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.endsWith("/model-skills")) return new Response(JSON.stringify({ detail: "Skill file reconcile.md: `needs` is missing." }), { status: 422 });
      if (url.endsWith("/models/m1")) return new Response(JSON.stringify({ status: "draft", yaml: "", sql: "", runs: [], has_published: false, target_columns: [], build_error: null, spec: model(), earlier: null }), { status: 200 });
      return new Response(JSON.stringify(url.endsWith("/model-inputs") ? { objects: [], models: [] } : []), { status: 200 });
    });
    fireEvent.click(await screen.findByRole("button", { name: /Agent drafts, you review/ }));
    fireEvent.mouseDown(screen.getByRole("tab", { name: /Ask the agent/ }));
    expect(await screen.findByText(/Skill file reconcile\.md: `needs` is missing\./)).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Skill" })).toBeNull();
  });


  it("opens with the skill the model was drafted with (A9)", async () => {
    open(model({ agent: { skill: "reconcile", prompt: "", requirements: [], rationale: [] } }));
    await askTheAgent();
    expect(list().textContent).toContain("Reconcile two sources");
    expect(within(about()).getByText("This skill needs two tables or more")).toBeTruthy(); // the model has one table
  });

  it("starts with the first skill of the layer when the model names none, or one of another layer", async () => {
    open(model({ layer: "mart", agent: { skill: "conform_and_join", prompt: "", requirements: [], rationale: [] } }));
    await askTheAgent();
    expect(list().textContent).toContain("Star schema for reporting");
    expect(promptBox().placeholder).toBe("Example of Star schema for reporting.");
  });

  it("puts the example in the box, and asks for the draft with the chosen skill and that text (A3)", async () => {
    const calls = open(model());
    await askTheAgent();
    await choose("Stack similar sources");
    expect(promptBox().value).toBe("");
    expect(promptBox().placeholder).toBe("Example of Stack similar sources.");
    fireEvent.click(screen.getByRole("button", { name: "Use this example" }));
    expect(promptBox().value).toBe("Example of Stack similar sources.");
    fireEvent.click(screen.getByRole("button", { name: /Generate requirements and SQL/ }));
    await vi.waitFor(() => expect(calls.some((c) => c.url.endsWith("/models/agent"))).toBe(true));
    const sent = calls.find((c) => c.url.endsWith("/models/agent"))?.body;
    expect(sent).toMatchObject({ skill: "stack_sources", prompt: "Example of Stack similar sources.", layer: "base" });
  });

  it("changes the box only on a click, and never once the person has typed (A3, A4)", async () => {
    open(model());
    await askTheAgent();
    fireEvent.click(screen.getByRole("button", { name: "Use this example" }));
    expect(promptBox().value).toBe("Example of Conform and join.");
    await choose("Reconcile two sources");
    expect(promptBox().value).toBe("Example of Conform and join."); // nothing changes without a click
    fireEvent.click(screen.getByRole("button", { name: "Use this example" }));
    expect(promptBox().value).toBe("Example of Reconcile two sources.");
    fireEvent.change(promptBox(), { target: { value: "One row per payout, with the bank name." } });
    expect(screen.queryByRole("button", { name: "Use this example" })).toBeNull();
    await choose("Stack similar sources");
    expect(promptBox().value).toBe("One row per payout, with the bank name.");
    expect(screen.queryByRole("button", { name: "Use this example" })).toBeNull();
    expect(within(about()).getByText("“Example of Stack similar sources.”")).toBeTruthy(); // still shown, to read
  });
});
