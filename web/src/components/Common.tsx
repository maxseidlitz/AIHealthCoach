import type { ReactNode } from "react";
import { errorMessage } from "../errors";

export function Loading(): ReactNode {
  return (
    <p className="lbl" role="status">
      Lade …
    </p>
  );
}

export function ErrorBox({ error, onRetry }: { error: unknown; onRetry: () => void }): ReactNode {
  return (
    <section className="g card" role="alert">
      <h2>Das hat nicht geklappt</h2>
      <div className="txt">{errorMessage(error)}</div>
      <div className="row">
        <button className="btn gl" onClick={onRetry}>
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

/** Screen header: small subtitle above the 28px title, optional element on the right. */
export function ScreenHead({ sub, title, right }: { sub?: ReactNode; title: ReactNode; right?: ReactNode }): ReactNode {
  return (
    <header className="head row sp" style={{ alignItems: "flex-start" }}>
      <div>
        {sub !== undefined && <div className="sub">{sub}</div>}
        <h1>{title}</h1>
      </div>
      {right}
    </header>
  );
}

/** Right-side action of a section heading: a link (href) or a button (onClick). */
export interface SectionAction {
  label: string;
  onClick?: () => void;
  href?: string;
  id?: string;
}

/**
 * Section with its 17px heading outside the card. `children` is the content below the
 * heading (usually one or more `.g` cards, e.g. `<ListCard>`).
 */
export function Section({
  title,
  action,
  id,
  children,
}: {
  title: string;
  action?: SectionAction;
  id?: string;
  children: ReactNode;
}): ReactNode {
  const headingId = id ? `${id}-h` : undefined;
  return (
    <section className="section" id={id} aria-labelledby={headingId}>
      <div className="sec-head">
        <h2 id={headingId}>{title}</h2>
        {action &&
          (action.href !== undefined ? (
            <a className="link" href={action.href} id={action.id}>
              {action.label}
            </a>
          ) : (
            <button type="button" className="link" id={action.id} onClick={action.onClick}>
              {action.label}
            </button>
          ))}
      </div>
      {children}
    </section>
  );
}

/** Card holding `ListRow`s, separated by `--line` dividers. */
export function ListCard({ children, id }: { children: ReactNode; id?: string }): ReactNode {
  return (
    <div className="g list" id={id}>
      {children}
    </div>
  );
}

/**
 * List row: time column (52px, muted; omitted when `time` is undefined), title with optional
 * sub line, optional trailing element (tag, button). `lead` renders before the time column
 * (e.g. a check circle); the grid then gets an extra 28px column.
 */
export function ListRow({
  time,
  title,
  sub,
  trailing,
  lead,
  id,
}: {
  time?: string;
  title: ReactNode;
  sub?: ReactNode;
  trailing?: ReactNode;
  lead?: ReactNode;
  id?: string;
}): ReactNode {
  const cols = [lead !== undefined ? "28px" : null, time !== undefined ? "52px" : null, "minmax(0,1fr)", "auto"]
    .filter((c): c is string => c !== null)
    .join(" ");
  return (
    <div className="li" id={id} style={{ gridTemplateColumns: cols }}>
      {lead}
      {time !== undefined && <div className="t">{time}</div>}
      <div>
        <div className="ti">{title}</div>
        {sub !== undefined && sub !== null && sub !== "" && <div className="su">{sub}</div>}
      </div>
      <div className="ac">{trailing}</div>
    </div>
  );
}

/** Type tag: "Training" (teal), "Wellness" (indigo), anything else neutral. */
export function Tag({ type, children }: { type: string; children?: ReactNode }): ReactNode {
  const t = type.toLowerCase();
  const cls = t === "training" ? "tag training" : t === "wellness" ? "tag wellness" : "tag";
  return <span className={cls}>{children ?? type}</span>;
}

/** Status dot (`on` = teal, `warn` = amber, otherwise muted). */
export function Dot({ tone }: { tone?: "on" | "warn" | "off" }): ReactNode {
  return <span className={tone === "on" || tone === "warn" ? `dot ${tone}` : "dot"} aria-hidden="true" />;
}

export type IconName =
  | "heart"
  | "activity"
  | "moon"
  | "calendar"
  | "sparkles"
  | "clock"
  | "check"
  | "trash"
  | "chevron"
  | "send";

// Paths follow docs/design/2026-12-redesign/*.html (24x24, stroke 1.8).
const ICON_PATHS: Record<IconName, ReactNode> = {
  heart: <path d="M12 20s-7-4.4-7-10a4 4 0 0 1 7-2.6A4 4 0 0 1 19 10c0 5.6-7 10-7 10z" />,
  activity: <path d="M3 12h4l2-5 4 10 2-5h6" />,
  moon: <path d="M20 14.5A8 8 0 1 1 9.5 4a6.5 6.5 0 0 0 10.5 10.5z" />,
  calendar: (
    <>
      <rect x="3" y="5" width="18" height="16" rx="2" />
      <path d="M3 10h18M8 3v4M16 3v4" />
    </>
  ),
  sparkles: <path d="M12 3l1.8 4.7L18.5 9.5l-4.7 1.8L12 16l-1.8-4.7L5.5 9.5l4.7-1.8zM19 15l.8 2.2L22 18l-2.2.8L19 21l-.8-2.2L16 18l2.2-.8z" />,
  clock: (
    <>
      <circle cx="12" cy="12" r="9" />
      <path d="M12 7v5l3 2" />
    </>
  ),
  check: <path d="M5 12.5l4.5 4.5L19 7.5" />,
  trash: <path d="M4 7h16M10 11v6M14 11v6M6 7l1 13h10l1-13M9 7V4h6v3" />,
  chevron: <path d="M9 6l6 6-6 6" />,
  send: <path d="M12 19V5M5 12l7-7 7 7" />,
};

/**
 * Inline SVG icon (decorative, `aria-hidden`). Colour via `color` (default: currentColor);
 * give the surrounding button an `aria-label` when the icon is its only content.
 */
export function Icon({
  name,
  size = 18,
  color,
  strokeWidth = 1.8,
}: {
  name: IconName;
  size?: number;
  color?: string;
  strokeWidth?: number;
}): ReactNode {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke={color ?? "currentColor"}
      strokeWidth={strokeWidth}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
      focusable="false"
      style={{ flex: "none" }}
    >
      {ICON_PATHS[name]}
    </svg>
  );
}
