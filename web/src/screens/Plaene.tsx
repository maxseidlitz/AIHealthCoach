import { useState, type ReactNode } from "react";
import { api } from "../api";
import { ErrorBox, Icon, ListCard, Loading, ScreenHead, Tag } from "../components/Common";
import { Confirm } from "../components/Overlay";
import { errorMessage } from "../errors";
import { useAsync } from "../hooks";
import { planDayLabel } from "../labels";
import type { PlanItem } from "../types";

const ADJUST_PROMPT = "Passe meinen Plan an meine aktuellen Daten und meinen Kalender an und speichere ihn.";

function group(items: PlanItem[]): [string, PlanItem[]][] {
  const by = new Map<string, PlanItem[]>();
  for (const p of items) by.set(p.date, [...(by.get(p.date) ?? []), p]);
  return [...by.entries()]
    .sort(([a], [b]) => a.localeCompare(b))
    .map(([d, list]) => [d, [...list].sort((x, y) => x.time.localeCompare(y.time))]);
}

/** Round check button in front of a plan row. */
function CheckCircle({ p, onToggle }: { p: PlanItem; onToggle: () => void }): ReactNode {
  return (
    <button
      type="button"
      aria-label={p.done ? `${p.title}: als offen markieren` : `${p.title}: als erledigt markieren`}
      aria-pressed={p.done}
      data-done={p.id}
      onClick={onToggle}
      style={{
        width: 44,
        height: 44,
        margin: -10,
        padding: 0,
        border: 0,
        background: "none",
        cursor: "pointer",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
      }}
    >
      <span
        style={{
          width: 24,
          height: 24,
          borderRadius: 12,
          border: p.done ? "2px solid var(--teal)" : "2px solid var(--dash)",
          background: p.done ? "var(--teal)" : "transparent",
          color: "var(--bg)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
        }}
      >
        {p.done && <Icon name="check" size={14} strokeWidth={3} />}
      </span>
    </button>
  );
}

export function Plaene({ onAsk }: { onAsk: (q: string) => void }): ReactNode {
  const plan = useAsync(() => api.plan());
  const settings = useAsync(() => api.settings());
  const [err, setErr] = useState("");
  const [edit, setEdit] = useState(false);
  const [pending, setPending] = useState<PlanItem | null>(null);
  if (plan.error && !plan.data) return <ErrorBox error={plan.error} onRetry={plan.reload} />;
  if (!plan.data) return <Loading />;
  const items = plan.data;
  const done = items.filter((p) => p.done).length;
  const today = new Date();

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
      <ScreenHead
        sub={settings.data?.goal || "Deine nächsten Tage"}
        title="Pläne"
        right={
          items.length > 0 ? (
            <button type="button" className="link" id="planEdit" aria-pressed={edit} onClick={() => setEdit((v) => !v)}>
              {edit ? "Fertig" : "Bearbeiten"}
            </button>
          ) : undefined
        }
      />

      <section className="g card" aria-label="Fortschritt">
        <div className="row sp" style={{ fontSize: 14 }}>
          <span style={{ color: "var(--ink2)" }}>Erledigt</span>
          <span className="num">
            {done} von {items.length}
          </span>
        </div>
        <div className="bar" role="progressbar" aria-label="Erledigt" aria-valuemin={0} aria-valuemax={items.length} aria-valuenow={done}>
          <i style={{ width: `${items.length ? (done / items.length) * 100 : 0}%` }} />
        </div>
        <button type="button" className="link" style={{ alignSelf: "flex-start", fontWeight: 600, minHeight: 32 }} onClick={() => onAsk(ADJUST_PROMPT)}>
          Vom Coach anpassen lassen →
        </button>
        {err && (
          <div className="err" role="alert">
            {err}
          </div>
        )}
      </section>

      {items.length === 0 && (
        <p className="lbl" id="plan-empty">
          Noch kein Plan. Bitte den Coach, einen zu erstellen.
        </p>
      )}

      {group(items).map(([date, list]) => (
        <section key={date} style={{ display: "flex", flexDirection: "column", gap: 10 }} aria-label={planDayLabel(date, today)}>
          <div className="mini">{planDayLabel(date, today)}</div>
          <ListCard>
            {list.map((p) => (
              <div className="li" key={p.id} data-plan={p.id} style={{ gridTemplateColumns: "24px 44px minmax(0,1fr) auto", gap: 12, padding: "13px 0" }}>
                <CheckCircle p={p} onToggle={() => void toggle(p)} />
                <div className="t">{p.time}</div>
                <div style={{ opacity: p.done ? 0.6 : 1 }}>
                  <div className="ti" style={{ textDecoration: p.done ? "line-through" : undefined }}>
                    {p.title}
                  </div>
                  <div className="su">
                    {p.minutes} Min{p.note ? " · " + p.note : ""}
                  </div>
                </div>
                <div className="ac">
                  {edit ? (
                    <button type="button" className="iconbtn" aria-label={`${p.title} löschen`} data-del={p.id} onClick={() => setPending(p)} style={{ color: "var(--danger)" }}>
                      <Icon name="trash" size={20} />
                    </button>
                  ) : (
                    <Tag type={p.type} />
                  )}
                </div>
              </div>
            ))}
          </ListCard>
        </section>
      ))}

      {pending && (
        <Confirm
          title="Eintrag löschen?"
          text={`„${pending.title}“ wird aus deinem Plan entfernt.`}
          confirmLabel="Löschen"
          onClose={() => setPending(null)}
          onConfirm={() => {
            const p = pending;
            setPending(null);
            void remove(p);
          }}
        />
      )}
    </>
  );
}
