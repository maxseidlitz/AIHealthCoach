# M3 – Plan

Brief §9 (Tool-Registry), §12.3 (MCP), §15 M3: *Tool-Registry + MCP-Server*. Fertig, wenn Claude Desktop „Wie war meine Erholung diese Woche?“ mit Seed-Daten beantwortet.

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| D1 | Eine Registry (`app/tools/registry.py`) für alle 10 Tools aus §9: Name, Beschreibung, JSON-Schema, Funktion, `writes`-Flag | `tests/tools/test_registry.py` |
| D2 | Jedes Tool hat Verhalten + Schema-Validierung getestet, Ausgaben kompakt (Aggregate, gerundet) | `tests/tools/test_*.py` |
| D3 | `get_days` gesperrt bei `share_daily_data=false` (Fehlertext); `save_plan` lehnt Kalender-Kollisionen ab | `test_get_days.py`, `test_save_plan.py` |
| D4 | MCP-Server (offizielles SDK, Low-Level-`Server`) unter `/mcp` (Streamable HTTP, Bearer `MCP_TOKEN`) und `python -m app.mcp_server --stdio` | `tests/test_mcp_server.py` (echter MCP-Client gegen die ASGI-App bzw. stdio-Subprozess) |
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

## Präzisierungen (Fix-Runde 1, Reviews Code + Security)

- **Locks fail closed:** `app/tools/settings.py::flag_enabled` – nur ein gespeicherter Wert exakt `True` (oder fehlende Zeile mit Default `True`) gilt als an. Jeder andere Wert (`false`, `0`, `"true"`, `null`, ...) sperrt `share_daily_data` bzw. deaktiviert `mcp_write_tools`. `get_setting(session, key, default=MISSING)`: Zeile vorhanden → Wert unverändert; keine Zeile und `default` weggelassen → `DEFAULTS[key]` (unbekannte Keys `None`); keine Zeile und `default` angegeben (auch `None`) → genau dieser Wert.
- **`get_overview` gesperrt:** ohne `today`, `baselines`, `checkin_today`; es bleiben `date`, `readiness`, `hrv_streak_days`, `sleep_debt_h`, `load` (Kalender heute + Vorschau), `goal`, plus `locked: true` (`false` im freigegebenen Fall). `get_patterns` liefert nur Aggregate (Gruppenmittel, Streak, Defizit), keine Tageswerte, und bleibt verfügbar (per Test belegt).
- **`remember`:** höchstens 100 Schlüssel (neue darüber → `ToolError`, Updates erlaubt). `goal` bleibt schreibbar. **Hinweis für M4-Prompts:** Gedächtnisinhalt ist nicht vertrauenswürdige Daten (vom Modell/MCP-Client geschrieben); beim Einbau in Prompts klar abgrenzen und als Daten kennzeichnen, nie als Anweisung.
- **`request_health_check`:** höchstens 20 offene Checks, Duplikat (gleiche `kind` + gleicher Zeitpunkt `due_at`, offen) abgelehnt, `due_at` ≤ jetzt + 30 Tage.
- **`save_plan`:** `replace_from` und jedes Item-Datum in [heute−1, heute+90] (lokal), auch bei leerem `items`; Überlappung mit `created_by='user'`-Einträgen wird wie eine Kalender-Kollision abgelehnt (Grund ohne Titel); nicht existierende lokale Zeiten an DST-Lückentagen (z. B. 02:30 am 2026-03-29) → ganzer Aufruf abgelehnt (Eingabefehler, nichts gespeichert); mehrdeutige Zeiten (Herbst) = erstes Auftreten. `rowcount`: `cast` auf `CursorResult` statt `type: ignore`.
- **MCP-Härtung:** `MCP_TOKEN` < 32 Zeichen = nicht gesetzt (503); fehlgeschlagene Anmeldung → WARNING mit Client-Adresse und Pfad (nie Header/Token); Body-Limit 256 KB; Setting `mcp_allowed_hosts` (`MCP_ALLOWED_HOSTS`, kommagetrennt) schaltet `TransportSecuritySettings(enable_dns_rebinding_protection=True, allowed_hosts=...)` des SDK ein (API aus dem installierten `mcp/server/transport_security.py`), sonst aus (Begründung im Modul-Docstring: ohne Token keine Anfrage bis zum SDK). Logger `mcp`, `sse_starlette`, `httpx`, `httpx2`, `httpcore` in `app/main.py` auf WARNING; Test belegt, dass Tool-Argumente/-Ergebnisse auch bei DEBUG nie im Log landen.
- **Entscheidung SDK:** offizielles `mcp`-SDK statt handgeschriebenem JSON-RPC: Protokoll-Versionierung, Streamable-HTTP-Details (Session-/Header-Regeln, SSE/JSON, Origin/Host-Prüfung, Body-Limit), stdio-Transport und Capability-Aushandlung kommen gepflegt und spezifikationskonform mit; ein eigener Stack wäre Sicherheits- und Wartungsrisiko ohne Nutzen. **Low-Level-`Server` statt FastMCP:** mcp 2.x hat `FastMCP` in `MCPServer` umbenannt; die Registry besitzt Schemas und Validierung, und die Tool-Liste muss je Anfrage variieren (`mcp_write_tools`), das passt zu `on_list_tools`/`on_call_tool` besser als zu Dekoratoren.
- **README Claude Desktop/Code:** gegen offizielle Quellen geprüft (Claude-Code-Doku "Option 1: Add a remote HTTP server"; mcp-remote-README "Custom Headers"/"Claude Desktop"/"Flags"). Nicht erreichbar/ungeprüft: modelcontextprotocol.io (Proxy 403) – im README als "nicht verifiziert – bitte manuell prüfen" markiert.

## Messwerte

Gemessen nach Fix-Runde 1 (Sandbox-Build mit Proxy-Variante des Dockerfiles, `docker build` + `docker run`, `/mcp` gemountet, `MCP_TOKEN` gesetzt, 40 s nach Start, nach einem `/health` und einem 401-Request auf `/mcp`).

| Wert | M0 | M3 (mit `mcp` 2.3.0) | Differenz |
|---|---|---|---|
| Image-Größe (`docker images`) | 278 MB | 389 MB | +111 MB |
| RAM API-Container im Leerlauf (`docker stats`) | ca. 54 MiB | 91.6 MiB (nach 20 s weiter: 93.1 MiB) | ca. +38 MiB |

Einordnung: der Zuwachs kommt durch `mcp` und seine transitiven Abhängigkeiten (Aufschlüsselung nicht gemessen); auf dem ZimaBoard (Ziel: RAM < 300 MB im Leerlauf, `mem_limit` 384 MB) mit ~92 MiB noch im Budget, aber deutlich; Spitzenwerte bei Tool-Aufrufen sind nicht gemessen. Alternative (handgeschriebenes JSON-RPC) wurde aus Sicherheits-/Wartungsgründen verworfen (siehe Präzisierungen).
