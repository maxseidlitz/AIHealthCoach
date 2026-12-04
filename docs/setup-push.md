# Push-Benachrichtigungen einrichten

Baseline verschickt Pushes (Morgen-Briefing, Hinweise, Wochenrückblick) über zwei Kanäle, die unabhängig voneinander laufen: Web Push (PWA auf dem iPhone) und ntfy. Ohne Konfiguration eines Kanals wird dieser übersprungen. In den Quiet Hours (Standard 22:00–07:00 lokal, einstellbar unter „Daten“) wird nichts gesendet.

## 1. Web Push (VAPID)

Im Verzeichnis `server/`:

```bash
uv run python -m scripts.gen_vapid
```

Das Skript gibt `VAPID_PUBLIC_KEY` und `VAPID_PRIVATE_KEY` aus (Format: base64url; [RFC 8292](https://www.rfc-editor.org/rfc/rfc8292)). In `deploy/.env` eintragen, dazu den Kontakt:

```
VAPID_PUBLIC_KEY=…
VAPID_PRIVATE_KEY=…
VAPID_SUBJECT=mailto:du@example.com
```

Der private Schlüssel gehört nur in die `.env`, nie ins Repo. Ein neuer Schlüssel macht bestehende Abos ungültig; die App muss dann neu abonnieren.

iOS erlaubt Web Push nur für die auf dem Home-Bildschirm installierte PWA (iOS 16.4+), siehe README „Web/PWA“. Unter „Daten“ Push aktivieren, danach „Test-Push senden“.

### Sicherheit des Versands

Der Endpoint eines Abos stammt aus dem Browser und wird deshalb vor dem Senden geprüft (`app/notify/ssrf.py`):

- nur `https`, Port 443, keine Zugangsdaten in der URL;
- Host auf der Allowlist: `fcm.googleapis.com`, `*.push.services.mozilla.com`, `*.push.apple.com`, `*.notify.windows.com`;
- DNS-Auflösung und tatsächliche Gegenstelle müssen öffentliche Adressen sein (keine privaten, Loopback-, Link-Local-, CGNAT-/Tailnet-Bereiche);
- keine Redirects, keine Umgebungs-Proxys, Timeout 10 s.

Restrisiken: `getaddrinfo` hat kein eigenes Timeout; ein kompromittierter Hostname auf der Allowlist wird als vertrauenswürdig behandelt; die ntfy-URL ist Betreiber-Konfiguration und wird nicht gefiltert. Abos, die mit 404/410 beantwortet werden, löscht der Server automatisch. In Logs stehen nie Titel, Text, Endpoint oder Schlüssel.

## 2. ntfy

Der Compose-Stack enthält einen ntfy-Server mit `deny-all`. Einen Publisher-Benutzer und ein Token anlegen ([ntfy-Doku](https://docs.ntfy.sh/config/#access-tokens)) und in `deploy/.env` setzen:

```
NTFY_URL=http://ntfy
NTFY_TOPIC=baseline
NTFY_TOKEN=tk_…
```

Die ntfy-App abonniert das Topic. Gesendet wird `POST {NTFY_URL}/{NTFY_TOPIC}` mit `Authorization: Bearer …` ([API](https://docs.ntfy.sh/publish/)).

### Was im Push steht

Der Push-Body enthält den ersten Satz von Briefing bzw. Follow-up (Gesundheitsbezug möglich). Bei Web Push ist die Nachricht Ende-zu-Ende verschlüsselt ([RFC 8291](https://www.rfc-editor.org/rfc/rfc8291)) und auf dem Sperrbildschirm sichtbar. Bei ntfy liegt sie im Klartext im ntfy-Cache (Server) und ebenfalls auf dem Sperrbildschirm. Wer das nicht möchte, nutzt nur Web Push. Der ntfy-Client ignoriert Proxy-Umgebungsvariablen; geht das Token per `http://` an einen anderen Host als `ntfy`/`localhost`/`127.0.0.1`, steht eine Warnung im Log (nur `https` oder der interne Compose-Dienst verwenden).

## 3. Quiet Hours

Unter „Daten“ oder per `PUT /api/settings` mit `{"quiet_hours": {"start": "22:00", "end": "07:00"}}` (`HH:MM`, Start ≠ Ende, lokale Zeit laut `TIMEZONE`; Fenster über Mitternacht sind erlaubt). `POST /api/push/test` umgeht die Quiet Hours nicht und ist auf einen Aufruf je 10 s begrenzt.

## 4. Backups

Der Job `backup` schreibt täglich um 03:00 nach `/data/backups/baseline-YYYYMMDD.db` (0600, 14 Kopien). Das Verzeichnis liegt im selben Volume wie die Datenbank: ein Volume-Verlust trifft beide. Für echten Schutz ein Off-Volume-Ziel einrichten (Bind-Mount eines anderen Datenträgers auf `/data/backups` oder eine regelmäßige Kopie, z. B. per `rsync` auf ein verschlüsseltes Medium). Die 14 Kopien sind unverschlüsselt und enthalten alle Gesundheitsdaten; Zugriff und Ziel entsprechend schützen.
