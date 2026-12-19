# M10 – Plan: Homescreen-Widgets in der iOS-App

Auftrag von Max (2026-12-19): passende Widgets zum neuen Design (M9). Entwurf:
`docs/design/2026-12-redesign/Widgets.png|.html`. Eine PWA kann auf iOS keine
Homescreen-Widgets anbieten, deshalb kommen sie als WidgetKit-Erweiterung in die
bestehende iOS-App `ios/BaselineSync` (Brief §12.2 wird dafür erweitert: die App bleibt
„keine zweite UI der PWA“, die Widgets zeigen nur eine Zusammenfassung und öffnen beim
Antippen die PWA).

**Umgebung** wie M7: Server voll per pytest; Swift-Logik im SwiftPM-Paket `BaselineCore`
(Foundation only), getestet per `swift test` (Docker `swift:6.0-noble` oder macOS-CI);
App- und Widget-Target nur in der macOS-CI (`xcodebuild … CODE_SIGNING_ALLOWED=NO`).
Lauf auf dem iPhone ist **manuell offen (S4)**: braucht Apple Developer Program
(App Group + Keychain Sharing) und ein iPhone mit aktivem Tailscale.

## Datenfluss

```
Widget-Erweiterung ──(alle ~30 min, TimelineProvider)──► GET /widget/summary  (Bearer WIDGET_TOKEN)
      │                                                       (FastAPI, nur lesend, ohne LLM)
      └─ letzte Antwort als Snapshot im App-Group-Container (Fallback offline, „Stand HH:MM“)
App: Einstellungen → Widget-Token (Keychain, Access Group mit der Erweiterung geteilt)
Tippen auf ein Widget → App öffnet die PWA-URL (Server-URL + `/#heute` bzw. `/#plaene`)
```

Kein Datenmodell-Änderung. Neue Einstellung `WIDGET_TOKEN` (optional; ohne Token
antwortet der Endpunkt 503). Eigenes Token statt `INGEST_TOKEN`, weil der Lese-Zugriff
auf Gesundheitswerte nicht an das Schreib-Token des Imports gekoppelt sein soll und
einzeln widerrufbar ist (ADR 0009).

## Server-Vertrag `GET /widget/summary`

- Auth: `Authorization: Bearer <WIDGET_TOKEN>`, Vergleich mit `hmac.compare_digest`; fehlt das Setting → 503 `widget not configured`; falsch/fehlend → 401. Keine Cookie-Auth, kein CSRF nötig (nur GET). `Cache-Control: no-store`.
- Keine Gesundheitswerte in Logs. Kein LLM-Aufruf. Die Sperre `share_daily_data` gilt hier nicht (eigene UI, wie die PWA).
- Antwort 200 (Werte `null`, wenn nicht berechenbar; gleiche Quellen/Logik wie `GET /api/overview`, **keine** doppelte Berechnung):

```json
{
  "schema_version": 1,
  "generated_at": "2026-12-04T06:42:00Z",
  "date": "2026-12-04",
  "data_state": "ok",
  "readiness": 26,
  "readiness_label": "low",
  "hrv_ms": 41, "hrv_baseline": 49,
  "rhr": 58, "rhr_baseline": 55,
  "sleep_h": 6.2, "sleep_baseline_h": 7.25,
  "brief_line": "Heute locker bleiben: Zone-2-Lauf statt Intervallen.",
  "plan": {"done": 1, "total": 2},
  "next": [
    {"time": "17:30", "title": "Lockerer Lauf, Zone 2", "kind": "plan", "type": "training"},
    {"time": "18:15", "title": "1 Min Atmung", "kind": "health_check", "type": "wellness"}
  ]
}
```

- `brief_line`: erster Satz des heutigen Briefings (Markdown entfernt, ≤ 120 Zeichen, sonst gekürzt mit „…“), `null` ohne heutiges Briefing.
- `next`: heutige noch nicht erledigte Plan-Einträge und offene Health-Checks ab „jetzt“ (Europe/Berlin), nach Zeit sortiert, max. 3. Health-Check-Titel als deutscher Anzeigename (gleiche Tabelle wie `web/src/labels.ts`, serverseitig als Konstante; ein Test prüft Gleichheit der Schlüssel mit `tools/health_check.py`).
- `plan`: erledigte/gesamte Plan-Einträge von heute.

## iOS

- `BaselineCore` (testbar unter Linux): `WidgetSummary` (Codable, exakt nach Vertrag), `WidgetFormatter` (Readiness-Stufe → Farbrolle `good|limited|low|none`, Deltas „↓ 8“/„↑ 3“ mit Richtung „schlechter“, Schlaf „6:12“, „Stand HH:MM“), `WidgetRefreshPolicy` (nächster Abruf 30 min, bei Fehler 15 min, Snapshot älter als 3 h = veraltet), `SnapshotStore` (JSON-Datei in einem übergebenen Verzeichnis), `WidgetConfig.validate(url, token)`.
- Widget-Erweiterung `BaselineWidgets` (neues XcodeGen-Target, `app-extension`, WidgetKit + SwiftUI, iOS 18): Widgets nach Entwurf: Readiness (klein, mittel), Als Nächstes (klein), Tagesplan (groß), Sperrbildschirm rund + rechteckig (`accessoryCircular`, `accessoryRectangular`). Farben/Abstände aus dem Entwurf (Tokens aus `web/src/styles.css`), `containerBackground` dunkel, Platzhalter/`redacted` für `placeholder`. Leerer Zustand „Widget-Token in der App eintragen“.
- App: Abschnitt „Widgets“ im Status-Screen mit Feld für das Widget-Token (SecureField, Keychain mit Access Group), Knopf „Widgets aktualisieren“ (`WidgetCenter.reloadAllTimelines`). `onOpenURL`: `baseline://open?view=heute|plaene` öffnet `<Server-URL>/#<view>` in Safari.
- Entitlements: App Group `group.app.baseline.sync` und Keychain Access Group als Platzhalter (wie Bundle-ID in `docs/setup-ios.md`), für App **und** Erweiterung.

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| W1 | `GET /widget/summary`: Auth (503 ohne Setting, 401 falsch/fehlt, `compare_digest`), `no-store`, Werte wie `/api/overview` für denselben Tag, `next`/`plan`/`brief_line`-Regeln, leere DB → `data_state:"empty"` | `server/tests/api/test_widget.py` |
| W2 | Keine Gesundheitswerte in Logs beim Abruf; kein LLM-Aufruf | `test_widget.py` (caplog, gemockter Client nie aufgerufen) |
| W3 | Vertragstest: Server-Antwort für Seed-Daten passt auf das Swift-Fixture-Schema; dieselbe Fixture `ios/BaselineSync/Core/Tests/Fixtures/widget_summary_v1.json` wird vom Swift-Decoder gelesen | `test_widget_contract.py` + `swift test` |
| W4 | Swift-Kernlogik: Decoding, Formatter, RefreshPolicy, SnapshotStore, Config-Validierung | `swift test` (Docker `swift:6.0-noble` oder CI) |
| W5 | App + Widget-Erweiterung bauen für den Simulator | CI-Job `ios` grün |
| W6 | Doku: `docs/setup-widgets.md` (Token erzeugen, `.env`, App-Einstellung, App Group/Keychain Sharing in Xcode, Tailscale nötig, Fehlersuche), `.env.example` um `WIDGET_TOKEN` ergänzt, ADR 0009, Brief §12.2/§15 | Dateien |
| W7 | Widgets auf dem iPhone sichtbar und aktuell | **manuell offen (S4)** |

## Arbeitspakete

| P | Inhalt | Dateien | Abhängig |
|---|---|---|---|
| P1 | Server: Setting `widget_token`, Router `/widget/summary` (Wiederverwendung der Overview-Logik), Health-Check-Anzeigenamen, `.env.example`, ADR 0009 | `server/app/config.py`, `server/app/api/routes_widget.py` (+ Registrierung in `main.py`), `deploy/.env.example`, `docs/adr/0009-*.md` | – |
| P2 | `BaselineCore`: Modelle, Formatter, Policy, SnapshotStore, Config + Fixture | `ios/BaselineSync/Core/Sources/BaselineCore/Widget*.swift`, `Core/Tests/...` | Vertrag oben |
| P3 | Widget-Erweiterung + App-Anbindung + XcodeGen + Entitlements + CI | `ios/BaselineSync/Widgets/**`, `App/Sources/*`, `App/Resources/*`, `project.yml`, `.github/workflows/*` (nur falls nötig) | P2 |
| P4 | Doku W6 | `docs/setup-widgets.md`, `docs/AGENT_BRIEF.md`, `docs/setup-ios.md` | P1, P3 |
| T | Server-Tests W1–W3 aus dem Vertrag | `server/tests/api/test_widget*.py` | parallel zu P1 |
