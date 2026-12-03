# M3 – Plan

Brief §9 (Tool-Registry), §12.3 (MCP), §15 M3: *Tool-Registry + MCP-Server*. Fertig, wenn Claude Desktop „Wie war meine Erholung diese Woche?“ mit Seed-Daten beantwortet.

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| D1 | Eine Registry (`app/tools/registry.py`) für alle 10 Tools aus §9: Name, Beschreibung, JSON-Schema, Funktion, `writes`-Flag | `tests/tools/test_registry.py` |
| D2 | Jedes Tool hat Verhalten + Schema-Validierung getestet, Ausgaben kompakt (Aggregate, gerundet) | `tests/tools/test_*.py` |
| D3 | `get_days` gesperrt bei `share_daily_data=false` (Fehlertext); `save_plan` lehnt Kalender-Kollisionen ab | `test_get_days.py`, `test_save_plan.py` |
| D4 | MCP-Server (FastMCP) unter `/mcp` (Streamable HTTP, Bearer `MCP_TOKEN`) und `python -m app.mcp_server --stdio` | `tests/test_mcp_server.py` (echter MCP-Client gegen die ASGI-App bzw. stdio-Subprozess) |
| D5 | Schreibende Tools standardmäßig aktiv, per Setting `mcp_write_tools=false` abschaltbar (dann nicht gelistet und nicht aufrufbar) | `test_mcp_server.py` |
| D6 | README-Abschnitt mit fertiger Konfiguration für Claude Desktop und Claude Code | README |
| D7 | Claude Desktop beantwortet die Beispielfrage | **manuell offen (S4)**: Test beweist, dass der MCP-Client alle Tools sieht und `get_overview`/`get_days` Seed-Daten liefern; die Antwort in Claude Desktop prüft Max |

## Festlegungen

- **Registry:** `Tool` (frozen dataclass: `name`, `description`, `input_model` (Pydantic-Modell → JSON-Schema), `handler(session, args, now) -> dict`, `writes: bool`). `REGISTRY: dict[str, Tool]`, `list_tools(include_writes: bool)`, `call_tool(session, name, arguments, now, allow_writes) -> dict` mit Validierung (Pydantic) und einheitlichen Fehlern (`ToolError(message)`; Text ohne Gesundheitswerte). Anthropic-Tool-Format via `to_anthropic_schema()` (für M4), MCP-Format via FastMCP.
- Ein Modul je Tool unter `app/tools/` (`overview.py`, `days.py`, `trend.py`, `calendar.py`, `patterns.py`, `checkins.py`, `plan.py` (get_plan + save_plan), `health_check.py`, `memory.py`). Logik der Analytik wird **nur aufgerufen**, nie dupliziert (`app.analytics.*`).
- **Ausgaben:** kompakte Dicts, Zahlen gerundet (Stunden 1–2 Stellen, ms/bpm 0–1), Datumsangaben ISO (`YYYY-MM-DD`), Zeiten lokal (`Europe/Berlin`) als `HH:MM`. Keine Rohsamples.
- `get_overview()`: Readiness, Baselines (HRV, RHR, Schlaf), Streak, Schlafdefizit, Termin-Last heute + Vorschau 5 Tage, heutiger Check-in, Ziel (aus `coach_memory['goal']`).
- `get_days(days≤30)`, `get_trend(metric, days≤90)` (metric ∈ `hrv, rhr, sleep_h, steps, cal_h, readiness, stress, energy`; Zeitreihe + Ø/Min/Max + Baseline), `get_calendar(days≤14)`, `get_patterns()` (Termin-Effekt + Streak/Defizit), `get_checkins(days≤30)`, `get_plan(from, to)`.
- `get_days` und `get_trend`/`get_checkins`: gesperrt bei Setting `share_daily_data=false` → `ToolError("Tageswerte sind vom Nutzer gesperrt (share_daily_data=false).")`. `get_overview`/`get_patterns` liefern nur Aggregate und bleiben verfügbar. Default `share_daily_data=true` (Annahme: persönlicher Einsatz; in Doku erwähnt).
- `save_plan(items, replace_from)`: Items `{date, time "HH:MM", title, minutes, type Training|Wellness, note?}`; ersetzt alle `plan_items` mit `created_by='coach'` ab `replace_from` (user-Einträge bleiben); Kollisionsprüfung gegen `calendar_events` (nicht ganztägig, Überlappung von [time, time+minutes) mit [start, end)) und gegen andere Items im selben Aufruf → kollidierende Items werden **abgelehnt**, restliche gespeichert, Antwort listet `saved` und `rejected` mit Grund (nur Titel/Zeit, keine Kalender-Titel). Kein Speichern bei ungültigen Eingaben (Validierung vorab, atomar).
- `request_health_check(kind, due_at, reason)`: legt `health_checks` an (kind ∈ `breathing_1min, outdoor_run_vo2, checkin`; `due_at` tz-aware, nicht in der Vergangenheit > 1 h); Push folgt mit M6 (Stub-Hook `notify` im Code markiert, keine Netzwerkaufrufe).
- `remember(key, value)`: Upsert in `coach_memory`; Key `[a-z0-9_]{1,64}`, Value ≤ 2000 Zeichen.
- **MCP:** `app/mcp_server.py` baut mit dem offiziellen Python-SDK (`mcp`, FastMCP) einen Server aus der Registry; ASGI-App wird unter `/mcp` in `app.main` gemountet; Auth per ASGI-Middleware (Bearer `MCP_TOKEN`, `hmac.compare_digest`, 503 wenn nicht gesetzt, 401 sonst), **kein** Zugriff ohne Token. `--stdio` startet denselben Server ohne HTTP (lokale Entwicklung). Jeder Tool-Aufruf nutzt eine frische DB-Session und committet nur bei schreibenden Tools. Fehler → MCP-Fehlerantwort mit `ToolError`-Text. Ob die SDK-Version `streamable_http_app()` o.ä. bietet, aus der installierten Version/Doku belegen (Quelle im Code verlinken).
- Settings: `mcp_token: SecretStr | None` existiert; neu Setting in `settings`-Tabelle (nicht ENV): `mcp_write_tools` (Default true), `share_daily_data` (Default true). Zugriff über Helper `app/tools/settings.py` (`get_setting(session, key, default)`).
- Neue Abhängigkeit: `mcp` (exakt gepinnt, nur Runtime); Image-Größe/RAM nach dem Bau messen und im PR nennen.

## Arbeitspakete

| P | Inhalt | Rolle |
|---|---|---|
| P1 | Registry + Settings-Helper + 8 lesende Tools + `remember` | implementer |
| P2 | `save_plan`, `request_health_check`, `get_plan` | implementer (parallel zu P1, nach Registry-Skelett) |
| P3 | MCP-Server (HTTP + stdio), Auth, Verdrahtung in `main.py`, README | implementer (nach P1/P2) |
| T | Tests D1–D5 aus dieser Spezifikation | test-writer (parallel) |
