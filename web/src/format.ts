// de-DE presentation helpers (display only, no business logic).

const DOW = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"] as const;

const nf = (digits: number): Intl.NumberFormat =>
  new Intl.NumberFormat("de-DE", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
const NF = [nf(0), nf(1), nf(2)] as const;

/** 6.5 -> "6,5"; null/NaN -> "–". */
export function fmtNum(v: number | null | undefined, digits: 0 | 1 | 2 = 1): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  return NF[digits].format(v);
}

/** Signed number: 3 -> "+3", -2.5 -> "-2,5", 0 -> "0". */
export function fmtSigned(v: number | null | undefined, digits: 0 | 1 | 2 = 0): string {
  if (v === null || v === undefined || !Number.isFinite(v)) return "–";
  const s = NF[digits].format(v);
  return v > 0 && !s.startsWith("+") ? "+" + s : s;
}

/** Hours as h:mm, rounded to whole minutes: 6.99 -> "7:00", 7.5 -> "7:30". */
export function fmtHours(h: number | null | undefined): string {
  if (h === null || h === undefined || !Number.isFinite(h)) return "–";
  const total = Math.round(h * 60);
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

/** "2026-12-03" -> "Do 3.12." (calendar arithmetic only, no timezone shifts). */
export function fmtDay(ymd: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd);
  if (!m) return ymd;
  const [y, mo, d] = [Number(m[1]), Number(m[2]), Number(m[3])];
  const dow = new Date(Date.UTC(y, mo - 1, d)).getUTCDay();
  return `${DOW[dow]} ${d}.${mo}.`;
}

/** "2026-12-03" -> "03.12." for chart axes. */
export function fmtAxisDate(ymd: string): string {
  return `${ymd.slice(8, 10)}.${ymd.slice(5, 7)}.`;
}

/** ISO timestamp -> "HH:MM" in the browser's (Europe/Berlin) zone; "" if invalid. */
export function fmtTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return new Intl.DateTimeFormat("de-DE", {
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Europe/Berlin",
  }).format(d);
}

/** ISO timestamp -> "3.12. 14:05" (Europe/Berlin). */
export function fmtDateTime(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  const parts = new Intl.DateTimeFormat("de-DE", {
    day: "numeric",
    month: "numeric",
    hour: "2-digit",
    minute: "2-digit",
    timeZone: "Europe/Berlin",
  }).format(d);
  return parts.replace(",", "");
}
