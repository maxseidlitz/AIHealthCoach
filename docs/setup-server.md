# Server einrichten und über Tailscale erreichen

Baseline läuft als Docker-Compose-Stack (`api` + `ntfy`) auf deinem Server, z. B. dem ZimaBoard. Erreichbar ist er nur im Tailnet ([ADR 0003](adr/0003-network-exposure.md)); am Router wird nichts freigegeben.

## 1. Voraussetzungen

- Docker mit dem Compose-Plugin auf dem Server (Image: linux/amd64).
- Tailscale auf dem Server und auf deinen Geräten, im selben Tailnet. In der Tailscale-Admin-Konsole sind MagicDNS und HTTPS-Zertifikate aktiviert ([Doku](https://tailscale.com/kb/1153/enabling-https)).
- Das Repo auf dem Server (`git clone`).

## 2. Konfiguration

```bash
cp deploy/.env.example deploy/.env
chmod 600 deploy/.env
```

`deploy/.env` wird nie committed. Trage mindestens ein:

| Variable | Wofür | Anleitung |
|---|---|---|
| `INGEST_TOKEN` | Import (HAE, iOS-App, Check-in-Kurzbefehl) | `openssl rand -hex 32` |
| `APP_PASSWORD_HASH`, `SESSION_SECRET` | Login der PWA | [setup-login.md](setup-login.md) |
| `MCP_TOKEN` | Claude Desktop / Claude Code | [setup-mcp.md](setup-mcp.md) |
| `ANTHROPIC_API_KEY` | Coach-Chat, Briefing, Agent-Jobs | im Anthropic-Account erzeugen |
| `CALDAV_*`, `WORK_CALENDARS` | Kalender | README, „Kalender (CalDAV)“ |
| `VAPID_*`, `NTFY_*` | Push | [setup-push.md](setup-push.md) |

Zeitzone (`TIMEZONE`, Default `Europe/Berlin`) und `DEMO_MODE=false` für den Echtbetrieb prüfen. Tokens sind mindestens 32 Zeichen lang.

## 3. Starten

```bash
docker compose -f deploy/docker-compose.yml up -d --build
curl -fsS http://127.0.0.1:8000/health      # {"status":"ok","db":"ok"}
```

Der Container führt beim Start `alembic upgrade head` aus. Die SQLite-Datei liegt im Volume unter `/data/baseline.db`, Backups unter `/data/backups` ([setup-backup.md](setup-backup.md)). Baseline braucht genau einen Worker-Prozess (Scheduler, Chat-Sperre, LLM-Zähler); `WEB_CONCURRENCY` bleibt ungesetzt oder `1`.

Updates: `git pull`, dann denselben `up -d --build`-Befehl. Vorher ein Backup anlegen (Abschnitt „Manuell sichern“ in [setup-backup.md](setup-backup.md)).

## 4. HTTPS über Tailscale

Service Worker und Web Push brauchen HTTPS. `tailscale serve` auf dem Host stellt es bereit und leitet an den lokal gebundenen Port weiter ([Doku](https://tailscale.com/kb/1242/tailscale-serve)):

```bash
tailscale serve --bg 8000                  # https://<host>.<tailnet>.ts.net -> 127.0.0.1:8000
tailscale serve status
```

Läuft Tailscale selbst als Container, braucht er `network_mode: host`, damit er `127.0.0.1:8000` erreicht. Nutze **kein** `tailscale funnel`: das würde die App ins öffentliche Internet stellen.

Nicht verifiziert (nur aus der Tailscale-Doku abgeleitet, bitte auf dem ZimaBoard prüfen): die konkrete Tailscale-Installation unter ZimaOS und ob `tailscale serve` dort ohne weitere Rechte läuft.

## 5. Erster Login und Geräte verbinden

1. `https://<host>.<tailnet>.ts.net` im Safari öffnen, mit dem App-Passwort anmelden, „Teilen“ → „Zum Home-Bildschirm“ (siehe README, „Web/PWA“).
2. Apple-Health-Import einrichten: [setup-health-auto-export.md](setup-health-auto-export.md) und/oder [setup-ios.md](setup-ios.md).
3. Check-in-Kurzbefehl: [setup-checkin-shortcut.md](setup-checkin-shortcut.md).
4. Push: [setup-push.md](setup-push.md).
5. Unter „Daten“ ist nach dem ersten Import jede Quelle mit Zeitpunkt und Anzahl sichtbar.

## 6. Betrieb

- Logs: `docker compose -f deploy/docker-compose.yml logs -f api`. Sie enthalten keine Gesundheitswerte, nur Typen und Anzahlen.
- Export und Löschen aller Daten: „Daten“ in der PWA ([ADR 0007](adr/0007-export-delete-restore.md)).
- Stack stoppen: `docker compose -f deploy/docker-compose.yml down` (das Volume bleibt; `down -v` löscht die Datenbank).
