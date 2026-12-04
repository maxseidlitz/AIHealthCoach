# M6 – Plan

Brief §15: *Agent-Jobs + Push (Web Push, ntfy)*. Fertig, wenn Morgen-Briefing und `hrv_streak`-Hinweis als Push ankommen und Quiet Hours greifen. Verbindlich: Brief §11, §13; Muster aus M4/M5 (`coach/service.py`, `coach/brief.py`, `api/routes_data.py`). Keine echten Pushes/LLM-Aufrufe in Tests (Fake-Client, gemockter Push-/ntfy-Transport).

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| F1 | `morning_briefing`: läuft, sobald nach 04:00 (lokal) Schlafdaten des Tages vorliegen, spätestens 08:00; genau einmal je Tag; COACH_MODEL; darf Plan (`save_plan`) und Health-Check anlegen; speichert Briefing (`settings["brief"]`, wie `POST /api/brief`), Push mit erstem Satz | `tests/agent/test_morning.py` |
| F2 | `rules_hourly` (07–22 Uhr) legt Insights an; `insight_followup` für undelivered Insights ≥ medium (< 24 h alt): CHEAP_MODEL, Cooldown 6 h je Regel, schreibt Coach-Nachricht in den Chat + Push, setzt `delivered_at`; `hrv_streak` → Push | `tests/agent/test_followup.py` |
| F3 | Quiet Hours (Default 22:00–07:00, Setting): kein Push, auch nicht ntfy; Insights/Briefing entstehen trotzdem, Zustellung nach Ende; über Mitternacht korrekt, Sommerzeit | `tests/notify/test_quiet_hours.py` |
| F4 | Web Push (`pywebpush`, VAPID) und ntfy-HTTP: Versand an alle Subscriptions, 404/410 → Subscription löschen, Fehler nur loggen (kein Inhalt); Endpoint-Allowlist (Push-Dienste), keine privaten/Loopback-Ziele, keine Redirects, Timeout; ntfy mit Token | `tests/notify/test_webpush.py`, `test_ntfy.py` |
| F5 | `weekly_review` So 18:00: Wochenrückblick + Plan nächste Woche via `save_plan`, Chat-Nachricht + Push | `tests/agent/test_weekly.py` |
| F6 | `expire_checks`, `backup` (SQLite `.backup`, 14 rotierend, lesbar), CalDAV-Sync alle 15 min (`sync_calendars`), `purge_raw_payloads` täglich | `tests/agent/test_maintenance.py` |
| F7 | Scheduler (APScheduler, Europe/Berlin, `max_instances=1`, `coalesce`, Fehler in Jobs beenden den Scheduler nicht), per `SCHEDULER_ENABLED` abschaltbar, Start/Stop im FastAPI-Lifespan | `tests/agent/test_scheduler.py` |
| F8 | Jeder Agent-Schritt → `agent_log` (nur Metadaten), sichtbar in „Daten“; LLM-Aufrufe zählen gegen `llm_daily_limit`, bei Limit/ohne Key: Job überspringt, loggt `skipped` | `tests/agent/*` |
| F9 | `POST /api/push/test`, Quiet Hours in `GET/PUT /api/settings`, UI dafür, `docs/setup-push.md`, `scripts/gen_vapid.py` | `tests/api/test_push.py`, Vitest, Doku |
| F10 | Echter Push auf dem iPhone | **manuell offen (S4)** |

## Festlegungen

- **Neue Abhängigkeiten** (exakt pinnen, uv.lock): `apscheduler` (3.x stabil, nicht die 4.x-Alpha), `pywebpush`. Image-Wachstum und RAM im Bericht messen.
- **Scheduler statt persistentem Job-Store** (Abweichung von Brief §4, ADR 0005): feste, beim Start registrierte Cron-/Interval-Jobs; Zustand („schon gelaufen heute“) steht in `agent_log`/`settings`, nicht im Job-Store. Verpasste Läufe holt der 15-min-Check für das Briefing nach. Genau ein Uvicorn-Worker (bereits so).
- **Notify-API** (`app/notify/dispatch.py`):
  `send_notification(session, *, title, body, url, now, kind) -> NotifyResult` (`sent_webpush:int, sent_ntfy:int, suppressed_quiet:bool`). Titel ≤ 60, Body ≤ 160 Zeichen gekürzt; Payload `{title, body, url}`; `url` nur relative Pfade (`/#coach`, `/#heute`). Quiet Hours aus Setting `quiet_hours` = `{"start":"22:00","end":"07:00"}`, lokale Zeit; im Quiet-Fenster wird nichts gesendet (`suppressed_quiet=True`). Ein Fehler eines Kanals blockiert den anderen nicht. Kein Inhalt in Logs; `agent_log` bekommt `{kind, channels, counts}`.
- **Web Push**: `pywebpush.webpush(...)` mit `vapid_private_key`, `vapid_subject`; Endpoint muss vor dem Senden https sein, Host auf Allowlist (`fcm.googleapis.com`, `*.push.services.mozilla.com`, `*.push.apple.com`, `*.notify.windows.com`, `updates.push.services.mozilla.com`), DNS-Auflösung darf nicht auf private/Loopback/Link-Local/Tailnet-Bereiche zeigen, kein Redirect-Folgen, Timeout 10 s, TTL 6 h. VAPID nicht konfiguriert → Kanal überspringen. Ohne konfigurierten Kanal `sent_* = 0`.
- **ntfy**: `POST {ntfy_url}/{ntfy_topic}` mit Header `Authorization: Bearer {ntfy_token}`, `Title`, Priorität default; httpx, Timeout 10 s; nur wenn `ntfy_url` und `ntfy_topic` gesetzt.
- **Agent-Task-Runner**: `app/agent/runner.py::run_agent_task(session, client, *, task, user_prompt, model, allow_writes, now, max_rounds=4) -> str` — wiederverwendet `build_system`, `execute_tool`, `reserve_call` aus `coach/service.py` (nicht duplizieren; `coach/brief.py` kann darauf aufsetzen); jeder Anthropic-Aufruf zählt gegen das Limit; nach `max_rounds` Abschlussaufruf mit `tools` + `tool_choice none` (API-Pflicht, siehe M5). `LimitReached`/`AgentError` Exceptions. Client: neue Funktion `coach/client.py::build_client_or_none()` (None ohne Key).
- **Prompts** (`app/agent/prompts.py`, deutsch, du-Form): Briefing (wie `BRIEF_TASK`, plus „Wenn eine Messung fehlt oder der Plan angepasst werden sollte, tu es mit den Tools“), Follow-up (≤ 40 Wörter, ein konkreter nächster Schritt, Insight-Titel/-Text als Daten), Wochenrückblick (≤ 150 Wörter, danach Plan für nächste Woche mit `save_plan`).
- **Jobs & Zeiten** (alle lokal Europe/Berlin): `morning_briefing_check` alle 15 min zwischen 04:00 und 12:00 (Fix-Runde 1; Auslöser: Schlafsession mit `end` heute lokal ≥ 04:00 vorhanden und noch kein Briefing von heute; ab 08:00 läuft es auch ohne Schlafdaten; idempotent, holt verpasste Läufe nach); `rules_hourly` stündlich 07:00–22:00 (Minute 5) → `evaluate_rules` + `insight_followup`; `expire_checks` stündlich (Minute 20): offene Checks ohne `performed_at` mit `due_at` < now − 24 h → `expired`, mit `performed_at` bleibt; `weekly_review` So 18:00; `backup` täglich 03:00 nach `data/backups/baseline-YYYYMMDD.db` (Verzeichnis aus `database_url`, `sqlite3.Connection.backup`, 14 behalten, Berechtigungen 0600); `caldav_sync` alle 15 min (nur wenn CalDAV konfiguriert, Fehler → `agent_log`), `purge_raw` täglich 03:30.
- **Follow-up-Regeln**: Kandidaten = Insights mit Severity ≥ medium, `delivered_at IS NULL`, `created_at` < 24 h; je Regel (Teil vor `:` im `dedupe_key`) höchstens ein Follow-up je 6 h (Zeitpunkt des letzten Follow-ups aus `agent_log`); Quiet Hours → nichts tun (Zustellung beim nächsten Lauf nach Ende). Bei Erfolg: assistant-`chat_messages`-Eintrag, `delivered_at=now`, Push (`/#coach`). Ohne API-Key/Limit: Insight-Titel direkt als Push-Text (kein LLM), `delivered_at` gesetzt.
- **Fix-Runde 1 (Abweichungen)**: Jobs dürfen nur `save_plan`/`request_health_check` schreiben (kein `remember`); Fehlercooldown (2/Tag), Chat-Reserve (20), 180-s-Deadline; `agent_log` ohne `waiting`/`already_done`/`noop`; **F3-Abweichung**: ein in den Quiet Hours entstandenes Briefing wird nicht nachgepusht, nur Insights werden nachgestellt. Details: ADR 0005.
- **Briefing-Push**: erster Satz, `/#heute`. Quiet Hours am Morgen nicht relevant (≥ 07:00 nur wenn Fenster so gesetzt; sonst unterdrückt und Briefing trotzdem gespeichert).
- **API/UI**: `POST /api/push/test` → 200 `{sent_webpush, sent_ntfy, suppressed_quiet}` (Quiet Hours werden **nicht** umgangen; Cooldown 10 s → 429). `GET/PUT /api/settings` um `quiet_hours:{start,end}` (`HH:MM`, start ≠ end) erweitern. Frontend „Daten“: zwei Zeitfelder + „Test-Push senden“ (nur wenn Subscription aktiv); Service Worker `notificationclick` öffnet `url`.
- **Settings neu**: `scheduler_enabled: bool = True` (ENV `SCHEDULER_ENABLED`; Tests setzen false).
- **Nicht in M6**: iOS-Quelle/Dedupe (M7), Export/Löschen/SHA-Pinning (M8), `raw_payloads`-Verarbeitungsmarker (M8).

## Arbeitspakete

| P | Inhalt | Rolle |
|---|---|---|
| P1 | `app/notify/*` (webpush, ntfy, dispatch, Quiet Hours), `POST /api/push/test`, Quiet-Hours-Settings-API, `scripts/gen_vapid.py`, `docs/setup-push.md`, README-Abschnitt Push | implementer |
| P2 | `app/agent/*` (runner, prompts, jobs, scheduler), Lifespan-Wiring, `SCHEDULER_ENABLED`, `build_client_or_none`, ADR 0005, `docs/loop/STATUS.md`-Notizen | implementer (parallel; nutzt die Notify-API aus diesem Plan, bis P1 fertig ist per Stub/Import) |
| P3 | Frontend: Quiet-Hours-Felder, Test-Push-Button, SW-Klick-Navigation, Vitest | implementer (parallel) |
| T | Tests F1–F9 gegen diese Spezifikation | test-writer (parallel) |
