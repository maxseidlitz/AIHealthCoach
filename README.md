# Baseline

Selbst gehosteter, persönlicher Health-Coach (Apple Health + Kalender + Claude API).

- Spezifikation: [docs/AGENT_BRIEF.md](docs/AGENT_BRIEF.md)
- Hintergrund: [docs/Health-Coach-App-Plan.md](docs/Health-Coach-App-Plan.md)
- UI-Prototyp: [docs/prototype/index.html](docs/prototype/index.html)
- Arbeitsweise (Meilenstein-Loop): [docs/LOOP.md](docs/LOOP.md), Status: [docs/loop/STATUS.md](docs/loop/STATUS.md)

## Quickstart (lokale Entwicklung)

Voraussetzung: [uv](https://docs.astral.sh/uv/) (installiert Python 3.12 bei Bedarf selbst).

```bash
cd server
uv sync                                   # Abhängigkeiten inkl. Dev-Tools
uv run alembic upgrade head               # SQLite-DB unter server/data/ anlegen
uv run python -m scripts.seed_testdata --days 60 --seed 7   # optional: Testdaten
uv run uvicorn app.main:app --reload      # http://127.0.0.1:8000/health
uv run pytest                             # Tests
```

Qualitäts-Gate (ruff, mypy, pytest, Secret-Scan, Compose-Check) aus dem Repo-Root:

```bash
bash scripts/gate.sh
```

## Analytik

Die Tabelle `daily_summary` enthält pro lokalem Kalendertag (Zeitzone `TIMEZONE`) die
abgeleiteten Tageswerte: Schlaf (h), Morgen-HRV (ms), Ruhepuls, Schritte, Kalenderlast und
Termine, Arbeitsstunden (`WORK_CALENDARS`), Trainingsminuten, Stress/Energie aus den Check-ins
und den Readiness-Score. Sie wird über `recompute_days`/`recompute_all` neu berechnet
(höchstens 730 Tage zurück); das Seed-Skript füllt sie am Ende automatisch.

Formeln und Schwellen sind in [docs/loop/m1-plan.md](docs/loop/m1-plan.md) definiert und liegen
im Code unter `server/app/analytics/` (`summary.py` Tageswerte, `baselines.py`, `readiness.py`,
`patterns.py`, `rules.py` für die Insights).

## Docker

Der Stack (`api` + `ntfy`) läuft als linux/amd64-Image und bindet Ports nur an `127.0.0.1`.

```bash
cp deploy/.env.example deploy/.env        # Werte eintragen; deploy/.env nie committen
docker compose -f deploy/docker-compose.yml up -d --build
curl -fsS http://127.0.0.1:8000/health    # {"status":"ok","db":"ok"}
docker compose -f deploy/docker-compose.yml exec api python -m scripts.seed_testdata --days 60 --seed 7
```

`--reset` löscht **alle** Zeilen der befüllten Tabellen (auch echte Importe) und ist deshalb nur
mit `DEMO_MODE=true` erlaubt; ohne Demo-Modus bricht das Skript mit Exit-Code 1 ab. Ebenso sind
`/docs`, `/redoc` und `/openapi.json` nur im Demo-Modus erreichbar.

Der Container führt beim Start `alembic upgrade head` aus. Die SQLite-Datei liegt im Volume
unter `/data/baseline.db`, ntfy ist unter `http://127.0.0.1:8080` erreichbar.

### ntfy-Zugang

ntfy läuft mit `auth-default-access: deny-all` ([Doku](https://docs.ntfy.sh/config/#access-control)):
anonym darf niemand lesen oder schreiben. Einmalig einen User mit Schreibrecht auf das Topic
anlegen und ein Token erzeugen (Passwort wird interaktiv abgefragt):

```bash
docker compose -f deploy/docker-compose.yml exec ntfy ntfy user add baseline
docker compose -f deploy/docker-compose.yml exec ntfy ntfy access baseline '<NTFY_TOPIC>' rw
docker compose -f deploy/docker-compose.yml exec ntfy ntfy token add baseline
```

Das ausgegebene Token (`tk_...`) als `NTFY_TOKEN` in `deploy/.env` eintragen. Zum Abonnieren in
der ntfy-App denselben User (oder einen eigenen mit `ro`-Recht) verwenden.

### Zugriff über Tailscale

Der Server ist nur im Tailnet erreichbar, am Router wird nichts freigegeben
([ADR 0003](docs/adr/0003-network-exposure.md)). Auf dem Host stellt
`tailscale serve` HTTPS bereit (nötig für Service Worker und Web Push), z. B.:

```bash
tailscale serve --bg 8000                 # https://<host>.<tailnet>.ts.net -> 127.0.0.1:8000
```

Die genaue Einrichtung auf dem ZimaBoard folgt in `docs/setup-zimaboard.md` (M8).
