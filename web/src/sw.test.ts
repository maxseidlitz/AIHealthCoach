import { readFileSync } from "node:fs";
import { describe, expect, it, vi } from "vitest";

// Loads public/sw.js against a fake ServiceWorker scope (no browser needed).
const ORIGIN = "https://baseline.example.invalid";
const SOURCE = readFileSync(new URL("../public/sw.js", import.meta.url), "utf8");

type Handler = (event: Record<string, unknown>) => void;

interface FakeClient {
  focus: ReturnType<typeof vi.fn>;
  navigate?: ReturnType<typeof vi.fn>;
  postMessage: ReturnType<typeof vi.fn>;
}

function load(clients: FakeClient[] = []) {
  const handlers: Record<string, Handler> = {};
  const showNotification = vi.fn(() => Promise.resolve());
  const openWindow = vi.fn(() => Promise.resolve(null));
  const self = {
    location: { origin: ORIGIN },
    addEventListener: (type: string, fn: Handler) => {
      handlers[type] = fn;
    },
    registration: { showNotification },
    clients: { matchAll: () => Promise.resolve(clients), openWindow, claim: () => Promise.resolve() },
  };
  new Function("self", "caches", "URL", SOURCE)(self, {}, URL);
  return { handlers, showNotification, openWindow };
}

function push(json: unknown) {
  const { handlers, showNotification } = load();
  const waits: Promise<unknown>[] = [];
  handlers["push"]?.({ data: { json: () => json, text: () => "" }, waitUntil: (p: Promise<unknown>) => waits.push(p) });
  const options = (showNotification.mock.calls[0] as unknown[])[1] as { data: { url: string } };
  return options.data.url;
}

describe("sw.js push target", () => {
  it("keeps same-origin paths with search and hash", () => {
    expect(push({ url: "/#/coach?x=1" })).toBe("/#/coach?x=1");
    expect(push({ url: "/plans?day=2026-12-03#top" })).toBe("/plans?day=2026-12-03#top");
  });
  it("reduces absolute same-origin URLs to path+search+hash", () => {
    expect(push({ url: `${ORIGIN}/a?b=1#c` })).toBe("/a?b=1#c");
  });
  it.each([
    "https://evil.example.invalid/x",
    "//evil.example.invalid/x",
    "/\\evil.example.invalid/x",
    "javascript:alert(1)",
    "http://baseline.example.invalid/x",
    42,
    null,
  ])("falls back to / for %s", (url) => {
    expect(push({ url })).toBe("/");
  });
  it("falls back to / without a url", () => {
    expect(push({ title: "t" })).toBe("/");
  });
});

describe("sw.js notificationclick", () => {
  function click(clients: FakeClient[], url: unknown) {
    const { handlers, openWindow } = load(clients);
    const waits: Promise<unknown>[] = [];
    handlers["notificationclick"]?.({
      notification: { close: vi.fn(), data: { url } },
      waitUntil: (p: Promise<unknown>) => waits.push(p),
    });
    return { done: Promise.all(waits), openWindow };
  }

  it("focuses an open window and navigates it to the target", async () => {
    const c: FakeClient = { focus: vi.fn(() => Promise.resolve(c)), navigate: vi.fn(() => Promise.resolve(null)), postMessage: vi.fn() };
    const { done, openWindow } = click([c], "/#/plans");
    await done;
    expect(c.focus).toHaveBeenCalled();
    expect(c.navigate).toHaveBeenCalledWith("/#/plans");
    expect(openWindow).not.toHaveBeenCalled();
  });
  it("navigates an open window to a hash target like /#coach", async () => {
    const c: FakeClient = { focus: vi.fn(() => Promise.resolve(c)), navigate: vi.fn(() => Promise.resolve(null)), postMessage: vi.fn() };
    await click([c], "/#coach").done;
    expect(c.navigate).toHaveBeenCalledWith("/#coach");
  });
  it("opens a new window with the hash target", async () => {
    const { done, openWindow } = click([], `${ORIGIN}/#heute`);
    await done;
    expect(openWindow).toHaveBeenCalledWith("/#heute");
  });
  it("posts a message when navigate is unavailable or fails", async () => {
    const noNav: FakeClient = { focus: vi.fn(() => Promise.resolve(noNav)), postMessage: vi.fn() };
    await click([noNav], "/x").done;
    expect(noNav.postMessage).toHaveBeenCalledWith({ type: "navigate", url: "/x" });
    const failing: FakeClient = {
      focus: vi.fn(() => Promise.resolve(failing)),
      navigate: vi.fn(() => Promise.reject(new Error("blocked"))),
      postMessage: vi.fn(),
    };
    await click([failing], "/y").done;
    expect(failing.postMessage).toHaveBeenCalledWith({ type: "navigate", url: "/y" });
  });
  it("opens a window when none exists and sanitizes the target", async () => {
    const { done, openWindow } = click([], "https://evil.example.invalid/");
    await done;
    expect(openWindow).toHaveBeenCalledWith("/");
  });
});
