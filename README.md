# Baseline

Selbst gehosteter, persönlicher Health-Coach (Apple Health + Kalender + Claude API).

- Spezifikation: [docs/AGENT_BRIEF.md](docs/AGENT_BRIEF.md)
- Hintergrund: [docs/Health-Coach-App-Plan.md](docs/Health-Coach-App-Plan.md)
- UI-Prototyp: [docs/prototype/index.html](docs/prototype/index.html)
- Einrichtung: [Server und Tailscale](docs/setup-server.md) · [Login](docs/setup-login.md) ·
  [Health Auto Export](docs/setup-health-auto-export.md) · [iOS-Sync-App](docs/setup-ios.md) ·
  [Widgets](docs/setup-widgets.md) ·
  [Push](docs/setup-push.md) · [Check-in-Kurzbefehl](docs/setup-checkin-shortcut.md) ·
  [MCP / Claude Desktop](docs/setup-mcp.md) · [Backup und Restore](docs/setup-backup.md) ·
  [Coach mit Ollama](docs/setup-ollama.md)
- Entscheidungen: [docs/adr/](docs/adr/) (u. a. [Export/Löschen/Restore](docs/adr/0007-export-delete-restore.md))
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

## Kalender (CalDAV)

`server/app/ingest/caldav_sync.py` (`sync_calendars`) lädt die Termine von heute −60 bis
+14 Tage (lokale Tage in `TIMEZONE`), expandiert Serientermine, speichert sie eindeutig über
`(uid, recurrence_id)` ([ADR 0002](docs/adr/0002-time-and-identity.md)), löscht im Fenster
nicht mehr vorhandene Termine der synchronisierten Kalender und berechnet danach die
betroffenen Tage neu. Abgesagte Termine (`STATUS:CANCELLED`) zählen nicht. Den
15-Minuten-Job richtet M6 ein.

| Variable | Bedeutung |
|---|---|
| `CALDAV_URL` | CalDAV-Server, für iCloud `https://caldav.icloud.com/` |
| `CALDAV_USER` | Apple-ID (E-Mail-Adresse) |
| `CALDAV_PASSWORD` | **App-spezifisches Passwort**, nicht das Apple-ID-Passwort |
| `CALDAV_CALENDARS` | Kommagetrennte Kalendernamen (Anzeigename, exakt); leer = alle |
| `WORK_CALENDARS` | Teilmenge davon, die als Arbeitszeit (`work_h`) zählt |

Ist `CALDAV_URL` weder `https` noch `localhost`/`127.0.0.1`/`*.ts.net`, schreibt der Sync eine
Warnung ins Log (nur Hostname, keine Zugangsdaten). Liefert der Server für einen Kalender 0
Termine, obwohl ≥ 5 im Fenster gespeichert sind, werden dessen Termine nicht gelöscht (Warnung).

`raw_payloads`-Zeilen tragen `status` (`pending`/`processed`/`failed`) und `processed_at`; die tägliche Bereinigung löscht verarbeitete Sendungen nach 30 Tagen, unverarbeitete (`pending`/`failed`) nach 90 Tagen ([ADR 0007](docs/adr/0007-export-delete-restore.md)).

Das app-spezifische Passwort erzeugst du unter [account.apple.com](https://account.apple.com)
→ „Anmelden und Sicherheit“ → „App-spezifische Passwörter“
([Apple-Anleitung](https://support.apple.com/de-de/102654)). Es gehört nur in `deploy/.env`
und lässt sich dort jederzeit widerrufen. Titel und Zeiten der Termine werden nicht geloggt,
nur Anzahlen.

Check-ins per iOS-Kurzbefehl: [docs/setup-checkin-shortcut.md](docs/setup-checkin-shortcut.md).

## iOS-Sync (`POST /ingest/ios`)

Die iOS-App (`ios/BaselineSync`) sendet HealthKit-Daten als JSON (Schema v1, siehe
`server/tests/fixtures/ios/payload_v1.json`) mit `Authorization: Bearer <INGEST_TOKEN>`; Antwort
`202`, Verarbeitung im Hintergrund, Limit `INGEST_MAX_BYTES`. Zeilen sind über die HealthKit-UUID
eindeutig (`source="ios"`), `deleted` löscht Zeilen. iOS hat Vorrang vor HAE: überlappende
HAE-Zeilen werden gelöscht bzw. nicht geschrieben
([ADR 0006](docs/adr/0006-ios-ingest-and-dedupe.md)).

## MCP (Claude Desktop / Claude Code)

Der Server stellt die 10 Coach-Tools (Registry `app/tools/`) per MCP bereit: Streamable HTTP unter
`/mcp` (Bearer-Token) oder lokal per stdio. Token erzeugen (`openssl rand -hex 32`) und in
`deploy/.env` als `MCP_TOKEN=...` eintragen (Vorlage: `deploy/.env.example`, nie committen).
Das Token muss **mindestens 32 Zeichen** lang sein; ein kürzeres (oder leeres) Token gilt als nicht
gesetzt. Ohne gültig gesetztes `MCP_TOKEN` antwortet `/mcp` mit 503, mit falschem Token mit 401
(fehlgeschlagene Anmeldungen werden mit Client-Adresse und Pfad, nie mit Token oder Headern, als
WARNING geloggt). Request-Bodies sind auf 256 KB begrenzt.

Optional: `MCP_ALLOWED_HOSTS` (kommagetrennte Host-Header, z. B. `baseline.tailnet.ts.net:*`)
aktiviert zusätzlich den DNS-Rebinding-Schutz des MCP-SDK; leer = aus. Der Default ist sicher, weil
jede Anfrage ohne Bearer-Token vor dem SDK mit 401 endet (ein Browser unter fremdem Host-Namen kennt
das Token nicht). Ist die Liste gesetzt, werden außerdem Anfragen mit `Origin`-Header (Browser)
abgelehnt; MCP-Clients senden keinen.

**Claude Code** (Abschnitt "Option 1: Add a remote HTTP server" in der
[Doku](https://code.claude.com/docs/en/mcp), geprüft: `--transport http` und `--header`):

```bash
claude mcp add --transport http baseline https://<tailscale-host>/mcp \
  --header "Authorization: Bearer <MCP_TOKEN>"
```

**Claude Desktop**, Variante A: Remote-Server per [`mcp-remote`](https://github.com/geelen/mcp-remote)
in `claude_desktop_config.json` (macOS `~/Library/Application Support/Claude/`, Windows
`%APPDATA%\Claude\`; mcp-remote-README, Abschnitte "Claude Desktop" und "Custom Headers"). Die
Schreibweise `Authorization:${AUTH_HEADER}` ohne Leerzeichen und das Token in `env` ist der dort
beschriebene Workaround für Leerzeichen in `args` (Claude Desktop unter Windows); `-y` empfiehlt der
Abschnitt "Flags", `--transport http-only` ist in "Transport Strategies" beschrieben:

```json
{
  "mcpServers": {
    "baseline": {
      "command": "npx",
      "args": ["-y", "mcp-remote", "https://<tailscale-host>/mcp", "--transport", "http-only", "--header", "Authorization:${AUTH_HEADER}"],
      "env": { "AUTH_HEADER": "Bearer <MCP_TOKEN>" }
    }
  }
}
```

Nicht verifiziert – bitte manuell prüfen: die Claude-Desktop-Anleitung auf modelcontextprotocol.io
(`connect-local-servers` / `connect-remote-servers`) war beim Prüfen nicht erreichbar (Proxy), und
ob die aktuelle Claude-Desktop-Version die `mcpServers`-Datei neben den Connectors in den
Einstellungen noch so einliest, wurde nicht getestet. Auch dass `mcp-remote` mit dem
Tailscale-Zertifikat und dem `${...}`-Platzhalter in `args` unter macOS funktioniert, ist nur aus
dessen README abgeleitet.

Variante B: lokal per stdio (Entwicklung, gleiche DB über `DATABASE_URL`; kein Token nötig):

```json
{
  "mcpServers": {
    "baseline": {
      "command": "uv",
      "args": ["run", "--directory", "/pfad/zu/AIHealthCoach/server", "python", "-m", "app.mcp_server", "--stdio"]
    }
  }
}
```

Die schreibenden Tools (`save_plan`, `request_health_check`, `remember`) sind standardmäßig aktiv.
Mit dem Setting `mcp_write_tools=false` (Tabelle `settings`, Wert JSON `false`) werden sie weder
gelistet noch ausgeführt; das Setting wird bei jeder Anfrage neu gelesen.

Sperren sind **fail closed**: nur der gespeicherte JSON-Wert `true` (oder keine Zeile, Default `true`)
schaltet frei. Jeder andere Wert (`false`, `0`, `"true"`, `null` ...) sperrt bzw. deaktiviert. Mit
`share_daily_data` ungleich `true` sind `get_days`, `get_trend` und `get_checkins` gesperrt;
`get_overview` liefert dann ohne Rohwerte (heutige Schlaf-/HRV-/Ruhepuls-Werte, Baselines,
Check-in) nur Readiness, HRV-Streak, Schlafdefizit, Termin-Last, Ziel, Datum und `locked: true`.
`get_patterns` enthält ohnehin nur Aggregate (Gruppenmittel, Streak, Defizit) und bleibt verfügbar.
Das Coach-Gedächtnis (`remember`) fasst höchstens 100 Schlüssel; sein Inhalt ist vom Modell
geschrieben und gilt als **nicht vertrauenswürdige Daten**, auch `goal`. Weitere Grenzen:
`request_health_check` höchstens 20 offene Checks, keine Duplikate (gleiche Art und Fälligkeit),
Fälligkeit höchstens 30 Tage voraus; `save_plan` nur für Daten von gestern bis heute+90 Tage.

## Coach-API

`POST /api/chat` (Body `{"message": "..."}`, 1-2000 Zeichen) streamt die Antwort als Server-Sent
Events (`text`, `tool`, `done`, `error`). Der Server führt die Tool-Schleife (höchstens 8 Runden)
selbst aus. `GET /api/chat?limit=` liefert den Verlauf, `DELETE /api/chat` löscht ihn.
Authentifizierung: `Authorization: Bearer <API_TOKEN>` (mindestens 32 Zeichen, sonst 503; Session-Login
der PWA siehe [Web/PWA](#webpwa)). Ohne `ANTHROPIC_API_KEY` antwortet der Chat mit 503, bei bereits laufendem Chat mit 409.
Das Tageslimit an Anthropic-Aufrufen steht im Setting `llm_daily_limit` (Default 60); danach
antwortet der Coach freundlich ohne API-Aufruf (der Zähler setzt einen einzelnen Worker-Prozess
voraus, ebenso die Chat-Sperre). Prompts und Antworten werden nicht geloggt.

Der Chat-Lauf endet auch bei Client-Abbruch sauber; die Sperre wird erst danach freigegeben.
`DELETE /api/chat` antwortet bei laufendem Chat mit 409. Das Setting `mcp_write_tools` gilt nur
für MCP; der Coach darf immer schreiben (`save_plan`, `request_health_check`, `remember`).
`share_daily_data=false` sperrt die Tools, nicht den bereits gespeicherten Chatverlauf; dieser wird
mit `DELETE /api/chat` geleert. Den Bestätigungsdialog vor dem Löschen liefert die UI in M5. Das
Coach-Gedächtnis geht höchstens mit 4000 Zeichen in den Prompt (nach Schlüssel sortiert, Rest
weggelassen).

## Web/PWA

Die App ist eine PWA (Vite + React, `web/`), die der API-Container unter `/` ausliefert
(Plan: [docs/loop/m5-plan.md](docs/loop/m5-plan.md)). Das Docker-Image baut sie mehrstufig mit
(Node 22, `npm ci --ignore-scripts && npm run build`) und legt sie nach `/app/web`
(`WEB_DIST_DIR`). Der Build-Kontext ist deshalb das Repo-Root (`server/Dockerfile`).

Entwicklung (API läuft auf `127.0.0.1:8000`, Vite proxyt `/api` dorthin):

```bash
cd web && npm ci && npm run dev
```

Login einrichten (`APP_PASSWORD_HASH`, `SESSION_SECRET`): [docs/setup-login.md](docs/setup-login.md).
Der Hash enthält `$`; zum Quoting in `deploy/.env` siehe die Hinweise in `deploy/.env.example`.

Installation auf dem iPhone: die App über die Tailscale-HTTPS-Adresse
(`https://<host>.<tailnet>.ts.net`, siehe [Zugriff über Tailscale](#zugriff-über-tailscale)) in
Safari öffnen, Teilen-Menü → „Zum Home-Bildschirm“. Service Worker und Web Push funktionieren
nur über HTTPS und auf iOS nur für die so installierte App.

## Push

Web Push (VAPID) und ntfy, mit Quiet Hours (Standard 22:00–07:00) und SSRF-Schutz für die
Abo-Endpoints (`app/notify/`). Einrichtung: [docs/setup-push.md](docs/setup-push.md);
VAPID-Schlüssel mit `uv run python -m scripts.gen_vapid`. `POST /api/push/test` sendet eine
Test-Nachricht.

## Export, Löschen, Backup

Unter „Daten“ in der PWA: „Daten exportieren“ (`GET /api/export`, ZIP mit einer JSON-Datei je
Tabelle, ohne Push-Schlüssel und Rohdaten-Bodies) und im Gefahrenbereich „Alle Daten löschen“
(`DELETE /api/data` mit `{"confirm": "DELETE ALL DATA"}`; Schalter, Ruhezeiten, LLM-Limit und Push-Abos bleiben).
Backups und das Restore-Skript `server/scripts/restore_backup.py`: [docs/setup-backup.md](docs/setup-backup.md),
Entscheidungen: [ADR 0007](docs/adr/0007-export-delete-restore.md).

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

Die Einrichtung Schritt für Schritt steht in [docs/setup-server.md](docs/setup-server.md).
