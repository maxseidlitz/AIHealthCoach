# Loop-Status

| Meilenstein | Status | Branch | PR | Gate-Runden |
|---|---|---|---|---|
| M0 Repo, Compose, Config, DB, Seed, CI | merged | claude/m0-foundation | #1 | 2 |
| M1 Analytik + Regeln | merged (mit #3) | claude/m1-analytics | #2, #3 | 2 |
| M2 Ingest HAE + Check-ins + CalDAV | merged | claude/m2-ingest | #3 | 2 |
| M3 Tool-Registry + MCP | merged | claude/m3-tools | #4 | 2 |
| M4 Coach-API | merged | claude/m4-coach | #5 | 2 |
| M5 PWA | merged | claude/m5-pwa | #6 | 2 |
| M6 Agent-Jobs + Push | merged | claude/m6-agent | #7 | 2 |
| M7 iOS-Sync-App | merged | claude/m7-ios | #8 | 2 |
| M8 Härtung | merged | claude/m8-hardening | #9 | 1 |
| M9 Ruhigeres Design (PWA) | merged | claude/project-thread-ojqrhh | #29 | 2 |
| M10 Homescreen-Widgets (iOS) | review_ready | claude/project-thread-ojqrhh | #30 | 2 |

## Aktuelle Phase
M0–M8 und Ollama-Anbindung (#19) gemergt. 2026-12-19: M9 (Redesign PWA nach docs/design/2026-12-redesign/) in Arbeit, Plan docs/loop/m9-plan.md. M9 gemergt (#29). M10 Widgets: PR #30. Manuell offen: Widgets auf dem iPhone (Developer-Account, Tailscale), Entscheidung Sperrbildschirm-Werte schwärzen (privacySensitive) bei Max.

## Getroffene Entscheidungen (nicht neu verhandeln)
- 2026-12-03: Spezifikation = docs/AGENT_BRIEF.md; Defaults aus §18 gelten.
- 2026-12-03: Loop freigegeben (Max). Meilensteine als gestapelte Branches claude/mN-<slug>, PR je Meilenstein.
- 2026-12-19: Max: OpenStrap/edge nicht als Basis (nur Apple Watch, kein WHOOP). Design ruhiger nach Entwurf docs/design/2026-12-redesign/, danach Homescreen-Widgets; Umsetzung per Loop mit Unteragenten.
- 2026-12-03: Datenmodell (Max): Import-Zeilen eindeutig über (source, source_id); calendar_events eindeutig über (uid, recurrence_id). ADR 0002.

## M6 P2 Notizen (Agent)
- 2026-12-04: `app/agent/*` (runner, prompts, jobs, scheduler) + Lifespan-Wiring + `SCHEDULER_ENABLED` + `build_client_or_none` + ADR 0005. Jobs laufen unter dem Coach-Lock (geteilt mit Chat/Briefing); `agent_log`-Aktionen: done, noop, waiting, already_done, skipped (reason), error (Typ), sent (Follow-up, Regel + Modus). mypy-Override für `apscheduler.*` (keine Typen).

## M8 Notizen
- 2026-12-04: H1-H7 umgesetzt (restore_backup.py, /api/export, DELETE /api/data + UI, Migration 0002, SHA-Pins + Dependabot + Gate-Check, setup-server/-mcp/-backup, ADR 0007). Manuell offen: echter Restore auf dem ZimaBoard. Fix-Runde 1: Settings-Allowlist beim Löschen (brief weg), pending/failed nach 90 Tagen bereinigt, WAL-Entfernung nach os.replace, Dependabot pip/npm/docker.

## Nach M8: Ollama-Anbindung
- 2026-12-07: Coach über Ollama (Anthropic-kompatibel, `ANTHROPIC_BASE_URL`). Neu: `LLM_TIMEOUT_SECONDS`, `LLM_DISABLE_THINKING`; letzte Tool-Runde trägt zusätzlich einen Hinweistext, weil Ollama `tool_choice` ignoriert. Anleitung docs/setup-ollama.md. Zeitabhängiger Scheduler-Test (CalDAV-Intervall ab festem Datum) auf Trigger-Startzeit umgestellt. Live-Test gegen echtes Ollama steht aus (auf Max' PC).

## Offene Fragen an Max
- (keine)

## Für spätere Meilensteine vorgemerkt
- M5: /api/* nutzt in M4 Bearer API_TOKEN (app/api/auth.py) – durch Session-Cookie-Login ergänzen; Bestätigungsdialog für „Chat löschen“.
- M6: Wirkung von request_health_check (Push) neu bewerten (Prompt-Injection via Kalendertitel möglich, Schaden begrenzt).
- M6: missing_measurement feuert täglich, solange ein überfälliger Check open ist – expire_checks muss Checks auf expired setzen.
- M6: Vor dem Push-Versand den Endpoint-Host der Subscription gegen eine Allowlist bekannter Push-Dienste prüfen (z. B. FCM, Mozilla autopush, Apple web.push.apple.com), private/Loopback/Link-Local-Adressen blockieren, keine Redirects folgen, Timeout setzen (SSRF-Schutz; Subscribe validiert nur Schema/Userinfo).
- M8 erledigt: Actions auf SHAs gepinnt (H5), raw_payloads-Marker (H4, ADR 0007).
- Offen: Schritte-Dedupe HAE↔iOS (M7, ADR 0006); nach HAE-Einrichtung echte Payload per scripts/check_hae_payload.py prüfen (C8, source-Stabilität).

## Versuche (Fix-Schleife)
<!-- Format: YYYY-MM-DD Mn | Fehlerbild | Versuch | Ergebnis -->
2026-12-03 M0 | Review Runde 1: Seed-Reset löscht Echtdaten (MAJOR), §14-Termin-Effekt ungetestet (MAJOR), 12 MINOR | Fix-Runde 1 | Gate grün, 79 Tests
2026-12-03 M0 | Re-Review: beide APPROVE, 5 MINOR | tmpfs-Optionen, gehärteter CI-Smoke, ADR 0001, engerer pytest.raises, Docs-Positivtest | Gate grün, 80 Tests
2026-12-03 M1 | Reviews APPROVE, 8 MINOR | Recompute-Grenze 730 Tage, Index-taugliche Start-Query, Event-Bucketing, HRV-Fallback Hauptschlaf, Regel-Fenster + exakte Dedupe-Keys, half-up sleep_debt, Docs | Gate grün, 268 Tests
2026-12-03 M2 | Review: Security MAJOR (Check-in-Auth nach Body-Parsing) + Minors | Fix-Runde 1, Re-Review APPROVE, Check-in-Zeitfenster nachgezogen | Gate grün
2026-12-03 M3 | Reviews: Sperre in get_overview umgehbar, unbegrenzte Schreibzugriffe, flaky stdio-Test (3 MAJOR) | Fix-Runde 1, Re-Review APPROVE | Gate grün, 709 Tests
2026-12-03 M4 | Reviews APPROVE, 11 MINOR (Lock-Freigabe bei Abbruch, Memory-Budget, Limit-Audit, Absatztrenner, DELETE-409, Doku) | Fix-Runde 1 | Gate grün, 814 Tests
2026-12-04 M5 | Code-Review MAJOR: Abschlussaufruf ohne tools bei tool_use-Blöcken (auch latent in M4); Security APPROVE + 9 MINOR | Fix-Runde 1 (tools + tool_choice none, Login atomar, Secure-Cookie, CSP, SW-URL, Push-Limit, Brief-Cooldown, expired-Checks) | Gate grün, 1201 Tests, E2E 11/11
2026-12-04 M6 | Security MAJOR: Prompt-Injection über Kalendertitel → `remember` in autonomen Jobs; Code-Review APPROVE; 10 MINOR | Fix-Runde 1 (Job-Tool-Whitelist, Titel neutralisiert, Fehlercooldown, Chat-Reserve, Deadline, Briefing-Catch-up bis 12:00, ntfy/Backup/Doku) | Gate grün, 1589 Tests
2026-12-04 M7 | Code-/Security-Review CHANGES_REQUESTED (Intervalllängen, Sleep-O(n·m), stabile Schlaf-ID, Schritte-Doppelzählung, Poison-Pill, Keychain/Redirect/Backup) | Fix-Runde 1 (Server-Caps, SleepIndex, SyncEngine/SleepPlanner/StepsPlanner im Core, Halbierung bei 4xx) | Gate grün, 59 Swift-Tests; App-Target nur per macOS-CI kompilierbar
2026-12-19 M9 | Code-Review MAJOR: Touch-Ziele < 44px; 10 MINOR (R6-Abdeckung Agent-Log, reason/mcp-Tests, TZ-Maskierung, relativeTime Zukunft, Tabs-ARIA, Check-Datum, Kontrastpaare, Zeitspalte, M10-Zeile, CLAUDE.md); Security APPROVE (Font-Links in Design-Refs entfernt) | Fix-Runde 1 (::before-Trefferflächen + E2E-Prüfung, logReason-Test, TZ New York, …), Re-Review APPROVE | Gate grün, vitest 240, E2E 15/15
2026-12-19 M10 | Reviews APPROVE (Code unter Vorbehalt CI ios), 9 MINOR (Token-Mindestlänge, Offline-Stand von gestern, Token-Speichern, Deep-Link ohne Ingest-Token, Widget-Namen, Safari-Hinweis, CI-Check .appex, config-Kommentar) | Fix-Runde 1 | Gate grün, pytest Widget 49, swift 92
