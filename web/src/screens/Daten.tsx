import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import { ErrorBox, Loading } from "../components/Common";
import { Confirm, Dialog } from "../components/Overlay";
import { DELETE_PHRASE, EXPORT_URL, deleteError, isDeleteConfirmed } from "../deletion";
import { errorMessage } from "../errors";
import { fmtDateTime, fmtNum } from "../format";
import { useAsync, type ChatState } from "../hooks";
import { currentPushState, disablePush, enablePush, type PushState } from "../push";
import { DEFAULT_QUIET_HOURS, pushTestError, pushTestMessage, validateQuietHours } from "../quiet";
import type { MemoryItem, QuietHours, Settings } from "../types";

function Share({ s, onChange }: { s: Settings; onChange: (s: Settings) => void }): ReactNode {
  const [goal, setGoal] = useState(s.goal);
  const [err, setErr] = useState("");
  // Optimistic update: show the change at once, roll back if the server rejects it.
  const put = async (p: Parameters<typeof api.putSettings>[0]): Promise<void> => {
    const prev = s;
    onChange({ ...s, ...p });
    try {
      onChange(await api.putSettings(p));
      setErr("");
    } catch (e) {
      onChange(prev);
      if ("goal" in p) setGoal(prev.goal);
      setErr(errorMessage(e));
    }
  };
  return (
    <section className="g card">
      <h2>Freigabe an die KI</h2>
      <label className="row sp" style={{ cursor: "pointer" }}>
        <span style={{ fontSize: 15 }}>
          Tagesdaten an den Coach geben
          <br />
          <span className="lbl">Aus: Coach sieht nur Zusammenfassungen</span>
        </span>
        <input type="checkbox" id="share" checked={s.share_daily_data} onChange={(e) => void put({ share_daily_data: e.target.checked })} />
      </label>
      <label className="lbl" htmlFor="goal">Dein Ziel</label>
      <input id="goal" value={goal} maxLength={120} onChange={(e) => setGoal(e.target.value)} onBlur={() => { if (goal !== s.goal) void put({ goal }); }} />
      <label className="row sp" style={{ cursor: "pointer" }}>
        <span style={{ fontSize: 15 }}>Demo-Messung (10 s statt 60 s)</span>
        <input type="checkbox" id="demo" checked={s.demo_measure} onChange={(e) => void put({ demo_measure: e.target.checked })} />
      </label>
      <div className="lbl">KI-Aufrufe heute: {s.llm_calls_today} von {s.llm_daily_limit}</div>
      {err && <div className="err" role="alert">{err}</div>}
    </section>
  );
}

function QuietHoursCard({ s, onChange }: { s: Settings; onChange: (s: Settings) => void }): ReactNode {
  const saved = s.quiet_hours ?? DEFAULT_QUIET_HOURS;
  const [q, setQ] = useState<QuietHours>(saved);
  const [err, setErr] = useState("");
  const edit = async (next: QuietHours): Promise<void> => {
    setQ(next);
    const bad = validateQuietHours(next);
    if (bad) {
      setErr(bad);
      return;
    }
    setErr("");
    const prev = s;
    onChange({ ...s, quiet_hours: next }); // optimistic
    try {
      onChange(await api.putSettings({ quiet_hours: next }));
    } catch (e) {
      onChange(prev);
      setQ(prev.quiet_hours ?? DEFAULT_QUIET_HOURS);
      setErr(errorMessage(e));
    }
  };
  return (
    <section className="g card" id="quiet">
      <h2>Ruhezeit</h2>
      <div className="lbl">In dieser Zeit sendet Baseline keine Push-Benachrichtigungen.</div>
      <div className="row" style={{ flexWrap: "wrap" }}>
        <label className="lbl" htmlFor="quietStart">Von</label>
        <input type="time" id="quietStart" value={q.start} onChange={(e) => void edit({ ...q, start: e.target.value })} />
        <label className="lbl" htmlFor="quietEnd">Bis</label>
        <input type="time" id="quietEnd" value={q.end} onChange={(e) => void edit({ ...q, end: e.target.value })} />
      </div>
      {err && <div className="err" role="alert">{err}</div>}
    </section>
  );
}

function MemoryRow({ item, onSaved, onDeleted }: { item: MemoryItem; onSaved: () => void; onDeleted: () => void }): ReactNode {
  const [v, setV] = useState(item.value);
  const [err, setErr] = useState("");
  useEffect(() => setV(item.value), [item.value]);
  const save = async (): Promise<void> => {
    if (v === item.value || !v.trim()) return;
    try {
      await api.putMemory(item.key, v);
      setErr("");
      onSaved();
    } catch (e) {
      setErr(errorMessage(e));
    }
  };
  const del = async (): Promise<void> => {
    try {
      await api.deleteMemory(item.key);
      onDeleted();
    } catch (e) {
      setErr(errorMessage(e));
    }
  };
  return (
    <div className="mem">
      <label className="lbl" htmlFor={"mem-" + item.key}>{item.key}</label>
      <div className="mem-row">
        <input id={"mem-" + item.key} value={v} maxLength={500} onChange={(e) => setV(e.target.value)} onBlur={() => void save()} />
        <button className="iconbtn" aria-label={`${item.key} löschen`} data-memdel={item.key} onClick={() => void del()}>×</button>
      </div>
      {err && <div className="err" role="alert">{err}</div>}
    </div>
  );
}

function PushCard(): ReactNode {
  const [state, setState] = useState<PushState | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [test, setTest] = useState<{ kind: "ok" | "warn"; text: string } | null>(null);
  useEffect(() => {
    void currentPushState().then(setState);
  }, []);
  const toggle = async (): Promise<void> => {
    setBusy(true);
    setErr("");
    try {
      setState(state === "on" ? await disablePush() : await enablePush());
    } catch (e) {
      setErr(errorMessage(e));
    }
    setBusy(false);
  };
  const sendTest = async (): Promise<void> => {
    setBusy(true);
    setErr("");
    setTest(null);
    try {
      setTest(pushTestMessage(await api.pushTest()));
    } catch (e) {
      setErr(pushTestError(e));
    }
    setBusy(false);
  };
  const hint: Partial<Record<PushState, string>> = {
    "ios-install": "Auf dem iPhone und iPad funktionieren Push-Benachrichtigungen nur für Web-Apps, die auf dem Homescreen installiert sind: In Safari „Teilen“ → „Zum Home-Bildschirm“, dann die App von dort öffnen.",
    unsupported: "Dieser Browser unterstützt keine Web-Push-Benachrichtigungen.",
    denied: "Benachrichtigungen sind für diese App blockiert. Erlaube sie in den System- oder Browser-Einstellungen.",
    unconfigured: "Push ist auf dem Server noch nicht eingerichtet (VAPID-Schlüssel fehlen).",
  };
  return (
    <section className="g card" id="push">
      <h2>Benachrichtigungen</h2>
      <div className="lbl">Briefing, Health-Checks und Hinweise des Coachs als Push. Nur für auf dem Homescreen installierte PWAs auf iOS.</div>
      {state && hint[state] && <div style={{ fontSize: 14, color: "var(--amber)" }}>{hint[state]}</div>}
      {(state === "off" || state === "on") && (
        <div className="row">
          <button className={state === "on" ? "btn gl" : "btn"} id="pushBtn" disabled={busy} onClick={() => void toggle()}>
            {state === "on" ? "Push ausschalten" : "Push aktivieren"}
          </button>
        </div>
      )}
      {state === "on" && <div className="ok">Push ist aktiv.</div>}
      {state === "on" && (
        <div className="row">
          <button className="btn gl" id="pushTest" disabled={busy} onClick={() => void sendTest()}>Test-Push senden</button>
        </div>
      )}
      {test && (
        <div className={test.kind === "ok" ? "ok" : undefined} style={test.kind === "warn" ? { fontSize: 14, color: "var(--amber)" } : undefined} role="status">
          {test.text}
        </div>
      )}
      {err && <div className="err" role="alert">{err}</div>}
    </section>
  );
}

/** Dialog that asks for the exact phrase before everything is deleted (ADR 0007). */
function DeleteAllDialog({ onDone, onClose }: { onDone: () => void; onClose: () => void }): ReactNode {
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState("");
  const run = async (): Promise<void> => {
    if (!isDeleteConfirmed(text)) return;
    setBusy(true);
    setErr("");
    try {
      await api.deleteAllData();
      onDone();
    } catch (e) {
      setErr(deleteError(e));
      setBusy(false);
    }
  };
  return (
    <Dialog titleId="delT" onClose={onClose}>
      <h1 id="delT" style={{ fontSize: 22 }}>Alle Daten löschen?</h1>
      <div style={{ fontSize: 14, color: "var(--mut)" }}>
        Alle Gesundheitsdaten, Check-ins, Pläne, Chat, Insights und das Coach-Gedächtnis werden unwiderruflich gelöscht.
        Schalter, Ruhezeiten, KI-Limit und Push-Abos bleiben. Tippe zur Bestätigung <b>{DELETE_PHRASE}</b> ein.
      </div>
      <input id="delConfirm" aria-label="Bestätigung" autoComplete="off" autoCapitalize="characters" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} />
      {err && <div className="err" role="alert">{err}</div>}
      <div className="row" style={{ justifyContent: "center", flexWrap: "wrap" }}>
        <button className="btn danger" id="delGo" disabled={busy || !isDeleteConfirmed(text)} onClick={() => void run()}>Endgültig löschen</button>
        <button className="btn gl" onClick={onClose}>Abbrechen</button>
      </div>
    </Dialog>
  );
}

export function Daten({ chat, onLogout }: { chat: ChatState; onLogout: () => void }): ReactNode {
  const settings = useAsync(() => api.settings());
  const memory = useAsync(() => api.memory());
  const status = useAsync(() => api.status());
  const [confirm, setConfirm] = useState(false);
  const [wipe, setWipe] = useState(false);
  const [wiped, setWiped] = useState(false);

  if (settings.error && !settings.data) return <ErrorBox error={settings.error} onRetry={settings.reload} />;
  if (!settings.data) return <Loading />;

  return (
    <>
      <div>
        <div className="lbl">Quellen, Freigaben, Agent</div>
        <h1>Daten</h1>
      </div>

      <section className="g card">
        <h2>Quellen</h2>
        {status.data?.sources.map((q) => (
          <div className="row sp sep" key={q.id}>
            <div>
              <div style={{ fontWeight: 600 }}>{q.label}</div>
              <div className="lbl">
                {q.last_at ? `zuletzt ${fmtDateTime(q.last_at)}` : "noch keine Daten"} · {fmtNum(q.count, 0)} Datenpunkte
              </div>
            </div>
          </div>
        ))}
        {status.error && !status.data ? <div className="err">Status konnte nicht geladen werden.</div> : null}
      </section>

      <Share s={settings.data} onChange={settings.set} />

      <section className="g card" id="memory">
        <h2>Coach-Gedächtnis</h2>
        {memory.data?.length === 0 && <span className="lbl">Der Coach hat sich noch nichts gemerkt.</span>}
        {memory.data?.map((m) => (
          <MemoryRow key={m.key} item={m} onSaved={memory.reload} onDeleted={memory.reload} />
        ))}
        {memory.error && !memory.data ? <div className="err">Gedächtnis konnte nicht geladen werden.</div> : null}
      </section>

      <PushCard />
      <QuietHoursCard s={settings.data} onChange={settings.set} />

      <section className="g card">
        <h2>Agent-Aktivität</h2>
        {status.data && status.data.agent_log.length === 0 && <span className="lbl">Noch nichts.</span>}
        {status.data?.agent_log.map((l, i) => (
          <div className="row" style={{ fontSize: 14, alignItems: "flex-start" }} key={i}>
            <span className="lbl" style={{ width: 80, flex: "none" }}>{fmtDateTime(l.at)}</span>
            <span>{l.job}: {l.action}{l.detail ? ` · ${l.detail}` : ""}</span>
          </div>
        ))}
      </section>

      <section className="g card">
        <h2>Konto</h2>
        <div className="row" style={{ flexWrap: "wrap" }}>
          <button className="btn gl" id="clearChat" onClick={() => setConfirm(true)}>Chat leeren</button>
          <button className="btn gl" id="logout" onClick={onLogout}>Abmelden</button>
        </div>
      </section>

      <section className="g card" id="export">
        <h2>Export</h2>
        <div className="lbl">Alle deine Daten als ZIP mit einer JSON-Datei je Tabelle (ohne Push-Schlüssel und Rohdaten-Bodies).</div>
        <div className="row">
          <a className="btn gl" id="exportBtn" href={EXPORT_URL} download style={{ display: "inline-flex", alignItems: "center", textDecoration: "none" }}>Daten exportieren</a>
        </div>
      </section>

      <section className="g card danger-zone" id="danger">
        <h2>Gefahrenbereich</h2>
        <div className="lbl">Löscht alle Daten auf dem Server. Exportiere sie vorher, wenn du sie behalten willst.</div>
        {wiped && <div className="ok" role="status">Alle Daten gelöscht.</div>}
        <div className="row">
          <button className="btn danger" id="wipeBtn" onClick={() => setWipe(true)}>Alle Daten löschen</button>
        </div>
      </section>

      {wipe && (
        <DeleteAllDialog
          onClose={() => setWipe(false)}
          onDone={() => {
            setWipe(false);
            setWiped(true);
            settings.reload();
            memory.reload();
            status.reload();
            void chat.reloadHistory();
          }}
        />
      )}

      {confirm && (
        <Confirm
          title="Chat leeren?"
          text="Der gesamte Chatverlauf wird gelöscht. Das Gedächtnis des Coachs bleibt erhalten."
          confirmLabel="Chat leeren"
          onClose={() => setConfirm(false)}
          onConfirm={() => {
            setConfirm(false);
            void chat.clear();
          }}
        />
      )}
    </>
  );
}
