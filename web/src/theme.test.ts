// M9 R1/R2 (docs/loop/m9-plan.md, "Designsprache"): design tokens and WCAG 2.x contrast.
// Expected values come from the plan's token table, not from styles.css.
// Contrast formula: WCAG 2.1 relative luminance / contrast ratio,
// https://www.w3.org/TR/WCAG21/#dfn-relative-luminance and #dfn-contrast-ratio
import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";

const css = readFileSync(new URL("./styles.css", import.meta.url), "utf8");
const cssNoComments = css.replace(/\/\*[\s\S]*?\*\//g, "");

/** All custom properties declared in any `:root{...}` block (later declarations win). */
function rootTokens(source: string): Record<string, string> {
  const out: Record<string, string> = {};
  const blocks = source.matchAll(/:root\s*\{([^}]*)\}/g);
  for (const b of blocks) {
    for (const decl of (b[1] ?? "").split(";")) {
      const m = /^\s*(--[\w-]+)\s*:\s*(.+?)\s*$/.exec(decl);
      if (m?.[1] && m[2] !== undefined) out[m[1]] = m[2];
    }
  }
  return out;
}

const tokens = rootTokens(cssNoComments);

// Token table of m9-plan.md.
const REQUIRED: Record<string, string> = {
  "--bg": "#0B1017",
  "--card": "#151C26",
  "--card2": "#1D2632",
  "--line": "#232C39",
  "--ink": "#E8ECF1",
  "--ink2": "#C9D1DB",
  "--mut": "#9AA4B2",
  "--teal": "#5EEAD4",
  "--ind": "#A5B4FC",
  "--amber": "#FBBF24",
  "--rose": "#FB7185",
  "--sky": "#7DD3FC",
  "--danger": "#FCA5A5",
};

const TAB_BG = "#0F151E";
const TAB_INACTIVE = "#8B95A3";

function channel(c8: number): number {
  const c = c8 / 255;
  return c <= 0.03928 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4;
}

function luminance(hex: string): number {
  const m = /^#([0-9a-f]{6})$/i.exec(hex.trim());
  if (!m) throw new Error(`not a #RRGGBB colour: ${hex}`);
  const n = parseInt(m[1] ?? "", 16);
  const r = (n >> 16) & 0xff;
  const g = (n >> 8) & 0xff;
  const b = n & 0xff;
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

function contrast(a: string, b: string): number {
  const la = luminance(a);
  const lb = luminance(b);
  return (Math.max(la, lb) + 0.05) / (Math.min(la, lb) + 0.05);
}

describe("WCAG helper (sanity)", () => {
  it("matches known reference ratios", () => {
    expect(contrast("#000000", "#FFFFFF")).toBeCloseTo(21, 5);
    expect(contrast("#FFFFFF", "#FFFFFF")).toBeCloseTo(1, 5);
    // #767676 on white is the classic 4.54:1 AA threshold example.
    expect(contrast("#767676", "#FFFFFF")).toBeGreaterThan(4.5);
    expect(contrast("#777777", "#FFFFFF")).toBeLessThan(4.5);
  });
});

describe("R1 design tokens in styles.css", () => {
  for (const [name, value] of Object.entries(REQUIRED)) {
    it(`defines ${name}: ${value} in :root`, () => {
      expect(tokens[name], `${name} missing in :root`).toBeDefined();
      expect((tokens[name] ?? "").toLowerCase()).toBe(value.toLowerCase());
    });
  }

  it("uses the docked tab bar colours", () => {
    const lower = cssNoComments.toLowerCase();
    expect(lower).toContain(TAB_BG.toLowerCase());
    expect(lower).toContain(TAB_INACTIVE.toLowerCase());
  });

  it("has no backdrop-filter", () => {
    expect(cssNoComments).not.toMatch(/backdrop-filter/i);
  });

  it("has no gradients", () => {
    expect(cssNoComments).not.toMatch(/gradient\(/i);
  });

  it("has no .orb rules", () => {
    expect(cssNoComments).not.toMatch(/\.orb\b/);
  });
});

describe("R2 text contrast >= 4.5:1 (spec values)", () => {
  const TEXT = ["--ink", "--ink2", "--mut", "--teal", "--ind", "--amber"] as const;
  const SURFACES = ["--bg", "--card", "--card2"] as const;
  for (const fg of TEXT) {
    for (const bg of SURFACES) {
      it(`${fg} on ${bg}`, () => {
        expect(contrast(REQUIRED[fg] ?? "", REQUIRED[bg] ?? "")).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
  it("inactive tab #8B95A3 on tab background #0F151E", () => {
    expect(contrast(TAB_INACTIVE, TAB_BG)).toBeGreaterThanOrEqual(4.5);
  });
  // Tool status lines in the chat use --tab-ink on the page background.
  it("--tab-ink #8B95A3 on --bg", () => {
    expect(contrast(TAB_INACTIVE, REQUIRED["--bg"] ?? "")).toBeGreaterThanOrEqual(4.5);
  });
  for (const bg of ["--bg", "--card"] as const) {
    it(`--danger on ${bg}`, () => {
      expect(contrast(REQUIRED["--danger"] ?? "", REQUIRED[bg] ?? "")).toBeGreaterThanOrEqual(4.5);
    });
  }
});

describe("R2 text contrast >= 4.5:1 (values actually in styles.css)", () => {
  it("--tab-ink on --bg", () => {
    expect(tokens["--tab-ink"], "--tab-ink missing").toBeDefined();
    expect(contrast(tokens["--tab-ink"] ?? "", tokens["--bg"] ?? "")).toBeGreaterThanOrEqual(4.5);
  });
  for (const bg of ["--bg", "--card"] as const) {
    it(`--danger on ${bg}`, () => {
      expect(contrast(tokens["--danger"] ?? "", tokens[bg] ?? "")).toBeGreaterThanOrEqual(4.5);
    });
  }
  const TEXT = ["--ink", "--ink2", "--mut", "--teal", "--ind", "--amber"] as const;
  const SURFACES = ["--bg", "--card", "--card2"] as const;
  for (const fg of TEXT) {
    for (const bg of SURFACES) {
      it(`${fg} on ${bg}`, () => {
        expect(tokens[fg], `${fg} missing`).toBeDefined();
        expect(tokens[bg], `${bg} missing`).toBeDefined();
        expect(contrast(tokens[fg] ?? "", tokens[bg] ?? "")).toBeGreaterThanOrEqual(4.5);
      });
    }
  }
});
