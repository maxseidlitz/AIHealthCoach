# Health Auto Export einrichten

Die iOS-App **Health Auto Export** (HAE, Premium nötig) schickt deine Apple-Health-Daten
per REST-API-Automation an Baseline (`POST /ingest/hae`, Brief §7.1). Der Server speichert
jede Sendung roh, antwortet sofort mit `202` und verarbeitet sie im Hintergrund. Doppelte
Sendungen sind unproblematisch: Zeilen werden über einen stabilen Schlüssel aktualisiert statt
neu angelegt.

Quellen (offizielles Help Center):
- Automationen allgemein: https://help.healthyapps.dev/en/health-auto-export/automations
- REST-API-Automation: https://help.healthyapps.dev/en/health-auto-export/automations/rest-api
- Exportformat: https://help.healthyapps.dev/en/health-auto-export/export-format
- Details zum Format und offene Punkte: [research/hae-format.md](research/hae-format.md)

## Voraussetzungen

- `INGEST_TOKEN` ist in `deploy/.env` gesetzt (ohne Token antwortet der Endpoint mit `503`).
  Zum Erzeugen z. B. `openssl rand -hex 32`. Derselbe Token gilt für den Check-in-Kurzbefehl.
- Tailscale läuft auf dem iPhone, `tailscale serve` auf dem Server (README, „Zugriff über
  Tailscale“). Der Server ist nur im Tailnet erreichbar.
- Optional: `INGEST_MAX_BYTES` (Default 10 MB). Größere Requests werden mit `413` abgelehnt;
  dann in HAE „Batch Requests“ aktivieren (siehe unten) oder den Zeitraum verkleinern.

## Zwei Automationen anlegen

Eine REST-Automation exportiert genau **einen Datentyp** (Help Center „Automations“). Lege
deshalb in HAE unter *Automations → New Automation → REST API* zwei Automationen an:

1. **Baseline Metrics** – Datentyp *Health Metrics*
2. **Baseline Workouts** – Datentyp *Workouts*

### Gemeinsame Einstellungen (beide Automationen)

| Einstellung | Wert |
|---|---|
| URL | `https://<tailscale-host>/ingest/hae` |
| Header | Key `Authorization`, Value `Bearer <INGEST_TOKEN>` |
| Export Format | **JSON** |
| Export Version | **Version 2** (Version 1 ist Legacy; Workouts ohne `id` werden zwar angenommen, aber schlechter dedupliziert) |
| Date Range | **Default** (Vortag komplett + heute bis jetzt) |
| Batch Requests | **an** (verteilt große Exporte auf mehrere Requests; jeder wird einzeln verarbeitet) |
| Sync-Intervall | **15 Minuten** (nur Wunsch-Kadenz; iOS kann verzögern) |

`Content-Type: application/json` setzt HAE bei JSON automatisch. Mit Date Range *Default*
werden Vortag und heute mehrmals am Tag erneut gesendet – das ist gewollt: Werte des laufenden
Tages werden dabei aktualisiert.

Damit die Automation im Hintergrund läuft: iPhone gelegentlich entsperrt, Hintergrundaktualisierung
für HAE an, Stromsparmodus aus (Help Center „REST API“).

### Automation „Baseline Metrics“

- **Summarize Data:** an
- **Time Grouping:** **Hours** (*Empfehlung, noch nicht bestätigt*) – danach nicht mehr ändern. Die Zeitstempel der Gruppierung gehen
  in den Dedupe-Schlüssel ein; eine andere Gruppierung erzeugt für dieselben Rohdaten neue Zeilen.
  Tageswerte (z. B. HRV) berechnet `summary.py` aus den ankommenden Samples; die Gruppierung
  beeinflusst daher die Granularität, nicht die Korrektheit.
- **Metriken** auswählen:

| HAE-Metrik | wird zu | Einheit |
|---|---|---|
| Heart Rate Variability (`heart_rate_variability`) | `hrv` | ms |
| Resting Heart Rate (`resting_heart_rate`) | `resting_hr` | count/min |
| Heart Rate (`heart_rate`, Wert = Avg) | `heart_rate` | count/min |
| Step Count (`step_count`) | `steps` | count |
| Active Energy (`active_energy`) | `active_energy` | kcal (kJ wird umgerechnet) |
| VO2 Max (`vo2max` / `vo2_max`) | `vo2max` | ml/(kg·min) |
| Respiratory Rate (`respiratory_rate`) | `respiratory_rate` | count/min |
| Sleep Analysis (`sleep_analysis`) | Schlaf-Sessions | hr |

**Pflicht:** `sleep_analysis` muss mit **Summarize Data an** laufen (eine Session pro Nacht).
Unaggregierte Segmente werden zwar zusammengefasst, aber auf mehrere Requests verteilte Nächte
können sich überlappen (bis M7 akzeptiert).

Andere Metriken werden ignoriert (nur der Name wird geloggt). Kommt eine Metrik mit einer
unerwarteten Einheit, werden ihre Werte verworfen und Name + Einheit geloggt – dann bitte melden.

### Automation „Baseline Workouts“

- Datentyp *Workouts*, **Export Version 2**.
- „Include Workout Metrics“ ist nicht nötig; Baseline übernimmt Typ, Start, Ende, Dauer,
  aktive Energie, Durchschnittspuls und Distanz.

## Prüfen

1. In HAE die Automation einmal manuell auslösen. Erwartete Antwort: `202` mit
   `{"status": "accepted", "id": …}`. `401` = Token falsch, `503` = `INGEST_TOKEN` fehlt auf
   dem Server, `413` = Request zu groß.
2. Server-Log: `hae: upserted samples=… sleep_sessions=… workouts=…` (nur Anzahlen, keine Werte).
3. Optional eine Payload lokal prüfen, ohne Werte auszugeben (die Datei **nie committen**):

   ```sh
   cd server
   uv run python -m scripts.check_hae_payload /pfad/zur/payload.json
   ```

   Das Skript zeigt Metriknamen, Einheiten, Anzahl Punkte, ob die Metrik zugeordnet und die
   Einheit akzeptiert wird, sowie die Anzahl Workouts mit/ohne `id`.

Rohsendungen werden 30 Tage in `raw_payloads` aufbewahrt (Replay/Debug); das automatische
Aufräumen wird mit den Hintergrundjobs (M6) eingeplant.
