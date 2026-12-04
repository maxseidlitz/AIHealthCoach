import { useEffect, useRef, useState, type ReactNode } from "react";
import { BAR_METRICS, barWidth, definedPoints, labelStep, makeScale } from "../chart";
import { fmtAxisDate, fmtNum } from "../format";
import type { TrendPoint } from "../types";

/** SVG trend chart (line or bars), drawn like the prototype's drawChart(). */
export function Chart({
  points,
  metric,
  avg,
  color,
  label,
}: {
  points: TrendPoint[];
  metric: string;
  avg: number | null;
  color: string;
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
    const step = labelStep(points.length, W);
    const mean = avg ?? vs.reduce((s, v) => s + v, 0) / vs.length;
    const last = pts[pts.length - 1];
    const bw = barWidth(points.length, W);
    body = (
      <>
        <line x1={0} x2={W} y1={y(mean)} y2={y(mean)} stroke="rgba(255,255,255,.35)" strokeDasharray="4 4" />
        <text x={W - 4} y={y(mean) - 6} textAnchor="end" fill="rgba(255,255,255,.75)" fontSize={11}>
          Ø {fmtNum(mean, 1)}
        </text>
        {BAR_METRICS.has(metric) ? (
          pts.map((p) => (
            <rect key={p.i} x={x(p.i) - bw / 2} y={y(p.v)} width={bw} height={Math.max(0, H - 22 - y(p.v))} rx={2} fill={color} opacity={0.7} />
          ))
        ) : (
          <>
            <polyline points={pts.map((p) => `${x(p.i)},${y(p.v)}`).join(" ")} fill="none" stroke={color} strokeWidth={2.5} strokeLinejoin="round" />
            {last && <circle cx={x(last.i)} cy={y(last.v)} r={4.5} fill={color} stroke="#070B18" strokeWidth={2} />}
          </>
        )}
        {points.map((p, i) =>
          i % step === 0 ? (
            <text key={p.date} x={x(i)} y={H - 4} textAnchor="middle" fill="rgba(255,255,255,.7)" fontSize={11}>
              {fmtAxisDate(p.date)}
            </text>
          ) : null,
        )}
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
