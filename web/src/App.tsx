import { useCallback, useEffect, useState, type ReactNode } from "react";
import { api, setUnauthorizedHandler } from "./api";
import { Daten } from "./screens/Daten";
import { Coach } from "./screens/Coach";
import { Heute } from "./screens/Heute";
import { Login } from "./screens/Login";
import { Plaene } from "./screens/Plaene";
import { Trends } from "./screens/Trends";
import { useChat, useHashView, type View } from "./hooks";

// Tab icons as in docs/design/2026-12-redesign/*.html.
const ICONS: Record<View, ReactNode> = {
  heute: <path d="M3 10.5 12 3l9 7.5V20a1 1 0 0 1-1 1h-5v-6H9v6H4a1 1 0 0 1-1-1z" />,
  trends: <path d="M4 20V10M10 20V4M16 20v-7M22 20H2" />,
  coach: <path d="M21 12a8 8 0 0 1-11.6 7.1L4 20.5l1.4-4.9A8 8 0 1 1 21 12z" />,
  plaene: (
    <>
      <rect x="3" y="5" width="18" height="16" rx="2" />
      <path d="M3 10h18M8 3v4M16 3v4" />
    </>
  ),
  daten: (
    <>
      <ellipse cx="12" cy="5" rx="8" ry="3" />
      <path d="M4 5v14c0 1.7 3.6 3 8 3s8-1.3 8-3V5M4 12c0 1.7 3.6 3 8 3s8-1.3 8-3" />
    </>
  ),
};
const LABELS: Record<View, string> = { heute: "Heute", trends: "Trends", coach: "Coach", plaene: "Pläne", daten: "Daten" };

function Shell({ onLogout }: { onLogout: () => void }): ReactNode {
  const [view, go] = useHashView();
  const chat = useChat();
  const { reloadHistory, send } = chat;
  useEffect(() => {
    void reloadHistory();
  }, [reloadHistory]);

  const ask = useCallback(
    (q: string) => {
      go("coach");
      void send(q);
    },
    [go, send],
  );

  return (
    <>
      <main className="app" id="app">
        {view === "heute" && <Heute />}
        {view === "trends" && <Trends onAsk={ask} />}
        {view === "coach" && <Coach chat={chat} />}
        {view === "plaene" && <Plaene onAsk={ask} />}
        {view === "daten" && <Daten chat={chat} onLogout={onLogout} />}
      </main>
      <nav className="tabs" id="tabs" aria-label="Navigation">
        {(Object.keys(LABELS) as View[]).map((v) => (
          <button key={v} data-v={v} className={v === view ? "on" : ""} aria-current={v === view ? "page" : undefined} onClick={() => go(v)}>
            <svg width="22" height="22" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
              {ICONS[v]}
            </svg>
            {LABELS[v]}
          </button>
        ))}
      </nav>
    </>
  );
}

export function App(): ReactNode {
  const [auth, setAuth] = useState<"checking" | "in" | "out">("checking");
  // Changing `epoch` remounts the shell, so no data of a previous session survives a logout.
  const [epoch, setEpoch] = useState(0);

  useEffect(() => {
    setUnauthorizedHandler(() => setAuth("out"));
    api.session().then(
      () => setAuth("in"),
      () => setAuth("out"),
    );
    return () => setUnauthorizedHandler(null);
  }, []);

  const logout = useCallback(() => {
    void api.logout().catch(() => undefined).finally(() => setAuth("out"));
  }, []);

  return (
    <>
      {auth === "checking" && <p className="lbl" role="status" style={{ padding: 20 }}>Lade …</p>}
      {auth === "out" && (
        <Login
          onDone={() => {
            setEpoch((e) => e + 1);
            setAuth("in");
          }}
        />
      )}
      {auth === "in" && <Shell key={epoch} onLogout={logout} />}
    </>
  );
}
