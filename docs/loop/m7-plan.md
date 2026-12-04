# M7 – Plan

Brief §15: *iOS-Sync-App*. Fertig laut Brief: „Builds im Simulator; auf Gerät (sobald Developer-Account da) kommen neue HRV-Werte innerhalb ~1 h im Server an“. Verbindlich: Brief §7.2, §12.2, §13.

**Umgebung:** Die Sandbox ist Linux ohne Xcode. Beleg-Strategie: (1) Server-Seite voll getestet (pytest); (2) Swift-Logik als reines SwiftPM-Paket `BaselineCore` (nur Foundation), das in der Sandbox per Docker (`swift:6.0-noble`, bereits gezogen) kompiliert und getestet wird; (3) die App (SwiftUI + HealthKit) wird in **GitHub Actions auf macOS** (`xcodebuild … -sdk iphonesimulator`, `CODE_SIGNING_ALLOWED=NO`) gebaut – das ist der Beleg für „Builds im Simulator“; (4) Lauf auf dem Gerät und „HRV in ~1 h“ = **manuell offen (S4)**, braucht Apple Developer Program + iPhone.

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| G1 | `POST /ingest/ios` (Bearer `INGEST_TOKEN`, Schema v1, 202 + Hintergrundverarbeitung, Limits, idempotenter Upsert über `(ios, HealthKit-UUID)`, Löschungen) | `tests/ingest/test_ios.py` |
| G2 | Dedupe HAE ↔ iOS: iOS hat Vorrang, in beiden Importrichtungen, Schritte werden nicht doppelt gezählt; `daily_summary` danach korrekt | `tests/ingest/test_ios_dedupe.py` |
| G3 | Swift-Kernlogik (Payload-Modelle/Encoding exakt nach Server-Schema, Batching, Retry/Backoff, Anchor-Persistenz, Status, Server-Konfig-Validierung) | `swift test` in `ios/BaselineSync/Core` (Docker `swift:6.0-noble`), Ausgabe im Bericht |
| G4 | Vertragstest: ein vom Swift-Encoder erzeugtes Beispiel-JSON (`ios/BaselineSync/Core/Tests/Fixtures/payload_v1.json`) wird vom Server-Parser akzeptiert; Server-Fixture = Swift-Fixture | `tests/ingest/test_ios_contract.py` |
| G5 | App-Target (SwiftUI Onboarding, Status, HealthKit-Anbindung mit Observer/Anchored Query/Background Delivery) baut für den iOS-Simulator | CI-Job `ios` (macOS) grün |
| G6 | Doku `docs/setup-ios.md` (Xcode, Signing, Server-URL/Token, Berechtigungen, Fehlersuche) | Datei |
| G7 | Läuft auf dem Gerät, neue HRV-Werte kommen in ~1 h an | **manuell offen (S4)** |

## Server-Vertrag `POST /ingest/ios`

Auth wie `/ingest/hae` (`require_ingest_token`, 503 ohne Token). Body-Limit `INGEST_MAX_BYTES`, Auth vor Body-Parsing, Roh-Speicherung in `raw_payloads` (`source="ios"`), Antwort `202 {"status":"accepted","id":…}`, Verarbeitung im Hintergrund wie HAE (ungültiges JSON → 400; Schema-Verstoß → 422 nach Auth; unbekannte `schema_version` → 422 `unsupported schema_version`).

```json
{
  "schema_version": 1,
  "device": "iPhone15,2",              // optional, ≤ 64 Zeichen, nur Metadaten
  "samples":  [{"type": "hrv", "uuid": "<HK-UUID>", "start": "2026-12-04T05:31:00Z", "end": "2026-12-04T05:31:00Z", "value": 48.2, "unit": "ms"}],
  "sleep":    [{"uuid": "...", "start": "...", "end": "...", "asleep_min": 412, "deep_min": 62, "rem_min": 95, "core_min": 255, "awake_min": 18}],
  "workouts": [{"uuid": "...", "type": "Running", "start": "...", "end": "...", "duration_min": 42.5, "energy_kcal": 410, "avg_hr": 151, "distance_km": 7.2}],
  "deleted":  ["<HK-UUID>", "..."]    // HealthKit-Löschungen aus HKAnchoredObjectQuery
}
```
- `type` ∈ `hrv`, `resting_hr`, `heart_rate`, `steps`, `active_energy`, `vo2max`, `respiratory_rate`; erlaubte Einheiten je Typ wie in `ingest/hae.py` (`ms`, `bpm`/`count/min`, `count`, `kcal`, `mL/(kg·min)`, …); falsche Einheit → Zeile verwerfen + zählen (kein Wert im Log). `active_energy` in kJ → kcal wie bei HAE.
- Zeiten ISO-8601 mit `Z` oder Offset, Plausibilitätsfenster wie HAE (2000 … jetzt+2 Tage), `end ≥ start`; Listen je ≤ 5000 Einträge; Strings begrenzt; `uuid` 1–64 Zeichen.
- `source="ios"`, `source_id = uuid`. Upsert mit Wertaktualisierung (`ON CONFLICT (source, source_id) DO UPDATE`). `deleted`: löscht Zeilen mit `source="ios"` und diesen `source_id` in `samples`, `sleep_sessions`, `workouts`. Betroffene lokale Tage (auch alte Tage bei geänderten Zeiten und gelöschte Zeilen) → `recompute_days`.
- Sleep-Segmente: die App sendet **fertig aggregierte Sessions** (UUID = UUID des ersten Segments der Session, Aggregation in `BaselineCore`).

**Dedupe (§7.2, iOS hat Vorrang; Abweichung vom Wortlaut „Toleranz auf Wert“ → Überlappung, weil HAE Schritte/Energie als Zeit-Buckets liefert und Werte nicht vergleichbar sind; in ADR 0006 begründen):** Eine HAE-Zeile (`source="hae"`) gilt als ersetzt, wenn eine iOS-Zeile **derselben Metrik** existiert, deren Zeitintervall (± 60 s Toleranz) das HAE-Intervall überlappt. Für `sleep_sessions`: Überlappung > 50 % der kürzeren Session. Für `workouts`: gleicher Typ (case-insens.) und Start innerhalb 5 min. Ersetzte HAE-Zeilen werden **gelöscht** (nicht markiert) – beim iOS-Import (alte HAE-Zeilen verschwinden) **und** beim HAE-Import (HAE-Zeilen, die eine vorhandene iOS-Zeile überlappen, werden gar nicht erst geschrieben). Löscht iOS später per `deleted` eine Zeile, bleibt die HAE-Zeile weg (kein Rückschreiben; im ADR als bekannte Grenze). Implementierung in `app/ingest/dedupe.py`, von `hae.py` und `ios.py` genutzt; keine Formeln dupliziert.

## Swift-Vertrag

Struktur (alles unter `ios/BaselineSync/`):
```
Core/                      # SwiftPM-Paket BaselineCore (swift-tools-version 5.10, Swift-5-Sprachmodus), nur Foundation (+ FoundationNetworking auf Linux)
  Package.swift
  Sources/BaselineCore/    # Payload (Codable, exakt Server-Schema, snake_case, ISO-8601 UTC mit 'Z', Sekunden), SyncBatcher (≤ 500 Einträge je Request),
                           # RetryPolicy (exponentiell 30 s … 1 h, Jitter injizierbar), AnchorStore (Protokoll + FileAnchorStore: Anchor-Daten je Typ als Data),
                           # StatusStore (letzter Sync/Fehler je Typ; Codable, kein Gesundheitswert), ServerConfig (URL-Validierung: https oder localhost/127.0.0.1, Token nicht leer), 
                           # Uploader (Protokoll) + URLSessionUploader (Bearer, JSON, Timeout, Statuscode → Ergebnis: success / retry / permanentFailure(401,403,413,422)),
                           # SleepAggregator (HK-Schlaf-Segmente → Sessions; Lücke > 60 min trennt; asleep = core+deep+rem+asleepUnspecified)
  Tests/BaselineCoreTests/ # XCTest, inkl. Fixtures/payload_v1.json (identisch mit server/tests/fixtures/ios/payload_v1.json)
App/                       # nur auf macOS/Xcode baubar
  Sources/                 # BaselineSyncApp (SwiftUI), OnboardingView (URL + Token; Token im Keychain), StatusView (letzter Sync je Typ, Fehler, „Jetzt synchronisieren“),
                           # HealthKitClient (Authorisierung, Typen-Mapping HK → BaselineCore-Payload, HKObserverQuery + enableBackgroundDelivery(.immediate bzw. .hourly für steps),
                           # HKAnchoredObjectQuery mit persistiertem Anchor je Typ; Anchor erst nach erfolgreichem Upload committen; deletedObjects → `deleted`),
                           # SyncCoordinator (Observer-Callback → completionHandler erst nach Upload/Fehler, serielle Queue, Retry per RetryPolicy + BGAppRefreshTask),
  Resources/               # Info.plist-Schlüssel (NSHealthShareUsageDescription deutsch), Entitlements (HealthKit, background-delivery)
project.yml                # XcodeGen: App-Target BaselineSync, iOS 18.0, Bundle-ID-Platzhalter, lokales Paket BaselineCore, Signing aus (Placeholder-Team)
```
Keine Drittbibliotheken. HealthKit-Typen: HRV (`heartRateVariabilitySDNN`, ms), Ruhepuls (`restingHeartRate`, count/min), Schlaf (`sleepAnalysis` Kategorie), Workouts (`HKWorkout`), Schritte (`stepCount`, count). Optional zusätzlich `activeEnergyBurned`, `vo2Max`, `respiratoryRate`, `heartRate` nur wenn trivial – nicht zwingend. Token/URL nie loggen. Fehler-UI ohne Werte. Die optionale Watch-Atem-Notification (§12.2) ist **nicht** Teil von M7 (braucht eine API-Auth, die die App nicht hat) → im STATUS vermerken.

## Arbeitspakete

| P | Inhalt | Rolle |
|---|---|---|
| P1 | Server: `app/ingest/ios.py`, `routes_ios.py`, `dedupe.py`, Einbindung in `hae.py`, `main.py`, `docs/adr/0006-ios-ingest-and-dedupe.md`, Fixture `server/tests/fixtures/ios/payload_v1.json` (Quelle der Wahrheit für den Vertrag; Swift-Fixture = Kopie) | implementer |
| P2 | `ios/BaselineSync/Core` (BaselineCore + Tests), danach `App/` + `project.yml`, `docs/setup-ios.md`, CI-Job `ios` (macOS) in `.github/workflows/ci.yml`, `scripts/gate.sh`-Schritt (Swift-Tests falls `swift` oder Docker verfügbar, sonst Hinweis) | implementer (parallel zu P1) |
| T | Server-Tests G1, G2, G4 gegen diese Spezifikation | test-writer (parallel) |
