# Loop-Status

| Meilenstein | Status | Branch | PR | Gate-Runden |
|---|---|---|---|---|
| M0 Repo, Compose, Config, DB, Seed, CI | review_ready | claude/m0-foundation | #1 | 2 |
| M1 Analytik + Regeln | review_ready | claude/m1-analytics | #2 | 2 |
| M2 Ingest HAE + Check-ins + CalDAV | in_progress | claude/m2-ingest | – | 0 |
| M3 Tool-Registry + MCP | offen | – | – | 0 |
| M4 Coach-API | offen | – | – | 0 |
| M5 PWA | offen | – | – | 0 |
| M6 Agent-Jobs + Push | offen | – | – | 0 |
| M7 iOS-Sync-App | offen | – | – | 0 |
| M8 Härtung | offen | – | – | 0 |

## Aktuelle Phase
M0 #1 und M1 #2 warten auf Merge. M2: Bauen (P1, P2, Tests). Danach Pause (S5), bis Max merged.

## Getroffene Entscheidungen (nicht neu verhandeln)
- 2026-12-03: Spezifikation = docs/AGENT_BRIEF.md; Defaults aus §18 gelten.
- 2026-12-03: Loop freigegeben (Max). Meilensteine als gestapelte Branches claude/mN-<slug>, PR je Meilenstein.
- 2026-12-03: Datenmodell (Max): Import-Zeilen eindeutig über (source, source_id); calendar_events eindeutig über (uid, recurrence_id). ADR 0002.

## Offene Fragen an Max
- (keine)

## Für spätere Meilensteine vorgemerkt
- M6: missing_measurement feuert täglich, solange ein überfälliger Check open ist – expire_checks muss Checks auf expired setzen.
- M8: GitHub Actions auf Commit-SHAs pinnen.
- M6/M8: raw_payloads processed_at/Status-Marker; Schritte-Dedupe HAE↔iOS (M7); nach HAE-Einrichtung echte Payload per scripts/check_hae_payload.py prüfen (C8, source-Stabilität).

## Versuche (Fix-Schleife)
<!-- Format: YYYY-MM-DD Mn | Fehlerbild | Versuch | Ergebnis -->
2026-12-03 M0 | Review Runde 1: Seed-Reset löscht Echtdaten (MAJOR), §14-Termin-Effekt ungetestet (MAJOR), 12 MINOR | Fix-Runde 1 | Gate grün, 79 Tests
2026-12-03 M0 | Re-Review: beide APPROVE, 5 MINOR | tmpfs-Optionen, gehärteter CI-Smoke, ADR 0001, engerer pytest.raises, Docs-Positivtest | Gate grün, 80 Tests
2026-12-03 M1 | Reviews APPROVE, 8 MINOR | Recompute-Grenze 730 Tage, Index-taugliche Start-Query, Event-Bucketing, HRV-Fallback Hauptschlaf, Regel-Fenster + exakte Dedupe-Keys, half-up sleep_debt, Docs | Gate grün, 268 Tests
