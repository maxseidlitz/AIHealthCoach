// End-to-end check of all PWA flows against a real server with seed data (plan M5, E6).
//
// Prerequisites: `uv` (server deps synced), Node 22, Playwright with Chromium available globally
//   (NODE_PATH=$(npm root -g)), and a built PWA: `cd web && npm ci --ignore-scripts && npx vite build`.
//
// Usage (from the repository root):
//   cd web && NODE_PATH=$(npm root -g) node e2e/run.mjs
//
// What it does (everything in a temp directory, nothing of your real DB is touched):
//   1. DATABASE_URL=sqlite:////<tmp>/e2e.db, `alembic upgrade head`, then
//        cd server && DATABASE_URL=sqlite:////tmp/e2e.db uv run python -m scripts.seed_testdata --days 60 --seed 7
//      (the script runs exactly these steps for you)
//   2. Hashes the test password with server/scripts/hash_password.py (password piped to stdin;
//      set E2E_APP_PASSWORD_HASH to skip) and starts uvicorn with APP_PASSWORD_HASH, SESSION_SECRET,
//      DEMO_MODE=true, COOKIE_INSECURE=true (plain http), WEB_DIST_DIR=web/dist. No ANTHROPIC_API_KEY and no API_TOKEN are needed: the
//      coach is expected to answer 503 ("nicht konfiguriert"). With E2E_EXPECT_COACH=1 a real answer is expected.
//   3. Drives Chromium through login, Heute, Trends, Coach, Pläne, Daten, health-check overlay, export, delete-all, logout.
//   Screenshots go to $E2E_OUT (default: <os tmpdir>/baseline-e2e). Exit code 1 on any failed step.
//
// Env: E2E_PORT (default 18765), E2E_PASSWORD (default generated), E2E_APP_PASSWORD_HASH, E2E_EXPECT_COACH.
import { spawn, spawnSync } from "node:child_process";
import { createRequire } from "node:module";
import { mkdirSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { dirname, join, resolve } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(import.meta.url);
const { chromium } = require("playwright");

const here = dirname(fileURLToPath(import.meta.url));
const webDir = resolve(here, "..");
const serverDir = resolve(webDir, "..", "server");
const port = process.env.E2E_PORT ?? "18765";
const base = `http://127.0.0.1:${port}`;
const password = process.env.E2E_PASSWORD ?? "e2e-" + Math.random().toString(36).slice(2, 12);
const expectCoach = process.env.E2E_EXPECT_COACH === "1";
const work = mkdtempSync(join(tmpdir(), "baseline-e2e-db-"));
const shots = process.env.E2E_OUT ?? join(tmpdir(), "baseline-e2e");
mkdirSync(shots, { recursive: true });

const dbUrl = `sqlite:///${join(work, "e2e.db")}`; // absolute path -> sqlite:////tmp/...
const baseEnv = { ...process.env, DATABASE_URL: dbUrl, DEMO_MODE: "true", COOKIE_INSECURE: "true", TIMEZONE: "Europe/Berlin" };
delete baseEnv.ANTHROPIC_API_KEY;
delete baseEnv.API_TOKEN;

function sh(cmd, args, opts = {}) {
  const r = spawnSync(cmd, args, { cwd: serverDir, env: baseEnv, encoding: "utf8", ...opts });
  if (r.status !== 0) throw new Error(`${cmd} ${args.join(" ")} failed:\n${r.stdout}\n${r.stderr}`);
  return r.stdout;
}

let server;
const results = [];
async function step(name, fn) {
  try {
    await fn();
    results.push([name, true]);
    console.log("ok   -", name);
  } catch (e) {
    results.push([name, false]);
    console.log("FAIL -", name, "\n      ", String(e?.message ?? e).split("\n").slice(0, 4).join("\n       "));
  }
}
const assert = (c, msg) => {
  if (!c) throw new Error(msg);
};

async function waitHealthy() {
  for (let i = 0; i < 60; i++) {
    try {
      if ((await fetch(base + "/health")).ok) return;
    } catch {
      /* not up yet */
    }
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error("server did not become healthy");
}

try {
  sh("uv", ["run", "--frozen", "alembic", "upgrade", "head"]);
  sh("uv", ["run", "--frozen", "python", "-m", "scripts.seed_testdata", "--days", "60", "--seed", "7"]);
  const hash =
    process.env.E2E_APP_PASSWORD_HASH ??
    sh("uv", ["run", "--frozen", "python", "scripts/hash_password.py"], { input: password + "\n" + password + "\n" })
      .trim()
      .split("\n")
      .pop();
  server = spawn("uv", ["run", "--frozen", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", port], {
    cwd: serverDir,
    env: {
      ...baseEnv,
      APP_PASSWORD_HASH: hash,
      SESSION_SECRET: "e2e-session-secret-" + "x".repeat(32),
      WEB_DIST_DIR: join(webDir, "dist"),
    },
    stdio: ["ignore", "ignore", "inherit"],
  });
  await waitHealthy();
} catch (e) {
  console.error(e.message);
  server?.kill();
  process.exit(2);
}

const browser = await chromium.launch();
const ctx = await browser.newContext({ viewport: { width: 390, height: 844 }, locale: "de-DE", timezoneId: "Europe/Berlin" });
const page = await ctx.newPage();
const consoleErrors = [];
page.on("pageerror", (e) => consoleErrors.push(String(e)));
const snap = (n) => page.screenshot({ path: join(shots, n + ".png"), fullPage: true });
// M9 R6: internal identifiers such as `breathing_1min` must never be visible.
const rawIdentifiers = () =>
  page.evaluate(() => (document.querySelector("#app").innerText.match(/\b[a-z]+_[a-z0-9_]+\b/g) ?? []).slice(0, 5));
const tab = async (v) => {
  await page.click(`#tabs [data-v="${v}"]`);
  await page.waitForTimeout(150);
};

try {
  await step("static: index, manifest, sw, security headers", async () => {
    const r = await fetch(base + "/");
    assert(r.ok, "GET / " + r.status);
    assert((r.headers.get("content-security-policy") ?? "").includes("default-src 'self'"), "CSP missing");
    const m = await (await fetch(base + "/manifest.webmanifest")).json();
    assert(m.display === "standalone" && m.icons.length >= 3, "manifest");
    const sw = await fetch(base + "/sw.js");
    assert(sw.ok && (await sw.text()).includes("notificationclick"), "sw.js");
    const unauth = await fetch(base + "/api/overview");
    assert(unauth.status === 401, "api must be protected, got " + unauth.status);
  });

  await step("login: wrong password rejected, right password accepted", async () => {
    await page.goto(base + "/");
    await page.waitForSelector("#pw");
    await snap("01-login");
    await page.fill("#pw", "definitiv-falsch");
    await page.click("#login-btn");
    await page.waitForSelector("#login-err");
    assert((await page.textContent("#login-err")).includes("falsch"), "error text");
    await page.fill("#pw", password);
    await page.click("#login-btn");
    await page.waitForSelector("#tabs");
  });

  await step("daten: demo measure on (10 s), sources, memory, push card", async () => {
    await tab("daten");
    await page.waitForSelector("#share");
    if (!(await page.isChecked("#demo"))) await page.check("#demo");
    await page.waitForSelector("#push");
    const t = await page.textContent("#push");
    assert(/Push|Benachrichtigungen/.test(t), "push card");
    await page.waitForSelector("text=Quellen");
    await snap("02-daten");
  });

  await step("heute: readiness, tiles, check-in (2 taps), brief without coach", async () => {
    await tab("heute");
    await page.waitForSelector('svg[aria-label^="Readiness"]');
    assert((await page.locator(".grid2 .card").count()) === 4, "4 tiles");
    await page.click('[data-ci="stress"][data-n="2"]');
    await page.click('[data-ci="energy"][data-n="4"]');
    await page.waitForSelector("text=Gespeichert.");
    await page.click("#mkBrief");
    if (!expectCoach) await page.waitForSelector("#mkBrief ~ .err, section .err", { timeout: 8000 });
    await snap("03-heute");
  });

  await step("health check: overlay, Escape, reduced motion, run, waiting state", async () => {
    await tab("heute");
    await page.waitForSelector("[data-measure]");
    await page.click("[data-measure]");
    await page.waitForSelector('[role="dialog"]');
    await page.keyboard.press("Escape");
    await page.waitForSelector('[role="dialog"]', { state: "detached" });
    await page.click("[data-measure]");
    await page.click("#bstart");
    await page.waitForSelector(".run .breath");
    const anim = () => page.$eval(".breath", (el) => getComputedStyle(el).animationName);
    assert((await anim()) !== "none", "breathing animation should run");
    await page.emulateMedia({ reducedMotion: "reduce" });
    assert((await anim()) === "none", "prefers-reduced-motion must stop the animation");
    await page.emulateMedia({ reducedMotion: "no-preference" });
    await snap("04-overlay");
    await page.waitForSelector("text=Messung abgeschlossen", { timeout: 20000 });
    await page.click("#bclose");
    // Contract: status "open" + performed_at -> "wartet auf Watch-Daten". The seed holds HRV samples later
    // today (timestamps in the future), so lazy resolution may complete the check at once -> "erledigt".
    await page.waitForSelector("text=/wartet auf Watch-Daten|Health-Check erledigt/");
  });

  await step("trends: all metrics and ranges render a chart", async () => {
    await tab("trends");
    for (const m of ["hrv", "sleep", "rhr", "cal", "steps", "stress"]) {
      await page.click(`[data-m="${m}"]`);
      await page.waitForSelector("svg[aria-label^='Verlauf'] text", { state: "attached" });
    }
    await page.click('[data-m="hrv"]');
    for (const r of [14, 30, 60, 90]) {
      await page.click(`[data-r="${r}"]`);
      await page.waitForSelector("svg[aria-label^='Verlauf'] polyline");
    }
    await snap("05-trends");
  });

  await step("coach: history, question, answer or 'not configured'", async () => {
    await tab("coach");
    await page.fill("#q", "Wie war meine Erholung diese Woche?");
    await page.press("#q", "Enter");
    if (expectCoach) {
      await page.waitForSelector("#msgs .msg.ai:not(#live)", { timeout: 60000 });
    } else {
      await page.waitForSelector("#cerr");
      assert((await page.textContent("#cerr")).includes("nicht konfiguriert"), "503 text");
    }
    await snap("06-coach");
  });

  await step("plaene: toggle done, delete, persists after reload", async () => {
    await tab("plaene");
    await page.waitForSelector("[data-done]");
    const before = await page.locator("[data-plan]").count();
    assert(before > 0, "seed plan items");
    await page.locator("[data-done]").first().click();
    await page.waitForSelector("text=/[1-9] von \\d+/");
    await page.click("#planEdit"); // delete buttons appear in edit mode
    await page.locator("[data-del]").first().click();
    await page.waitForSelector('[role="dialog"]');
    await page.click('[role="dialog"] .btn:not(.gl)');
    await page.waitForFunction((n) => document.querySelectorAll("[data-plan]").length === n - 1, before);
    await page.reload();
    await page.waitForSelector("[data-plan]");
    assert((await page.locator("[data-plan]").count()) === before - 1, "delete persisted");
    await snap("07-plaene");
  });

  await step("daten: share toggle + goal persist, chat clear confirm, memory", async () => {
    await tab("daten");
    await page.waitForSelector("#share");
    const was = await page.isChecked("#share");
    await page.setChecked("#share", !was);
    await page.fill("#goal", "E2E-Ziel Halbmarathon");
    await page.press("#goal", "Tab");
    await page.waitForTimeout(400);
    await page.reload();
    await page.waitForSelector("#share");
    assert((await page.isChecked("#share")) === !was, "share persisted");
    assert((await page.inputValue("#goal")) === "E2E-Ziel Halbmarathon", "goal persisted");
    await page.setChecked("#share", was); // restore
    await page.click("#clearChat");
    await page.waitForSelector('[role="dialog"]');
    await page.keyboard.press("Escape");
    await page.waitForSelector('[role="dialog"]', { state: "detached" });
    await page.click("#clearChat");
    await page.click('[role="dialog"] .btn:not(.gl)');
    await page.waitForSelector('[role="dialog"]', { state: "detached" });
    const mem = page.locator("[data-memdel]");
    if ((await mem.count()) > 0) {
      const n = await mem.count();
      await mem.last().click();
      await page.waitForFunction((k) => document.querySelectorAll("[data-memdel]").length === k - 1, n);
    }
    await snap("08-daten");
  });

  // M9 R5/R6: the docked tab bar never covers content, and no screen shows raw identifiers.
  await step("layout: tab bar docked, nothing hidden under it, no raw identifiers", async () => {
    for (const v of ["heute", "trends", "coach", "plaene", "daten"]) {
      await tab(v);
      await page.waitForTimeout(400);
      await page.evaluate(() => window.scrollTo(0, document.documentElement.scrollHeight));
      await page.waitForTimeout(150);
      const r = await page.evaluate(() => {
        const bar = document.querySelector("#tabs").getBoundingClientRect();
        const docked = Math.abs(bar.bottom - window.innerHeight) < 2 && bar.left <= 0 && bar.right >= window.innerWidth - 1;
        // Last laid-out element of the screen content (the coach composer dock is fixed above the bar by design).
        const els = [...document.querySelectorAll("#app *")].filter((e) => {
          const s = getComputedStyle(e);
          return e.getClientRects().length > 0 && s.position !== "fixed" && !e.closest(".dock");
        });
        const bottom = Math.max(...els.map((e) => e.getBoundingClientRect().bottom));
        const dock = document.querySelector(".dock");
        const limit = dock ? dock.getBoundingClientRect().top : bar.top;
        return { docked, bottom, limit };
      });
      const raw = await rawIdentifiers();
      assert(r.docked, `${v}: tab bar not docked to the bottom`);
      assert(r.bottom <= r.limit + 1, `${v}: content bottom ${r.bottom} is under the bar/dock at ${r.limit}`);
      assert(raw.length === 0, `${v}: raw identifiers visible: ${raw.join(", ")}`);
    }
  });

  // M9 "Touch-Ziele >= 44px": every visible control (tab bar included) must take taps on a 44x44
  // area around its centre. Hit-tested with elementFromPoint, so transparent ::before hit layers
  // count (a pseudo-element hit-tests as its element) and clipping or overlapping elements do not.
  // Inline links inside running text are exempt (WCAG 2.5.8 inline exception).
  await step("touch targets: every control has a hit area >= 44x44 on all screens", async () => {
    const bad = [];
    for (const v of ["heute", "trends", "coach", "plaene", "daten"]) {
      await tab(v);
      await page.waitForTimeout(400);
      const r = await page.evaluate(() => {
        const out = [];
        const sel = 'button, a[href], [role="switch"], input[type="checkbox"]';
        const els = [...document.querySelectorAll(`#app ${sel}, #tabs ${sel}`)].filter((e) => {
          const s = getComputedStyle(e);
          if (e.getClientRects().length === 0 || s.visibility === "hidden") return false;
          return !(e.tagName === "A" && s.display === "inline");
        });
        for (const e of els) {
          e.scrollIntoView({ block: "center", inline: "center", behavior: "instant" });
          const b = e.getBoundingClientRect();
          const cx = b.left + b.width / 2;
          const cy = b.top + b.height / 2;
          const pts = [[cx - 21, cy], [cx + 21, cy], [cx, cy - 21], [cx, cy + 21]];
          const miss = pts.filter(([x, y]) => {
            const hit = document.elementFromPoint(x, y);
            return !(hit && (hit === e || e.contains(hit)));
          });
          if (miss.length) {
            const name = (e.getAttribute("aria-label") || e.textContent || e.id || e.className).trim().slice(0, 30);
            out.push(`${e.tagName.toLowerCase()} "${name}" ${Math.round(b.width)}x${Math.round(b.height)}`);
          }
        }
        window.scrollTo(0, 0);
        return { n: els.length, out };
      });
      assert(r.n > 0, `${v}: no controls found`);
      bad.push(...r.out.map((x) => `${v}: ${x}`));
    }
    assert(bad.length === 0, `${bad.length} controls below 44x44:\n${bad.slice(0, 12).join("\n")}`);
  });

  await step("daten: export download, delete-all dialog needs the exact phrase", async () => {
    await tab("daten");
    await page.waitForSelector("#exportBtn");
    // Same-origin fetch with the session cookie, as the download link does.
    const exp = await page.evaluate(async () => {
      const r = await fetch("/api/export", { credentials: "same-origin" });
      const b = new Uint8Array(await r.arrayBuffer());
      return { status: r.status, type: r.headers.get("content-type"), magic: String.fromCharCode(b[0], b[1]) };
    });
    assert(exp.status === 200 && exp.type === "application/zip" && exp.magic === "PK", "export zip " + JSON.stringify(exp));
    await page.click("#wipeBtn");
    await page.waitForSelector('[role="dialog"]');
    await page.keyboard.press("Escape");
    await page.waitForSelector('[role="dialog"]', { state: "detached" });
    await page.click("#wipeBtn");
    assert(await page.isDisabled("#delGo"), "delete must be disabled without the phrase");
    await page.fill("#delConfirm", "delete all data");
    assert(await page.isDisabled("#delGo"), "phrase is case-sensitive");
    await snap("09-delete-dialog");
    await page.fill("#delConfirm", "DELETE ALL DATA");
    await page.click("#delGo");
    await page.waitForSelector('[role="dialog"]', { state: "detached" });
    await page.waitForSelector("text=Alle Daten gelöscht.");
    const left = await page.evaluate(async () => {
      const r = await fetch("/api/plan", { credentials: "same-origin" });
      return (await r.json()).length;
    });
    assert(left === 0, "plan items must be gone, got " + left);
    assert((await page.isChecked("#share")) !== undefined, "settings card still rendered");
    await snap("10-deleted");
  });

  // M9 R6 for the agent log: after delete-all it holds the api/delete_all_data entry.
  await step("daten: agent log after delete-all shows German names only", async () => {
    await page.reload();
    await page.waitForSelector("#tabs");
    await tab("daten");
    await page.waitForSelector("#agentlog");
    if ((await page.locator("#logAll").count()) > 0) await page.click("#logAll");
    await page.waitForSelector("#agentlog >> text=/alle Daten gelöscht/");
    const raw = await rawIdentifiers();
    assert(raw.length === 0, `daten: raw identifiers visible: ${raw.join(", ")}`);
  });

  await step("auth: 401 returns to login, logout works", async () => {
    await ctx.clearCookies();
    await tab("heute");
    await page.click("#tabs [data-v='plaene']").catch(() => undefined);
    await page.waitForSelector("#pw", { timeout: 8000 });
    await page.fill("#pw", password);
    await page.click("#login-btn");
    await page.waitForSelector("#tabs");
    await tab("daten");
    await page.click("#logout");
    await page.waitForSelector("#pw");
    await page.reload();
    await page.waitForSelector("#pw");
  });

  await step("no uncaught page errors", async () => {
    assert(consoleErrors.length === 0, consoleErrors.join("\n"));
  });
} finally {
  await browser.close();
  server?.kill();
  rmSync(work, { recursive: true, force: true });
}

const failed = results.filter(([, ok]) => !ok).length;
console.log(`\n${results.length - failed}/${results.length} steps passed; screenshots in ${shots}`);
process.exit(failed ? 1 : 0);
