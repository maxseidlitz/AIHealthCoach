# ADR 0007 – Export, Löschen, Restore und Raw-Payload-Marker

Status: angenommen (M8, 2026-12-04)

## Kontext
Brief §13/§15 (M8): Du sollst deine Daten mitnehmen, vollständig löschen und ein Backup zurückspielen können. Das Datenmodell bleibt bis auf eine Spalte unverändert (Entscheidung Max, ADR 0002); neu ist nur der Verarbeitungs-Marker an `raw_payloads`.

## Entscheidungen

### Export (`GET /api/export`)
- ZIP mit einer `<tabelle>.json` je Tabelle des Modells (15 Stück) und `manifest.json` (Zeitpunkt, Zeilenzahlen je Tabelle, Hinweis auf Kürzungen). Zeitstempel als ISO-8601 UTC mit `Z`.
- Auth wie alle `/api/*` (Session-Cookie oder Bearer). GET braucht keinen CSRF-Header, damit ein normaler Download-Link der PWA funktioniert.
- Das ZIP wird in eine temporäre Datei (0600) geschrieben, zeilenweise in Batches, und nach dem Senden gelöscht. Es liegt nie komplett im Speicher. Header `Content-Disposition: attachment`, `Cache-Control: no-store`.
- **Nicht exportiert:** `push_subscriptions` nur als `endpoint_host` + `created_at` (die Schlüssel `p256dh`/`auth` und der Endpoint-Pfad sind Zugriffsmaterial). Passwort-Hash, Session-Secret und alle Tokens stehen in der Umgebung, nicht in der Datenbank, und kommen daher nicht vor.
- **Gekürzt:** `raw_payloads` nur Metadaten (`id`, `source`, `received_at`, `status`, `processed_at`), ohne `body`. Der Body ist eine Kopie von Daten, die in `samples`/`sleep_sessions`/`workouts` bereits stehen, würde das ZIP aber um ein Vielfaches vergrößern.
- **Exportiert, obwohl sensibel:** alle Gesundheitsdaten, Chat (inkl. `tool_calls_json`), Coach-Gedächtnis, `settings`. Das ZIP ist unverschlüsselt; du bist für den Ablageort verantwortlich.
- Der Export ist kein Backup (siehe unten) und hat keinen Import.

### Alle Daten löschen (`DELETE /api/data`)
- Body `{"confirm": "DELETE ALL DATA"}`, exakt (Groß-/Kleinschreibung, kein Trimmen); sonst 422 und nichts wird gelöscht. Auth wie `/api/*`, bei Cookie-Auth gilt die CSRF-Header-Regel.
- **Gelöscht** (eine Transaktion): `samples`, `sleep_sessions`, `workouts`, `calendar_events`, `checkins`, `daily_summary`, `health_checks`, `plan_items`, `chat_messages`, `coach_memory` (inkl. Ziel), `insights`, `agent_log`, `raw_payloads`.
- **Behalten:** `settings` (Freigabe-Schalter, Ruhezeit, LLM-Tageslimit und -Zähler; Konfiguration, keine Nutzerdaten, und das Zurücksetzen des Tageszählers würde das Kostenlimit umgehen) und `push_subscriptions` (Geräte-Registrierung; ohne sie müsstest du Push neu einrichten). Beides lässt sich einzeln ausschalten bzw. in der App abmelden. Passwort-Hash und Tokens liegen in der Umgebung und sind nicht betroffen.
- Danach steht genau eine `agent_log`-Zeile (`api` / `delete_all_data`, Detail nur `tables=<Anzahl>`) als Nachweis. Antwort: Zeilenzahlen je Tabelle und die Liste der behaltenen Tabellen. In Logs stehen nur Anzahlen.
- Backups auf dem Volume bleiben unberührt; wer wirklich alles loswerden will, löscht auch `/data/backups` (siehe [setup-backup.md](../setup-backup.md)).
- UI („Daten“): Export-Button, roter Bereich „Gefahrenbereich“, Dialog mit Eingabefeld für die Phrase; der Löschen-Button bleibt bis zur exakten Eingabe deaktiviert.

### Restore (`scripts/restore_backup.py`)
- Offline-Werkzeug, kein API-Endpunkt (ein Endpunkt, der die Datenbank ersetzt, wäre ein zu großes Risiko). Der Container wird vorher gestoppt; das Skript erkennt laufende Prozesse nicht.
- Prüft `PRAGMA integrity_check` und das Vorhandensein von `alembic_version`; erst danach wird etwas verändert. Die laufende Datenbank wird als `.pre-restore` gesichert (nie überschrieben, bei Wiederholung `-1`, `-2`, ...), das Backup per `os.replace` atomar eingesetzt, `-wal`/`-shm` der alten Datenbank entfernt.
- Ein älteres Backup wird beim nächsten Start von `alembic upgrade head` migriert.

### Raw-Payload-Marker (Migration 0002)
- `raw_payloads.status` (`pending` | `processed` | `failed`, Default `pending`) und `processed_at` (nullable). HAE- und iOS-Ingest setzen `processed` in derselben Transaktion wie den Import, bei einem Fehler danach `failed`.
- Die Bereinigung (30 Tage, täglich 03:30) löscht nur `processed`. `pending` und `failed` bleiben für Replay/Fehlersuche. Offener Punkt: häufig fehlschlagende Payloads wachsen unbegrenzt; bei Bedarf später eine längere Frist für `failed` ergänzen.
- Bestehende Zeilen werden in der Migration auf `processed` mit `processed_at = received_at` gesetzt: Vor dem Marker hat der Hintergrundtask sie verarbeitet oder den Fehler nur geloggt, ein Rückstau würde sonst nie bereinigt.

## Konsequenzen
- Der Export ist für Portabilität gedacht, das Backup für Wiederherstellung; beide sind getrennt dokumentiert.
- Wer „alle Daten löschen“ ausführt, behält Einstellungen und Push-Abos bewusst.
- Offen (manuell): echter Restore auf dem ZimaBoard.
