import { describe, expect, it } from "vitest";
import { barWidth, definedPoints, domain, labelStep, makeScale } from "./chart";

describe("chart scaling", () => {
  it("skips null points but keeps their index", () => {
    const pts = definedPoints([
      { date: "a", value: 1 },
      { date: "b", value: null },
      { date: "c", value: 3 },
    ]);
    expect(pts).toEqual([{ i: 0, v: 1 }, { i: 2, v: 3 }]);
  });

  it("pads the domain by 15 % and falls back to 1 for flat data", () => {
    const d = domain([40, 60]);
    expect(d.lo).toBeCloseTo(37);
    expect(d.hi).toBeCloseTo(63);
    expect(domain([5, 5])).toEqual({ lo: 4, hi: 6 });
  });

  it("maps x across the padded width and y inverted inside the plot area", () => {
    const s = makeScale(11, [40, 60], 316, 190);
    expect(s.x(0)).toBe(8);
    expect(s.x(10)).toBe(308);
    expect(s.x(5)).toBe(158);
    expect(s.y(s.hi)).toBeCloseTo(8); // top
    expect(s.y(s.lo)).toBeCloseTo(8 + 160); // bottom of plot (H - 30)
    expect(s.y(50)).toBeCloseTo(8 + 80);
    expect(s.y(60)).toBeLessThan(s.y(40));
  });

  it("centres a single point", () => {
    expect(makeScale(1, [1], 200, 100).x(0)).toBe(100);
  });

  it("derives bar width and label step", () => {
    expect(barWidth(30, 316)).toBeCloseTo(316 / 30 - 16 / 30 - 3);
    expect(barWidth(200, 316)).toBe(3);
    expect(labelStep(30, 300)).toBe(8);
    expect(labelStep(30, 480)).toBe(5);
    expect(labelStep(1, 480)).toBe(1);
  });
});
