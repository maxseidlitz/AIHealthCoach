// Renders PWA icons from one SVG source with Chromium (Playwright).
// Usage: cd web && NODE_PATH=$(npm root -g) node scripts/make-icons.mjs
// Output (committed): public/icons/{icon.svg,icon-192.png,icon-512.png,icon-maskable-512.png,apple-touch-icon.png}
// Maskable safe zone: https://www.w3.org/TR/appmanifest/#icon-masks (content within the inner 80 % circle).
import { createRequire } from "node:module";
import { mkdirSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");
const out = join(dirname(fileURLToPath(import.meta.url)), "..", "public", "icons");
mkdirSync(out, { recursive: true });

// Readiness-ring motif on night blue, teal glow. 512 x 512 viewBox, full bleed (OS applies the mask).
const motif = `
  <circle cx="256" cy="256" r="150" fill="none" stroke="rgba(255,255,255,.18)" stroke-width="34"/>
  <circle cx="256" cy="256" r="150" fill="none" stroke="#5EEAD4" stroke-width="34" stroke-linecap="round"
    stroke-dasharray="942.5" stroke-dashoffset="250" transform="rotate(-90 256 256)"/>
  <path d="M196 262h34l16-40 28 80 18-40h28" fill="none" stroke="#fff" stroke-width="18" stroke-linecap="round" stroke-linejoin="round"/>`;
const wrap = (inner, scale = 1) => `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 512 512" width="512" height="512">
  <defs>
    <radialGradient id="a" cx=".2" cy=".15" r=".8"><stop offset="0" stop-color="#14B8A6" stop-opacity=".75"/><stop offset="1" stop-color="#14B8A6" stop-opacity="0"/></radialGradient>
    <radialGradient id="b" cx=".9" cy=".85" r=".8"><stop offset="0" stop-color="#6366F1" stop-opacity=".7"/><stop offset="1" stop-color="#6366F1" stop-opacity="0"/></radialGradient>
  </defs>
  <rect width="512" height="512" fill="#070B18"/><rect width="512" height="512" fill="url(#a)"/><rect width="512" height="512" fill="url(#b)"/>
  <g transform="translate(256 256) scale(${scale}) translate(-256 -256)">${inner}</g>
</svg>`;

const any = wrap(motif, 1.0);
const maskable = wrap(motif, 0.8);
writeFileSync(join(out, "icon.svg"), any);

const browser = await chromium.launch();
async function png(svg, size, name) {
  const page = await browser.newPage({ viewport: { width: size, height: size } });
  await page.setContent(`<html><body style="margin:0">${svg.replace(/width="512" height="512"/, `width="${size}" height="${size}"`)}</body></html>`);
  await page.screenshot({ path: join(out, name), omitBackground: false });
  await page.close();
}
await png(any, 192, "icon-192.png");
await png(any, 512, "icon-512.png");
await png(maskable, 512, "icon-maskable-512.png");
await png(any, 180, "apple-touch-icon.png");
await browser.close();
console.log("icons written to", out);
