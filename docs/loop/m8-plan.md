# M8 Plan – Härtung

Quelle: AGENT_BRIEF §13, §15 (M8), STATUS „für spätere Meilensteine vorgemerkt“.

## Pakete
- **H1 Backup/Restore getestet:** `scripts/restore_backup.py <backup.db>` (prüft `PRAGMA integrity_check`, sichert die aktuelle DB als `.pre-restore`, ersetzt sie atomar; verweigert bei laufender Datei-Sperre nicht, dokumentiert aber „Container vorher stoppen“). Test: Seed → `job_backup` → Daten ändern → Restore → Stand identisch (Zeilenzahlen + Stichproben). Doku `docs/setup-backup.md` (inkl. Off-Volume-Hinweis, Restore-Schritte).
- **H2 Export:** `GET /api/export` → ZIP, je Tabelle eine `<table>.json` (alle Tabellen des Modells, außer Secrets: Push-Subscription-Keys und Session-/Token-Material nicht exportieren; `raw_payloads` ausschließen oder auf Metadaten kürzen, im ADR begründen). Streaming/temporäre Datei, auth wie übrige `/api/*`, Header `Content-Disposition`. Keine Gesundheitswerte in Logs.
- **H3 „Alle Daten löschen“:** `DELETE /api/data` mit Body `{"confirm": "DELETE ALL DATA"}` (sonst 422), löscht alle Nutzerdaten-Tabellen (Samples, Schlaf, Workouts, Check-ins, Insights, Pläne, Chat, Health-Checks, Kalender, agent_log, raw_payloads), behält Settings-Grundkonfiguration/Passworthash/Push-Abos nach ADR-Entscheidung (dokumentieren). CSRF-Header-Regel gilt. UI in „Daten“: Export-Button, roter Löschen-Bereich mit Bestätigungsdialog (Eingabe des Wortes), Vitest-Tests, E2E-Schritt.
- **H4 Raw-Payload-Marker:** `raw_payloads` bekommt `processed_at`/`status` (Alembic-Migration), HAE-/iOS-Ingest setzen ihn nach erfolgreicher Verarbeitung; Bereinigungsjob löscht nur verarbeitete Payloads älter als Frist.
- **H5 Actions auf SHA pinnen** (Kommentar mit Tag dahinter): checkout `fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09` (v5), setup-uv `37802adc94f370d6bfd71619e3f0bf239e1f3b78` (v7), setup-node `a0853c24544627f65ddf259abe73b1d18a591444` (v5). Dependabot-Config für github-actions ergänzen.
- **H6 Doku vollständig:** `docs/setup-*.md` prüfen (Server/Deploy via Tailscale, Login, HAE, iOS, Push, Check-in-Shortcut, MCP/Claude Desktop, Backup); fehlende Seiten ergänzen (`setup-server.md`, `setup-mcp.md`, `setup-backup.md`), README-Index. Keine echten Secrets.
- **H7 ADR 0007** Export/Löschen/Restore-Entscheidungen.

## Abnahme → Evidenz
| # | Kriterium | Evidenz |
|---|---|---|
| H1 | Restore stellt Backup wieder her, Integritätsprüfung, Pre-Restore-Kopie | tests/scripts/test_restore.py |
| H2 | Export liefert ZIP mit allen Tabellen, ohne Secrets, auth-pflichtig | tests/api/test_export.py |
| H3 | Löschen nur mit Bestätigung, leert Tabellen, UI-Dialog | tests/api/test_delete_data.py, Vitest, E2E |
| H4 | Marker gesetzt, Bereinigung respektiert ihn | tests/ingest, tests/agent |
| H5 | Alle `uses:` mit 40-stelliger SHA | grep im Gate/CI-Check |
| H6 | Alle genannten Doku-Seiten vorhanden, in README verlinkt | Datei-Check |
| H7 | ADR vorhanden | Datei |
Manuell offen: echter Restore auf dem ZimaBoard.
