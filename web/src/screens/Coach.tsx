import { useEffect, useRef, useState, type ReactNode } from "react";
import { Markdown } from "../markdown";
import type { ChatState } from "../hooks";

const CHIPS = [
  "Erstell mir einen Trainingsplan für die nächsten 7 Tage",
  "Warum schlafe ich schlechter?",
  "Wellness-Plan für die volle Woche",
  "Welche Messung fehlt dir?",
];

export function Coach({ chat }: { chat: ChatState }): ReactNode {
  const [q, setQ] = useState("");
  const end = useRef<HTMLDivElement>(null);
  useEffect(() => {
    end.current?.scrollIntoView?.({ block: "end" });
  }, [chat.messages.length, chat.live]);

  const submit = (e: React.FormEvent): void => {
    e.preventDefault();
    const v = q;
    setQ("");
    void chat.send(v);
  };
  return (
    <>
      <div className="row">
        <div style={{ width: 44, height: 44, borderRadius: "50%", background: "#14B8A6", display: "flex", alignItems: "center", justifyContent: "center", flex: "none" }}>
          <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="#0A0F1E" strokeWidth="2" strokeLinejoin="round" aria-hidden="true">
            <path d="M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9z" />
          </svg>
        </div>
        <div>
          <h1 style={{ fontSize: 24 }}>Coach</h1>
          <div className="lbl">Claude · liest deine Daten über Tools</div>
        </div>
      </div>
      <div id="msgs" style={{ display: "flex", flexDirection: "column", gap: 10, minHeight: 200 }} aria-live="polite">
        {chat.messages.length === 0 && chat.live === null && (
          <div className="msg ai g">
            Hi. Ich lese Schlaf, HRV, Ruhepuls, Workouts, Termine und Check-ins über Tools. Frag mich etwas oder lass dir einen Plan bauen – Pläne landen direkt im Tab „Pläne“.
          </div>
        )}
        {chat.messages.map((m, i) =>
          m.role === "user" ? (
            <div key={i} className="msg me">{m.content}</div>
          ) : (
            <div key={i} className="msg ai g"><Markdown text={m.content} /></div>
          ),
        )}
        {chat.live !== null && (
          <div className="msg ai g" id="live">
            {chat.live ? <Markdown text={chat.live} /> : "Coach denkt …"}
          </div>
        )}
        <div ref={end} />
      </div>
      <div className="seg" id="chips">
        {CHIPS.map((c) => (
          <button key={c} disabled={chat.busy} onClick={() => void chat.send(c)}>
            {c}
          </button>
        ))}
      </div>
      <form id="f" className="g row" onSubmit={submit} style={{ padding: "6px 6px 6px 14px", borderRadius: 28, position: "sticky", bottom: 96 }}>
        <label htmlFor="q" className="sr">Nachricht</label>
        <input id="q" autoComplete="off" maxLength={2000} placeholder="Frag deinen Coach …" value={q} onChange={(e) => setQ(e.target.value)} style={{ border: 0, background: "transparent", padding: "8px 0" }} />
        <button className="btn" style={{ width: 44, padding: 0 }} aria-label="Senden" disabled={chat.busy || !q.trim()}>
          ↑
        </button>
      </form>
      <div id="cstat" className="lbl" aria-live="polite">{chat.busy && chat.tool ? "Liest: " + chat.tool : ""}</div>
      {chat.notice && <div className="err" role="alert" id="cerr">{chat.notice}</div>}
    </>
  );
}
