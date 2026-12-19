# ADR 0009 – Widget-Endpunkt `GET /widget/summary`

Status: angenommen (M10, 2026-12-19)

## Kontext
M10 bringt Homescreen- und Sperrbildschirm-Widgets in die iOS-App (`ios/BaselineSync`, Plan `docs/loop/m10-plan.md`). Eine WidgetKit-Erweiterung läuft ohne Browser-Session, kann also das Session-Cookie der PWA nicht nutzen und soll auch kein Passwort kennen. Sie braucht nur eine kleine, lesende Zusammenfassung des heutigen Tages.

## Entscheidung
- Eigener Endpunkt `GET /widget/summary` außerhalb von `/api/*` (Router `app/api/routes_widget.py`), Antwort exakt nach dem Vertrag in `docs/loop/m10-plan.md` (`schema_version: 1`).
- **Eigenes Token `WIDGET_TOKEN`** (Bearer, Vergleich mit `hmac.compare_digest`). Nicht `INGEST_TOKEN`: Lese-Zugriff auf Gesundheitswerte soll nicht am Schreib-Token des Imports hängen, und das Widget-Token lässt sich einzeln widerrufen (neues Token in `.env`, Container neu starten, Token in der App ersetzen). Nicht `API_TOKEN`: das öffnet die ganze App-API inklusive Löschen und Coach-Chat.
- Ohne `WIDGET_TOKEN` (oder leer) antwortet der Endpunkt mit 503 `widget not configured`, bei fehlendem oder falschem Token mit 401. Keine Cookie-Auth, kein CSRF-Header (nur GET). Alle Antworten tragen `Cache-Control: no-store`.
- Die Werte kommen aus `get_ui_overview` (dieselbe Logik wie `GET /api/overview`, inkl. der verzögerten Auflösung der Health-Checks), der Router wählt nur aus und formt um. Kein LLM-Aufruf, keine Gesundheitswerte in Logs. `share_daily_data` gilt hier nicht: die Sperre betrifft nur die KI-Tools, das Widget ist deine eigene Oberfläche wie die PWA.
- `/widget` ist im SPA-Fallback (`app/web.py`) reserviert, unbekannte Pfade darunter liefern 404 statt der PWA.
- Deutsche Anzeigenamen der Health-Checks stehen serverseitig als Konstante (`HEALTH_CHECK_LABELS`), gespiegelt aus `web/src/labels.ts`; ein Test hält die Schlüssel mit `app/tools/health_check.py` gleich.

## Folgen
- Das Token liegt auf dem iPhone im Keychain (Access Group mit der Erweiterung geteilt). Wer es hat, kann die Tageszusammenfassung lesen, aber nichts schreiben oder löschen.
- Wie alle Endpunkte ist `/widget/summary` nur im Tailnet erreichbar (ADR 0003); das iPhone braucht aktives Tailscale.
- Eine neue Health-Check-Art braucht Einträge in `labels.ts` und in `routes_widget.py`.
