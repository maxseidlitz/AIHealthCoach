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

### Zugriff über Tailscale

Der Server ist nur im Tailnet erreichbar, am Router wird nichts freigegeben
([ADR 0003](docs/adr/0003-network-exposure.md)). Auf dem Host stellt
`tailscale serve` HTTPS bereit (nötig für Service Worker und Web Push), z. B.:

```bash
tailscale serve --bg 8000                 # https://<host>.<tailnet>.ts.net -> 127.0.0.1:8000
```

Die genaue Einrichtung auf dem ZimaBoard folgt in `docs/setup-zimaboard.md` (M8).
