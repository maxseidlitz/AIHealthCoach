import { useState, type ReactNode } from "react";
import { ApiError, api } from "../api";
import { Icon } from "../components/Common";

export function loginErrorMessage(e: unknown): string {
  if (e instanceof ApiError) {
    if (e.status === 401) return "Passwort falsch.";
    if (e.status === 429) return "Zu viele Fehlversuche. Bitte in 15 Minuten erneut versuchen.";
    if (e.status === 503) return "Login ist auf dem Server nicht eingerichtet (APP_PASSWORD_HASH und SESSION_SECRET).";
    return `Der Server meldet einen Fehler (${e.status}).`;
  }
  return "Keine Verbindung zum Server.";
}

export function Login({ onDone }: { onDone: () => void }): ReactNode {
  const [pw, setPw] = useState("");
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const submit = async (e: React.FormEvent): Promise<void> => {
    e.preventDefault();
    if (!pw || busy) return;
    setBusy(true);
    setErr("");
    try {
      await api.login(pw);
      setPw("");
      onDone();
    } catch (x) {
      setErr(loginErrorMessage(x));
    }
    setBusy(false);
  };
  return (
    <div className="login">
      <form className="g card" onSubmit={(e) => void submit(e)} aria-labelledby="lt">
        <div className="brand">
          <span className="mark">
            <Icon name="activity" size={18} />
          </span>
          Baseline Health-Coach
        </div>
        <h1 id="lt">Anmelden</h1>
        <label className="mini" htmlFor="pw">Passwort</label>
        <input id="pw" type="password" autoComplete="current-password" value={pw} onChange={(e) => setPw(e.target.value)} autoFocus />
        {err && <div className="err" role="alert" id="login-err">{err}</div>}
        <button className="btn" id="login-btn" disabled={busy || !pw}>Anmelden</button>
      </form>
    </div>
  );
}
