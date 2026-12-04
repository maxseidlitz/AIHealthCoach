import { afterEach, describe, expect, it, vi } from "vitest";
import { ApiError, api, setUnauthorizedHandler } from "./api";

function mockFetch(res: Response): ReturnType<typeof vi.fn> {
  const f = vi.fn().mockResolvedValue(res);
  vi.stubGlobal("fetch", f);
  return f;
}
const json = (body: unknown, status = 200): Response =>
  new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });

afterEach(() => {
  vi.unstubAllGlobals();
  setUnauthorizedHandler(null);
});

describe("api client", () => {
  it("sends GET without CSRF header, same-origin credentials", async () => {
    const f = mockFetch(json({ authenticated: true }));
    await api.session();
    const [path, init] = f.mock.calls[0] as [string, RequestInit];
    expect(path).toBe("/api/session");
    expect(init.method).toBe("GET");
    expect(init.credentials).toBe("same-origin");
    expect(init.headers).not.toHaveProperty("X-Requested-With");
  });

  it.each([
    ["POST", () => api.checkin({ stress: 2, energy: 4 })],
    ["PATCH", () => api.setPlanDone(3, true)],
    ["PUT", () => api.putSettings({ goal: "x" })],
    ["DELETE", () => api.deletePlan(3)],
  ])("adds X-Requested-With on %s", async (method, call) => {
    const f = mockFetch(method === "DELETE" ? new Response(null, { status: 204 }) : json({}));
    await call();
    const init = f.mock.calls[0]![1] as RequestInit;
    expect(init.method).toBe(method);
    expect(init.headers).toMatchObject({ "X-Requested-With": "baseline" });
    expect(init.credentials).toBe("same-origin");
  });

  it("serialises JSON bodies with content type", async () => {
    const f = mockFetch(new Response(null, { status: 204 }));
    await api.login("secret");
    const init = f.mock.calls[0]![1] as RequestInit;
    expect(init.body).toBe('{"password":"secret"}');
    expect(init.headers).toMatchObject({ "Content-Type": "application/json" });
  });

  it("sends the confirmation phrase with DELETE /api/data and the CSRF header", async () => {
    const f = mockFetch(json({ deleted: {}, kept: [] }));
    await api.deleteAllData();
    const [path, init] = f.mock.calls[0] as [string, RequestInit];
    expect(path).toBe("/api/data");
    expect(init.method).toBe("DELETE");
    expect(init.body).toBe('{"confirm":"DELETE ALL DATA"}');
    expect(init.headers).toMatchObject({ "X-Requested-With": "baseline" });
  });

  it("returns undefined for 204", async () => {
    mockFetch(new Response(null, { status: 204 }));
    await expect(api.logout()).resolves.toBeUndefined();
  });

  it("builds query strings and encodes memory keys", async () => {
    const f = mockFetch(json({}));
    await api.trend("hrv", 30);
    expect(f.mock.calls[0]![0]).toBe("/api/trend?metric=hrv&days=30");
    f.mockResolvedValue(new Response(null, { status: 204 }));
    await api.deleteMemory("a_b");
    expect(f.mock.calls[1]![0]).toBe("/api/memory/a_b");
  });

  it("throws ApiError with the server detail", async () => {
    mockFetch(json({ detail: "nope" }, 503));
    await expect(api.overview()).rejects.toMatchObject({ status: 503, message: "nope" });
    mockFetch(json({ detail: [{ msg: "x" }] }, 422));
    await expect(api.overview()).rejects.toBeInstanceOf(ApiError);
  });

  it("falls back to HTTP status if the body is not JSON", async () => {
    mockFetch(new Response("<html>", { status: 502 }));
    await expect(api.overview()).rejects.toMatchObject({ status: 502, message: "HTTP 502" });
  });

  it("fires the unauthorized handler on 401, but not for the login request", async () => {
    const h = vi.fn();
    setUnauthorizedHandler(h);
    mockFetch(json({ detail: "unauthorized" }, 401));
    await expect(api.overview()).rejects.toMatchObject({ status: 401 });
    expect(h).toHaveBeenCalledTimes(1);
    await expect(api.login("bad")).rejects.toMatchObject({ status: 401 });
    expect(h).toHaveBeenCalledTimes(1);
  });
});
