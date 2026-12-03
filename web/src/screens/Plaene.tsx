import { useState, type ReactNode } from "react";
import { api } from "../api";
import { Ask, ErrorBox, Loading } from "../components/Common";
import { errorMessage } from "../errors";
import { fmtDay } from "../format";
import { useAsync } from "../hooks";
import type { PlanItem } from "../types";

function group(items: PlanItem[]): [string, PlanItem[]][] {
  const by = new Map<string, PlanItem[]>();
  for (const p of items) by.set(p.date, [...(by.get(p.date) ?? []), p]);
  return [...by.entries()].sort(([a], [b]) => a.localeCompare(b));
}

export function Plaene({ onAsk }: { onAsk: (q: string) => void }): ReactNode {
  const plan = useAsync(() => api.plan());
  const settings = useAsync(() => api.settings());
  const [err, setErr] = useState("");
  if (plan.error && !plan.data) return <ErrorBox error={plan.error} onRetry={plan.reload} />;
  if (!plan.data) return <Loading />;
  const items = plan.data;
  const done = items.filter((p) => p.done).length;
  const todayKey = new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Berlin" });

  const toggle = async (p: PlanItem): Promise<void> => {
    try {
      const n = await api.setPlanDone(p.id, !p.done);
      plan.set(items.map((x) => (x.id === n.id ? n : x)));
      setErr("");
    } catch (e) {
      setErr(errorMessage(e));
    }
  };
  const remove = async (p: PlanItem): Promise<void> => {
    try {
      await api.deletePlan(p.id);
      plan.set(items.filter((x) => x.id !== p.id));
      setErr("");
    } catch (e) {
      setErr(errorMessage(e));
    }
  };

  return (
    <>
      <div>
        <div className="lbl">{settings.data?.goal || "Kein Ziel gesetzt"}</div>
        <h1>Pläne</h1>
      </div>
      <section className="g card">
        <div className="row sp" style={{ fontSize: 14 }}>
          <span>Erledigt</span>
          <span>{done} von {items.length}</span>
        </div>
        <div className="bar"><i style={{ width: `${items.length ? (done / items.length) * 100 : 0}%`, background: "var(--teal)" }} /></div>
        <div className="row" style={{ flexWrap: "wrap" }}>
          <Ask onAsk={onAsk} text="Passe meinen Plan an meine aktuellen Daten und meinen Kalender an und speichere ihn.">
            Vom Coach anpassen lassen
          </Ask>
        </div>
        {err && <div className="err" role="alert">{err}</div>}
      </section>
      {items.length === 0 && <p className="lbl" id="plan-empty">Noch kein Plan. Bitte den Coach, einen zu erstellen.</p>}
      {group(items).map(([date, list]) => (
        <section className="g card" key={date}>
          <h2>{fmtDay(date)}{date === todayKey ? " · heute" : ""}</h2>
          {list.map((p) => (
            <div className="row sep" style={{ alignItems: "flex-start", paddingTop: 10 }} key={p.id} data-plan={p.id}>
              <button aria-label={p.done ? "Als offen markieren" : "Als erledigt markieren"} data-done={p.id} onClick={() => void toggle(p)}
                style={{ width: 30, height: 30, flex: "none", borderRadius: "50%", border: "2px solid rgba(255,255,255,.5)", background: p.done ? "var(--teal)" : "transparent", color: "#0A0F1E", fontWeight: 700, cursor: "pointer" }}>
                {p.done ? "✓" : ""}
              </button>
              <div style={{ flex: 1 }}>
                <div style={{ fontWeight: 600, opacity: p.done ? 0.6 : 1 }}>{p.title}</div>
                <div className="lbl">{p.time} · {p.minutes} Min{p.note ? " · " + p.note : ""}</div>
              </div>
              <span className="chip" style={{ background: p.type === "Training" ? "rgba(94,234,212,.18)" : "rgba(165,180,252,.2)" }}>{p.type}</span>
              <button className="iconbtn" aria-label="Löschen" data-del={p.id} onClick={() => void remove(p)}>×</button>
            </div>
          ))}
        </section>
      ))}
    </>
  );
}
