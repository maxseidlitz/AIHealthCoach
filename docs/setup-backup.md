# Backup und Restore

Alle Daten liegen in einer SQLite-Datei (`/data/baseline.db` im Container-Volume). Der Job `backup` sichert sie täglich um 03:00 konsistent (SQLite-Backup-API, danach `PRAGMA quick_check`) nach `/data/backups/baseline-YYYYMMDD.db` (Rechte 0600, die 14 neuesten bleiben). Die Entscheidungen zu Export, Löschen und Restore stehen in [ADR 0007](adr/0007-export-delete-restore.md).

## Wichtig: Off-Volume sichern

Das Backup-Verzeichnis liegt im selben Volume wie die Datenbank. Geht das Volume oder der Datenträger verloren, sind beide weg. Richte deshalb ein Ziel auf einem **anderen Datenträger** ein:

- Bind-Mount eines anderen Datenträgers auf `/data/backups` (in `deploy/docker-compose.yml` unter `volumes`), oder
- regelmäßige Kopie, z. B. per `rsync` oder `restic` auf ein verschlüsseltes externes Medium.

Die Backups sind **unverschlüsselt** und enthalten alle Gesundheitsdaten. Schütze Ziel und Zugriff entsprechend und lege sie nie in ein öffentliches oder synchronisiertes Cloud-Verzeichnis ohne Verschlüsselung.

## Manuell sichern

```bash
docker compose -f deploy/docker-compose.yml exec api python -c \
  "import sqlite3; s=sqlite3.connect('file:/data/baseline.db?mode=ro', uri=True); d=sqlite3.connect('/data/backups/manual.db'); s.backup(d); d.close()"
```

Oder ohne Container-Zugriff: den Export in der PWA („Daten“ → „Daten exportieren“) liefert ein ZIP mit je einer JSON-Datei pro Tabelle. Der Export ist **kein** Ersatz für das Backup: Push-Schlüssel und Rohdaten-Bodies fehlen, und er lässt sich nicht automatisch zurückspielen.

## Restore

`server/scripts/restore_backup.py` prüft das Backup (`PRAGMA integrity_check` muss `ok` liefern, die Tabelle `alembic_version` muss existieren), sichert die aktuelle Datenbank als `baseline.db.pre-restore` und ersetzt sie atomar. Veraltete `-wal`/`-shm`-Dateien werden nach dem erfolgreichen Ersetzen entfernt.

**Der Container muss vorher gestoppt sein.** Das Skript erkennt einen laufenden Server nicht; ein laufender Prozess würde weiter in die alte Datei schreiben.

```bash
# 1. Stoppen
docker compose -f deploy/docker-compose.yml stop api

# 2. Restore (einmaliger Container auf demselben Volume; das Backup liegt in /data/backups)
docker compose -f deploy/docker-compose.yml run --rm --no-deps --entrypoint \
  python api -m scripts.restore_backup /data/backups/baseline-20261204.db

# 3. Starten (alembic upgrade head bringt ein älteres Backup auf das aktuelle Schema)
docker compose -f deploy/docker-compose.yml up -d api
curl -fsS http://127.0.0.1:8000/health
```

Ohne Docker, im Ordner `server/` (mit `DATABASE_URL` oder `--db <pfad>`): `uv run python -m scripts.restore_backup <backup.db> [--db <datenbank>]`.

Danach prüfen: „Daten“ zeigt Quellen mit den erwarteten Zeitpunkten, „Heute“ den letzten Stand. Passt alles, kannst du `baseline.db.pre-restore` löschen (sie enthält die Daten vor dem Restore). Bei einem zweiten Restore bleibt die erste Kopie erhalten; es entsteht `baseline.db.pre-restore-1` usw.

Fehlermeldungen: `integrity_check failed` heißt, dass die Backup-Datei beschädigt ist (nimm ein älteres); `not a Baseline database` heißt, dass es eine fremde SQLite-Datei ist. In beiden Fällen bleibt die laufende Datenbank unverändert.

## Manuell offen

Ein echter Restore auf dem ZimaBoard ist noch nicht durchgespielt. Die Schritte sind durch Tests mit synthetischen Daten abgedeckt (`server/tests/scripts/test_restore.py`); den Ablauf mit dem Compose-Befehl oben bitte einmal auf dem Zielsystem üben, bevor du ihn brauchst.
