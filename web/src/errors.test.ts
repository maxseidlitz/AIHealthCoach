import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { coachErrorMessage, errorMessage } from "./errors";

describe("errorMessage", () => {
  it("handles 409 (coach busy) and 502 (briefing unavailable) in German", () => {
    expect(errorMessage(new ApiError(409, "coach busy"))).toMatch(/Coach antwortet/);
    expect(coachErrorMessage(new ApiError(502, "briefing unavailable"))).toMatch(/Briefing/);
  });
});
