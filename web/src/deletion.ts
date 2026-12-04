import { ApiError } from "./api";

/** The exact phrase the server expects in `DELETE /api/data` (case-sensitive). */
export const DELETE_PHRASE = "DELETE ALL DATA";

/** True only for the exact phrase: no trimming, no case folding (mirrors the server). */
export function isDeleteConfirmed(input: string): boolean {
  return input === DELETE_PHRASE;
}

/** User-facing message for a failed "delete all data" request (no payload values involved). */
export function deleteError(e: unknown): string {
  if (e instanceof ApiError && e.status === 422) return "Bestätigung ungültig. Es wurde nichts gelöscht.";
  if (e instanceof ApiError && e.status === 401) return "Sitzung abgelaufen. Bitte neu anmelden.";
  return "Löschen fehlgeschlagen. Es wurde nichts gelöscht, bitte erneut versuchen.";
}

/** URL of the ZIP export (GET, cookie auth, so a plain download link works). */
export const EXPORT_URL = "/api/export";
