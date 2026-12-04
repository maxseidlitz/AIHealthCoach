import { afterEach, describe, expect, it, vi } from "vitest";
import { parseView, subscribeHash } from "./hooks";

afterEach(() => vi.unstubAllGlobals());

describe("hash router", () => {
  it("parses known views only", () => {
    expect(parseView("#coach")).toBe("coach");
    expect(parseView("#heute")).toBe("heute");
    expect(parseView("#nope")).toBeNull();
  });
  it("reacts to hashchange while the app is open and unsubscribes", () => {
    const listeners: (() => void)[] = [];
    const loc = { hash: "#heute" };
    vi.stubGlobal("location", loc);
    vi.stubGlobal("window", {
      addEventListener: (_: string, fn: () => void) => listeners.push(fn),
      removeEventListener: (_: string, fn: () => void) => listeners.splice(listeners.indexOf(fn), 1),
    });
    const seen: string[] = [];
    const off = subscribeHash((v) => seen.push(v));
    loc.hash = "#coach";
    listeners[0]?.();
    loc.hash = "#unknown";
    listeners[0]?.();
    expect(seen).toEqual(["coach"]);
    off();
    expect(listeners).toHaveLength(0);
  });
});
