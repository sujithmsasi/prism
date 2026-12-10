// @vitest-environment jsdom
import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render } from "@testing-library/react";
import { QueryClient } from "@tanstack/react-query";
import { VersionChange } from "./ObjectPage";
import { changeKind, changeLines } from "../format";
import { isObjectQuery, retryOnce } from "../queries";

afterEach(cleanup);

describe("VersionChange (D131)", () => {
  it("shows a change saved as a plain note instead of crashing the page", () => {
    const { container } = render(<VersionChange change="source system renamed" />);
    expect(container.textContent).toBe("source system renamed");
  });

  it("shows breaking then compatible lines", () => {
    const { container } = render(
      <VersionChange change={{ kind: "breaking", breaking: ["amount dropped"], compatible: ["note added"] }} />,
    );
    expect(container.textContent).toBe("amount dropped; note added");
  });

  it("tolerates missing or non-list fields", () => {
    expect(() => render(<VersionChange change={{ kind: "compatible", breaking: null }} />)).not.toThrow();
    expect(() => render(<VersionChange change={{ kind: "breaking", breaking: true, compatible: "x" }} />)).not.toThrow();
    const { container } = render(<VersionChange change={{ kind: "none", breaking: [], compatible: [] }} />);
    expect(container.textContent).toBe("");
  });

  it("changeLines and changeKind read every shape", () => {
    expect(changeLines(null)).toEqual([]);
    expect(changeLines("renamed")).toEqual(["renamed"]);
    expect(changeLines({ breaking: "a", compatible: ["b", null] })).toEqual(["a", "b"]);
    expect(changeKind("renamed")).toBe("compatible");
    expect(changeKind(null)).toBe("none");
    expect(changeKind({ kind: "breaking", breaking: ["a"] })).toBe("breaking");
  });
});

describe("queries after a delete (D131)", () => {
  it("does not retry a 4xx answer, retries a server error once", () => {
    expect(retryOnce(0, new Error("404: object x not found"))).toBe(false);
    expect(retryOnce(0, new Error("409: conflict"))).toBe(false);
    expect(retryOnce(0, new Error("500: boom"))).toBe(true);
    expect(retryOnce(0, new TypeError("Failed to fetch"))).toBe(true);
    expect(retryOnce(1, new Error("500: boom"))).toBe(false);
  });

  it("matches only the deleted object's queries", () => {
    expect(isObjectQuery(["object", "fin", "a"], "fin", "a")).toBe(true);
    expect(isObjectQuery(["object", "fin", "a", "runs"], "fin", "a")).toBe(true);
    expect(isObjectQuery(["domain-repo-status", "fin", "a"], "fin", "a")).toBe(true);
    expect(isObjectQuery(["job-start", "fin", "a"], "fin", "a")).toBe(true);
    expect(isObjectQuery(["lumen-pin", "fin", "a"], "fin", "a")).toBe(true);
    expect(isObjectQuery(["object", "fin", "ab"], "fin", "a")).toBe(false);
    expect(isObjectQuery(["domain", "fin", "sidebar"], "fin", "a")).toBe(false);
  });

  it("afterObjectDeleted leaves the page and refetches everything but the deleted object", async () => {
    const { afterObjectDeleted } = await import("../queries");
    const qc = new QueryClient();
    const calls: string[] = [];
    const add = (key: string[]) =>
      qc.prefetchQuery({ queryKey: key, queryFn: async () => { calls.push(key.join("/")); return 1; } });
    await add(["object", "fin", "a"]);
    await add(["object", "fin", "a", "runs"]);
    await add(["domain", "fin", "sidebar"]);
    calls.length = 0;
    // no observers here, so nothing refetches: check what is invalidated and what is dropped
    await afterObjectDeleted(qc, "fin", "a", "#/domains/fin/systems/eft");
    expect(window.location.hash).toBe("#/domains/fin/systems/eft");
    expect(qc.getQueryCache().find({ queryKey: ["object", "fin", "a"] })).toBeUndefined();
    expect(qc.getQueryCache().find({ queryKey: ["object", "fin", "a", "runs"] })).toBeUndefined();
    expect(qc.getQueryState(["domain", "fin", "sidebar"])?.isInvalidated).toBe(true);
    expect(calls).toEqual([]);
  });
});
