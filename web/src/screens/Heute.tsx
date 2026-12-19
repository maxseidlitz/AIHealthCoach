import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import { Dot, ErrorBox, Icon, ListCard, ListRow, Loading, ScreenHead, Section, Tag, type IconName } from "../components/Common";
import { HealthCheckOverlay } from "../components/Overlay";
import { coachErrorMessage } from "../errors";
import { fmtHours, fmtNum, fmtSigned, fmtTime } from "../format";
import { useAsync, useOnVisible } from "../hooks";
import { berlinYmd, greeting, healthCheckLabel, relativeTime, shortDayLabel } from "../labels";
import { Markdown } from "../markdown";
import type { HealthCheck, Overview, PlanItem, ReadinessLabel, Status } from "../types";

// Layout follows docs/design/2026-12-redesign/Heute.html (M9).

const READY: Record<ReadinessLabel, [string, string]> = {
  good: ["Gut erholt", "var(--teal)"],
  limited: ["Eingeschränkt erholt", "var(--amber)"],
  low: ["Wenig erholt", "var(--amber)"],
};

const R = 38;
const RING = 2 * Math.PI * R;

// Display emphasis thresholds only; all values come from the API. Amber (with arrow) marks
// HRV/resting-HR deviations; sleep and calendar tiles stay neutral as in the design.
const HRV_WORSE = -3;
const RHR_WORSE = 2;
const SLEEP_SHORT_H = 0.5;
const CAL_FULL_H = 5;

/** "2026-12-04" -> "Freitag, 4. Dezember" (calendar arithmetic, no timezone shift). */
function longDate(ymd: string): string {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(ymd);
  if (!m) return ymd;
  const d = new Date(Date.UTC(Number(m[1]), Number(m[2]) - 1, Number(m[3])));
  return new Intl.DateTimeFormat("de-DE", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" }).format(d);
}

/** First non-empty line of a Markdown text without list/heading/emphasis markers. */
function firstLine(text: string): string {
  for (const raw of text.split("\n")) {
    const s = raw
      .replace(/^\s*(#{1,6}\s+|[-*•]\s+|\d+[.)]\s+)/, "")
      .replace(/\*\*|__|`/g, "")
      .trim();
    if (s) return s;
  }
  return "";
}

/** One sentence describing the situation, built from the overview values. */
function situation(o: Overview, dH: number | null): string {
  const parts: string[] = [];
  if (dH !== null) {
    if (dH < HRV_WORSE) parts.push("HRV unter deiner Baseline");
    else if (dH > -HRV_WORSE) parts.push("HRV über deiner Baseline");
    else parts.push("HRV im Bereich deiner Baseline");
  }
  if (o.sleep_h !== null && o.sleep_baseline_h !== null) {
    parts.push(o.sleep_h < o.sleep_baseline_h - SLEEP_SHORT_H ? "kurzer Schlaf" : "Schlaf im üblichen Rahmen");
  }
  if (o.cal_h !== null && o.cal_h > CAL_FULL_H) parts.push("voller Kalender");
  else if (o.meetings === 0) parts.push("keine Termine");
  else if (o.meetings !== null) parts.push(`${fmtNum(o.meetings, 0)} ${o.meetings === 1 ? "Termin" : "Termine"}`);
  if (!parts.length) return "Noch zu wenige Werte für eine Einschätzung.";
  const s = parts.join(", ");
  return s.charAt(0).toUpperCase() + s.slice(1) + ".";
}

/** Delta text with arrow: "↓ 8 unter Baseline", "↑ 3 über Baseline". */
function deltaText(d: number | null): string {
  if (d === null) return "keine Baseline";
  const r = Math.round(d);
  if (r === 0) return "auf Baseline-Niveau";
  return r < 0 ? `↓ ${fmtNum(-r, 0)} unter Baseline` : `↑ ${fmtNum(r, 0)} über Baseline`;
}

function Tile({
  icon,
  color,
  label,
  value,
  unit,
  sub,
  worse,
}: {
  icon: IconName;
  color: string;
  label: string;
  value: string;
  unit?: string;
  sub: string;
  worse: boolean;
}): ReactNode {
  return (
    <div className="g card" style={{ gap: 6 }}>
      <div className="row" style={{ gap: 8, color: "var(--mut)", fontSize: 14 }}>
        <Icon name={icon} color={color} />
        {label}
      </div>
      <div className="num" style={{ fontSize: 26, fontWeight: 700, lineHeight: 1.2 }}>
        {value}
        {unit && <span style={{ fontSize: 14, fontWeight: 500, color: "var(--mut)" }}> {unit}</span>}
      </div>
      <div className={"delta" + (worse ? " worse" : "")}>{sub}</div>
    </div>
  );
}

function Hero({ o, dH }: { o: Overview; dH: number | null }): ReactNode {
  const [rt, rc] = o.readiness_label ? READY[o.readiness_label] : ["Noch keine Einschätzung", "var(--mut)"];
  const filled = (RING * Math.max(0, Math.min(100, o.readiness ?? 0))) / 100;
  const line = o.brief ? firstLine(o.brief.text) : "";
  return (
    <section className="g card" style={{ padding: 20, gap: 16 }}>
      <div className="row" style={{ gap: 18 }}>
        <div style={{ position: "relative", width: 92, height: 92, flex: "none" }}>
          <svg width="92" height="92" viewBox="0 0 92 92" role="img" aria-label={`Readiness ${o.readiness ?? "unbekannt"} von 100`}>
            <circle cx="46" cy="46" r={R} fill="none" stroke="var(--track)" strokeWidth="8" />
            {o.readiness !== null && (
              <circle cx="46" cy="46" r={R} fill="none" stroke={rc} strokeWidth="8" strokeLinecap="round" strokeDasharray={`${filled} ${RING}`} transform="rotate(-90 46 46)" />
            )}
          </svg>
          <div className="num" aria-hidden="true" style={{ position: "absolute", inset: 0, display: "flex", alignItems: "center", justifyContent: "center", fontSize: 28, fontWeight: 700 }}>
            {o.readiness ?? "–"}
          </div>
        </div>
        <div style={{ display: "flex", flexDirection: "column", gap: 4 }}>
          <div className="mini">Readiness</div>
          <div style={{ fontSize: 20, fontWeight: 600 }}>{rt}</div>
          <div style={{ fontSize: 14, color: "var(--mut)" }}>{situation(o, dH)}</div>
        </div>
      </div>
      {line && (
        <div className="row" style={{ borderTop: "1px solid var(--line)", paddingTop: 14, alignItems: "flex-start" }}>
          <span style={{ marginTop: 2, display: "inline-flex" }}>
            <Icon name="sparkles" color="var(--ind)" />
          </span>
          <div className="txt">{line}</div>
        </div>
      )}
    </section>
  );
}

/** Berlin day of a check's due time (YYYY-MM-DD), or null without a due time. */
function checkDay(c: HealthCheck): string | null {
  return c.due_at ? berlinYmd(new Date(c.due_at)) : null;
}

/** Health-check row; `date` is the overview day. A due time on another day gets "Mo 21.12." in the sub line. */
function checkRow(c: HealthCheck, date: string, onMeasure: (c: HealthCheck) => void): ReactNode {
  const done = c.status === "done";
  const waiting = !done && c.performed_at !== null;
  const label = healthCheckLabel(c.kind);
  const time = c.due_at ? fmtTime(c.due_at) : "–";
  const day = checkDay(c);
  const withDay = (text: string | null): string | undefined =>
    [day && day !== date ? shortDayLabel(day) : null, text].filter((x): x is string => !!x).join(" · ") || undefined;
  if (done) {
    const res = c.result
      ? `HRV ${fmtNum(c.result.hrv_ms, 0)} ms${c.result.delta_ms !== null ? ` · ${fmtSigned(c.result.delta_ms, 0)} ms seit heute Morgen` : ""}`
      : "Ergebnis liegt vor";
    return <ListRow key={`c${c.id}`} time={time} title="Health-Check erledigt" sub={withDay(`${label} · ${res}`)} trailing={<Icon name="check" color="var(--teal)" />} />;
  }
  if (waiting) {
    return (
      <ListRow
        key={`c${c.id}`}
        time={time}
        title={`Health-Check: ${label}`}
        sub={withDay("Gemessen – wartet auf Watch-Daten. Das Ergebnis erscheint nach dem nächsten Sync.")}
      />
    );
  }
  return (
    <ListRow
      key={`c${c.id}`}
      time={time}
      title={`Health-Check: ${label}`}
      sub={withDay(c.reason)}
      trailing={
        <button className="btn sm" data-measure={c.id} onClick={() => onMeasure(c)}>
          Starten
        </button>
      }
    />
  );
}

function planRow(p: PlanItem): ReactNode {
  const sub = [p.done ? "Erledigt" : null, `${fmtNum(p.minutes, 0)} Min`, p.note].filter((s): s is string => !!s).join(" · ");
  return <ListRow key={`p${p.id}`} time={p.time ?? "–"} title={p.title} sub={sub} trailing={<Tag type={p.type} />} />;
}

function TodayList({ o, plan, planError, onMeasure }: { o: Overview; plan: PlanItem[] | null; planError: boolean; onMeasure: (c: HealthCheck) => void }): ReactNode {
  const checks = o.health_checks.filter((c) => c.status !== "expired");
  const items: { key: string; node: ReactNode }[] = [
    ...(plan ?? []).filter((p) => p.date === o.date).map((p) => ({ key: `${o.date} ${p.time ?? "99:99"}`, node: planRow(p) })),
    ...checks.map((c) => ({ key: `${checkDay(c) ?? o.date} ${c.due_at ? fmtTime(c.due_at) : "99:99"}`, node: checkRow(c, o.date, onMeasure) })),
  ];
  items.sort((a, b) => a.key.localeCompare(b.key));
  return (
    <Section title="Heute dran" id="today" action={{ label: "Alle Pläne", href: "#plaene" }}>
      {items.length ? (
        <ListCard>{items.map((i) => i.node)}</ListCard>
      ) : (
        <div className="g card">
          <div className="txt">{plan === null && !planError ? "Lade …" : "Für heute ist nichts geplant."}</div>
        </div>
      )}
      {planError && <div className="err">Pläne konnten nicht geladen werden.</div>}
    </Section>
  );
}

function CheckIn({ o, onSaved }: { o: Overview; onSaved: () => void }): ReactNode {
  const [stress, setStress] = useState<number | null>(o.checkin?.stress ?? null);
  const [energy, setEnergy] = useState<number | null>(o.checkin?.energy ?? null);
  const [err, setErr] = useState("");
  const [saved, setSaved] = useState(o.checkin !== null);

  const pick = async (k: "stress" | "energy", n: number): Promise<void> => {
    const s = k === "stress" ? n : stress;
    const e = k === "energy" ? n : energy;
    if (k === "stress") setStress(n);
    else setEnergy(n);
    setSaved(false);
    if (s === null || e === null) return; // two taps: both values needed
    try {
      await api.checkin({ stress: s, energy: e });
      setErr("");
      setSaved(true);
      onSaved();
    } catch (x) {
      setErr(coachErrorMessage(x));
    }
  };
  const lv = (k: "stress" | "energy", v: number | null): ReactNode =>
    [1, 2, 3, 4, 5].map((n) => (
      <button key={n} className={"lv" + (v === n ? " on" : "")} data-ci={k} data-n={n} aria-label={`${k === "stress" ? "Stress" : "Energie"} ${n}`} aria-pressed={v === n} onClick={() => void pick(k, n)}>
        {n}
      </button>
    ));
  return (
    <Section title="Check-in" id="checkin">
      <div className="g card">
        <div className="mini">Stress</div>
        <div className="row" style={{ gap: 6 }}>{lv("stress", stress)}</div>
        <div className="mini">Energie</div>
        <div className="row" style={{ gap: 6 }}>{lv("energy", energy)}</div>
        {saved && stress !== null && (
          <div className="ok">Gespeichert. {stress >= 4 ? "Hoher Stress fließt in die Abendempfehlung ein." : "Fließt in die Analyse ein."}</div>
        )}
        {err && <div className="err" role="alert">{err}</div>}
      </div>
    </Section>
  );
}

function Brief({ o, onChanged }: { o: Overview; onChanged: () => void }): ReactNode {
  const [text, setText] = useState(o.brief?.text ?? null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  useEffect(() => setText(o.brief?.text ?? null), [o.brief?.text]);
  const make = async (): Promise<void> => {
    setBusy(true);
    setErr("");
    try {
      const b = await api.brief();
      setText(b.text);
      onChanged();
    } catch (e) {
      setErr(coachErrorMessage(e));
    }
    setBusy(false);
  };
  return (
    <Section title="Coach-Briefing" id="briefing">
      <div className="g card">
        <div id="brief" className="txt">
          {busy ? (
            "Coach liest deine Daten …"
          ) : text ? (
            <Markdown text={text} />
          ) : (
            "Der Coach liest deine Daten, deinen Kalender und deine Pläne und fasst den Tag in drei Punkten zusammen."
          )}
        </div>
        {err && <div className="err" role="alert">{err}</div>}
        <button className="btn gl" id="mkBrief" onClick={() => void make()} disabled={busy}>
          {text ? "Briefing aktualisieren" : "Briefing erstellen"}
        </button>
      </div>
    </Section>
  );
}

/** "Apple Health synchronisiert · vor 12 Min" from /api/status (HAE, else the newest source). */
function SyncFooter({ status }: { status: Status | null }): ReactNode {
  if (!status) return null;
  const hae = status.sources.find((s) => s.id === "hae" && s.last_at);
  const newest = [...status.sources].filter((s) => s.last_at).sort((a, b) => (b.last_at ?? "").localeCompare(a.last_at ?? ""))[0];
  let text: string;
  let on = true;
  if (hae) text = `Apple Health synchronisiert · ${relativeTime(hae.last_at)}`;
  else if (newest) text = `${newest.label} aktualisiert · ${relativeTime(newest.last_at)}`;
  else {
    text = "Noch keine Daten synchronisiert";
    on = false;
  }
  return (
    <div id="sync" className="row" style={{ gap: 8, justifyContent: "center", fontSize: 13, color: "var(--tab-ink)" }}>
      <Dot tone={on ? "on" : "off"} />
      {text}
    </div>
  );
}

function Content({
  o,
  plan,
  planError,
  status,
  demo,
  reload,
}: {
  o: Overview;
  plan: PlanItem[] | null;
  planError: boolean;
  status: Status | null;
  demo: boolean;
  reload: () => void;
}): ReactNode {
  const [measuring, setMeasuring] = useState<HealthCheck | null>(null);
  const empty = o.data_state === "empty";
  const now = o.hrv_latest_ms ?? o.hrv_ms;
  const dH = now !== null && o.hrv_baseline !== null ? now - o.hrv_baseline : null;
  const dR = o.rhr !== null && o.rhr_baseline !== null ? o.rhr - o.rhr_baseline : null;

  return (
    <>
      <ScreenHead
        sub={longDate(o.date)}
        title={greeting()}
        right={
          <a className="iconbtn round" href="#coach" aria-label="Coach fragen">
            <Icon name="sparkles" size={20} />
          </a>
        }
      />

      {empty ? (
        <section className="g card" id="empty">
          <h2>Noch keine Daten</h2>
          <div className="txt">
            Sobald Apple Health (über Health Auto Export oder die Sync-App) Daten sendet, erscheinen hier Readiness, HRV, Schlaf und Trends. Check-in und Kalender funktionieren schon jetzt.
          </div>
        </section>
      ) : (
        <>
          <Hero o={o} dH={dH} />
          <Section title="Auf einen Blick" id="glance">
            <div className="grid2">
              <Tile icon="activity" color="var(--teal)" label="HRV" value={fmtNum(now, 0)} unit="ms" sub={deltaText(dH)} worse={dH !== null && dH < HRV_WORSE} />
              <Tile icon="heart" color="var(--rose)" label="Ruhepuls" value={fmtNum(o.rhr, 0)} unit="bpm" sub={deltaText(dR)} worse={dR !== null && dR > RHR_WORSE} />
              <Tile
                icon="moon"
                color="var(--ind)"
                label="Schlaf"
                value={fmtHours(o.sleep_h)}
                unit="h"
                sub={`Ø 30 Tage ${fmtHours(o.sleep_baseline_h)} h`}
                worse={false}
              />
              <Tile icon="calendar" color="var(--sky)" label="Termine" value={fmtNum(o.meetings, 0)} sub={`${fmtNum(o.cal_h, 1)} h gebucht`} worse={false} />
            </div>
          </Section>
        </>
      )}

      <TodayList o={o} plan={plan} planError={planError} onMeasure={setMeasuring} />

      <CheckIn o={o} onSaved={reload} />

      {o.insights.length > 0 && (
        <Section title="Hinweise" id="insights">
          <ListCard>
            {o.insights.map((i) => (
              <ListRow key={i.id} lead={<Dot tone={i.severity === "low" ? "on" : "warn"} />} title={i.title} sub={i.body} />
            ))}
          </ListCard>
        </Section>
      )}

      <Brief o={o} onChanged={reload} />

      <Section title="Termine heute" id="events">
        {o.events_today.length ? (
          <ListCard>
            {o.events_today.map((e, i) => (
              <ListRow key={i} time={e.all_day ? "ganzt." : e.start_local} title={e.title} sub={e.all_day ? "ganztägig" : `${e.minutes} Min`} />
            ))}
          </ListCard>
        ) : (
          <div className="g card">
            <div className="txt">Keine Termine</div>
          </div>
        )}
      </Section>

      <SyncFooter status={status} />

      {measuring && (
        <HealthCheckOverlay
          reason={measuring.reason ?? ""}
          demo={demo}
          onPerformed={async () => {
            await api.performed(measuring.id);
          }}
          onClose={(performed) => {
            setMeasuring(null);
            if (performed) reload();
          }}
        />
      )}
    </>
  );
}

export function Heute(): ReactNode {
  const ov = useAsync(() => api.overview());
  const st = useAsync(() => api.settings());
  const plan = useAsync(() => api.plan());
  const status = useAsync(() => api.status());
  useOnVisible(() => {
    ov.reload();
    plan.reload();
    status.reload();
  });
  if (ov.error && !ov.data) return <ErrorBox error={ov.error} onRetry={ov.reload} />;
  if (!ov.data) return <Loading />;
  return (
    <Content
      o={ov.data}
      plan={plan.data}
      planError={plan.error !== null && !plan.data}
      status={status.data}
      demo={st.data?.demo_measure ?? false}
      reload={ov.reload}
    />
  );
}
