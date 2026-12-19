# iOS-Sync-App einrichten

Die App `BaselineSync` liest HRV, Ruhepuls, Schlaf, Workouts und Schritte aus Apple Health und schickt Änderungen (Deltas) per `POST /ingest/ios` an deinen Server. Sie hat bewusst nur zwei Bildschirme: Einrichtung und Status.

Homescreen- und Sperrbildschirm-Widgets (M10) richtest du danach mit [setup-widgets.md](setup-widgets.md) ein.

## Voraussetzungen

- Mac mit Xcode 16 oder neuer (iOS 18 SDK) und [XcodeGen](https://github.com/yonaskolb/XcodeGen): `brew install xcodegen`
- Apple Developer Program (nötig für HealthKit-Background-Delivery auf dem Gerät; im Simulator reicht ein Build)
- iPhone mit iOS 18 oder neuer
- Server über Tailscale erreichbar (`https://<tailscale-host>`), `INGEST_TOKEN` in der Server-`.env` gesetzt

## Projekt erzeugen und öffnen

```bash
cd ios/BaselineSync
xcodegen generate
open BaselineSync.xcodeproj
```

`BaselineSync.xcodeproj` wird generiert und ist per `.gitignore` ausgeschlossen. Nach jeder Änderung an `project.yml` neu generieren. Die Logik liegt im Swift-Paket `Core` (`swift test` im Ordner `Core`, ohne Xcode lauffähig).

## Signing und Bundle-ID

1. In Xcode das Target `BaselineSync` wählen, Reiter *Signing & Capabilities*.
2. Dein Team auswählen (alternativ `DEVELOPMENT_TEAM` in `project.yml` setzen und neu generieren).
3. Die Bundle-ID `app.baseline.sync` ist ein Platzhalter und global vergeben. Ersetze sie durch eine eigene (z. B. `de.deinname.baseline.sync`), und zwar in `project.yml` (`PRODUCT_BUNDLE_IDENTIFIER`).
4. Die Capabilities *HealthKit* und *Background Delivery* kommen aus `App/Resources/Baseline.entitlements`. Xcode legt die passende App-ID automatisch an; prüfe, dass beide Häkchen gesetzt sind.
5. Wenn du die Bundle-ID änderst, ist die Kennung des Hintergrund-Tasks (`app.baseline.sync.refresh`) unabhängig davon und muss nicht angepasst werden. Sie steht in `App/Resources/Info.plist` und in `AppEnvironment.swift` und muss an beiden Stellen gleich sein.

## Erster Start

1. App auf das iPhone installieren und starten.
2. Server-URL eintragen: `https://<tailscale-host>` (ohne `/ingest/ios`). `http://` wird nur für `localhost`/`127.0.0.1` akzeptiert.
3. `INGEST_TOKEN` einfügen. Das Token landet im Schlüsselbund (Schutzklasse „Nach erstem Entsperren“, nur auf diesem Gerät, nicht in Backups), die URL in den App-Einstellungen. Beides wird nie geloggt.
4. „Verbinden und Health freigeben“ tippen und im Health-Dialog **alle** Kategorien erlauben (HRV, Ruhepuls, Schlaf, Workouts, Schritte). Die App liest nur und schreibt nichts nach Health.
5. Der erste Sync holt die letzten 60 Tage und läuft seitenweise (je 1000 Einträge, Upload in Paketen zu 500). Das kann bei Schritten einen Moment dauern.

Hinweis: iOS verrät einer App nicht, ob Lesezugriff verweigert wurde; ohne Berechtigung liefert Health einfach keine Daten. Prüfe das unter *Einstellungen → Health → Datenzugriff & Geräte → Baseline Sync*.

## Wie der Hintergrund-Sync funktioniert und wo die Grenzen liegen

- Pro Datentyp läuft eine `HKObserverQuery` mit `enableBackgroundDelivery`: HRV, Ruhepuls, Schlaf und Workouts „sofort“, Schritte „stündlich“. iOS weckt die App dann im Hintergrund; sie lädt per `HKAnchoredObjectQuery` nur das, was seit dem gespeicherten Anchor neu ist, und sendet es.
- Der Anchor wird erst nach erfolgreichem Upload gespeichert. Scheitert der Upload, wird dasselbe Delta später erneut gesendet (der Server schreibt idempotent).
- Retry mit Backoff (30 s, verdoppelt bis 1 h) läuft über einen `BGAppRefreshTask`; den genauen Zeitpunkt bestimmt iOS.
- **Schritte:** Die App sendet keine einzelnen Schritt-Samples. iPhone und Watch zählen dieselben Schritte oft parallel, und der Server würde Roh-Samples addieren (Doppelzählung). Stattdessen fragt die App per `HKStatisticsCollectionQuery` stündliche Summen ab; HealthKit dedupliziert die Quellen dabei selbst. Jeder Stunden-Bucket hat die feste ID `steps-<Epoch des Stundenbeginns>`, der Server aktualisiert ihn bei Änderungen. Bei jedem Schritt-Trigger werden mindestens die letzten 48 Stunden neu berechnet (nachträglich synchronisierte Watch-Daten).
- **Schlaf:** Die App sendet fertig aggregierte Sessions mit der stabilen ID `sleep-<Epoch des Beginns>`. Kommen später Segmente dazu, wird die ganze Nacht neu berechnet; ändert sich der Beginn oder verschwindet eine Session, löscht die App die alte ID per `deleted`.
- **Abgelehnte Einträge:** Lehnt der Server ein Paket ab (400/413/422), teilt die App es in Hälften, bis das einzelne fehlerhafte Element gefunden ist. Dieses wird übersprungen und im Status als Zähler vermerkt (kein Wert); der Sync läuft weiter.
- **Gesperrtes Gerät:** Health-Daten sind bei gesperrtem Gerät verschlüsselt. Background-Delivery liefert dann erst nach dem Entsperren. Damit die App danach ohne Öffnen arbeiten kann, liegen Token (Keychain) und Sync-Stand (Dateien) in der Schutzklasse „Nach erstem Entsperren“. Nach einem Neustart passiert deshalb nichts, bis du das iPhone einmal entsperrt hast.
- **App nicht force-quitten:** Wenn du die App im App-Umschalter wegwischst, stellt iOS das Hintergrund-Wecken ein, bis du sie wieder manuell öffnest.
- Weitere Dämpfer: Low-Power-Modus, deaktivierte „Hintergrundaktualisierung“ (Einstellungen → Allgemein), schlechte Netzverbindung. iOS garantiert keine Zeitpunkte; „innerhalb etwa einer Stunde“ ist ein Richtwert, keine Zusage.

## Fehlersuche

| Anzeige im Status | Bedeutung / Maßnahme |
|---|---|
| „Token abgelehnt“ | Token stimmt nicht mit `INGEST_TOKEN` überein (Server ohne Token antwortet 503, dann „Serverfehler“). Verbindung zurücksetzen und neu einrichten. |
| „Server nicht erreichbar“ | Tailscale auf dem iPhone aktiv? `https://<tailscale-host>/health` im Safari prüfen. |
| „Serverfehler“ | Server-Logs prüfen (`docker compose logs api`). Die App versucht es mit Backoff erneut. |
| „Server hat die Daten abgelehnt“ | HTTP 400/413/422: Schema oder Größe. Server-Logs enthalten nur Metriknamen und Zähler. |
| „Health-Zugriff fehlgeschlagen“ | Berechtigungen prüfen, Gerät entsperren. |
| Nie ein Sync | Entitlement/Signing prüfen (Xcode meldet fehlende Capability), Bundle-ID eindeutig? |

Zurücksetzen: „Verbindung zurücksetzen“ löscht URL, Token, Anchors und Status (und Widget-Token samt Widget-Stand). Beim nächsten Einrichten werden wieder die letzten 60 Tage gesendet; Duplikate vermeidet der Server über die HealthKit-UUID.

## Datenschutz

Die App schickt Daten nur an die eingetragene URL. Es gibt keine Drittanbieter-Bibliotheken, keine Analyse-SDKs und keine Logs mit Gesundheitswerten, URL oder Token.

## Manuell zu prüfen (Abnahme G7)

Das lässt sich ohne Gerät nicht automatisch belegen:

1. App läuft auf dem iPhone, Status zeigt je Typ einen letzten Sync.
2. Neue HRV-Messung (z. B. Atem-Session auf der Watch) erzeugen; die Werte erscheinen innerhalb etwa einer Stunde im Server (`GET /api/...` oder PWA), ohne die App zu öffnen.
3. Gerät sperren, Messung erzeugen, später entsperren: Daten kommen nach dem Entsperren an.
4. Flugmodus an, Messung erzeugen, Flugmodus aus: Status zeigt erst „nicht erreichbar“, danach Erfolg.
5. Eine Messung in Health löschen: sie verschwindet beim Server (`deleted`).
6. Läuft ein gleichzeitiger Health-Auto-Export, werden Schritte und Schlaf nicht doppelt gezählt (iOS hat Vorrang, ADR 0006).

Der Build für den Simulator wird bei jedem Push im CI-Job `ios` (macOS) geprüft.
