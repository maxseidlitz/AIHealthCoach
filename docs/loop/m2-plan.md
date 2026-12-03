# M2 – Plan

Brief §15: *Ingest HAE + Check-ins + CalDAV*. Fertig, wenn eine HAE-Fixture importiert wird, doppelter Import keine Duplikate erzeugt und CalDAV gegen einen Mock-Server getestet ist.

Grundlage zum HAE-Format: `docs/research/hae-format.md` (mit Quellen). Fixtures: `server/tests/fixtures/hae/`.

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| C1 | HAE-Fixture wird importiert (Samples, Schlaf, Workouts) | `tests/ingest/test_hae.py` (Parser + Endpoint) |
| C2 | Doppelter Import erzeugt keine Duplikate, geänderte Werte werden aktualisiert | `tests/ingest/test_hae.py::test_reimport_*` |
| C3 | `POST /ingest/hae` antwortet schnell (roh speichern, Verarbeitung im Hintergrund), Bearer-Auth, Größenlimit | `tests/ingest/test_hae_endpoint.py` |
| C4 | CalDAV gegen Mock-Server (Radicale im Test), Upsert, Serientermine, Löschungen im Fenster | `tests/ingest/test_caldav.py` |
| C5 | Check-in per `POST /ingest/checkin` (Bearer) | `tests/ingest/test_checkin.py` |
| C6 | Nach jedem Ingest werden `daily_summary` der betroffenen Tage neu berechnet | Tests in C1/C4/C5 |
| C7 | Doku `docs/setup-health-auto-export.md`, `docs/setup-checkin-shortcut.md` | Dateien |
| C8 | Echte HAE-Payload | **manuell offen (S4)**: erst möglich, wenn Max HAE einrichtet; echte Daten werden nie committet. Ein Prüfskript `scripts/check_hae_payload.py <datei>` zeigt nur Metriknamen/Anzahlen, keine Werte. |

## Festlegungen

**HAE (`app/ingest/hae.py`):**
- Mapping HAE-Name → `metric`: `heart_rate_variability→hrv`, `resting_heart_rate→resting_hr`, `heart_rate→heart_rate` (Wert = `Avg`), `step_count→steps`, `active_energy→active_energy`, `vo2max`/`vo2_max→vo2max`, `respiratory_rate→respiratory_rate`. Unbekannte Metriken: einmal je Request mit Name (ohne Werte) loggen, ignorieren.
- Einheiten aus `units` übernehmen; `active_energy` in kJ → kcal umrechnen. Andere unerwartete Einheit → Zeile verwerfen, Name+Einheit loggen.
- Zeitformat `yyyy-MM-dd HH:mm:ss Z`; Schlaf-`date` auch als reines Datum akzeptieren. Alles nach UTC.
- `sleep_analysis` aggregiert → `sleep_sessions` (start=`sleepStart`, end=`sleepEnd`, Minuten aus Stunden; `asleep_min` = `totalSleep` bzw. Summe core+deep+rem+asleep). Unaggregiert → Segmente je Nacht zusammenfassen (Lücke > 60 min trennt Sessions).
- Workouts v2: `id` → `source_id`; v1 ohne `id` → `name|start|end`. `duration` in Sekunden → Minuten.
- `source_id` für Samples: `sha256("hae|name|date_utc|source")`. Upsert mit Wert-Update (`ON CONFLICT (source, source_id) DO UPDATE`), damit wiederholte Sendungen von HAE Werte korrigieren.
- `source` in der DB = `"hae"`; die Geräte-Quelle aus der Payload fließt nur in den Key ein.
- Endpoint: Body-Limit `INGEST_MAX_BYTES` (Default 10 MB) → 413; Bearer `INGEST_TOKEN` per `hmac.compare_digest` → 401; fehlt `INGEST_TOKEN` in der Konfiguration → 503 (nie offen). Roh in `raw_payloads` speichern, `202 {"status":"accepted","id":…}`, Verarbeitung per FastAPI-BackgroundTask in eigener Session. Ungültiges JSON → 400.
- Nach der Verarbeitung `recompute_days` für alle berührten lokalen Tage.
- `purge_raw_payloads(session, now, days=30)` als Funktion (Scheduler kommt in M6).
- Quellenübergreifende Dubletten HAE ↔ iOS (§7.2) kommen mit M7, wenn die iOS-Quelle existiert.

**Check-ins (`app/ingest/checkin.py`):** Service `create_checkin(session, stress, energy, mood, note, at)`; `POST /ingest/checkin` (Bearer, Pydantic: stress/energy 1–5, mood optional 1–5, note ≤ 500 Zeichen, `at` optional, Default jetzt). `POST /api/checkins` braucht den Session-Login aus M5 und kommt dort dazu (nutzt denselben Service).

**CalDAV (`app/ingest/caldav_sync.py`):** `sync_calendars(session, client_factory, now)` lädt Events heute −60 bis +14 Tage aus den Kalendern in `CALDAV_CALENDARS` (leer = alle), mit Expansion von Serienterminen (`recurrence_id` = RECURRENCE-ID bzw. Instanzbeginn in UTC ISO), Upsert über `(uid, recurrence_id)`, löscht im Fenster nicht mehr vorhandene Events desselben Kalenders. Ganztägige Events → `all_day=True`. Zeitzonen aus VTIMEZONE bzw. floating = Europe/Berlin. Danach `recompute_days` für betroffene Tage. Quelle zu Bibliothek/RFC im Code verlinken. Scheduler-Anbindung (alle 15 min) in M6.

**Neue Settings:** `ingest_max_bytes: int = 10_000_000`.
**Neue Abhängigkeiten:** `caldav`, `icalendar` (gepinnt); dev: `radicale` für den Mock-Server.

## Arbeitspakete

| P | Inhalt | Rolle |
|---|---|---|
| P1 | HAE-Parser, Upsert, Endpoint, Hintergrundverarbeitung, Purge, Prüfskript, Doku HAE | implementer |
| P2 | Check-in-Service + Endpoint, CalDAV-Sync, Doku Kurzbefehl | implementer (parallel) |
| T | Tests C1–C6 aus dieser Spezifikation und `docs/research/hae-format.md` | test-writer (parallel) |
