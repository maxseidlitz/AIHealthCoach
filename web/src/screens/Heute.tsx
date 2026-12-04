import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import { ErrorBox, Loading } from "../components/Common";
import { HealthCheckOverlay } from "../components/Overlay";
import { coachErrorMessage } from "../errors";
import { fmtDateTime, fmtDay, fmtHours, fmtNum, fmtSigned } from "../format";
import { useAsync, useOnVisible } from "../hooks";
import { Markdown } from "../markdown";
import type { HealthCheck, Insight, Overview, ReadinessLabel } from "../types";

const READY: Record<ReadinessLabel, [string, string]> = {
  good: ["Gut erholt", "var(--teal)"],
  limited: ["Eingeschränkt erholt", "var(--amber)"],
  low: ["Wenig erholt", "#FB923C"],
};

const RING = 251.3; // circumference of r=40

function insightColor(i: Insight): string {
  if (i.kind === "heavy_week") return "var(--ind)";
  return i.severity === "low" ? "var(--teal)" : "var(--amber)";
}

function Tile({ label, value, unit, sub, warn }: { label: string; value: string; unit: string; sub: string; warn: boolean }): ReactNode {
  return (
    <div className="g card" style={{ gap: 2 }}>
      <div className="lbl">{label}</div>
      <div style={{ fontSize: 26, fontWeight: 600 }}>
        {value} <span style={{ fontSize: 13 }}>{unit}</span>
      </div>
      <div style={{ fontSize: 12, color: warn ? "var(--amber)" : "var(--mut)" }}>{sub}</div>
    </div>
  );
}

function CheckCard({ c, onMeasure }: { c: HealthCheck; onMeasure: (c: HealthCheck) => void }): ReactNode {
  const done = c.status === "done";
  const waiting = !done && c.performed_at !== null;
  let head: string;
  let text: string;
  if (done) {
    head = "Health-Check erledigt";
    text = c.result ? `HRV ${fmtNum(c.result.hrv_ms, 0)} ms${c.result.delta_ms !== null ? ` · ${fmtSigned(c.result.delta_ms, 0)} ms seit heute Morgen` : ""}` : "Ergebnis liegt vor.";
  } else if (waiting) {
    head = "Health-Check · wartet auf Watch-Daten";
    text = "Gemessen. Das Ergebnis erscheint, sobald die Apple Watch den nächsten HRV-Wert synchronisiert.";
  } else {
    head = "Health-Check angefragt" + (c.due_at ? " · " + fmtDateTime(c.due_at) : "");
    text = `${c.kind}${c.reason ? " – " + c.reason : ""}`;
  }
  return (
    <div className="g card" data-check={c.id}>
      <div className="row">
        <div style={{ width: 40, height: 40, borderRadius: "50%", background: "rgba(94,234,212,.2)", display: "flex", alignItems: "center", justifyContent: "center", flex: "none" }}>
          <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="#5EEAD4" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            <path d="M3 12h4l2-5 4 10 2-5h6" />
          </svg>
        </div>
        <div style={{ flex: 1 }}>
          <div className="lbl">{head}</div>
          <div style={{ fontSize: 15 }}>{text}</div>
        </div>
        {!done && !waiting && (
          <button className="btn" data-measure={c.id} onClick={() => onMeasure(c)}>
            Messen
          </button>
        )}
      </div>
    </div>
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
    <section className="g card">
      <h2>Check-in</h2>
      <div className="lbl">Stress</div>
      <div className="row" style={{ gap: 6 }}>{lv("stress", stress)}</div>
      <div className="lbl">Energie</div>
      <div className="row" style={{ gap: 6 }}>{lv("energy", energy)}</div>
      {saved && stress !== null && (
        <div className="ok">Gespeichert. {stress >= 4 ? "Hoher Stress fließt in die Abendempfehlung ein." : "Fließt in die Analyse ein."}</div>
      )}
      {err && <div className="err" role="alert">{err}</div>}
    </section>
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
    <section className="g card">
      <div className="row sp">
        <h2>Coach-Briefing</h2>
        <span className="chip">KI</span>
      </div>
      <div id="brief" style={{ fontSize: 15 }}>
        {busy ? (
          <span className="lbl">Coach liest deine Daten …</span>
        ) : text ? (
          <Markdown text={text} />
        ) : (
          <span className="lbl">Der Coach liest deine Daten, deinen Kalender und deine Pläne und fasst den Tag zusammen.</span>
        )}
      </div>
      {err && <div className="err" role="alert">{err}</div>}
      <button className="btn" id="mkBrief" onClick={() => void make()} disabled={busy}>
        {text ? "Briefing aktualisieren" : "Briefing erstellen"}
      </button>
    </section>
  );
}

function Content({ o, demo, reload }: { o: Overview; demo: boolean; reload: () => void }): ReactNode {
  const [measuring, setMeasuring] = useState<HealthCheck | null>(null);
  const empty = o.data_state === "empty";
  const now = o.hrv_latest_ms ?? o.hrv_ms;
  const dH = now !== null && o.hrv_baseline !== null ? now - o.hrv_baseline : null;
  const dR = o.rhr !== null && o.rhr_baseline !== null ? o.rhr - o.rhr_baseline : null;
  const [rt, rc] = o.readiness_label ? READY[o.readiness_label] : ["Noch keine Einschätzung", "var(--mut)"];
  const off = RING * (1 - (o.readiness ?? 0) / 100);
  const checks = o.health_checks.filter((c) => c.status !== "expired");

  return (
    <>
      <div className="row sp">
        <div>
          <div className="lbl">{fmtDay(o.date)}</div>
          <h1>Hallo</h1>
        </div>
      </div>

      {empty ? (
        <section className="g card" id="empty">
          <h2>Noch keine Daten</h2>
          <div style={{ fontSize: 15, color: "var(--mut)" }}>
            Sobald Apple Health (über Health Auto Export oder die Sync-App) Daten sendet, erscheinen hier Readiness, HRV, Schlaf und Trends. Check-in und Kalender funktionieren schon jetzt.
          </div>
        </section>
      ) : (
        <>
          <section className="g card">
            <div className="row" style={{ gap: 16 }}>
              <svg width="104" height="104" viewBox="0 0 96 96" role="img" aria-label={`Readiness ${o.readiness ?? "unbekannt"} von 100`}>
                <circle cx="48" cy="48" r="40" fill="none" stroke="rgba(255,255,255,.15)" strokeWidth="10" />
                {o.readiness !== null && (
                  <circle cx="48" cy="48" r="40" fill="none" stroke={rc} strokeWidth="10" strokeLinecap="round" strokeDasharray={RING} strokeDashoffset={off} transform="rotate(-90 48 48)" />
                )}
                <text x="48" y="56" textAnchor="middle" fill="#fff" fontSize="26" fontWeight="700" fontFamily="Inter, sans-serif">
                  {o.readiness ?? "–"}
                </text>
              </svg>
              <div style={{ flex: 1 }}>
                <div className="lbl">Readiness</div>
                <div style={{ fontSize: 20, fontWeight: 600 }}>{rt}</div>
                <div style={{ fontSize: 14, color: "var(--mut)" }}>
                  HRV {fmtNum(o.hrv_ms, 0)} ms (Baseline {fmtNum(o.hrv_baseline, 0)}), {fmtHours(o.sleep_h)} h Schlaf, {fmtNum(o.meetings, 0)} Termine heute.
                </div>
              </div>
            </div>
          </section>

          <div className="grid2">
            {/* Highlight thresholds are display emphasis only; all values come from the API. */}
            <Tile label="HRV" value={fmtNum(now, 0)} unit="ms" sub={dH === null ? "keine Baseline" : `${fmtSigned(dH, 0)} ggü. Baseline`} warn={dH !== null && dH < -3} />
            <Tile label="Ruhepuls" value={fmtNum(o.rhr, 0)} unit="bpm" sub={dR === null ? "keine Baseline" : `${fmtSigned(dR, 0)} ggü. Baseline`} warn={dR !== null && dR > 2} />
            <Tile label="Schlaf" value={fmtHours(o.sleep_h)} unit="h" sub={`Ø 30 Tage ${fmtHours(o.sleep_baseline_h)} h`} warn={o.sleep_h !== null && o.sleep_baseline_h !== null && o.sleep_h < o.sleep_baseline_h - 0.5} />
            <Tile label="Kalender" value={fmtNum(o.meetings, 0)} unit="Termine" sub={`${fmtNum(o.cal_h, 1)} h gebucht`} warn={o.cal_h !== null && o.cal_h > 5} />
          </div>
        </>
      )}

      <Brief o={o} onChanged={reload} />

      {o.insights.length > 0 && (
        <section className="g card" id="insights">
          <h2>Proaktive Hinweise</h2>
          {o.insights.map((i) => (
            <div key={i.id} className="sep">
              <div style={{ fontWeight: 600, color: insightColor(i) }}>{i.title}</div>
              <div style={{ fontSize: 14, color: "var(--mut)" }}>{i.body}</div>
            </div>
          ))}
        </section>
      )}

      {checks.map((c) => (
        <CheckCard key={c.id} c={c} onMeasure={setMeasuring} />
      ))}

      <CheckIn o={o} onSaved={reload} />

      <section className="g card">
        <h2>Kalender heute</h2>
        <div>
          {o.events_today.length ? (
            o.events_today.map((e, i) => (
              <div className="ev" key={i}>
                <span className="lbl">{e.all_day ? "ganztägig" : e.start_local}</span>
                <span>{e.title}</span>
                <span className="lbl">{e.all_day ? "" : `${e.minutes} Min`}</span>
              </div>
            ))
          ) : (
            <span className="lbl">Keine Termine</span>
          )}
        </div>
      </section>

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
  useOnVisible(ov.reload);
  if (ov.error && !ov.data) return <ErrorBox error={ov.error} onRetry={ov.reload} />;
  if (!ov.data) return <Loading />;
  return <Content o={ov.data} demo={st.data?.demo_measure ?? false} reload={ov.reload} />;
}
