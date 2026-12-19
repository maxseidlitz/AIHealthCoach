import { useEffect, useState, type ReactNode } from "react";
import { api } from "../api";
import { Dot, ErrorBox, Icon, ListCard, ListRow, Loading, ScreenHead, Section } from "../components/Common";
import { Confirm, Dialog } from "../components/Overlay";
import { DELETE_PHRASE, EXPORT_URL, deleteError, isDeleteConfirmed } from "../deletion";
import { errorMessage } from "../errors";
import { fmtNum, fmtTime } from "../format";
import { useAsync, type ChatState } from "../hooks";
import { agentLogLabel, berlinYmd, fallbackLabel, reasonLabel, relativeTime } from "../labels";
import { currentPushState, disablePush, enablePush, type PushState } from "../push";
import { DEFAULT_QUIET_HOURS, pushTestError, pushTestMessage, validateQuietHours } from "../quiet";
import type { AgentLogEntry, MemoryItem, QuietHours, Settings, SourceStatus } from "../types";

type PutSettings = Parameters<typeof api.putSettings>[0];

/** Entries shown in "Was der Coach getan hat" before "Alle" is tapped. */
const LOG_PREVIEW = 5;
/** A source counts as active when it delivered within this window. */
const ACTIVE_MS = 48 * 3_600_000;

const SOURCE_DESC: Readonly<Record<SourceStatus["id"], string>> = {
  hae: "Apple Health, automatisch",
  calendar: "CalDAV",
  checkins: "Stress und Energie",
  mcp: "MCP-Zugriffe",
};

/** Switch button (role="switch"); its accessible name comes from the row title. */
function Switch({ id, on, labelledBy, disabled, onToggle }: { id?: string; on: boolean; labelledBy: string; disabled?: boolean; onToggle: () => void }): ReactNode {
  return (
    <button
      type="button"
      role="switch"
      className="switch"
      id={id}
      aria-checked={on}
      aria-labelledby={labelledBy}
      disabled={disabled}
      onClick={onToggle}
      style={disabled ? { opacity: 0.5, cursor: "default" } : undefined}
    />
  );
}

/** Row with title, optional sub line and a switch on the right. */
function SwitchRow({
  id,
  title,
  sub,
  on,
  disabled,
  onToggle,
}: {
  id: string;
  title: string;
  sub?: ReactNode;
  on: boolean;
  disabled?: boolean;
  onToggle: () => void;
}): ReactNode {
  return (
    <ListRow
      title={<span id={id + "-l"}>{title}</span>}
      sub={sub}
      trailing={<Switch id={id} on={on} labelledBy={id + "-l"} disabled={disabled} onToggle={onToggle} />}
    />
  );
}

function sourceState(q: SourceStatus, now: number): { tone: "on" | "warn" | "off"; text: string } {
  if (!q.last_at) return { tone: "off", text: "keine Daten" };
  if (q.id === "checkins") return { tone: "off", text: "manuell" };
  const age = now - new Date(q.last_at).getTime();
  return age <= ACTIVE_MS ? { tone: "on", text: "aktiv" } : { tone: "warn", text: "veraltet" };
}

function SourceRow({ q }: { q: SourceStatus }): ReactNode {
  const st = sourceState(q, Date.now());
  const rel = relativeTime(q.last_at);
  const when = !q.last_at ? "noch keine Daten" : /^(vor|gerade)/.test(rel) ? rel : `zuletzt ${rel}`;
  const color = st.tone === "on" ? "var(--teal)" : st.tone === "warn" ? "var(--amber)" : "var(--mut)";
  return (
    <ListRow
      title={q.label}
      sub={
        <>
          {SOURCE_DESC[q.id] ?? fallbackLabel(q.id)} · {when}
          {q.count > 0 && (
            <>
              {" · "}
              <span className="num">{fmtNum(q.count, 0)}</span> Einträge
            </>
          )}
        </>
      }
      trailing={
        <span className="row" style={{ gap: 6, fontSize: 13, color }} data-source={q.id}>
          <Dot tone={st.tone} />
          {st.text}
        </span>
      }
    />
  );
}

/** Only the `reason` of a JSON detail is shown (as a German label); other keys stay internal. */
function logReason(detail: string | null): string {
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

function LogRow({ l, today }: { l: AgentLogEntry; today: string }): ReactNode {
  const day = l.at && berlinYmd(new Date(l.at)) !== today ? relativeTime(l.at) : "";
  const sub = [day, logReason(l.detail)].filter(Boolean).join(" · ");
  return <ListRow time={fmtTime(l.at)} title={agentLogLabel(l.job, l.action)} sub={sub || undefined} />;
}

function CoachCard({ s, onChange, onClearChat }: { s: Settings; onChange: (s: Settings) => void; onClearChat: () => void }): ReactNode {
  const [goal, setGoal] = useState(s.goal);
  const [err, setErr] = useState("");
  useEffect(() => setGoal(s.goal), [s.goal]);
  // Optimistic update: show the change at once, roll back if the server rejects it.
  const put = async (p: PutSettings): Promise<void> => {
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
    <ListCard>
      <SwitchRow
        id="share"
        title="Tagesdaten an den Coach geben"
        sub="Aus: Coach sieht nur Zusammenfassungen"
        on={s.share_daily_data}
        onToggle={() => void put({ share_daily_data: !s.share_daily_data })}
      />
      <div style={{ padding: "14px 0", borderBottom: "1px solid var(--line)", display: "flex", flexDirection: "column", gap: 8 }}>
        <label htmlFor="goal" style={{ fontWeight: 500 }}>
          Dein Ziel
        </label>
        <input
          id="goal"
          value={goal}
          maxLength={120}
          placeholder="z. B. Halbmarathon im Frühjahr"
          onChange={(e) => setGoal(e.target.value)}
          onBlur={() => {
            if (goal !== s.goal) void put({ goal });
          }}
        />
      </div>
      <SwitchRow id="demo" title="Demo-Messung" sub="Health-Check mit 10 s statt 60 s" on={s.demo_measure} onToggle={() => void put({ demo_measure: !s.demo_measure })} />
      <ListRow
        title="KI-Anfragen heute"
        sub="Tageslimit des Coachs"
        trailing={
          <span className="num" id="llmUse" style={{ fontSize: 14, color: "var(--ink2)" }}>
            {s.llm_calls_today} von {s.llm_daily_limit}
          </span>
        }
      />
      <ListRow
        title="Chatverlauf"
        sub="Das Gedächtnis bleibt erhalten"
        trailing={
          <button type="button" className="btn gl sm" id="clearChat" onClick={onClearChat}>
            Chat leeren
          </button>
        }
      />
      {err && (
        <div className="err" role="alert" style={{ paddingBottom: 14 }}>
          {err}
        </div>
      )}
    </ListCard>
  );
}

function MemoryRow({ item, onSaved, onDeleted }: { item: MemoryItem; onSaved: () => void; onDeleted: () => void }): ReactNode {
  const [v, setV] = useState(item.value);
  const [err, setErr] = useState("");
  useEffect(() => setV(item.value), [item.value]);
  const name = fallbackLabel(item.key);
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
    <div className="mem" style={{ padding: "12px 0", borderBottom: "1px solid var(--line)" }}>
      <label className="lbl" htmlFor={"mem-" + item.key}>
        {name}
      </label>
      <div className="mem-row">
        <input id={"mem-" + item.key} value={v} maxLength={500} onChange={(e) => setV(e.target.value)} onBlur={() => void save()} />
        <button type="button" className="iconbtn" aria-label={`${name} löschen`} data-memdel={item.key} onClick={() => void del()}>
          <Icon name="trash" size={18} />
        </button>
      </div>
      {err && (
        <div className="err" role="alert">
          {err}
        </div>
      )}
    </div>
  );
}

function MemoryCard({ items, error, reload }: { items: MemoryItem[] | null; error: unknown; reload: () => void }): ReactNode {
  return (
    <div className="g card" id="memory" style={{ gap: 0, paddingBottom: 4 }}>
      <div className="mini">Gedächtnis des Coachs</div>
      {items?.length === 0 && (
        <div className="lbl" style={{ padding: "10px 0 12px" }}>
          Der Coach hat sich noch nichts gemerkt.
        </div>
      )}
      {items?.map((m) => <MemoryRow key={m.key} item={m} onSaved={reload} onDeleted={reload} />)}
      {error && !items ? <div className="err" style={{ padding: "10px 0 12px" }}>Gedächtnis konnte nicht geladen werden.</div> : null}
    </div>
  );
}

const PUSH_HINT: Partial<Record<PushState, string>> = {
  "ios-install":
    "Auf iPhone und iPad gibt es Push nur für Web-Apps auf dem Home-Bildschirm: In Safari „Teilen“ → „Zum Home-Bildschirm“, dann die App von dort öffnen.",
  unsupported: "Dieser Browser unterstützt keine Web-Push-Benachrichtigungen.",
  denied: "Benachrichtigungen sind für diese App blockiert. Erlaube sie in den System- oder Browser-Einstellungen.",
  unconfigured: "Push ist auf dem Server noch nicht eingerichtet.",
};

function PushCard({ s, onChange }: { s: Settings; onChange: (s: Settings) => void }): ReactNode {
  const [state, setState] = useState<PushState | null>(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const [test, setTest] = useState<{ kind: "ok" | "warn"; text: string } | null>(null);
  const saved = s.quiet_hours ?? DEFAULT_QUIET_HOURS;
  const [q, setQ] = useState<QuietHours>(saved);
  const [qErr, setQErr] = useState("");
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
  const editQuiet = async (next: QuietHours): Promise<void> => {
    setQ(next);
    const bad = validateQuietHours(next);
    if (bad) {
      setQErr(bad);
      return;
    }
    setQErr("");
    const prev = s;
    onChange({ ...s, quiet_hours: next }); // optimistic
    try {
      onChange(await api.putSettings({ quiet_hours: next }));
    } catch (e) {
      onChange(prev);
      setQ(prev.quiet_hours ?? DEFAULT_QUIET_HOURS);
      setQErr(errorMessage(e));
    }
  };
  const usable = state === "on" || state === "off";
  const hint = state ? PUSH_HINT[state] : undefined;

  return (
    <ListCard>
      <SwitchRow
        id="pushBtn"
        title="Push auf diesem Gerät"
        sub="Briefing, Health-Checks und Hinweise des Coachs"
        on={state === "on"}
        disabled={busy || !usable}
        onToggle={() => void toggle()}
      />
      {(hint || state === "on" || test || err) && (
        <div style={{ padding: "12px 0", borderBottom: "1px solid var(--line)", display: "flex", flexDirection: "column", gap: 10 }}>
          {hint && <div style={{ fontSize: 14, color: "var(--amber)" }}>{hint}</div>}
          {state === "on" && (
            <div className="row sp">
              <span className="ok">Push ist aktiv.</span>
              <button type="button" className="btn gl sm" id="pushTest" disabled={busy} onClick={() => void sendTest()}>
                Test-Push senden
              </button>
            </div>
          )}
          {test && (
            <div className={test.kind === "ok" ? "ok" : undefined} style={test.kind === "warn" ? { fontSize: 14, color: "var(--amber)" } : undefined} role="status">
              {test.text}
            </div>
          )}
          {err && (
            <div className="err" role="alert">
              {err}
            </div>
          )}
        </div>
      )}
      <div id="quiet" style={{ padding: "12px 0 14px", display: "flex", flexDirection: "column", gap: 8 }}>
        <div style={{ fontWeight: 500 }}>Ruhezeit</div>
        <div className="row" style={{ gap: 8 }}>
          <label className="lbl" htmlFor="quietStart" style={{ flex: "none" }}>
            Von
          </label>
          <input type="time" id="quietStart" value={q.start} style={{ flex: 1 }} onChange={(e) => void editQuiet({ ...q, start: e.target.value })} />
          <label className="lbl" htmlFor="quietEnd" style={{ flex: "none" }}>
            Bis
          </label>
          <input type="time" id="quietEnd" value={q.end} style={{ flex: 1 }} onChange={(e) => void editQuiet({ ...q, end: e.target.value })} />
        </div>
        {qErr && (
          <div className="err" role="alert">
            {qErr}
          </div>
        )}
      </div>
    </ListCard>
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
      <h1 id="delT">Alle Daten löschen?</h1>
      <div className="txt">
        Alle Gesundheitsdaten, Check-ins, Pläne, Chat, Insights und das Coach-Gedächtnis werden unwiderruflich gelöscht. Schalter, Ruhezeiten,
        KI-Limit und Push-Abos bleiben. Exportiere vorher, wenn du die Daten behalten willst. Tippe zur Bestätigung <b>{DELETE_PHRASE}</b> ein.
      </div>
      <input id="delConfirm" aria-label="Bestätigung" autoComplete="off" autoCapitalize="characters" spellCheck={false} value={text} onChange={(e) => setText(e.target.value)} />
      {err && (
        <div className="err" role="alert">
          {err}
        </div>
      )}
      <div className="row" style={{ justifyContent: "center", flexWrap: "wrap" }}>
        <button className="btn danger" id="delGo" disabled={busy || !isDeleteConfirmed(text)} onClick={() => void run()}>
          Endgültig löschen
        </button>
        <button className="btn gl" onClick={onClose}>
          Abbrechen
        </button>
      </div>
    </Dialog>
  );
}

const fullWidth = { width: "100%", display: "flex", alignItems: "center", justifyContent: "center", textDecoration: "none", fontWeight: 500 } as const;

export function Daten({ chat, onLogout }: { chat: ChatState; onLogout: () => void }): ReactNode {
  const settings = useAsync(() => api.settings());
  const memory = useAsync(() => api.memory());
  const status = useAsync(() => api.status());
  const [confirm, setConfirm] = useState(false);
  const [wipe, setWipe] = useState(false);
  const [wiped, setWiped] = useState(false);
  const [allLog, setAllLog] = useState(false);

  if (settings.error && !settings.data) return <ErrorBox error={settings.error} onRetry={settings.reload} />;
  if (!settings.data) return <Loading />;

  const log = status.data?.agent_log ?? [];
  const today = berlinYmd(new Date());

  return (
    <>
      <ScreenHead sub="Quellen und Verlauf" title="Daten" />

      <Section title="Quellen" id="sources">
        <ListCard>
          {status.data?.sources.map((q) => <SourceRow key={q.id} q={q} />)}
          {status.error && !status.data ? (
            <div className="err" style={{ padding: "14px 0" }}>
              Status konnte nicht geladen werden.
            </div>
          ) : null}
          {!status.data && !status.error ? (
            <div className="lbl" style={{ padding: "14px 0" }}>
              Lade …
            </div>
          ) : null}
        </ListCard>
      </Section>

      <Section title="Benachrichtigungen" id="push">
        <PushCard s={settings.data} onChange={settings.set} />
      </Section>

      <Section title="Coach" id="coach">
        <CoachCard s={settings.data} onChange={settings.set} onClearChat={() => setConfirm(true)} />
        <MemoryCard items={memory.data} error={memory.error} reload={memory.reload} />
      </Section>

      <Section
        title="Was der Coach getan hat"
        id="agentlog"
        action={log.length > LOG_PREVIEW ? { label: allLog ? "Weniger" : "Alle", onClick: () => setAllLog((v) => !v), id: "logAll" } : undefined}
      >
        <ListCard>
          {status.data && log.length === 0 && (
            <div className="lbl" style={{ padding: "14px 0" }}>
              Noch nichts.
            </div>
          )}
          {(allLog ? log : log.slice(0, LOG_PREVIEW)).map((l, i) => (
            <LogRow key={i} l={l} today={today} />
          ))}
        </ListCard>
      </Section>

      <section id="export" style={{ display: "flex", flexDirection: "column", gap: 10 }} aria-label="Konto und Export">
        {wiped && (
          <div className="ok" role="status">
            Alle Daten gelöscht.
          </div>
        )}
        <a className="btn gl" id="exportBtn" href={EXPORT_URL} download style={fullWidth}>
          Daten exportieren
        </a>
        <button type="button" className="btn gl" id="logout" style={fullWidth} onClick={onLogout}>
          Abmelden
        </button>
        <button type="button" className="btn danger" id="wipeBtn" style={fullWidth} onClick={() => setWipe(true)}>
          Daten löschen …
        </button>
        <div className="lbl">Export: ZIP mit einer JSON-Datei je Tabelle (ohne Push-Schlüssel und Rohdaten).</div>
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
