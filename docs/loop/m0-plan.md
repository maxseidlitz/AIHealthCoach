# M0 – Plan

Brief §15: *Repo, Docker-Compose, Config, DB + Alembic, Seed-Skript, CI-Skripte (ruff, mypy, pytest).*

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| A1 | `docker compose up` startet auf amd64 | `docker compose -f deploy/docker-compose.yml up -d --build` (Image `linux/amd64`) + Container `healthy` |
| A2 | `/health` antwortet | `tests/test_health.py` + `curl 127.0.0.1:8000/health` gegen den Container |
| A3 | Seed füllt DB | `tests/test_seed.py` + `docker compose exec api python -m scripts.seed_testdata --days 60 --seed 7` mit Zeilenzahlen |
| A4 | Alembic-Migration erzeugt alle Tabellen aus §6 | `tests/test_migrations.py` (upgrade head / downgrade base, Abgleich Metadata ↔ DB) |
| A5 | CI-Skripte | `scripts/gate.sh` lokal grün + `.github/workflows/ci.yml` |

## Festgelegte Schnittstellen (für implementer und test-writer)

- Python-Projekt in `server/` (`pyproject.toml`, uv, Python 3.12). Paket `app`, Skripte als Paket `scripts`.
- `app.config.Settings` (pydantic-settings, ENV ohne Präfix), `app.config.get_settings()` (lru_cache).
  Felder M0: `database_url: str = "sqlite:///./data/baseline.db"`, `timezone: str = "Europe/Berlin"`,
  `ingest_token`, `mcp_token`, `anthropic_api_key` (alle `SecretStr | None`), `coach_model="claude-sonnet-5-5"`,
  `cheap_model="claude-haiku-5-5"`, `caldav_url/caldav_user/caldav_password(SecretStr)/caldav_calendars/work_calendars`,
  `app_password_hash: SecretStr | None`, `session_secret: SecretStr | None`, `demo_mode: bool = False`,
  `vapid_public_key/vapid_private_key(SecretStr)/vapid_subject`, `ntfy_url`, `ntfy_topic`, `log_level="INFO"`.
- `app.db.base.Base` (DeclarativeBase), `app.db.models` mit allen Tabellen aus §6
  (Klassennamen: RawPayload, Sample, SleepSession, Workout, CalendarEvent, Checkin, DailySummary,
  HealthCheck, PlanItem, ChatMessage, CoachMemory, Insight, AgentLog, Setting, PushSubscription).
  Zeiten: `DateTime(timezone=True)`, immer UTC. Unique `(source, source_id)` bei samples, sleep_sessions, workouts; `calendar_events` unique `(uid, recurrence_id)` (Entscheidung Max, ADR 0002); `insights.dedupe_key` unique.
- `app.db.session.make_engine(url)` (SQLite: `PRAGMA journal_mode=WAL`, `foreign_keys=ON`), `get_session()` FastAPI-Dependency, `SessionLocal`.
- Alembic unter `server/alembic/`, Migration `0001_initial`. Container führt beim Start `alembic upgrade head` aus.
- `app.main.app` (FastAPI), `GET /health` → `200 {"status": "ok", "db": "ok"}` (DB-Ping via `SELECT 1`), bei DB-Fehler `503 {"status":"degraded","db":"error"}`. Keine Auth.
- `scripts.seed_testdata`: `main(argv)` und `seed(session, days=60, seed=7, today=None, reset=False) -> dict[str, int]` (Zeilenzahl je Tabelle). Logik nach `makeData` im Prototyp: Termin-Last beeinflusst Schlaf/HRV am Folgetag, letzte 4 Tage HRV 47/45/43/41, Folgewoche (+1…+7) Werktage 5–7,2 h Termine, Plan-Einheiten + ein offener Health-Check. Deterministisch bei gleichem `seed` und `today`. Ohne `reset` und bei vorhandenen Daten: Abbruch mit Hinweis (kein Duplikat). Schreibt samples (hrv, resting_hr, steps), sleep_sessions, workouts, calendar_events, checkins, plan_items, health_checks. `daily_summary` entsteht erst mit M1 (recompute).
- Logging: keine Gesundheitswerte, nur Zählwerte.

## Arbeitspakete

| P | Inhalt | Rolle |
|---|---|---|
| P1 | pyproject/uv.lock, ruff/mypy/pytest-Konfiguration, config, db (base, models, session), Alembic, main + /health | implementer |
| P2 | Seed-Skript | implementer (nach P1) |
| P3 | Dockerfile (amd64, slim, Non-root), `deploy/docker-compose.yml` (api + ntfy, Bind nur 127.0.0.1), `deploy/.env.example`, CI-Workflow, README-Setup | implementer (parallel zu P2) |
| T | Tests: config, health, migrations, models (Unique-Constraints), seed (Determinismus, Muster, kein Duplikat) | test-writer (parallel zu P1) |

## ADRs
- 0001 Repo-Layout und Tooling (uv, ruff, mypy strict für ganz `app`)
- 0002 Zeit- und Identitätsmodell (UTC, `(source, source_id)` eindeutig)
- 0003 Netzwerk (Compose bindet an 127.0.0.1, Zugriff über `tailscale serve`)
