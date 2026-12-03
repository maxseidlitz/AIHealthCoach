# Loop-Status

| Meilenstein | Status | Branch | PR | Gate-Runden |
|---|---|---|---|---|
| M0 Repo, Compose, Config, DB, Seed, CI | review_ready | claude/m0-foundation | (PR folgt) | 2 |
| M1 Analytik + Regeln | offen | – | – | 0 |
| M2 Ingest HAE + Check-ins + CalDAV | offen | – | – | 0 |
| M3 Tool-Registry + MCP | offen | – | – | 0 |
| M4 Coach-API | offen | – | – | 0 |
| M5 PWA | offen | – | – | 0 |
| M6 Agent-Jobs + Push | offen | – | – | 0 |
| M7 iOS-Sync-App | offen | – | – | 0 |
| M8 Härtung | offen | – | – | 0 |

## Aktuelle Phase
M0: PR offen, wartet auf Merge durch Max. Nächster Schritt: M1 (gestapelt auf claude/m0-foundation).

## Getroffene Entscheidungen (nicht neu verhandeln)
- 2026-12-03: Spezifikation = docs/AGENT_BRIEF.md; Defaults aus §18 gelten.
- 2026-12-03: Loop freigegeben (Max). Meilensteine als gestapelte Branches claude/mN-<slug>, PR je Meilenstein.
- 2026-12-03: Datenmodell (Max): Import-Zeilen eindeutig über (source, source_id); calendar_events eindeutig über (uid, recurrence_id). ADR 0002.

## Offene Fragen an Max
- (keine)

## Versuche (Fix-Schleife)
<!-- Format: YYYY-MM-DD Mn | Fehlerbild | Versuch | Ergebnis -->
2026-12-03 M0 | Review Runde 1: Seed-Reset löscht Echtdaten (MAJOR), §14-Termin-Effekt ungetestet (MAJOR), 12 MINOR | Fix-Runde 1 | Gate grün, 79 Tests
2026-12-03 M0 | Re-Review: beide APPROVE, 5 MINOR | tmpfs-Optionen, gehärteter CI-Smoke, ADR 0001, engerer pytest.raises, Docs-Positivtest | Gate grün, 80 Tests
