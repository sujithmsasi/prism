// @vitest-environment jsdom
// The Salesforce object picker on New object (D127).
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { useState } from "react";
import type { SalesforceObject } from "../api";
import { browseSfObjects, rankSfObjects, SF_PICKER_LIMIT, SfObjectCombobox } from "./SfObjectCombobox";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

const sf = (name: string, over: Partial<SalesforceObject> = {}): SalesforceObject => ({
  name, label: name.replace(/__c$/, "").replace(/([a-z])([A-Z])/g, "$1 $2"), custom: name.endsWith("__c"),
  category: name.endsWith("__c") ? "custom" : "standard", replicateable: true, cdc: false, rows: null,
  object: null, draft_id: null, draft_object: null, ...over,
});

const OBJECTS = [
  sf("AccountHistory", { category: "history" }),
  sf("Account", { cdc: true, object: "account" }),
  sf("AccountContactRelation"),
  sf("ActivationTarget"),
  sf("Contact", { draft_object: "contact", draft_id: "d1" }),
  sf("Invoice__c", { label: "Customer invoice" }),
  sf("PartnerAccount"),
];

function Harness({ onChange = () => {} }: { onChange?: (v: string) => void }) {
  const [value, setValue] = useState("");
  return (
    <SfObjectCombobox
      objects={OBJECTS}
      value={value}
      onChange={(v) => {
        setValue(v);
        onChange(v);
      }}
      placeholder="Search by API name or label"
    />
  );
}

const options = () => screen.queryAllByRole("option").map((o) => o.textContent ?? "");

describe("ranking", () => {
  it("puts exact and prefix matches first, main objects before history, then label matches", () => {
    expect(rankSfObjects(OBJECTS, "account").items.map((o) => o.name)).toEqual([
      "Account", "AccountContactRelation", "AccountHistory", "PartnerAccount",
    ]);
    expect(rankSfObjects(OBJECTS, "customer").items.map((o) => o.name)).toEqual(["Invoice__c"]); // label only
    expect(rankSfObjects(OBJECTS, "zzz").total).toBe(0);
  });

  it("caps the list for large orgs and reports the total", () => {
    const many = Array.from({ length: 1460 }, (_, i) => sf(`Obj${i}__c`));
    const r = rankSfObjects(many, "obj");
    expect(r.items).toHaveLength(SF_PICKER_LIMIT);
    expect(r.total).toBe(1460);
  });
});

describe("object combobox", () => {
  it("opens under the input with one compact row per object, badges and highlighted matches", () => {
    render(<Harness />);
    const box = screen.getByRole("combobox", { name: "Salesforce object" });
    fireEvent.change(box, { target: { value: "acc" } });
    expect(box.getAttribute("aria-expanded")).toBe("true");
    const list = screen.getByRole("listbox", { name: "Salesforce objects" });
    expect(list.parentElement?.className).toContain("inset-x-0"); // as wide as the input
    const rows = within(list).getAllByRole("option");
    expect(rows[0].textContent).toContain("Account");
    expect(rows[0].textContent).toContain("CDC");
    expect(rows[0].textContent).toContain("In PRISM");
    expect(rows.find((r) => r.textContent?.includes("AccountHistory"))?.textContent).toContain("history");
    expect(rows[0].querySelector("mark")?.textContent).toBe("Acc");
    expect(screen.getByText("4 matches")).toBeTruthy();
  });

  it("moves with the arrow keys, picks with Enter and closes with Escape", () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    const box = screen.getByRole("combobox", { name: "Salesforce object" });
    fireEvent.change(box, { target: { value: "acc" } });
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(box.getAttribute("aria-activedescendant")).toBe(screen.getAllByRole("option")[1].id);
    fireEvent.keyDown(box, { key: "ArrowUp" });
    fireEvent.keyDown(box, { key: "ArrowUp" }); // wraps to the last match
    expect(screen.getAllByRole("option")[3].getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onChange).toHaveBeenLastCalledWith("PartnerAccount");
    expect(box.getAttribute("aria-expanded")).toBe("false");
    fireEvent.keyDown(box, { key: "ArrowDown" }); // reopens with every object, not only the one chosen
    expect(options()).toHaveLength(OBJECTS.length);
    fireEvent.keyDown(box, { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("picks the first match with Enter after the search narrows, even when a later row was active", () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    const box = screen.getByRole("combobox", { name: "Salesforce object" });
    fireEvent.change(box, { target: { value: "acc" } });
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "ArrowDown" }); // third of four
    fireEvent.change(box, { target: { value: "partner" } });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onChange).toHaveBeenLastCalledWith("PartnerAccount");
  });

  it("reopens on the object chosen, so Enter keeps it, and keeps it listed past the cap", () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    const box = screen.getByRole("combobox", { name: "Salesforce object" });
    fireEvent.change(box, { target: { value: "acc" } });
    fireEvent.keyDown(box, { key: "End" });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onChange).toHaveBeenLastCalledWith("PartnerAccount");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    const active = document.getElementById(box.getAttribute("aria-activedescendant") ?? "");
    expect(active?.textContent).toContain("PartnerAccount");
    fireEvent.keyDown(box, { key: "Home" });
    expect(screen.getAllByRole("option")[0].getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(box, { key: "Escape" });
    fireEvent.keyDown(box, { key: "ArrowDown" });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(onChange).toHaveBeenLastCalledWith("PartnerAccount");
    const many = [...Array.from({ length: 150 }, (_, i) => sf(`A${String(i).padStart(3, "0")}`)), sf("Zeta__c")];
    expect(browseSfObjects(many, many[150]).items[0].name).toBe("Zeta__c");
    expect(browseSfObjects(many, many[150]).items).toHaveLength(SF_PICKER_LIMIT);
  });

  it("shows drafts, closes on Tab and when focus leaves, and links the hint", () => {
    render(
      <>
        <SfObjectCombobox objects={OBJECTS} value="con" onChange={() => {}} describedBy="hint" />
        <span id="hint">hint text</span>
        <button>elsewhere</button>
      </>,
    );
    const box = screen.getByRole("combobox", { name: "Salesforce object" });
    expect(box.getAttribute("aria-describedby")).toBe("hint");
    fireEvent.click(box);
    expect(screen.getAllByRole("option").find((o) => o.textContent?.startsWith("Contact"))?.textContent).toContain("Draft");
    fireEvent.keyDown(box, { key: "Tab" });
    expect(screen.queryByRole("listbox")).toBeNull();
    fireEvent.click(box);
    fireEvent.blur(box, { relatedTarget: screen.getByText("elsewhere") });
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("picks with the mouse, clears, and says when nothing matches", () => {
    const onChange = vi.fn();
    render(<Harness onChange={onChange} />);
    const box = screen.getByRole("combobox", { name: "Salesforce object" });
    fireEvent.change(box, { target: { value: "invoice" } });
    expect(options()).toEqual([expect.stringContaining("Invoice__c")]);
    fireEvent.click(screen.getAllByRole("option")[0]);
    expect(onChange).toHaveBeenLastCalledWith("Invoice__c");
    expect((box as HTMLInputElement).value).toBe("Invoice__c");
    fireEvent.click(screen.getByLabelText("Clear Salesforce object"));
    expect((box as HTMLInputElement).value).toBe("");
    fireEvent.change(box, { target: { value: "nothing" } });
    expect(screen.getByText(/No object matches/)).toBeTruthy();
    fireEvent.mouseDown(document.body);
    expect(screen.queryByRole("listbox")).toBeNull();
  });

  it("stays shut and disabled until the objects are fetched", () => {
    render(<SfObjectCombobox objects={[]} value="" onChange={() => {}} disabled placeholder="Fetch objects first" />);
    const box = screen.getByRole("combobox", { name: "Salesforce object" }) as HTMLInputElement;
    expect(box.disabled).toBe(true);
    fireEvent.click(box);
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(box.getAttribute("aria-expanded")).toBe("false");
  });
});
