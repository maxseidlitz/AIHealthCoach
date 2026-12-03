// Pure chart scaling (SVG geometry) for the trend chart; mirrors drawChart() of the prototype.
import type { TrendPoint } from "./types";

export interface Point {
  i: number;
  v: number;
}

export interface Scale {
  lo: number;
  hi: number;
  x: (i: number) => number;
  y: (v: number) => number;
}

/** Index/value pairs of all non-null points. */
export function definedPoints(points: readonly TrendPoint[]): Point[] {
  const out: Point[] = [];
  points.forEach((p, i) => {
    if (p.value !== null && Number.isFinite(p.value)) out.push({ i, v: p.value });
  });
  return out;
}

/** Value domain with 15 % padding (1 if flat). */
export function domain(values: readonly number[]): { lo: number; hi: number } {
  const mn = Math.min(...values);
  const mx = Math.max(...values);
  const pad = (mx - mn) * 0.15 || 1;
  return { lo: mn - pad, hi: mx + pad };
}

/** Maps index -> x and value -> y inside a W x H box (8 px side padding, 22 px bottom for labels). */
export function makeScale(count: number, values: readonly number[], W: number, H: number): Scale {
  const { lo, hi } = domain(values);
  const x = (i: number): number => (count <= 1 ? W / 2 : 8 + (i / (count - 1)) * (W - 16));
  const y = (v: number): number => 8 + (1 - (v - lo) / (hi - lo)) * (H - 30);
  return { lo, hi, x, y };
}

export function barWidth(count: number, W: number): number {
  return Math.max(3, (W - 16) / count - 3);
}

/** Every n-th label so the axis stays readable. */
export function labelStep(count: number, W: number): number {
  return Math.max(1, W < 380 ? Math.ceil(count / 4) : Math.ceil(count / 6));
}

/** Display-only metrics shown as bars instead of a line. */
export const BAR_METRICS = new Set(["cal", "steps", "stress"]);
