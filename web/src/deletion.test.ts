import { describe, expect, it } from "vitest";
import { ApiError } from "./api";
import { DELETE_PHRASE, EXPORT_URL, deleteError, isDeleteConfirmed } from "./deletion";

describe("isDeleteConfirmed", () => {
  it("accepts only the exact phrase", () => {
    expect(DELETE_PHRASE).toBe("DELETE ALL DATA");
    expect(isDeleteConfirmed("DELETE ALL DATA")).toBe(true);
  });
  it.each(["", "delete all data", "DELETE ALL DATA ", " DELETE ALL DATA", "DELETE ALL", "Delete All Data"])(
    "rejects %j",
    (v) => {
      expect(isDeleteConfirmed(v)).toBe(false);
    },
  );
});

describe("deleteError", () => {
  it("explains 422, 401 and generic failures", () => {
    expect(deleteError(new ApiError(422, "x"))).toContain("Bestätigung");
    expect(deleteError(new ApiError(401, "x"))).toContain("anmelden");
    expect(deleteError(new ApiError(500, "x"))).toContain("fehlgeschlagen");
    expect(deleteError(new Error("boom"))).toContain("fehlgeschlagen");
  });
});

describe("export url", () => {
  it("points at the API export", () => {
    expect(EXPORT_URL).toBe("/api/export");
  });
});
