import { describe, expect, it } from "vitest";
import { fmtAxisDate, fmtDateTime, fmtDay, fmtHours, fmtNum, fmtSigned, fmtTime } from "./format";

describe("de-DE formatting", () => {
  it("formats numbers with decimal comma and thousands dot", () => {
    expect(fmtNum(6.5)).toBe("6,5");
    expect(fmtNum(12345, 0)).toBe("12.345");
    expect(fmtNum(52.04, 1)).toBe("52");
    expect(fmtNum(null)).toBe("–");
    expect(fmtNum(Number.NaN)).toBe("–");
  });
  it("formats signed values", () => {
    expect(fmtSigned(3)).toBe("+3");
    expect(fmtSigned(-2)).toBe("-2");
    expect(fmtSigned(0)).toBe("0");
    expect(fmtSigned(1.5, 1)).toBe("+1,5");
    expect(fmtSigned(undefined)).toBe("–");
  });
  it("formats hours as h:mm without 60-minute overflow", () => {
    expect(fmtHours(7.5)).toBe("7:30");
    expect(fmtHours(6.999)).toBe("7:00");
    expect(fmtHours(0)).toBe("0:00");
    expect(fmtHours(null)).toBe("–");
  });
  it("formats days independent of the local timezone", () => {
    expect(fmtDay("2026-12-03")).toBe("Do 3.12.");
    expect(fmtDay("2026-01-01")).toBe("Do 1.1.");
    expect(fmtDay("2026-03-29")).toBe("So 29.3.");
    expect(fmtDay("kaputt")).toBe("kaputt");
    expect(fmtAxisDate("2026-12-03")).toBe("03.12.");
  });
  it("formats timestamps in Europe/Berlin", () => {
    expect(fmtTime("2026-12-03T07:05:00Z")).toBe("08:05");
    expect(fmtTime("2026-07-03T07:05:00Z")).toBe("09:05");
    expect(fmtTime("nonsense")).toBe("");
    expect(fmtTime(null)).toBe("");
    expect(fmtDateTime("2026-12-03T13:05:00Z")).toBe("3.12. 14:05");
  });
});
