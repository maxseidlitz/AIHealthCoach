import { ApiError } from "./api";
import type { PushTestResult, QuietHours } from "./types";

export const DEFAULT_QUIET_HOURS: QuietHours = { start: "22:00", end: "07:00" };

const HHMM = /^([01]\d|2[0-3]):[0-5]\d$/;

/** Returns a German error message, or "" if the range is valid (HH:MM both, start != end). */
export function validateQuietHours(q: QuietHours): string {
  if (!HHMM.test(q.start) || !HHMM.test(q.end)) return "Bitte Start und Ende als Uhrzeit angeben.";
  if (q.start === q.end) return "Start und Ende dürfen nicht gleich sein.";
  return "";
}

/** User-facing result of POST /api/push/test (no health values involved). */
export function pushTestMessage(r: PushTestResult): { kind: "ok" | "warn"; text: string } {
  if (r.suppressed_quiet) return { kind: "warn", text: "Ruhezeit aktiv, nichts gesendet." };
  const n = r.sent_webpush + r.sent_ntfy;
  if (n > 0) return { kind: "ok", text: "Test-Push gesendet." };
  return { kind: "warn", text: "Nichts gesendet: kein Empfänger erreichbar." };
}

export function pushTestError(e: unknown): string {
  if (e instanceof ApiError && e.status === 429) return "Bitte kurz warten (ca. 10 Sekunden) und erneut versuchen.";
  if (e instanceof ApiError && e.status === 503) return "Push ist auf dem Server nicht eingerichtet.";
  return "Test-Push fehlgeschlagen.";
}
