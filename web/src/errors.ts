import { ApiError } from "./api";

/** German, user-facing message for a failed request (never includes response bodies/values). */
export function errorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    switch (e.status) {
      case 401:
        return "Nicht angemeldet.";
      case 409:
        return "Der Coach antwortet noch. Bitte einen Moment warten.";
      case 429:
        return "Zu viele Anfragen oder Tageslimit für KI-Aufrufe erreicht. Versuch es später erneut.";
      case 502:
        return "Das Briefing ist gerade nicht verfügbar. Versuch es später erneut.";
      case 503:
        return "Auf dem Server ist dieser Dienst nicht eingerichtet.";
      default:
        return `Der Server meldet einen Fehler (${e.status}).`;
    }
  }
  return "Keine Verbindung zum Server.";
}

/** Coach-specific wording for 503 (no Anthropic key configured). */
export function coachErrorMessage(e: unknown): string {
  if (e instanceof ApiError && e.status === 503) {
    return "Der Coach ist auf dem Server noch nicht konfiguriert (ANTHROPIC_API_KEY fehlt).";
  }
  return errorMessage(e);
}

/** Message for an `error` event inside the chat SSE stream. */
export function chatStreamError(code: string): string {
  if (code === "llm_unavailable") return "Der Coach ist gerade nicht erreichbar. Versuch es gleich nochmal.";
  return "Da ist etwas schiefgelaufen. Versuch es gleich nochmal.";
}
