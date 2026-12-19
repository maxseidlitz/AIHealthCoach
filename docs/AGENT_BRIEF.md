# Auftrag an den Coding Agent: „Baseline“ – persönlicher Health-Coach

> Lies dieses Dokument vollständig, bevor du Code schreibst. Es ist die verbindliche Spezifikation.
> UI-Referenz: Aussehen nach `docs/design/2026-12-redesign/` (seit M9, ADR 0008); Verhalten und Flows nach `docs/prototype/index.html` (klickbarer Prototyp).
> Planungsdokument mit Hintergrund: `docs/Health-Coach-App-Plan.md`.

---

## 1. Ziel

Baue eine selbst gehostete Software für **einen Nutzer** (Max), die Apple-Health-Daten mit Kontext (Kalender, Arbeitszeit, subjektiver Stress) zusammenführt, lokal auswertet und über einen **KI-Coach (Claude API)** proaktiv Hinweise, Auswertungen sowie Trainings- und Wellnesspläne liefert. Dieselben Daten sind über einen **MCP-Server** für Claude Desktop / Claude Code abfragbar.

**Kernprinzipien**
1. Local first: Rohdaten liegen nur auf dem eigenen Server. An die Claude API gehen nur Tool-Ergebnisse (bevorzugt Aggregate).
2. Zahlen rechnet der Code, nicht das Modell. Das Modell interpretiert und plant.
3. Eine Tool-Registry für Coach, Agent und MCP – keine doppelte Logik.
4. Proaktiv: Der Server prüft selbst und meldet sich per Push.

## 2. Feste Entscheidungen

| Thema | Entscheidung |
|---|---|
| Datenquelle | **Beides parallel:** (a) App „Health Auto Export“ pusht per REST an den Server, (b) eigene schlanke iOS-Sync-App (SwiftUI + HealthKit) als zweite Quelle. Beide schreiben ins selbe Datenmodell. |
| Server-Host | **ZimaBoard** (ZimaOS, Docker), erreichbar nur über **Tailscale**. Ressourcen sind knapp: kein Postgres, kein lokales LLM, schlanke Images. |
| Frontend | **Web-App/PWA**, installierbar auf dem iPhone-Homescreen, ruhiges flaches Dunkel-Design nach `docs/design/2026-12-redesign/` (bis M8: Liquid Glass aus dem Prototyp). |
| KI | **Claude API** (Anthropic Messages API mit Tool Use, Streaming). |
| Push | Web Push (VAPID) an die installierte PWA; Fallback **ntfy** (selbst gehostet). |
| Kalender | iCloud-Kalender per **CalDAV** (app-spezifisches Passwort). Später optional EventKit über die iOS-App. |

## 3. Nicht-Ziele (für diesen Auftrag)

- Kein Multi-User, keine Registrierung, kein App-Store-Release.
- Keine Android-/Garmin-/Oura-Anbindung (Architektur aber erweiterbar halten).
- Keine Diagnosen oder medizinischen Aussagen.
- Kein lokales LLM.

## 4. Tech-Stack

| Bereich | Wahl |
|---|---|
| Backend | Python 3.12, **FastAPI**, Uvicorn, Pydantic v2 |
| DB | **SQLite** (WAL-Modus) via SQLAlchemy 2 + Alembic; Analysen mit SQL/pandas oder polars |
| Scheduler | APScheduler im selben Prozess (persistenter Job-Store in SQLite) |
| KI | `anthropic` Python SDK; Modelle per ENV: `COACH_MODEL=claude-sonnet-5-5`, `CHEAP_MODEL=claude-haiku-5-5` |
| MCP | Offizielles Python-MCP-SDK (FastMCP), **Streamable HTTP** unter `/mcp` + `stdio`-Entry für lokale Entwicklung |
| Kalender | `caldav` + `icalendar` |
| Push | `pywebpush` (VAPID) + ntfy-HTTP |
| Frontend | **Vite + TypeScript + React**, PWA (Manifest + Service Worker), kein UI-Framework; CSS aus dem Prototyp übernehmen |
| iOS | SwiftUI, HealthKit, iOS 18+, ohne Drittbibliotheken |
| Qualität | pytest, ruff, mypy (strict für `server/core`), Vitest für Frontend-Logik |
| Deployment | `docker-compose.yml` (Services: `api`, `web` (statisch, über api ausgeliefert oder Caddy), `ntfy`), Images für **linux/amd64** |
| HTTPS | `tailscale serve` liefert TLS-Zertifikat (Pflicht für Service Worker und Web Push) |

## 5. Repo-Struktur

```
baseline/
├── server/
│   ├── app/
│   │   ├── main.py            # FastAPI-App, Routen-Registrierung
│   │   ├── config.py          # Settings aus ENV
│   │   ├── db/                # Modelle, Session, Alembic
│   │   ├── ingest/            # hae.py (Health Auto Export), ios.py, caldav_sync.py
│   │   ├── analytics/         # baselines.py, readiness.py, patterns.py, rules.py
│   │   ├── tools/             # registry.py + ein Modul je Tool (EINE Quelle für Coach/Agent/MCP)
│   │   ├── coach/             # prompts.py, chat.py (Tool-Loop, Streaming), memory.py
│   │   ├── agent/             # jobs.py (Scheduler), briefing.py, weekly.py
│   │   ├── notify/            # webpush.py, ntfy.py
│   │   ├── mcp_server.py      # FastMCP, nutzt tools/registry
│   │   └── api/               # REST-Routen für die PWA
│   ├── scripts/seed_testdata.py
│   └── tests/
├── web/                       # PWA
├── ios/BaselineSync/          # Xcode-Projekt
├── deploy/                    # docker-compose.yml, .env.example, Caddyfile (optional)
└── docs/                      # Prototyp, Plan, ADRs
```

## 6. Datenmodell (SQLite)

Alle Zeiten als UTC gespeichert, Anzeige in `Europe/Berlin`. Jede importierte Zeile hat `source` und eine eindeutige `source_id` → Import ist idempotent (Upsert).

| Tabelle | Wichtige Felder |
|---|---|
| `raw_payloads` | id, source, received_at, body (JSON) – jeder Ingest-Body wird roh gespeichert (Replay/Debug), 30 Tage Aufbewahrung |
| `samples` | id, metric (`hrv`, `resting_hr`, `heart_rate`, `steps`, `active_energy`, `vo2max`, `respiratory_rate`, …), start, end, value, unit, source, source_id (unique) |
| `sleep_sessions` | id, start, end, asleep_min, deep_min, rem_min, core_min, awake_min, source, source_id |
| `workouts` | id, type, start, end, duration_min, energy_kcal, avg_hr, distance_km, source, source_id |
| `calendar_events` | id, uid, calendar, title, start, end, all_day, updated_at |
| `checkins` | id, at, stress (1–5), energy (1–5), mood (1–5, optional), note |
| `daily_summary` | date (PK), sleep_h, hrv_ms (Morgenwert: Median der Werte 0–10 Uhr bzw. erster Wert nach Schlafende), rhr, steps, cal_h, meetings, work_h, workout_min, stress, energy, readiness, computed_at |
| `health_checks` | id, kind (`breathing_1min`, `outdoor_run_vo2`, `checkin`), requested_at, due_at, reason, status (`open`/`done`/`expired`), result_json |
| `plan_items` | id, date, time, title, minutes, type (`Training`/`Wellness`), note, done, created_by (`coach`/`user`), calendar_uid (nullable) |
| `chat_messages` | id, role, content, tool_calls_json, created_at |
| `coach_memory` | key, value (Ziele, Verletzungen, Vorlieben – vom Nutzer editierbar) |
| `insights` | id, created_at, kind, severity, title, body, dedupe_key, delivered_at |
| `agent_log` | id, at, job, action, detail (keine Rohgesundheitsdaten im Log) |
| `settings` | key, value (u. a. `share_daily_data`, `goal`, Quiet Hours, Tageslimit LLM) |
| `push_subscriptions` | endpoint, keys, created_at |

`daily_summary` wird nach jedem Ingest für die betroffenen Tage neu berechnet.

## 7. Datenaufnahme

### 7.1 Health Auto Export → `POST /ingest/hae`
- Auth: Header `Authorization: Bearer <INGEST_TOKEN>`.
- **Prüfe das tatsächliche JSON-Format anhand der offiziellen Doku/Wiki von Health Auto Export** (GitHub `Lybron/health-auto-export`) und lege echte Beispiel-Payloads als Fixtures in `server/tests/fixtures/hae/` ab. Rate keine Feldnamen. Erwartet wird grob `data.metrics[]` (name, units, data[]) und `data.workouts[]`; Schlaf kommt als eigene Metrik.
- Mapping-Tabelle HAE-Metrikname → interner `metric` in `ingest/hae.py`, unbekannte Metriken loggen und ignorieren.
- Antwort schnell (< 1 s): roh speichern, Verarbeitung im Hintergrund-Task.
- Doku in `docs/setup-health-auto-export.md`: welche Automationen anlegen (Metriken, Workouts, Intervall, URL `https://<tailscale-host>/ingest/hae`, Header).

### 7.2 iOS-Sync-App → `POST /ingest/ios`
- Eigenes, schlankes Schema (Pydantic), versioniert (`schema_version: 1`): Liste von `samples`, `sleep`, `workouts` mit HealthKit-UUID als `source_id`.
- iOS-App (Umfang in Abschnitt 12): `HKObserverQuery` + `enableBackgroundDelivery` für HRV, Ruhepuls, Schlaf, Workouts, Schritte; `HKAnchoredObjectQuery` mit persistiertem Anchor je Typ → nur Deltas senden.
- Duplikate zwischen HAE und iOS: Dedupe über (metric, start, end, value) mit Toleranz; iOS-Quelle hat Vorrang.

### 7.3 Kalender (CalDAV)
- Job alle 15 Min: Events von heute −60 bis +14 Tage laden, Upsert über `uid`.
- Konfigurierbar, welche Kalender zählen (ENV `CALDAV_CALENDARS`, kommagetrennt).
- `cal_h` = Summe der Dauer nicht-ganztägiger Events, überlappende Events zusammenführen. `work_h` = Events aus Kalendern in `WORK_CALENDARS`.

### 7.4 Check-ins
- `POST /api/checkins` aus der PWA.
- Zusätzlich `POST /ingest/checkin` (Bearer-Token) für einen iOS-Kurzbefehl; Anleitung in `docs/`.

## 8. Analytik (deterministisch, vollständig unit-getestet)

| Funktion | Definition |
|---|---|
| Baseline | Mittelwert der letzten 30 Tage **ohne heute**, mindestens 10 Datentage, sonst `None` |
| Readiness (0–100) | `clamp(62 + (hrv−baseHRV)·1.6 + (sleep_h−7.4)·9 − (rhr−baseRHR)·2 − max(0, cal_h−4)·2.5, 5, 99)` – Formel in einer Konstante, später kalibrierbar |
| HRV-Streak | Anzahl aufeinanderfolgender Tage bis heute mit HRV < Baseline − 3 ms |
| Schlafdefizit | Σ max(0, 7.5 − sleep_h) der letzten 7 Tage |
| Termin-Effekt | Ø HRV am Folgetag nach Tagen mit cal_h > 5 vs. ≤ 5 (nur bei ≥ 8 Tagen je Gruppe ausgeben) |
| Vorschau-Last | Σ cal_h und Anzahl Events der nächsten 5 Tage |

**Regeln (`analytics/rules.py`)** erzeugen `insights` mit `dedupe_key` (max. 1 je Regel und Tag):
- `hrv_streak` ≥ 3 Tage
- `sleep_debt` ≥ 3 h
- `heavy_week` Vorschau-Last ≥ 24 h
- `missing_checkin` nach 19 Uhr ohne Check-in
- `missing_measurement` offener Health-Check überfällig

## 9. Tool-Registry (gemeinsam für Coach, Agent, MCP)

Jedes Tool: Name, Beschreibung, JSON-Schema, Python-Funktion, Flag `writes: bool`. Ausgaben kompakt (Aggregate, gerundete Werte).

| Tool | Zweck |
|---|---|
| `get_overview()` | Heute: Readiness, Baselines, Streak, Schlafdefizit, Termin-Last heute + 5 Tage, Check-in, Ziel |
| `get_days(days≤30)` | Tageswerte aus `daily_summary`; gesperrt, wenn `share_daily_data=false` (dann Fehlertext) |
| `get_trend(metric, days≤90)` | Zeitreihe + Ø/Min/Max + Baseline |
| `get_calendar(days≤14)` | Events ab heute |
| `get_patterns()` | Termin-Effekt und weitere berechnete Zusammenhänge |
| `get_checkins(days≤30)` | Check-ins |
| `get_plan(from, to)` | Plan-Einheiten |
| `save_plan(items, replace_from)` | Ersetzt Plan ab Datum; prüft Kollision mit Kalender-Events und lehnt kollidierende Slots mit Fehlermeldung ab |
| `request_health_check(kind, due_at, reason)` | Legt Health-Check an + Push |
| `remember(key, value)` | Coach-Gedächtnis schreiben (Ziele, Vorlieben, Verletzungen) |

Schreibende Tools sind im MCP-Server standardmäßig aktiv, per Setting abschaltbar.

## 10. Coach (Chat)

- `POST /api/chat` → **Server-Sent Events** mit Text-Deltas und Tool-Status (`{type:"tool", name}`), damit die PWA wie im Prototyp „Liest: get_days“ anzeigt.
- Tool-Loop serverseitig, max. 8 Tool-Runden je Antwort.
- Kontext: letzte 20 Nachrichten + `coach_memory` + System-Prompt.
- System-Prompt (in `coach/prompts.py`, Basis aus dem Prototyp): Deutsch, du-Form, knapp, konkrete Zahlen aus Tools, Pläne immer via `save_plan` in freie Kalender-Slots, keine Diagnosen, bei Warnsignalen (z. B. Ruhepuls dauerhaft stark erhöht, Brustschmerz erwähnt) Arztverweis, max. ~150 Wörter.
- Prompt Caching für System-Prompt und Tool-Definitionen aktivieren.
- Kostenbremse: Tageslimit an LLM-Aufrufen (Setting, Default 60), danach freundliche Meldung.

## 11. Proaktiver Agent (Scheduler)

| Job | Trigger | LLM? | Ergebnis |
|---|---|---|---|
| `recompute` | nach jedem Ingest | nein | `daily_summary`, Regeln |
| `morning_briefing` | erste Schlafdaten nach 04:00 eingegangen, spätestens 08:00 | ja (`COACH_MODEL`) | Briefing (1 Satz Lage + 3 Punkte mit Uhrzeiten), Push, ggf. Planänderung + Health-Check |
| `rules_hourly` | stündlich 07–22 Uhr | nein | `insights` |
| `insight_followup` | neues Insight mit Severity ≥ medium | ja (`CHEAP_MODEL`), Cooldown 6 h je Regel | kurze Coach-Nachricht + Push |
| `weekly_review` | So 18:00 | ja | Wochenrückblick, Plan für nächste Woche via `save_plan` |
| `expire_checks` | stündlich | nein | überfällige Health-Checks → `expired` |
| `backup` | täglich 03:00 | nein | SQLite-Backup (`.backup`), 14 Stück rotierend |

Quiet Hours (Default 22:00–07:00): keine Pushes. Alles, was der Agent tut, landet in `agent_log` und ist in der PWA unter „Daten“ sichtbar.

## 12. Clients

### 12.1 PWA (`web/`)
Screens **Heute, Trends, Coach, Pläne, Daten** mit Flows wie im Prototyp und Aussehen nach `docs/design/2026-12-redesign/` (M9), plus Health-Check-Overlay (Atemkreis, 60 s; Ergebnis = nächster HRV-Wert, der danach per Sync eingeht – bis dahin Status „wartet auf Watch-Daten“).
- Daten nur über `/api/*`; kein Business-Logik-Duplikat im Frontend.
- Login: ein Passwort (Argon2-Hash in ENV) → HttpOnly-Session-Cookie, 30 Tage.
- Web-Push-Opt-in-Button auf „Daten“; Hinweis, dass iOS Push nur für auf dem Homescreen installierte PWAs erlaubt.
- Leere Zustände sauber (noch keine Daten, Coach nicht konfiguriert).
- Mobile first, max-width 520 px, `prefers-reduced-motion` respektieren.

### 12.2 iOS-Sync-App (`ios/BaselineSync`)
Bewusst klein – **keine zweite UI der PWA**:
- Onboarding: Server-URL + Token eingeben, HealthKit-Berechtigungen anfragen.
- Hintergrund-Sync wie in 7.2, Retry mit Backoff, Status-Screen (letzter Sync je Typ, Fehler).
- Optional: Watch-Atemsitzung kann nicht per Code gestartet werden – stattdessen lokale Notification „Öffne Achtsamkeit auf der Watch“, wenn ein Health-Check fällig ist.
- Voraussetzung: Apple Developer Program (Max legt es an). Bis dahin nur Simulator/Build-Fähigkeit sicherstellen.
- Widgets (M10, Max 2026-12-19): WidgetKit-Erweiterung `BaselineWidgets` mit Homescreen- und Sperrbildschirm-Widgets nach `docs/design/2026-12-redesign/Widgets.png`. Sie zeigen nur eine Zusammenfassung des Tages (Daten über `GET /widget/summary`, eigenes `WIDGET_TOKEN`, ADR 0009) und öffnen beim Antippen die PWA – die App bleibt damit „keine zweite UI der PWA“. Server-URL und letzter Stand liegen in einer App Group, das Widget-Token im Keychain mit geteilter Access Group. Einrichtung: `docs/setup-widgets.md`.

### 12.3 MCP
- `/mcp` (Streamable HTTP, Bearer-Token `MCP_TOKEN`) + `python -m app.mcp_server --stdio`.
- README-Abschnitt mit fertiger Konfiguration für Claude Desktop und Claude Code.

## 13. Sicherheit & Datenschutz

- Server nur im Tailnet erreichbar; keine Port-Freigabe am Router.
- Secrets nur in `.env` (nie committen), `.env.example` pflegen.
- Logs ohne Gesundheitswerte; `agent_log.detail` nur Metadaten.
- An die Claude API gehen ausschließlich Tool-Ergebnisse und Chatverlauf; keine Rohsamples.
- Export-Endpunkt `GET /api/export` (ZIP mit JSON aller Tabellen) und „Alle Daten löschen“ in „Daten“ (mit Bestätigungsdialog im UI).

## 14. Testdaten

`scripts/seed_testdata.py --days 60 --seed 7` erzeugt realistische Daten nach der Logik des Prototyps (`makeData` in `docs/prototype/index.html`): Termin-Last beeinflusst Schlaf und HRV am Folgetag, letzte 4 Tage sinkende HRV, volle Folgewoche im Kalender. Flag `DEMO_MODE=true` erlaubt Reset per UI. Alle Tests laufen gegen diese Daten.

## 15. Meilensteine & Abnahmekriterien

Arbeite strikt in dieser Reihenfolge. Nach jedem Meilenstein: Tests grün, README aktualisiert, kurze Zusammenfassung was fertig ist und was offen.

| # | Inhalt | Fertig, wenn … |
|---|---|---|
| M0 | Repo, Docker-Compose, Config, DB + Alembic, Seed-Skript, CI-Skripte (ruff, mypy, pytest) | `docker compose up` startet auf amd64; `/health` antwortet; Seed füllt DB |
| M1 | Analytik + Regeln + `daily_summary` | Unit-Tests decken alle Formeln aus Abschnitt 8 inkl. Randfälle (fehlende Tage, < 10 Datentage) |
| M2 | Ingest HAE + Check-ins + CalDAV | Echte HAE-Fixture wird importiert, doppelter Import erzeugt keine Duplikate; CalDAV gegen Mock-Server getestet |
| M3 | Tool-Registry + MCP-Server | Claude Desktop beantwortet „Wie war meine Erholung diese Woche?“ mit Seed-Daten |
| M4 | Coach-API (SSE, Tool-Loop, Memory, Limits) | Chat erstellt per `save_plan` einen 7-Tage-Plan ohne Kalenderkollision; Test mit gemocktem Anthropic-Client |
| M5 | PWA (alle Screens, Login, Push-Opt-in) | Auf dem iPhone installierbar, alle Prototyp-Flows funktionieren gegen echte API |
| M6 | Agent-Jobs + Push (Web Push, ntfy) | Morgen-Briefing und `hrv_streak`-Hinweis kommen als Push an; Quiet Hours greifen |
| M7 | iOS-Sync-App | Builds im Simulator; auf Gerät (sobald Developer-Account da) kommen neue HRV-Werte innerhalb ~1 h im Server an |
| M8 | Härtung | Backup/Restore getestet, Export/Löschen, Doku `docs/setup-*.md` vollständig |
| M9 | Ruhigeres Design der PWA (Max, 2026-12-19) | Alle Screens nach `docs/design/2026-12-redesign/`, Tab-Leiste angedockt, keine Rohbezeichner sichtbar, alle Flows grün (`docs/loop/m9-plan.md`) |
| M10 | Homescreen-Widgets in der iOS-App | Widgets nach docs/design/2026-12-redesign/Widgets.png, Daten über GET /widget/summary; CI baut App + Erweiterung; Gerät manuell offen |

## 16. Arbeitsregeln für dich

- Kleine, thematische Commits; ein Meilenstein = ein Branch/PR.
- Keine Annahmen über externe Formate (HAE, CalDAV, HealthKit) ohne Quelle – Quelle im Code-Kommentar verlinken.
- Jede Formel und jedes Tool hat Tests; Anthropic-API in Tests immer gemockt.
- Architekturentscheidungen als kurze ADR in `docs/adr/`.
- Ressourcen des ZimaBoards im Blick: Image-Größe, RAM < 300 MB im Leerlauf.
- **Wenn etwas unklar ist oder eine Entscheidung das Datenmodell oder Kosten betrifft: anhalten und fragen**, nicht raten.

## 17. Was Max bereitstellt

- Anthropic-API-Key (`ANTHROPIC_API_KEY`)
- Health Auto Export Premium auf dem iPhone
- iCloud-App-spezifisches Passwort + Namen der relevanten Kalender
- Tailscale-Hostname des ZimaBoards
- Apple Developer Program (für M7 auf echtem Gerät)

## 18. Offene Punkte (Defaults gesetzt, änderbar)

| Punkt | Default |
|---|---|
| Welche Kalender zählen als „Arbeit“ | `WORK_CALENDARS` leer → `work_h` = 0, bis gesetzt |
| Quiet Hours | 22:00–07:00 |
| Tageslimit LLM-Aufrufe | 60 |
| Trainingsziel | aus `coach_memory`, initial leer → Coach fragt im ersten Chat nach |
