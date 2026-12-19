import { useEffect, useRef, useState, type ReactNode } from "react";
import { api } from "../api";
import { Icon, ScreenHead } from "../components/Common";
import { useAsync, type ChatState } from "../hooks";
import { toolLabel } from "../labels";
import { Markdown } from "../markdown";

/** Suggestion chips: short label, full question sent to the coach. */
const CHIPS: readonly { label: string; q: string }[] = [
  { label: "Wie war meine Woche?", q: "Wie war meine Woche?" },
  { label: "Trainingsplan für 7 Tage", q: "Erstell mir einen Trainingsplan für die nächsten 7 Tage" },
  { label: "Warum schlafe ich schlechter?", q: "Warum schlafe ich schlechter?" },
  { label: "Wellness-Plan", q: "Wellness-Plan für die volle Woche" },
  { label: "Welche Messung fehlt?", q: "Welche Messung fehlt dir?" },
];

/** Grey status line with a clock icon, e.g. "Liest: Tageswerte". */
function ToolLine({ prefix, tools, id }: { prefix: string; tools: readonly string[]; id?: string }): ReactNode {
  return (
    <div className="tool" id={id}>
      <Icon name="clock" size={14} />
      <span>
        {prefix}: {tools.map(toolLabel).join(", ")}
      </span>
    </div>
  );
}

export function Coach({ chat }: { chat: ChatState }): ReactNode {
  const [q, setQ] = useState("");
  const end = useRef<HTMLDivElement>(null);
  const settings = useAsync(() => api.settings());
  const reloadSettings = settings.reload;
  // Tools used for the current (or last) answer; reset when a new question starts.
  const [tools, setTools] = useState<string[]>([]);
  const wasBusy = useRef(chat.busy);

  // The chat composer is docked above the tab bar: give the page extra bottom space.
  useEffect(() => {
    const app = document.getElementById("app");
    app?.classList.add("docked");
    return () => app?.classList.remove("docked");
  }, []);

  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [chat.messages.length, chat.live, tools.length]);

  useEffect(() => {
    if (chat.busy && !wasBusy.current) setTools([]);
    // A finished answer changes the request counter.
    if (!chat.busy && wasBusy.current) reloadSettings();
    wasBusy.current = chat.busy;
  }, [chat.busy, reloadSettings]);

  useEffect(() => {
    if (chat.tool) setTools((t) => (t.includes(chat.tool) ? t : [...t, chat.tool]));
  }, [chat.tool]);

  const submit = (e: React.FormEvent): void => {
    e.preventDefault();
    const v = q;
    setQ("");
    void chat.send(v);
  };

  const s = settings.data;
  const sub = s ? `${s.llm_calls_today} von ${s.llm_daily_limit} Anfragen heute` : "Dein Coach";
  const last = chat.messages[chat.messages.length - 1];
  // After an answer, "Hat gelesen: …" sits between the question and the answer.
  const doneToolsBefore = !chat.busy && tools.length > 0 && last?.role === "assistant" ? chat.messages.length - 1 : -1;

  return (
    <>
      <ScreenHead sub={<span id="llmCount" className="num">{sub}</span>} title="Coach" />

      <div className="hscroll" id="chips" role="group" aria-label="Vorschläge">
        {CHIPS.map((c) => (
          <button key={c.label} type="button" disabled={chat.busy} onClick={() => void chat.send(c.q)}>
            {c.label}
          </button>
        ))}
      </div>

      <div id="msgs" style={{ display: "flex", flexDirection: "column", gap: 14 }} aria-live="polite">
        {chat.messages.length === 0 && chat.live === null && (
          <div className="msg ai">
            Hi. Ich lese Schlaf, HRV, Ruhepuls, Workouts, Termine und Check-ins über Tools. Frag mich etwas oder lass dir einen Plan bauen – Pläne landen direkt im Tab „Pläne“.
          </div>
        )}
        {chat.messages.map((m, i) => (
          <MessageItem key={i} role={m.role} content={m.content} toolsBefore={i === doneToolsBefore ? tools : null} />
        ))}
        {chat.live !== null && (
          <>
            {tools.length > 0 && <ToolLine prefix="Liest" tools={tools} id="cstat" />}
            <div className="msg ai" id="live">
              {chat.live ? <Markdown text={chat.live} /> : "Coach denkt …"}
            </div>
          </>
        )}
        {chat.notice && (
          <div className="g card" role="alert" id="cerr" style={{ alignSelf: "stretch" }}>
            <div className="err">{chat.notice}</div>
          </div>
        )}
        <div ref={end} />
      </div>

      <form id="f" className="dock row" onSubmit={submit}>
        <label htmlFor="q" className="sr">
          Nachricht an den Coach
        </label>
        <input
          id="q"
          autoComplete="off"
          maxLength={2000}
          placeholder="Frag deinen Coach …"
          value={q}
          onChange={(e) => setQ(e.target.value)}
          style={{ flex: 1, height: 44, borderRadius: 22, background: "var(--card)", padding: "0 16px" }}
        />
        <button
          className="iconbtn"
          aria-label="Senden"
          disabled={chat.busy || !q.trim()}
          style={{ width: 44, height: 44, borderRadius: 22, background: "var(--teal)", color: "var(--bg)", opacity: chat.busy || !q.trim() ? 0.5 : 1 }}
        >
          <Icon name="send" size={20} strokeWidth={2} />
        </button>
      </form>
    </>
  );
}

function MessageItem({ role, content, toolsBefore }: { role: string; content: string; toolsBefore: readonly string[] | null }): ReactNode {
  if (role === "user") return <div className="msg me">{content}</div>;
  return (
    <>
      {toolsBefore && <ToolLine prefix="Hat gelesen" tools={toolsBefore} />}
      <div className="msg ai">
        <Markdown text={content} />
      </div>
    </>
  );
}
