import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { pushTestError, pushTestMessage, validateQuietHours } from "./quiet";

describe("validateQuietHours", () => {
  it("accepts overnight and daytime ranges", () => {
    expect(validateQuietHours({ start: "22:00", end: "07:00" })).toBe("");
    expect(validateQuietHours({ start: "01:00", end: "02:30" })).toBe("");
  });
  it("rejects equal, empty and malformed values", () => {
    expect(validateQuietHours({ start: "08:00", end: "08:00" })).not.toBe("");
    expect(validateQuietHours({ start: "", end: "08:00" })).not.toBe("");
    expect(validateQuietHours({ start: "24:00", end: "08:00" })).not.toBe("");
  });
});

describe("pushTestMessage", () => {
  it("reports quiet hours before anything else", () => {
    expect(pushTestMessage({ sent_webpush: 0, sent_ntfy: 0, suppressed_quiet: true }).text).toContain("Ruhezeit");
  });
  it("reports sent", () => {
    expect(pushTestMessage({ sent_webpush: 1, sent_ntfy: 0, suppressed_quiet: false }).kind).toBe("ok");
    expect(pushTestMessage({ sent_webpush: 0, sent_ntfy: 1, suppressed_quiet: false }).kind).toBe("ok");
  });
  it("warns when nothing was delivered", () => {
    expect(pushTestMessage({ sent_webpush: 0, sent_ntfy: 0, suppressed_quiet: false }).kind).toBe("warn");
  });
  it("maps 429 to a wait hint", () => {
    expect(pushTestError(new ApiError(429, "x"))).toContain("warten");
    expect(pushTestError(new Error("net"))).toContain("fehlgeschlagen");
  });
});
