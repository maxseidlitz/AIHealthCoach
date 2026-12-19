// German display names for internal identifiers and small date/time phrases (M9, docs/loop/m9-plan.md).
// Pure functions only. The user never sees raw identifiers such as `breathing_1min`:
// unknown values get a neutral fallback without underscores.
// Times are interpreted in Europe/Berlin, like web/src/format.ts.

const TZ = "Europe/Berlin";

/** Health-check kinds (server/app/tools/health_check.py, `RequestHealthCheckArgs.kind`). */
export const HEALTH_CHECK_LABELS: Readonly<Record<string, string>> = {
  breathing_1min: "1 Min Atmung",
  outdoor_run_vo2: "Lauf draußen (VO2max)",
  checkin: "Check-in",
};

/** Insight kinds = rule names (server/app/analytics/rules.py, `RULES`). */
export const INSIGHT_LABELS: Readonly<Record<string, string>> = {
  hrv_streak: "HRV mehrere Tage niedrig",
  sleep_debt: "Schlafdefizit",
  heavy_week: "Volle Woche",
  missing_checkin: "Check-in fehlt",
  missing_measurement: "Messung fehlt",
};

/** Coach tools (server/app/tools/*.py, registered names), as shown in the chat tool status. */
export const TOOL_LABELS: Readonly<Record<string, string>> = {
  get_overview: "Überblick",
  get_days: "Tageswerte",
  get_trend: "Verlauf",
  get_calendar: "Kalender",
  get_patterns: "Muster",
  get_checkins: "Check-ins",
  get_plan: "Pläne",
  save_plan: "Plan speichern",
  request_health_check: "Health-Check anfragen",
  remember: "Gedächtnis",
};

/**
 * `agent_log.job` values: agent jobs (server/app/agent/jobs.py, `JOB_*`), notifications
 * (server/app/notify/dispatch.py, `JOB`), "api" (server/app/api/routes_export.py) and
 * "mcp" (read in server/app/api/routes_data.py).
 */
export const JOB_LABELS: Readonly<Record<string, string>> = {
  morning_briefing: "Morgen-Briefing",
  rules_hourly: "Regelprüfung",
  insight_followup: "Hinweise zustellen",
  weekly_review: "Wochenrückblick",
  expire_checks: "Health-Checks aufräumen",
  backup: "Backup",
  caldav_sync: "Kalender-Abgleich",
  purge_raw: "Rohdaten bereinigen",
  notify: "Benachrichtigung",
  api: "App",
  mcp: "MCP-Zugriff",
};

/** `agent_log.action` values (server/app/agent/jobs.py, notify/dispatch.py, api/routes_export.py). */
export const ACTION_LABELS: Readonly<Record<string, string>> = {
  done: "erledigt",
  noop: "nichts zu tun",
  waiting: "wartet",
  already_done: "schon erledigt",
  skipped: "übersprungen",
  error: "fehlgeschlagen",
  sent: "gesendet",
  suppressed_quiet: "wegen Ruhezeit zurückgehalten",
  delete_all_data: "alle Daten gelöscht",
};

/** `reason` in the `agent_log.detail` of skipped/waiting jobs (server/app/agent/jobs.py). */
export const REASON_LABELS: Readonly<Record<string, string>> = {
  too_early: "noch zu früh",
  no_sleep_data: "noch keine Schlafdaten",
  error_cooldown: "Pause nach einem Fehler",
  no_key: "kein KI-Zugang eingerichtet",
  chat_reserve: "Anfragen für den Chat reserviert",
  busy: "Coach war beschäftigt",
  limit: "Tageslimit erreicht",
  quiet_hours: "Ruhezeit",
  not_sqlite_file: "keine SQLite-Datenbank",
};

/**
 * Neutral fallback for unknown identifiers: underscores/hyphens become spaces, first letter
 * upper case ("new_rule" -> "New rule"); empty input -> "Unbekannt".
 */
export function fallbackLabel(value: string | null | undefined): string {
  const s = (value ?? "").replace(/[_-]+/g, " ").replace(/\s+/g, " ").trim();
  if (!s) return "Unbekannt";
  return s.charAt(0).toUpperCase() + s.slice(1);
}

function lookup(table: Readonly<Record<string, string>>, value: string | null | undefined): string {
  if (value && Object.prototype.hasOwnProperty.call(table, value)) return table[value] as string;
  return fallbackLabel(value);
}

export const healthCheckLabel = (kind: string | null | undefined): string => lookup(HEALTH_CHECK_LABELS, kind);
export const insightLabel = (kind: string | null | undefined): string => lookup(INSIGHT_LABELS, kind);
export const toolLabel = (name: string | null | undefined): string => lookup(TOOL_LABELS, name);
export const jobLabel = (job: string | null | undefined): string => lookup(JOB_LABELS, job);
export const actionLabel = (action: string | null | undefined): string => lookup(ACTION_LABELS, action);
export const reasonLabel = (reason: string | null | undefined): string => lookup(REASON_LABELS, reason);

/**
 * German text for an `agent_log.detail`: only a JSON `reason` is shown (as a German label),
 * other keys stay internal; non-JSON or missing detail -> "".
 */
export function logReason(detail: string | null | undefined): string {
  if (!detail || !detail.startsWith("{")) return "";
  try {
    const d: unknown = JSON.parse(detail);
    if (d && typeof d === "object" && "reason" in d && typeof (d as { reason: unknown }).reason === "string") {
      return reasonLabel((d as { reason: string }).reason);
    }
  } catch {
    /* not JSON: nothing to show */
  }
  return "";
}

/** One agent_log line: "Morgen-Briefing · erledigt". */
export function agentLogLabel(job: string | null | undefined, action: string | null | undefined): string {
  return `${jobLabel(job)} · ${actionLabel(action)}`;
}

// --- date and time phrases (Europe/Berlin) ---

const DOW_SHORT = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"] as const;
const DOW_LONG = ["Sonntag", "Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag"] as const;

const berlinParts = new Intl.DateTimeFormat("en-CA", {
  timeZone: TZ,
  year: "numeric",
  month: "2-digit",
  day: "2-digit",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

function parts(d: Date): { ymd: string; hour: number } {
  const p: Record<string, string> = {};
  for (const x of berlinParts.formatToParts(d)) p[x.type] = x.value;
  return { ymd: `${p.year}-${p.month}-${p.day}`, hour: Number(p.hour) % 24 };
}

/** Local calendar day (Europe/Berlin) of an instant as "YYYY-MM-DD". */
export function berlinYmd(d: Date): string {
  return parts(d).ymd;
}

function parseYmd(ymd: string): { y: number; m: number; d: number } | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd);
  return m ? { y: Number(m[1]), m: Number(m[2]), d: Number(m[3]) } : null;
}

/** Whole days from `a` to `b` (both YYYY-MM-DD, calendar arithmetic, no DST effects). */
function dayDiff(a: string, b: string): number | null {
  const pa = parseYmd(a);
  const pb = parseYmd(b);
  if (!pa || !pb) return null;
  return Math.round((Date.UTC(pb.y, pb.m - 1, pb.d) - Date.UTC(pa.y, pa.m - 1, pa.d)) / 86_400_000);
}

/** "Guten Morgen" before 11:00, "Guten Tag" before 18:00, otherwise "Guten Abend" (Berlin time). */
export function greeting(date: Date = new Date()): string {
  const h = parts(date).hour;
  if (h < 11) return "Guten Morgen";
  if (h < 18) return "Guten Tag";
  return "Guten Abend";
}

/**
 * Relative time of a past instant: under 1 min "gerade eben", under 60 min "vor 12 Min",
 * same Berlin day "vor 3 h", previous Berlin day "gestern", otherwise "4.12.".
 * Future values (clock skew, timestamps ahead of the device clock) count as "gerade eben";
 * invalid input -> "".
 */
export function relativeTime(iso: string | null | undefined, now: Date = new Date()): string {
  if (!iso) return "";
  const t = new Date(iso);
  if (Number.isNaN(t.getTime()) || Number.isNaN(now.getTime())) return "";
  const diffMin = Math.floor((now.getTime() - t.getTime()) / 60_000);
  if (diffMin < 1) return "gerade eben";
  if (diffMin >= 1 && diffMin < 60) return `vor ${diffMin} Min`;
  const tDay = berlinYmd(t);
  const days = dayDiff(tDay, berlinYmd(now));
  if (diffMin >= 60 && days === 0) return `vor ${Math.floor(diffMin / 60)} h`;
  if (days === 1) return "gestern";
  const p = parseYmd(tDay);
  return p ? `${p.d}.${p.m}.` : "";
}

/**
 * Heading of a plan day: "Heute · Fr 4.12.", "Morgen · Sa 5.12.", otherwise "Sonntag 6.12.".
 * `date` is YYYY-MM-DD; `today` is YYYY-MM-DD or an instant (its Berlin day is used).
 */
export function planDayLabel(date: string, today: string | Date = new Date()): string {
  const p = parseYmd(date);
  if (!p) return date;
  const todayYmd = typeof today === "string" ? today : berlinYmd(today);
  const dow = new Date(Date.UTC(p.y, p.m - 1, p.d)).getUTCDay();
  const dm = `${p.d}.${p.m}.`;
  const diff = dayDiff(todayYmd, date);
  if (diff === 0) return `Heute · ${DOW_SHORT[dow]} ${dm}`;
  if (diff === 1) return `Morgen · ${DOW_SHORT[dow]} ${dm}`;
  return `${DOW_LONG[dow]} ${dm}`;
}

/** Short day label "Mo 21.12." for a YYYY-MM-DD date (calendar arithmetic, no timezone shift). */
export function shortDayLabel(date: string): string {
  const p = parseYmd(date);
  if (!p) return date;
  const dow = new Date(Date.UTC(p.y, p.m - 1, p.d)).getUTCDay();
  return `${DOW_SHORT[dow]} ${p.d}.${p.m}.`;
}
