import { useState, type ReactNode } from "react";
import { api } from "../api";
import { Chart } from "../components/Chart";
import { ErrorBox, ListCard, ListRow, Loading, ScreenHead, Section } from "../components/Common";
import { fmtDay, fmtNum } from "../format";
import { useAsync } from "../hooks";
import type { Metric, Workout } from "../types";

// Layout follows docs/design/2026-12-redesign/Trends.html (M9).

const MET: Record<Metric, [string, string]> = {
  hrv: ["HRV", "ms"],
  sleep: ["Schlaf", "h"],
  rhr: ["Ruhepuls", "bpm"],
  cal: ["Termin-Last", "h"],
  steps: ["Schritte", ""],
  stress: ["Stress", "1–5"],
};
const RANGES = [14, 30, 60, 90] as const;
// Bar of the "after full days" value: neutral slate from the design (not a semantic colour).
const BAR_NEUTRAL = "#7C8BA1";

/** 190 -> "3 h 10 Min", 45 -> "45 Min", 180 -> "3 h". */
function fmtDuration(min: number): string {
  const m = Math.round(min);
  const h = Math.floor(m / 60);
  const r = m % 60;
  if (!h) return `${r} Min`;
  return r ? `${h} h ${r} Min` : `${h} h`;
}

interface WorkoutGroup {
  type: string;
  count: number;
  minutes: number;
  last: string;
}

/** Groups workouts by type (most sessions first). */
function groupWorkouts(ws: readonly Workout[]): WorkoutGroup[] {
  const map = new Map<string, WorkoutGroup>();
  for (const w of ws) {
    const g = map.get(w.type) ?? { type: w.type, count: 0, minutes: 0, last: w.date };
    g.count += 1;
    g.minutes += w.minutes;
    if (w.date > g.last) g.last = w.date;
    map.set(w.type, g);
  }
  return [...map.values()].sort((a, b) => b.count - a.count || b.minutes - a.minutes);
}

function RangeControl({ range, onChange }: { range: number; onChange: (n: number) => void }): ReactNode {
  return (
    <div role="group" aria-label="Zeitraum" style={{ display: "grid", gridTemplateColumns: "repeat(4,minmax(0,1fr))", background: "var(--tab-bg)", borderRadius: 10, padding: 3 }}>
      {RANGES.map((n) => {
        const on = n === range;
        return (
          <button
            key={n}
            data-r={n}
            aria-pressed={on}
            onClick={() => onChange(n)}
            style={{
              height: 32,
              border: 0,
              borderRadius: 8,
              background: on ? "var(--card2-line)" : "transparent",
              color: on ? "var(--ink)" : "var(--mut)",
              fontSize: 13,
              fontWeight: on ? 600 : 400,
              cursor: "pointer",
            }}
          >
            {n} T
          </button>
        );
      })}
    </div>
  );
}

export function Trends({ onAsk }: { onAsk: (q: string) => void }): ReactNode {
  const [metric, setMetric] = useState<Metric>("hrv");
  const [range, setRange] = useState<number>(30);
  const trend = useAsync(() => api.trend(metric, range), [metric, range]);
  const patterns = useAsync(() => api.patterns());
  const workouts = useAsync(() => api.workouts(range), [range]);
  const [name, unit] = MET[metric];
  const t = trend.data;
  const le = patterns.data?.load_effect ?? null;
  const bar = (v: number | null, color: string): ReactNode =>
    v === null ? null : (
      <div className="bar">
        <i style={{ width: `${Math.min(100, (v / 70) * 100)}%`, background: color }} />
      </div>
    );
  const groups = workouts.data ? groupWorkouts(workouts.data) : null;

  return (
    <>
      <ScreenHead sub={`Letzte ${range} Tage`} title="Trends" />

      <div className="hscroll" role="tablist" aria-label="Messwert">
        {(Object.keys(MET) as Metric[]).map((k) => (
          <button key={k} role="tab" aria-selected={k === metric} className={k === metric ? "on" : ""} data-m={k} onClick={() => setMetric(k)}>
            {MET[k][0]}
          </button>
        ))}
      </div>

      <section className="g card" aria-label={name} style={{ gap: 16 }}>
        <RangeControl range={range} onChange={setRange} />
        {trend.error && !t ? (
          <ErrorBox error={trend.error} onRetry={trend.reload} />
        ) : !t ? (
          <Loading />
        ) : t.points.every((p) => p.value === null) ? (
          <div className="txt" id="trend-empty">Für diesen Zeitraum liegen noch keine Werte vor.</div>
        ) : (
          <>
            <div style={{ display: "grid", gridTemplateColumns: "repeat(3,minmax(0,1fr))", gap: 8 }}>
              {([["Schnitt", t.avg], ["Min", t.min], ["Max", t.max]] as const).map(([l, v]) => (
                <div key={l}>
                  <div className="mini">{l}</div>
                  <div className="num" style={{ fontSize: 24, fontWeight: 700 }}>
                    {fmtNum(v, 1)}
                    {l === "Schnitt" && unit && <span style={{ fontSize: 13, fontWeight: 500, color: "var(--mut)" }}> {unit}</span>}
                  </div>
                </div>
              ))}
            </div>
            <Chart points={t.points} metric={metric} avg={t.avg} label={`Verlauf ${name}`} />
          </>
        )}
      </section>

      {le && le.diff !== null && (
        <Section title="Muster erkannt" id="pattern">
          <div className="g card" style={{ gap: 14 }}>
            <div>
              Nach Tagen mit mehr als 5 h Terminen liegt deine HRV am Folgetag im Schnitt <b>{fmtNum(le.diff, 0)} ms niedriger</b>.
            </div>
            {([["Nach ruhigen Tagen", le.mean_hrv_normal, "var(--teal)"], ["Nach vollen Tagen", le.mean_hrv_high, BAR_NEUTRAL]] as const).map(([l, v, c]) => (
              <div key={l} style={{ display: "flex", flexDirection: "column", gap: 6 }}>
                <div className="row sp" style={{ fontSize: 14 }}>
                  <span style={{ color: "var(--ink2)" }}>{l}</span>
                  <span className="num">{fmtNum(v, 0)} ms</span>
                </div>
                {bar(v, c)}
              </div>
            ))}
            <div>
              <button type="button" className="link" style={{ fontWeight: 600 }} onClick={() => onAsk("Erklär mir das Muster zwischen Termin-Last und HRV und was ich daraus machen sollte.")}>
                Coach dazu fragen →
              </button>
            </div>
          </div>
        </Section>
      )}

      <Section title="Workouts" id="workouts">
        {workouts.error && !workouts.data ? (
          <div className="g card">
            <div className="err">Workouts konnten nicht geladen werden.</div>
          </div>
        ) : !groups ? (
          <Loading />
        ) : groups.length === 0 ? (
          <div className="g card">
            <div className="txt">Keine Workouts in den letzten {range} Tagen.</div>
          </div>
        ) : (
          <ListCard>
            {groups.map((g) => (
              <ListRow
                key={g.type}
                title={g.type}
                sub={`${g.count} ${g.count === 1 ? "Einheit" : "Einheiten"} · zuletzt ${fmtDay(g.last)}`}
                trailing={<span className="num" style={{ color: "var(--ink2)" }}>{fmtDuration(g.minutes)}</span>}
              />
            ))}
          </ListCard>
        )}
      </Section>
    </>
  );
}
