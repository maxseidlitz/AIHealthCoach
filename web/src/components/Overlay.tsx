import { useEffect, useRef, useState, type ReactNode } from "react";

/** Glass dialog: Escape closes, Tab stays inside, focus returns to the opener. */
export function Dialog({
  titleId,
  onClose,
  children,
}: {
  titleId: string;
  onClose: () => void;
  children: ReactNode;
}): ReactNode {
  const box = useRef<HTMLDivElement>(null);
  const closeRef = useRef(onClose);
  closeRef.current = onClose;
  useEffect(() => {
    const opener = document.activeElement as HTMLElement | null;
    const first = box.current?.querySelector<HTMLElement>("button, [href], input");
    first?.focus();
    const onKey = (e: KeyboardEvent): void => {
      if (e.key === "Escape") {
        e.preventDefault();
        closeRef.current();
        return;
      }
      if (e.key !== "Tab" || !box.current) return;
      const items = Array.from(box.current.querySelectorAll<HTMLElement>("button:not([disabled]), input"));
      if (!items.length) return;
      const firstEl = items[0] as HTMLElement;
      const lastEl = items[items.length - 1] as HTMLElement;
      if (e.shiftKey && document.activeElement === firstEl) {
        e.preventDefault();
        lastEl.focus();
      } else if (!e.shiftKey && document.activeElement === lastEl) {
        e.preventDefault();
        firstEl.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => {
      document.removeEventListener("keydown", onKey);
      opener?.focus?.();
    };
  }, []);
  return (
    <div className="ovl on" role="dialog" aria-modal="true" aria-labelledby={titleId}>
      <div className="g card" ref={box} style={{ width: "min(420px,100%)", textAlign: "center" }}>
        {children}
      </div>
    </div>
  );
}

export function Confirm({
  title,
  text,
  confirmLabel,
  onConfirm,
  onClose,
}: {
  title: string;
  text: string;
  confirmLabel: string;
  onConfirm: () => void;
  onClose: () => void;
}): ReactNode {
  return (
    <Dialog titleId="cfT" onClose={onClose}>
      <h1 id="cfT" style={{ fontSize: 22 }}>
        {title}
      </h1>
      <div style={{ fontSize: 14, color: "var(--mut)" }}>{text}</div>
      <div className="row" style={{ justifyContent: "center", flexWrap: "wrap" }}>
        <button className="btn" onClick={onConfirm}>
          {confirmLabel}
        </button>
        <button className="btn gl" onClick={onClose}>
          Abbrechen
        </button>
      </div>
    </Dialog>
  );
}

type Phase = "intro" | "running" | "saving" | "done" | "error";

/** Health-check overlay with breathing circle (60 s, 10 s in demo mode). */
export function HealthCheckOverlay({
  reason,
  demo,
  onPerformed,
  onClose,
}: {
  reason: string;
  demo: boolean;
  onPerformed: () => Promise<void>;
  onClose: (performed: boolean) => void;
}): ReactNode {
  const total = demo ? 10 : 60;
  const [phase, setPhase] = useState<Phase>("intro");
  const [left, setLeft] = useState(total);
  const performed = useRef(false);

  useEffect(() => {
    if (phase !== "running") return;
    const t = setInterval(() => setLeft((s) => s - 1), 1000);
    return () => clearInterval(t);
  }, [phase]);

  useEffect(() => {
    if (phase === "running" && left <= 0) {
      setPhase("saving");
      onPerformed().then(
        () => {
          performed.current = true;
          setPhase("done");
        },
        () => setPhase("error"),
      );
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [left, phase]);

  const close = (): void => onClose(performed.current);
  const running = phase === "running";

  return (
    <Dialog titleId="ovlT" onClose={close}>
      {phase === "done" ? (
        <>
          <div className="lbl">Messung abgeschlossen</div>
          <h1 id="ovlT" style={{ fontSize: 24 }}>
            Danke
          </h1>
          <div style={{ fontSize: 15 }}>
            Sobald deine Apple Watch den nächsten HRV-Wert synchronisiert hat, erscheint das Ergebnis auf „Heute“.
          </div>
          <div className="row" style={{ justifyContent: "center" }}>
            <button className="btn" id="bclose" onClick={close} autoFocus>
              Fertig
            </button>
          </div>
        </>
      ) : phase === "error" ? (
        <>
          <div className="lbl">Health-Check</div>
          <h1 id="ovlT" style={{ fontSize: 24 }}>
            Nicht gespeichert
          </h1>
          <div className="err">Die Messung konnte nicht gespeichert werden. Bitte später erneut versuchen.</div>
          <div className="row" style={{ justifyContent: "center" }}>
            <button className="btn" id="bclose" onClick={close} autoFocus>
              Schließen
            </button>
          </div>
        </>
      ) : (
        <>
          <div className="lbl">Health-Check · Apple Watch</div>
          <h1 id="ovlT" style={{ fontSize: 24 }}>
            1-Min-Atmung
          </h1>
          {reason && <div style={{ fontSize: 14, color: "var(--mut)" }}>{reason}</div>}
          <div className={running ? "run" : ""}>
            <div className="breath" id="bc" aria-live="off">
              {phase === "intro" ? total : Math.max(0, left)} s
            </div>
          </div>
          <div id="bh" className="lbl">
            {running ? "Atme mit dem Kreis: einatmen, wenn er wächst." : phase === "saving" ? "Speichere …" : "Setz dich ruhig hin."}
          </div>
          <div className="row" style={{ justifyContent: "center", flexWrap: "wrap" }}>
            {phase === "intro" && (
              <button className="btn" id="bstart" onClick={() => setPhase("running")}>
                Messung starten
              </button>
            )}
            <button className="btn gl" id="bcancel" onClick={close}>
              Abbrechen
            </button>
          </div>
        </>
      )}
    </Dialog>
  );
}
