# Homescreen-Widgets einrichten

Die iOS-App `BaselineSync` bringt eine WidgetKit-Erweiterung mit (M10, Entwurf `docs/design/2026-12-redesign/Widgets.png`):

| Widget | Größe | Antippen öffnet |
|---|---|---|
| Readiness | klein, mittel (mit HRV, Ruhepuls, Schlaf) | Heute |
| Als Nächstes | klein | Pläne |
| Tagesplan | groß (Satz aus dem Briefing + nächste Einträge) | Heute |
| Readiness (Sperrbildschirm) | rund, rechteckig | Heute |

Die Widgets holen etwa alle 30 Minuten `GET /widget/summary` von deinem Server (nur lesend, ohne KI-Aufruf, ADR 0009). Die letzte Antwort bleibt im App-Group-Container der App liegen; ist der Server nicht erreichbar, zeigen die Widgets diesen Stand mit „Stand HH:MM“. Antippen öffnet die App, die dann die PWA (`<Server-URL>/#heute` bzw. `/#plaene`) in Safari öffnet – nicht die zum Homescreen hinzugefügte PWA, denn iOS kann nicht direkt in eine Homescreen-PWA verlinken.

Voraussetzung: Die iOS-App ist nach [setup-ios.md](setup-ios.md) eingerichtet und synchronisiert.

## 1. Token auf dem Server

Das Widget hat ein eigenes Token `WIDGET_TOKEN` (nicht `INGEST_TOKEN`, nicht `API_TOKEN`): Es darf nur die Tageszusammenfassung lesen und lässt sich einzeln widerrufen. Es muss mindestens 32 Zeichen lang sein (`openssl rand -hex 32` liefert 64).

```bash
openssl rand -hex 32
```

Den Wert in `deploy/.env` eintragen:

```
WIDGET_TOKEN=<der erzeugte Wert>
```

Danach den Container neu erstellen, damit er die neue Umgebung liest:

```bash
docker compose -f deploy/docker-compose.yml up -d
```

Ohne `WIDGET_TOKEN` oder mit einem kürzeren als 32 Zeichen antwortet der Endpunkt mit 503 („Widget auf dem Server nicht eingerichtet“).

Prüfen im Tailnet (`read -s` liest das Token ein, ohne dass es in der Shell-History landet):

```bash
read -s WT && curl -s -H "Authorization: Bearer $WT" https://<tailscale-host>/widget/summary | head -c 200; echo
```

## 2. Xcode: App Group und Keychain Sharing

App und Erweiterung teilen sich zwei Dinge: die Server-URL und die letzte Antwort (App Group) sowie das Widget-Token (Keychain-Gruppe). Beides braucht das Apple Developer Program.

1. In `ios/BaselineSync/project.yml` die Platzhalter durch eigene Kennungen ersetzen (gleiches Präfix wie deine Bundle-ID aus [setup-ios.md](setup-ios.md)):
   - `PRODUCT_BUNDLE_IDENTIFIER` der App, z. B. `de.deinname.baseline.sync`
   - `PRODUCT_BUNDLE_IDENTIFIER` von `BaselineWidgets`: **muss** mit der App-ID beginnen, z. B. `de.deinname.baseline.sync.widgets`
   - `BASELINE_APP_GROUP`, z. B. `group.de.deinname.baseline.sync` (muss mit `group.` beginnen)
   - `BASELINE_KEYCHAIN_GROUP`, z. B. `de.deinname.baseline.sync.shared` (das Team-Präfix setzt Xcode selbst davor)
2. `xcodegen generate` und das Projekt öffnen.
3. Für **beide** Targets (`BaselineSync` und `BaselineWidgets`) unter *Signing & Capabilities* dein Team wählen.
4. Prüfen, dass bei beiden Targets die Capabilities *App Groups* (mit deiner Gruppe, Häkchen gesetzt) und *Keychain Sharing* erscheinen. Sie kommen aus `App/Resources/Baseline.entitlements` und `Widgets/Resources/BaselineWidgets.entitlements`. Meldet Xcode, dass die App Group noch nicht existiert, über das „+“ bzw. „Fix Issue“ anlegen lassen.
5. Die App enthält die Erweiterung, ein normaler Build/Run der App installiert beides.

Bestehende Installationen: Beim ersten Start nach dem Update zieht die App die Server-URL aus den alten App-Einstellungen in die App Group um. Das Ingest-Token bleibt im app-eigenen Schlüsselbund und ist für die Erweiterung nicht lesbar.

## 3. Token in der App

1. App öffnen, im Status-Screen zum Abschnitt **Widgets**.
2. `WIDGET_TOKEN` einfügen, „Widget-Token speichern“ tippen. Das Token landet im Schlüsselbund (geteilte Gruppe, „Nach erstem Entsperren“, nur auf diesem Gerät) und wird danach nicht mehr angezeigt.
3. „Widgets aktualisieren“ lädt alle Widgets sofort neu.

„Verbindung zurücksetzen“ löscht auch Widget-Token und gespeicherten Widget-Stand. „Widget-Token entfernen“ löscht nur diese beiden.

## 4. Widgets hinzufügen

- **Homescreen:** lange auf eine freie Stelle drücken → „Bearbeiten“ → „Widget hinzufügen“ → „Baseline Sync“ → Größe wählen.
- **Sperrbildschirm:** Sperrbildschirm lange drücken → „Anpassen“ → „Sperrbildschirm“ → Widget-Bereich antippen → „Baseline Sync“ → rund oder rechteckig.

**Tailscale muss auf dem iPhone aktiv sein.** Der Server ist nur im Tailnet erreichbar (ADR 0003); ohne Tailscale zeigen die Widgets den letzten Stand mit „Stand HH:MM“.

## Fehlersuche

| Anzeige im Widget | Bedeutung / Maßnahme |
|---|---|
| „Widget-Token in der App eintragen“ | Kein Token oder keine Server-URL in der App. Token speichern, „Widgets aktualisieren“. Bleibt es dabei: App Group / Keychain Sharing bei beiden Targets prüfen (Schritt 2), sonst sieht die Erweiterung die Werte nicht. |
| „Widget-Token abgelehnt“ (HTTP 401) | Token in der App stimmt nicht mit `WIDGET_TOKEN` überein. Neu eintragen; nach Änderung der `.env` den Container mit `up -d` neu erstellen. |
| „Widget auf dem Server nicht eingerichtet“ (HTTP 503) | `WIDGET_TOKEN` fehlt, ist leer oder kürzer als 32 Zeichen in `deploy/.env`, oder der Container wurde danach nicht neu erstellt. |
| „Server nicht erreichbar – Tailscale an?“ | Tailscale auf dem iPhone aktivieren; `https://<tailscale-host>/health` in Safari prüfen. |
| „Stand HH:MM“, „Stand gestern HH:MM“ | Daten sind älter als 3 Stunden, stammen von einem früheren Tag oder der letzte Abruf ist gescheitert; angezeigt wird der zuletzt geladene Stand (bei älteren Ständen mit Datum, z. B. „Stand 3.12. 07:42“). Bereits vergangene Einträge blendet das Widget aus. iOS bestimmt den Abrufzeitpunkt selbst (Low-Power-Modus, häufiges Neuladen und ein wenig genutztes Widget bremsen). „Widgets aktualisieren“ in der App erzwingt einen neuen Versuch. |
| „Serverfehler“ | Server-Logs prüfen (`docker compose -f deploy/docker-compose.yml logs api`); sie enthalten keine Gesundheitswerte. |
| „App aktualisieren“ | Server liefert eine neuere `schema_version`, als die App kennt. App neu bauen. |
| Antippen öffnet nur die App | Die App öffnet die PWA erst, wenn die Verbindung eingerichtet ist. |

## Token wechseln

Neues Token erzeugen, in `deploy/.env` ersetzen, `docker compose -f deploy/docker-compose.yml up -d`, in der App neu eintragen. Das alte Token ist damit sofort ungültig.

## Datenschutz

Die Sperrbildschirm-Widgets blenden ihre Werte aus, solange das iPhone gesperrt ist (`privacySensitive`); nach dem Entsperren erscheinen sie. Die Homescreen-Widgets zeigen die Werte, sobald der Homescreen sichtbar ist. Der Widget-Stand liegt nur im App-Group-Container auf dem iPhone; Token, URL und Werte werden nie geloggt.

## Manuell zu prüfen (Abnahme W7)

1. Alle vier Widgets lassen sich hinzufügen und zeigen Werte wie die PWA (Heute).
2. Antippen öffnet den passenden Screen der PWA.
3. Tailscale aus: nach dem nächsten Abruf erscheint „Stand HH:MM“, Tailscale an: wieder aktuell.
4. Falsches Token: „Widget-Token abgelehnt“.

Der Build von App und Erweiterung für den Simulator wird im CI-Job `ios` (macOS) geprüft.
