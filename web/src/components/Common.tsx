import type { ReactNode } from "react";
import { errorMessage } from "../errors";

export function Loading(): ReactNode {
  return <p className="lbl">Lade …</p>;
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry: () => void }): ReactNode {
  return (
    <section className="g card" role="alert">
      <h2>Das hat nicht geklappt</h2>
      <div className="err">{errorMessage(error)}</div>
      <div className="row">
        <button className="btn" onClick={onRetry}>
          Erneut versuchen
        </button>
      </div>
    </section>
  );
}

export function Ask({ text, children, onAsk, ghost = false }: { text: string; children: ReactNode; onAsk: (q: string) => void; ghost?: boolean }): ReactNode {
  return (
    <button className={ghost ? "btn gl" : "btn"} onClick={() => onAsk(text)}>
      {children}
    </button>
  );
}
