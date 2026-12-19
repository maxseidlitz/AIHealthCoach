import { useEffect, useRef, useState, type ReactNode } from "react";
import { BAR_METRICS, barWidth, definedPoints, makeScale } from "../chart";
import { fmtNum } from "../format";
import type { TrendPoint } from "../types";

/** "2026-11-05" -> "5.11." for chart axes (design: docs/design/2026-12-redesign/Trends.html). */
function axisDate(ymd: string): string {
  const m = /^\d{4}-(\d{2})-(\d{2})$/.exec(ymd);
  return m ? `${Number(m[2])}.${Number(m[1])}.` : ymd;
}

/** Indices of up to `k` evenly spaced axis labels, always including the first and last point. */
function labelIndices(count: number, W: number): number[] {
  if (count <= 1) return count ? [0] : [];
  const k = Math.min(count, W < 380 ? 5 : 6);
  const out = new Set<number>();
  for (let j = 0; j < k; j++) out.add(Math.round((j * (count - 1)) / (k - 1)));
  return [...out];
}

/**
 * SVG trend chart (line or bars): line in `--teal`, the period mean as a dashed `--dash`
 * line, last point marked with a background-filled ring, date labels along the bottom.
 */
export function Chart({
  points,
  metric,
  avg,
  label,
}: {
  points: TrendPoint[];
  metric: string;
  avg: number | null;
  label: string;
}): ReactNode {
  const ref = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ W: 0, H: 0 });
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const measure = (): void => setSize({ W: el.clientWidth, H: el.clientHeight });
    measure();
    if (typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(measure);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const { W, H } = size;
  const pts = definedPoints(points);
  let body: ReactNode = null;
  if (pts.length && W) {
    const vs = pts.map((p) => p.v);
    const { x, y } = makeScale(points.length, vs, W, H);
    const mean = avg ?? vs.reduce((s, v) => s + v, 0) / vs.length;
    const last = pts[pts.length - 1];
    const bw = barWidth(points.length, W);
    const idx = labelIndices(points.length, W);
    body = (
      <>
        <line x1={0} x2={W} y1={y(mean)} y2={y(mean)} stroke="var(--dash)" strokeDasharray="4 4">
          <title>Schnitt {fmtNum(mean, 1)}</title>
        </line>
        {BAR_METRICS.has(metric) ? (
          pts.map((p) => (
            <rect key={p.i} x={x(p.i) - bw / 2} y={y(p.v)} width={bw} height={Math.max(0, H - 22 - y(p.v))} rx={2} fill="var(--teal)" opacity={p === last ? 1 : 0.55} />
          ))
        ) : (
          <>
            <polyline points={pts.map((p) => `${x(p.i)},${y(p.v)}`).join(" ")} fill="none" stroke="var(--teal)" strokeWidth={2} strokeLinejoin="round" strokeLinecap="round" />
            {last && <circle cx={x(last.i)} cy={y(last.v)} r={4.5} fill="var(--bg)" stroke="var(--teal)" strokeWidth={2} />}
          </>
        )}
        {idx.map((i, j) => {
          const p = points[i];
          if (!p) return null;
          const anchor = idx.length > 1 && j === 0 ? "start" : idx.length > 1 && j === idx.length - 1 ? "end" : "middle";
          const tx = anchor === "start" ? 0 : anchor === "end" ? W : x(i);
          return (
            <text key={p.date} x={tx} y={H - 4} textAnchor={anchor} fill="var(--tab-ink)" fontSize={12}>
              {axisDate(p.date)}
            </text>
          );
        })}
      </>
    );
  }
  return (
    <div className="fig" ref={ref}>
      <svg role="img" aria-label={label}>
        {body}
      </svg>
    </div>
  );
}
