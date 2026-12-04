# M5 – Plan

Brief §15: *PWA (alle Screens, Login, Push-Opt-in)*. Fertig, wenn die PWA auf dem iPhone installierbar ist und alle Prototyp-Flows gegen die echte API funktionieren. Verbindlich: Brief §12.1, §13, UI = `docs/prototype/index.html` (Screens Heute, Trends, Coach, Pläne, Daten, Health-Check-Overlay; CSS übernehmen, kein UI-Framework). Der Prototyp rechnet lokal und ruft Claude direkt – in der PWA liefert **alles die API**, keine Business-Logik im Frontend.

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| E1 | Login: Argon2-Passwort, HttpOnly-Session-Cookie 30 Tage, Rate-Limit, Logout, CSRF-Schutz; alle `/api/*` außer Login geschützt (Cookie **oder** Bearer `API_TOKEN`) | `tests/api/test_auth.py` |
| E2 | REST-API für alle Screens (Verträge unten) inkl. Sperre `share_daily_data` nur für die KI, nicht für die eigene UI | `tests/api/test_*.py` |
| E3 | Health-Check-Fluss: „durchgeführt“ → Status „wartet auf Watch-Daten“ → Ergebnis = nächster HRV-Wert danach | `tests/api/test_health_checks.py` |
| E4 | Push-Subscription speichern/löschen, öffentlicher VAPID-Key | `tests/api/test_push.py` |
| E5 | API liefert die gebaute PWA unter `/` (SPA-Fallback, `/api` und `/mcp` unberührt), Security-Header/CSP | `tests/api/test_static.py` |
| E6 | Alle Prototyp-Flows im Browser gegen laufenden Server mit Seed-Daten (Playwright, lokal, Screenshots) | `web/e2e/` + Lauf im Abschlussbericht |
| E7 | Frontend-Logik getestet (API-Client, SSE-Parser, Formatierung, Chart-Skalierung), `tsc`, `vite build` | Gate (`vitest`, `tsc`, `vite build`) |
| E8 | PWA installierbar: Manifest, Icons (inkl. apple-touch-icon), Service Worker (nur App-Shell, nie `/api`), Push-Handler | Lighthouse-/Manifest-Check lokal; **iPhone-Installation manuell offen (S4)** |
| E9 | Docker-Image baut die PWA (Multi-Stage), CI baut sie mit | CI `docker`-Job |

## API-Vertrag (Backend ↔ Frontend, verbindlich)

Alle Pfade unter `/api`, JSON, Datum `YYYY-MM-DD` (lokal Europe/Berlin), Zeitstempel ISO-8601 UTC (`…Z`). Fehler: `{"detail": str}`. Unsichere Methoden mit Cookie-Auth brauchen Header `X-Requested-With: baseline` (sonst 403). Bearer `API_TOKEN` bleibt für Skripte/Tests gültig (kein Header nötig).

**Auth**
- `POST /api/login {password}` → 204 + `Set-Cookie: baseline_session` (HttpOnly, SameSite=Strict, Path=/, Max-Age 30 Tage, immer `Secure`, nur abschaltbar über `COOKIE_INSECURE=true` (lokales http/E2E)); 401 falsch; 503 wenn `APP_PASSWORD_HASH` oder `SESSION_SECRET` (≥ 32 Zeichen) fehlt; 429 nach 5 Fehlversuchen in 15 min (in-memory, global, thread-sicher; der Versuch wird vor der Passwortprüfung gezählt und bei Erfolg zurückgenommen). Passwort-Vergleich Argon2 (`argon2-cffi`), konstante Zeit auch bei unbekanntem Hash-Format.
- `POST /api/logout` → 204 (löscht Cookie). `GET /api/session` → 200 `{"authenticated":true}` oder 401.
- Session-Token = signiert (HMAC-SHA256 mit `SESSION_SECRET`, Ablaufzeit eingebettet), kein Server-State. `scripts/hash_password.py` erzeugt den Hash (liest Passwort per getpass, gibt nur den Hash aus).

**Heute**
- `GET /api/overview` → `{date, data_state:"empty"|"ok", readiness:int|null, readiness_label:"good"|"limited"|"low"|null, hrv_ms, hrv_latest_ms, hrv_baseline, rhr, rhr_baseline, sleep_h, sleep_baseline_h, meetings, cal_h, work_h, hrv_streak:int, sleep_debt_h, preview:{hours,events}, load_effect:{mean_hrv_high,mean_hrv_normal,diff,n_high,n_normal}|null, checkin:{stress,energy,mood}|null, goal:str|null, events_today:[{start,start_local:"HH:MM",minutes,title,all_day}], insights:[{id,kind,severity,title,body,created_at}] (heute, max 10), health_checks:[{id,kind,due_at,reason,status:"open"|"done"|"expired",performed_at|null,result:{hrv_ms,delta_ms}|null}] (offene + heute erledigte), brief:{text,created_at}|null}`. Werte `null`, wenn nicht berechenbar. Die Sperre `share_daily_data` gilt hier **nicht** (sie betrifft nur die KI).
- `POST /api/checkins {stress:1-5, energy:1-5, mood?:1-5, note?:≤500}` → 201 (nutzt `create_checkin`, danach Recompute). `GET /api/checkins?days=` (≤ 90) → Liste.
- `POST /api/brief` → 200 `{text, created_at}`: erzeugt Tagesbriefing mit dem Coach-Modell (nur lesende Tools, 1 Runde Tool-Loop erlaubt wie Chat, max ~90 Wörter laut Prompt), zählt gegen `llm_daily_limit`, speichert unter Setting `brief` (`{date,text,created_at}`); 503 ohne Key, 429 bei Limit, 409 `coach busy` (Chat/Briefing läuft, gemeinsames Lock), 502 `briefing unavailable` (LLM-Fehler oder leere Antwort). Cooldown: ist das gespeicherte Briefing von heute < 60 s alt, wird es ohne LLM-Aufruf zurückgegeben. Der Abschlussaufruf sendet dieselben `tools` mit `tool_choice={"type":"none"}` (die API verlangt `tools`, sobald tool_use/tool_result-Blöcke vorkommen; gilt auch für den Chat nach 8 Runden). Das Briefing in `overview.brief` gilt nur, wenn `date` == heute.
- offene Checks mit `due_at` vor dem lokalen Tagesbeginn ohne `performed_at` werden lazy `expired` (erscheinen nicht mehr in `overview.health_checks`). `POST /api/health-checks/{id}/performed` → 200 (Check-Objekt wie oben): setzt `performed_at=now` in `result_json`; Status bleibt `open`. Lazy-Auflösung bei `overview`/`GET /api/health-checks`: erster `hrv`-Sample mit `start ≥ performed_at` → `status=done`, `result_json={"hrv_ms","delta_ms" (zum Morgenwert),"performed_at"}`. `GET /api/health-checks` → alle, neueste zuerst (max 50).

**Trends**
- `GET /api/trend?metric=hrv|sleep|rhr|cal|steps|stress&days=14|30|60|90` → `{metric, unit, points:[{date,value|null}], avg, min, max, baseline|null}` (direkt aus `daily_summary`).
- `GET /api/patterns` → `{load_effect:{…}|null}`. `GET /api/workouts?days=≤90` → `[{date,type,minutes,start}]` neueste zuerst. `GET /api/calendar?days=≤14` → `[{date,events:[…wie events_today…]}]`.

**Pläne**
- `GET /api/plan?from=&to=` (Default heute−7 … heute+30) → `[{id,date,time,title,minutes,type,note,done,created_by}]` sortiert. `PATCH /api/plan/{id} {done:bool}` → 200 Objekt. `DELETE /api/plan/{id}` → 204.

**Daten**
- `GET /api/settings` → `{share_daily_data:bool, goal:str, demo_measure:bool, llm_daily_limit:int, llm_calls_today:int}`; `PUT /api/settings` (partiell: `share_daily_data`, `goal` ≤ 120 → `coach_memory["goal"]`, `demo_measure`) → neuer Stand.
- `GET /api/memory` → `[{key,value}]`; `PUT /api/memory/{key} {value≤500}`; `DELETE /api/memory/{key}` → 204 (Key `^[a-z0-9_]{1,64}$`).
- `GET /api/status` → `{sources:[{id:"hae"|"calendar"|"checkins"|"mcp",label,last_at|null,count}], agent_log:[{at,job,action,detail}] (12 neueste)}`.
- `GET /api/push/public-key` → `{key}` (503 wenn VAPID nicht konfiguriert); `POST /api/push/subscribe {endpoint,keys:{p256dh,auth}}` → 204 (Upsert, endpoint `^https://[^\s/@]+(/\S*)?$`, ≤ 1024 Zeichen; höchstens 20 Subscriptions, die 21. neue → 409); `DELETE /api/push/subscribe {endpoint}` → 204. Versand kommt in M6.
- Bestehend aus M4: `POST /api/chat` (SSE), `GET/DELETE /api/chat`.

**Statische PWA**: Setting `web_dist_dir` (Default `/app/web`, leer/fehlend = nicht ausliefern). `/` und unbekannte Nicht-`/api`/`/mcp`/`/ingest`/`/health`-Pfade → `index.html`; `/assets/*` mit langem Cache, `index.html`/`sw.js` `no-cache`. Header: `Content-Security-Policy: default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; connect-src 'self'; frame-ancestors 'none'`, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`.

## Frontend (`web/`)
Vite + React 18 + TypeScript strict, ohne UI-Framework, exakt gepinnte Versionen (`package-lock.json`, `npm ci --ignore-scripts`). Screens/Verhalten wie Prototyp: Tabs Heute/Trends/Coach/Pläne/Daten (Hash-Routing), Readiness-Ring, Check-in (2 Taps → `POST /api/checkins`), Chart (SVG wie Prototyp, Skalierung als getestete reine Funktion), Coach-Chat mit SSE (`fetch` + ReadableStream, Tool-Status „Liest: <tool>“, Verlauf aus `GET /api/chat`, „Chat leeren“ mit Bestätigung), Pläne (erledigt/löschen), Daten (Freigabe-Schalter, Ziel, Memory-Liste editierbar, Quellen, Agent-Aktivität, Push-Opt-in mit iOS-Hinweis „nur für auf dem Homescreen installierte PWAs“), Login-Screen, leere Zustände (keine Daten, Coach nicht konfiguriert = 503), Health-Check-Overlay mit Atemkreis (60 s, 10 s bei `demo_measure`; Escape schließt; `prefers-reduced-motion`), mobile first max-width 520 px. Markdown im Chat per eigener minimaler, XSS-sicherer Funktion (kein `dangerouslySetInnerHTML` mit ungefiltertem Text). Service Worker (`public/sw.js`): App-Shell-Cache, **nie** `/api` cachen, Push-Handler (`push` → `showNotification`, `notificationclick` → öffnet `/`). Manifest + Icons (192/512/maskable, apple-touch-icon 180) aus einem SVG erzeugt (Skript, Ergebnis committet). Dev: Vite-Proxy `/api` → `127.0.0.1:8000`. E2E: `web/e2e/run.mjs` (Playwright aus dem System, startet Server mit Seed-DB, Login, geht alle Flows durch, Screenshots nach `$TMPDIR`).

## Arbeitspakete

| P | Inhalt | Rolle |
|---|---|---|
| P1 | Backend: Auth (Login/Session/CSRF/Rate-Limit), `scripts/hash_password.py`, alle REST-Endpunkte oben, Push-Subscription, Brief-Erzeugung, statische Auslieferung + Header, Settings (`app_password_hash`, `session_secret`, `web_dist_dir`), ADR 0004 (Auth), `docs/setup-login.md` | implementer |
| P2 | Frontend `web/` komplett inkl. Vitest-Tests, SW, Manifest/Icons, E2E-Skript | implementer (parallel) |
| P3 | `Dockerfile` Multi-Stage (Node-Build der PWA → `/app/web`), CI (setup-node, `npm ci`), README-Abschnitt Web/Login, Compose-ENV (`APP_PASSWORD_HASH`, `SESSION_SECRET`, `API_TOKEN`) in `.env.example` | implementer (parallel) |
| T | Backend-Tests E1–E5 gegen diesen Vertrag (`server/tests/api/`) | test-writer (parallel) |
