# Login der PWA einrichten

Die PWA ist durch ein Passwort geschützt ([ADR 0004](adr/0004-auth-and-sessions.md)). Auf dem Server liegt nur ein Argon2-Hash, nie das Passwort.

## 1. Hash erzeugen

Im Verzeichnis `server/` (mit `uv`):

```bash
uv run python -m scripts.hash_password
```

Das Skript fragt das Passwort zweimal ab (ohne Echo, mindestens 12 Zeichen) und gibt nur den Hash aus, z. B. `$argon2id$v=19$m=65536,t=3,p=4$…`. Im Container geht es genauso mit `docker compose exec baseline python -m scripts.hash_password`.

## 2. Umgebungsvariablen

In `deploy/.env`:

```
APP_PASSWORD_HASH=$$argon2id$$v=19$$m=65536,t=3,p=4$$…
SESSION_SECRET=<openssl rand -hex 32>
API_TOKEN=<openssl rand -hex 32>
```

- `SESSION_SECRET` (mindestens 32 Zeichen) signiert das Session-Cookie. Ändern meldet alle Geräte ab.
- `API_TOKEN` ist optional und nur für Skripte (`Authorization: Bearer …`).
- Fehlt `APP_PASSWORD_HASH` oder `SESSION_SECRET`, antwortet `POST /api/login` mit 503.

### `$` in Docker Compose

Docker Compose ersetzt `$name` in `.env`-Dateien und in `docker-compose.yml` durch Variablen. Der Hash enthält viele `$`, deshalb jedes `$` im Hash zu `$$` verdoppeln (wie oben). Ein schneller Weg:

```bash
uv run python -m scripts.hash_password | sed 's/\$/$$/g'
```

Prüfen, was der Container sieht: `docker compose -f deploy/docker-compose.yml config | grep APP_PASSWORD_HASH` zeigt den Hash mit einfachen `$`. Wird die Variable direkt (ohne Compose) gesetzt, z. B. beim lokalen `uvicorn`, bleiben die `$` einfach und die Zeile wird in einfache Anführungszeichen gesetzt: `APP_PASSWORD_HASH='$argon2id$…'`.

## 3. Verhalten

- Nach dem Login gilt das Cookie `baseline_session` 30 Tage (HttpOnly, SameSite=Strict, Secure).
- Nach 5 falschen Passwörtern in 15 Minuten sperrt der Server den Login für alle (429), bis die Zeit abgelaufen ist.
- Passwort ändern: neuen Hash erzeugen, `.env` anpassen, Container neu starten. Zum Abmelden aller Geräte `SESSION_SECRET` ändern.
- Das Cookie ist immer `Secure`. Nur für lokale Tests über http setzt `COOKIE_INSECURE=true` das Cookie ohne `Secure` (nie in Produktion; `DEMO_MODE` ändert daran nichts).
