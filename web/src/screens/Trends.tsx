import { useState, type ReactNode } from "react";
import { api } from "../api";
import { Chart } from "../components/Chart";
import { Ask, ErrorBox, Loading } from "../components/Common";
import { fmtDay, fmtNum } from "../format";
import { useAsync } from "../hooks";
import type { Metric } from "../types";

const MET: Record<Metric, [string, string, string]> = {
  hrv: ["HRV", "ms", "#5EEAD4"],
  sleep: ["Schlaf", "h", "#A5B4FC"],
  rhr: ["Ruhepuls", "bpm", "#FB923C"],
  cal: ["Termin-Last", "h", "#FBBF24"],
  steps: ["Schritte", "", "#86EFAC"],
  stress: ["Stress (Check-in)", "1–5", "#F9A8D4"],
};
const RANGES = [14, 30, 60, 90] as const;

export function Trends({ onAsk }: { onAsk: (q: string) => void }): ReactNode {
  const [metric, setMetric] = useState<Metric>("hrv");
  const [range, setRange] = useState<number>(30);
  const trend = useAsync(() => api.trend(metric, range), [metric, range]);
  const patterns = useAsync(() => api.patterns());
  const workouts = useAsync(() => api.workouts(range), [range]);
  const [name, unit, color] = MET[metric];
  const t = trend.data;
  const le = patterns.data?.load_effect ?? null;
  const bar = (v: number | null): ReactNode =>
    v === null ? null : (
      <div className="bar">
        <i style={{ width: `${Math.min(100, (v / 70) * 100)}%`, background: "var(--teal)" }} />
      </div>
    );

  return (
    <>
      <div>
        <div className="lbl">Letzte {range} Tage</div>
        <h1>Trends</h1>
      </div>
      <div className="seg">
        {(Object.keys(MET) as Metric[]).map((k) => (
          <button key={k} className={k === metric ? "on" : ""} data-m={k} onClick={() => setMetric(k)}>
            {MET[k][0]}
          </button>
        ))}
      </div>

      <section className="g card">
        <div className="row sp">
          <h2>{name}</h2>
          <div className="seg">
            {RANGES.map((n) => (
              <button key={n} className={n === range ? "on" : ""} data-r={n} onClick={() => setRange(n)}>
                {n} T
              </button>
            ))}
          </div>
        </div>
        {trend.error && !t ? (
          <ErrorBox error={trend.error} onRetry={trend.reload} />
        ) : !t ? (
          <Loading />
        ) : t.points.every((p) => p.value === null) ? (
          <div className="lbl" id="trend-empty">Für diesen Zeitraum liegen noch keine Werte vor.</div>
        ) : (
          <>
            <div className="row" style={{ gap: 18 }}>
              {([["Ø", t.avg], ["Min", t.min], ["Max", t.max]] as const).map(([l, v]) => (
                <div key={l}>
                  <div className="lbl">{l}</div>
                  <div style={{ fontSize: 22, fontWeight: 600 }}>
                    {fmtNum(v, 1)} {l === "Ø" && <span style={{ fontSize: 13 }}>{unit}</span>}
                  </div>
                </div>
              ))}
            </div>
            <Chart points={t.points} metric={metric} avg={t.avg} color={color} label={`Verlauf ${name}`} />
          </>
        )}
      </section>

      {le && le.diff !== null && (
        <section className="g card" id="pattern">
          <div style={{ fontSize: 13, color: "var(--teal)", fontWeight: 600 }}>Muster erkannt</div>
          <div style={{ fontSize: 16, fontWeight: 500 }}>
            Nach Tagen mit mehr als 5 h Terminen liegt deine HRV am Folgetag im Schnitt <b>{fmtNum(le.diff, 0)} ms</b> niedriger.
          </div>
          {([["Nach ruhigen Tagen", le.mean_hrv_normal], ["Nach vollen Tagen", le.mean_hrv_high]] as const).map(([l, v]) => (
            <div key={l}>
              <div className="row sp" style={{ fontSize: 14 }}>
                <span>{l}</span>
                <span>{fmtNum(v, 0)} ms</span>
              </div>
              {bar(v)}
            </div>
          ))}
          <Ask ghost onAsk={onAsk} text="Erklär mir das Muster zwischen Termin-Last und HRV und was ich daraus machen sollte.">
            Coach dazu fragen
          </Ask>
        </section>
      )}

      <section className="g card">
        <h2>Workouts ({range} Tage)</h2>
        {workouts.data && workouts.data.length === 0 && <span className="lbl">Keine Workouts im Zeitraum.</span>}
        {workouts.data?.slice(0, 6).map((w, i) => (
          <div className="ev wide" key={i}>
            <span className="lbl">{fmtDay(w.date)}</span>
            <span>{w.type}</span>
            <span className="lbl">{w.minutes} Min</span>
          </div>
        ))}
        {workouts.error && !workouts.data ? <div className="err">Workouts konnten nicht geladen werden.</div> : null}
      </section>
    </>
  );
}
