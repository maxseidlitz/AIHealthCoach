# ADR 0004 – Authentifizierung und Sessions der PWA

Status: angenommen (M5, 2026-12-03)

## Kontext
Brief §12.1/§13: Die PWA ist durch ein einzelnes Passwort geschützt (Argon2-Hash in ENV) und hält danach eine 30 Tage gültige Session. Der Server läuft im Tailnet hinter `tailscale serve` (ADR 0003), es gibt genau einen Nutzer. Skripte und Tests brauchen weiterhin Zugriff per `Bearer API_TOKEN` (M4).

## Entscheidung
- **Passwort**: ein Argon2id-Hash (`argon2-cffi`, Bibliotheksstandard) in `APP_PASSWORD_HASH`, erzeugt mit `python -m scripts.hash_password`. Die Prüfung läuft auch bei unbrauchbarem Hash-Format (Fehlkonfiguration) mit einer Dummy-Verifikation, damit die Antwortzeit nichts verrät.
- **Session**: zustandsloses Token `v1.<Ablauf-Unixzeit>.<HMAC-SHA256-hex>`, signiert mit `SESSION_SECRET` (mind. 32 Zeichen, sonst Login 503). Kein Server-State: Logout löscht nur das Cookie; das Token bleibt nach dem Logout bis zum Ablauf gültig (bewusste Entscheidung: kein Server-State, ein Einzelnutzer-System). Widerruf = `SESSION_SECRET` rotieren; das meldet alle Geräte ab. Eine Sofort-Sperre geschieht über Rotation von `SESSION_SECRET` (meldet alle Geräte ab).
- **Cookie** `baseline_session`: `HttpOnly`, `SameSite=Strict`, `Path=/`, `Max-Age` 30 Tage, immer `Secure`. Abschaltbar nur über `COOKIE_INSECURE=true` (lokales http, z. B. E2E), nicht mehr über `DEMO_MODE`. Der Cookie-Name bleibt `baseline_session` (kein `__Host-`-Präfix, damit das Abschalten für lokale Tests einfach bleibt).
- **CSRF**: `SameSite=Strict` plus Pflicht-Header `X-Requested-With: baseline` bei unsicheren Methoden (alles außer GET/HEAD/OPTIONS) mit Cookie-Auth, sonst 403. Ein Cross-Site-Formular kann den Header nicht setzen, ein Cross-Origin-`fetch` löst Preflight aus, den der Server nicht freigibt (kein CORS). Bearer-Anfragen brauchen den Header nicht (Browser hängen Bearer nie selbst an).
- **Rate-Limit**: 5 Fehlversuche je 15 Minuten, global und im Speicher (ein Worker, wie das Chat-Lock); danach 429, auch bei richtigem Passwort. Global statt pro Client, weil hinter `tailscale serve` die Peer-Adresse kein verlässlicher Schlüssel ist. Der Versuch wird vor der Passwortprüfung gezählt (atomar unter einem Lock) und bei Erfolg zurückgenommen, damit parallele Versuche das Limit nicht umgehen; Argon2 läuft im Threadpool. Dokumentierte Entscheidung: Das globale Limit kann den Login für den einzigen Nutzer sperren, solange jemand Fehlversuche schickt (DoS-Risiko im Tailnet akzeptiert). Break-Glass: Container neu starten leert das Limit.
- **Zugriff `/api/*`** (`require_api_auth`): gültiges Cookie **oder** `Authorization: Bearer API_TOKEN`. Ist ein Authorization-Header gesetzt, zählt nur er. Sind weder `API_TOKEN` noch `SESSION_SECRET` brauchbar konfiguriert, antwortet die API 503 (nie offen). Nur `POST /api/login` ist ohne Authentifizierung erreichbar (und `/health`, `/ingest/*`, `/mcp` mit ihren eigenen Tokens).
- **Fehlertexte** sind generisch; Passwörter, Hashes, Secrets und Tokens werden nie geloggt, Validierungsfehler geben keine Eingabewerte zurück.
- **Statische PWA**: der Server liefert das gebaute Frontend mit `Content-Security-Policy: default-src 'self'; …`, `base-uri 'self'; object-src 'none'; form-action 'self'`, `nosniff` und `Referrer-Policy: no-referrer` aus; `X-Frame-Options: DENY` setzt die Middleware für alle Antworten (siehe `app/web.py`).

## Konsequenzen
- Kein Benutzermanagement, kein Passwort-Reset: Hash neu erzeugen und Container neu starten.
- Mehrere Worker würden das Rate-Limit aufteilen; das Deployment nutzt einen Worker.
- Der HMAC-Schlüssel ist ein zweites Geheimnis neben dem Passwort; es muss zufällig und lang sein (`openssl rand -hex 32`).
