# Baseline – Arbeitsregeln für Claude

- Verbindliche Spezifikation: `docs/AGENT_BRIEF.md`. UI-Referenz: Aussehen `docs/design/2026-12-redesign/` (ADR 0008), Flows `docs/prototype/index.html`.
- Gearbeitet wird ausschließlich nach dem Loop in `docs/LOOP.md`. Zustand steht in `docs/loop/STATUS.md` – vor jedem Arbeitsschritt lesen, danach fortschreiben.
- Meilensteine (M0–M8 laut Brief §15, danach M9 ff. laut `docs/loop/STATUS.md`) strikt der Reihe nach; ein Meilenstein = ein Branch/PR.
- Bei Fragen zu Datenmodell oder Kosten: anhalten und Max fragen (Stoppregel S2).
- Qualitäts-Gate: `scripts/gate.sh` muss grün sein, bevor Review oder PR passiert.
- Subagenten: `implementer`, `test-writer`, `code-reviewer`, `security-reviewer` (`.claude/agents/`).
- Repo ist öffentlich: niemals Secrets, echte Tokens oder echte Gesundheitsdaten committen.
- Anthropic-API in Tests immer mocken; keine Netzwerkzugriffe in Tests.
- Keine Gesundheitswerte in Logs.
- Externe Formate (HAE, CalDAV, HealthKit) nur mit verlinkter Quelle im Code-Kommentar.
- Kommunikation mit Max auf Deutsch, du-Form. Code, Bezeichner und Commits auf Englisch.
