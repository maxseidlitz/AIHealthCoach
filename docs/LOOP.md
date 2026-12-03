# Meilenstein-Loop „Baseline“

Wiederverwendbarer Arbeits-Loop für M0–M8 aus `docs/AGENT_BRIEF.md`.
Ziel: jeder Meilenstein läuft autonom von Plan bis PR durch, mit eingebauter
Qualitäts- und Sicherheitsprüfung. Max wird nur bei echten Entscheidungen
und fertigen PRs gefragt.

---

## 1. Ziel (je Meilenstein)

| | |
|---|---|
| Primärziel | Meilenstein Mn ist umgesetzt, wie Abschnitt 15 des Briefs ihn definiert. |
| Erfolgssignal | Ein PR `Mn: <Titel>` mit grünem Gate (`scripts/gate.sh`), allen Abnahmekriterien als abgehakter Checkliste, Review-Freigabe von `code-reviewer` und `security-reviewer`. |
| Abnahmeregel | Binär: jedes Abnahmekriterium ist durch einen Test, einen Befehl mit Ausgabe oder (nur wenn technisch unvermeidbar, z. B. iPhone) einen dokumentierten manuellen Prüfschritt belegt. |
| Scope | Nur Dateien, die der Meilenstein braucht. Keine Features späterer Meilensteine, keine Refactorings außerhalb des Scopes. |
| Eingaben | `docs/AGENT_BRIEF.md` (verbindlich), `docs/prototype/index.html` (UI), `docs/Health-Coach-App-Plan.md` (Hintergrund), `docs/loop/STATUS.md` (Zustand). |

## 2. Rollen (Subagenten unter `.claude/agents/`)

| Rolle | Aufgabe | Darf schreiben? |
|---|---|---|
| **Orchestrator** (Hauptsession) | Plant, verteilt, führt Gate aus, entscheidet weiter/retry/eskalieren, schreibt STATUS.md, öffnet PR | ja |
| `implementer` | Setzt genau ein Arbeitspaket um (Code + Doku), hält Scope | ja |
| `test-writer` | Schreibt Tests gegen die Spezifikation, **nicht** gegen die Implementierung (Formeln aus §8, Randfälle, Idempotenz) | nur `tests/`, Fixtures |
| `code-reviewer` | Liest den Diff gegen Brief + Plan: Korrektheit, Scope, Lesbarkeit, Testabdeckung, Abnahmekriterien | nein |
| `security-reviewer` | Prüft den Diff gegen die Security-Checkliste (§5 unten) | nein |

Parallelisierung: Arbeitspakete ohne gemeinsame Dateien laufen parallel
(je ein `implementer`), `test-writer` läuft parallel zum `implementer`
desselben Pakets. Reviewer laufen parallel zueinander, erst nach grünem Gate.

## 3. Zyklus je Meilenstein

```
0. VORBEREITEN  Branch claude/mN-<slug> vom letzten Meilenstein-Branch (bzw. main);
                STATUS.md: Meilenstein = in_progress
1. PLANEN       docs/loop/mN-plan.md: Abnahmekriterien → Arbeitspakete (≤ 6),
                je Paket: Dateien, Tests, Abhängigkeiten. Externe Formate:
                Quelle recherchieren und verlinken (§16 Brief).
                → Offene Frage zu Datenmodell/Kosten? ESKALIEREN (Stoppregel S2)
2. BAUEN        implementer + test-writer je Paket (parallel wo möglich),
                kleine thematische Commits
3. GATE         scripts/gate.sh  (ruff, ruff format --check, mypy strict server/app/core-Pfade,
                pytest, vitest/tsc sobald web/ existiert, gitleaks-artiger Secret-Scan)
                rot → Fix-Schleife (max. 3 Runden je Fehlerbild, s. §4)
4. REVIEW       code-reviewer ‖ security-reviewer auf `git diff <base>...HEAD`
                Befunde: BLOCKER | MAJOR | MINOR
                BLOCKER/MAJOR → implementer fixt → zurück zu 3
5. ABNAHME      Orchestrator prüft jedes Abnahmekriterium einzeln mit Beleg
                (Testname, Befehl + Ausgabe). Fehlt eines → zurück zu 2
6. ABSCHLIESSEN README + ADRs aktualisieren, STATUS.md fortschreiben,
                Push, Draft-PR mit Abnahme-Checkliste + Review-Zusammenfassung,
                PR als „ready“ markieren, Max benachrichtigen
7. WEITER       Nächsten Meilenstein starten (gestapelt auf diesem Branch),
                außer eine Stoppregel greift
```

## 4. Qualitätskontrolle

**Automatisch (Gate, jede Iteration):**
- `ruff check` + `ruff format --check` – 0 Befunde
- `mypy --strict` für `server/app/{analytics,tools,coach,agent,db,ingest}` (= „core“), normales mypy für den Rest
- `pytest -q` – 0 Fehler, keine übersprungenen Tests ohne Begründung; Coverage für `analytics/` und `tools/` ≥ 90 %
- ab M5: `tsc --noEmit`, `vitest run`, `vite build`
- ab M0: `docker compose config` valide; Docker-Build nur, wenn der Meilenstein Dockerfiles ändert
- Secret-Scan über den Diff (Regex auf Keys/Tokens, `.env` darf nicht getrackt sein)

**Review (je Meilenstein, nach grünem Gate):** siehe Rollen. Reviewer geben ein
strukturiertes Urteil zurück (`APPROVE` oder Befundliste mit Schweregrad).

**Fix-Schleife:**
- Je Fehlerbild (gleicher Test / gleiche Regel) max. **3** Fix-Versuche.
- Je Meilenstein max. **5** Gate→Review-Runden.
- Jeder Versuch wird in `docs/loop/STATUS.md` (Abschnitt „Versuche“) knapp protokolliert, damit nichts doppelt probiert wird.
- Verboten zum Grünmachen: Tests löschen/skippen/abschwächen, `# type: ignore` / `noqa` ohne Begründungskommentar, Abnahmekriterien umdeuten.

## 5. Security-Checkliste (security-reviewer)

1. Keine Secrets im Repo (Repo ist **öffentlich**): `.env` ignoriert, `.env.example` nur Platzhalter, keine echten Tokens in Fixtures/Tests.
2. Auth: `/ingest/*` Bearer-Token, `/mcp` `MCP_TOKEN`, `/api/*` Session-Cookie (HttpOnly, Secure, SameSite); Token-Vergleich mit `hmac.compare_digest`; kein Endpunkt ohne Auth außer `/health` und Login.
3. Tailnet-only: Compose bindet keine Ports an `0.0.0.0` öffentlich ohne Notwendigkeit; Doku verweist auf `tailscale serve`.
4. Keine Gesundheitswerte in Logs, Exceptions oder `agent_log.detail` (nur Metadaten).
5. Claude API: nur Tool-Ergebnisse/Aggregate, keine Rohsamples; in Tests immer gemockt, kein Netzwerkzugriff in Tests.
6. Eingaben: Pydantic-Validierung, Größenlimits für Ingest-Bodies, SQL nur parametrisiert/ORM.
7. Abhängigkeiten: gepinnt, keine unnötigen Pakete (ZimaBoard: RAM < 300 MB, schlanke Images).
8. Destruktive Endpunkte (Löschen, Demo-Reset) nur mit Auth + Bestätigung.

## 6. Stoppregeln

| # | Art | Bedingung | Verhalten |
|---|---|---|---|
| S1 | Erfolg | Abnahme komplett, Gate grün, beide Reviews `APPROVE` | PR fertig, Max kurz informieren, weiter mit nächstem Meilenstein |
| S2 | Entscheidung | Frage betrifft Datenmodell, Kosten (LLM-Aufrufe, Abos, Hardware), externe Formate ohne Quelle oder widerspricht dem Brief | **Anhalten**, Frage mit Empfehlung an Max (Entscheidungskarte). Unabhängige Pakete dürfen weiterlaufen. |
| S3 | Fehlschlag | Fix-Schleifen-Limit erreicht (3 je Fehlerbild / 5 Runden je Meilenstein) | Anhalten, Zustand + Hypothesen in STATUS.md, Max fragen |
| S4 | Blocker extern | Fehlt etwas aus §17 (API-Key, Hostname, Developer-Account, echtes Gerät) | Kriterium als „manuell offen“ markieren, Rest fertigstellen, im PR benennen; nicht blockieren, wenn mit Mock prüfbar |
| S5 | Budget | > 2 Meilensteine ohne Merge offen gestapelt | Pausieren bis Max merged (verhindert lange Review-Stapel) |
| S6 | Sicherheit | Security-BLOCKER, der nicht im Scope lösbar ist | Anhalten und fragen |

Nie ohne Max: Merge nach `main`, Force-Push, Änderungen am ZimaBoard/Produktion,
Kosten verursachende Accounts/Abos, Löschen von Branches.

## 7. Zustand zwischen Iterationen

- `docs/loop/STATUS.md` – Meilenstein-Status, aktuelle Phase, Iterationszähler, Versuchsprotokoll, offene Fragen, getroffene Entscheidungen (nicht neu verhandeln).
- `docs/loop/mN-plan.md` – Plan und Abnahme-Mapping je Meilenstein.
- `docs/adr/NNNN-*.md` – Architekturentscheidungen.
- Git-Historie + PR-Beschreibung – was geliefert wurde.

## 8. Kommunikation mit Max

Meldung nur bei: fertigem PR (S1), Entscheidung (S2), Abbruch (S3/S6), Pause (S5).
Format: Ergebnis zuerst, Link, max. ~80 Wörter. Fortschritt läuft still über die Checkliste.
