# Health Auto Export (HAE) – JSON-Format der REST-API-Automation

Recherche für Brief §7.1 (`POST /ingest/hae`). Stand: 2026-12-03.
Feldnamen sind ausschließlich aus den unten verlinkten Quellen übernommen. Alles, was nicht
belegt ist, ist mit **unverifiziert** markiert.

## Quellen

| Kürzel | Quelle | Art |
|---|---|---|
| **[HC-FMT]** | https://help.healthyapps.dev/en/health-auto-export/export-format | offizielles Help Center (aktuell) |
| **[HC-MET]** | https://help.healthyapps.dev/en/health-auto-export/export-format/health-metrics | offizielles Help Center |
| **[HC-WO]** | https://help.healthyapps.dev/en/health-auto-export/export-format/workouts | offizielles Help Center |
| **[HC-AUTO]** | https://help.healthyapps.dev/en/health-auto-export/automations | offizielles Help Center |
| **[HC-REST]** | https://help.healthyapps.dev/en/health-auto-export/automations/rest-api | offizielles Help Center |
| **[HC-SUP]** | https://help.healthyapps.dev/en/health-auto-export/getting-started/supported-data | offizielles Help Center |
| **[WIKI-JSON]** | https://github.com/Lybron/health-auto-export/wiki/API-Export---JSON-Format/6a5dae2b56a69684b740469be7b86335370d6631 | offizielles Wiki, letzte Vollfassung (Rev. `6a5dae2`, 2026-01-21). Die aktuelle Seite verweist nur noch aufs Help Center. |
| **[WIKI-CFG]** | https://github.com/Lybron/health-auto-export/wiki/Configuration-&-Deep-Linking | offizielles Wiki |
| **[SRV]** | https://github.com/HealthyApps/health-auto-export-server (Commit `d0f3a78`, 2025-12-15), v.a. `server/src/models/MetricName.ts`, `Metric.ts`, `Workout.ts`, `controllers/metrics.ts` | Referenz-Server des App-Herstellers (Org „HealthyApps“) |
| **[MCP]** | https://github.com/HealthyApps/health-auto-export-mcp-server/blob/main/docs/tcp-server.md (Commit `8340c7e`) | Hersteller-Repo, Metrikliste für die TCP/MCP-Abfrage (nicht REST-Export) |
| [FR] | https://github.com/meltforce/FreeReps/blob/main/server/specs/hae-rest-api.md | Drittanbieter, nur als Gegenprobe |
| [AHI] | https://github.com/irvinlim/apple-health-ingester (Test-Payloads in `pkg/healthautoexport/marshal_test.go`) | Drittanbieter, im Wiki unter „Projects“ verlinkt |

Das Repo `Lybron/health-auto-export` selbst enthält nur `README.md` und ein GIF – keinen Code und
keine Beispiel-Payload-Dateien. Eine vollständige offizielle Beispiel-Payload als Datei gibt es nicht;
die Help-Center-Seiten enthalten nur Ausschnitte pro Datentyp. Die Fixtures unten sind daran
modelliert.

## 1. Top-Level-Struktur und Übertragung

### Struktur
Alles steckt in einem Objekt `data` mit Arrays je Datentyp [HC-FMT], [WIKI-JSON]:

```json
{ "data": { "metrics": [], "workouts": [], "stateOfMind": [], "medications": [],
            "symptoms": [], "cycleTracking": [], "ecg": [], "heartRateNotifications": [] } }
```

- „An export may include only the types that have data.“ [HC-FMT] – Arrays können also fehlen.
  [AHI]-Testpayload zeigt außerdem `"data": null` innerhalb einer Metrik (Metrik ohne Werte).
- Eine REST-Automation exportiert **einen Datentyp** (Health Metrics, Workouts, Symptoms, …);
  Manual Export kombiniert mehrere Typen in einer Datei [HC-FMT], [HC-AUTO]. Der Hersteller-Server
  empfiehlt separate Automationen für Metrics und Workouts [SRV README]. Praktisch kommen also
  meist Payloads mit nur `metrics` **oder** nur `workouts`.
- Für M2 relevant: nur `metrics` und `workouts`. Andere Arrays ignorieren (ggf. loggen, ohne Werte).

### Zeitformate
- Standard: `yyyy-MM-dd HH:mm:ss Z`, Beispiel `2024-02-06 14:30:00 -0800`; der Offset ist die
  Zeitzone [HC-FMT], [HC-MET]. Offset-Format ist `±HHMM` ohne Doppelpunkt (laut Beispielen).
  Python: `datetime.strptime(s, "%Y-%m-%d %H:%M:%S %z")`.
- Ausnahmen [HC-FMT]: State of Mind = ISO 8601; ECG-Voltage, HR-Notification-Messwerte und
  Beat-to-Beat-HRV = Unix-Epoch-Sekunden.
- Aggregierter Schlaf `date`: [HC-MET] zeigt `"2024-02-06 00:00:00 -0800"` (Vollformat), das ältere
  [WIKI-JSON] dokumentierte `yyyy-MM-dd` (nur Datum). **Parser muss beide akzeptieren.**

### REST-API-Automation [HC-REST], [HC-AUTO], [WIKI-CFG]
- **Methode:** `POST` an die konfigurierte URL (http oder https).
- **Header:** `Content-Type: application/json` wird automatisch für JSON gesetzt [WIKI-CFG]
  (bei CSV `multipart/form-data`). Eigene Header (Key/Value) frei konfigurierbar, Beispiel
  `Authorization: Bearer YOUR_TOKEN` [HC-REST] → passt zu unserem `Authorization: Bearer <INGEST_TOKEN>`.
- **Von der App mitgesendete Header** [HC-REST]: `automation-name`, `automation-id`,
  `automation-aggregation` (Time Grouping), `automation-period` (Date Range), `session-id`
  („Request identifier“). Konkrete Wertebeispiele dieser Header: **unverifiziert** ([FR] nennt z.B.
  `minutes`, `sinceLastSync` – nicht offiziell).
- **Export Format:** JSON, CSV oder Markdown. Wir verwenden JSON.
- **Export Version:** Version 2 (aktuell, empfohlen) oder Version 1 (Legacy) [HC-AUTO], [HC-WO].
  Unterschied betrifft v.a. Workouts (siehe 4).
- **Date Range (Period):** `Default` (Vortag komplett + heute bis Laufzeit), `Since Last Sync`,
  `Today`, `Yesterday`, `Previous 7 Days` [HC-REST]. Bei `Default` werden Vortag/heute
  **mehrfach täglich erneut gesendet** [WIKI-CFG] → Ingest muss idempotent per Upsert sein.
- **Summarize Data / Time Grouping:** nur JSON + Health Metrics. An = Werte werden in die gewählte
  Gruppierung zusammengefasst (Schritte summiert, Gewicht gemittelt); aus = Einzelwerte „where
  available“ [HC-REST], [HC-AUTO]. Genannte Gruppierungen: u.a. seconds/minute/hourly/daily
  [HC-REST]; ältere Liste [WIKI-CFG]: `minutes, hours, days, weeks, months, years`; Default bei JSON =
  Sekunden für Herzfrequenz, Minuten für andere Metriken. Vollständige aktuelle Liste: **unverifiziert**.
  Workout-Metriken (v2) haben eigene Time Grouping: Minutes oder Seconds [HC-WO].
- **Batch Requests:** nur REST + JSON; verteilt die Daten auf mehrere Requests; „The receiving
  service must handle each request separately.“ [HC-REST]. Nach welchem Kriterium gesplittet wird
  (Metrik, Tag, Größe): **unverifiziert**. Ob alle Batches dieselbe `session-id` tragen: **unverifiziert**.
- **Sync-Kadenz:** Zahl + Einheit (Minutes/Hours/Days/Weeks), z.B. alle 15 Minuten; nur
  Wunsch-Kadenz, iOS kann verzögern; Gerät muss entsperrt sein, Background App Refresh an,
  Low Power Mode aus [HC-REST], [HC-AUTO]. Deep-Link-Grenzen: minutes 5–60, hours 1–24, days 1–7 [WIKI-CFG].
- **Request Timeout:** in der App einstellbar, kein Default dokumentiert [HC-REST].
- **Erwartete HTTP-Antwort / Retries:** nicht dokumentiert (**unverifiziert**). Der Hersteller-Server
  antwortet `200`, bei Teilfehlern `207`, bei Totalfehler `500` [SRV `controllers/ingester.ts`].
  Für uns: schnell `200`/`202` nach Rohspeicherung.

## 2. Metrik-Objekt

Gemeinsames Format [HC-MET], [WIKI-JSON]:

```json
{ "name": "step_count", "units": "count",
  "data": [ { "qty": 8500, "date": "2024-02-06 14:30:00 -0800", "source": "Apple Watch" } ] }
```

- `name` (String, snake_case), `units` (String, gilt für alle Punkte der Metrik), `data[]`.
- Datenpunkt: `qty` (Number), `date` (Zeitformat oben), `source` (String, „when available“ – also optional).
- [SRV] modelliert zusätzlich optional `metadata: Record<string,string>` pro Punkt.
- Einheiten sind **nutzerabhängig** (z.B. `active_energy` in `kcal` oder `kJ` – [HC-MET] nennt
  `kcal`, die [AHI]-Testpayload enthält `kJ`). → Immer `units` aus der Payload lesen und normalisieren,
  nie annehmen.

### Sonderformen
- **`heart_rate`** [HC-MET]: units `count/min`; Punkt mit `date`, `Min`, `Avg`, `Max` (groß
  geschrieben!), `source`. Kein `qty`.
- **`blood_pressure`** [HC-MET]: units `mmHg`; `date`, `start`, `end`, `systolic`, `diastolic`, `source`.
  Zusammengefasst = Mittelwert je Zeitgruppe.
- **`sleep_analysis`, aggregiert (Summarize Data an)** [HC-MET]: units `hr`; Felder `date`,
  `totalSleep`, `asleep` (Schlaf ohne Phase, nicht Gesamtschlaf!), `core`, `deep`, `rem`, `awake`,
  `sleepStart`, `sleepEnd`, `inBed`, `inBedStart`, `inBedEnd`, `source`. Alle Dauern in Stunden.
  Erkennung: Feld `totalSleep` vorhanden.
- **`sleep_analysis`, nicht aggregiert (Summarize Data aus)** [HC-MET]: units `hr`; pro Segment
  `date`/`start`/`startDate` (Segmentbeginn), `end`/`endDate` (Segmentende), `qty` (Dauer in h),
  `value` ∈ `"Awake" | "Asleep" | "In Bed" | "Core" | "REM" | "Deep" | "Unspecified"`, `source`.
  Erkennung: Feld `value` bzw. `startDate` vorhanden. (Das alte [WIKI-JSON] hatte hier zusätzliche,
  offensichtlich fehlerhafte Felder wie `endDate: <Number>` – aktuelles Help Center gilt.)
- **HRV Beat-to-Beat:** Bei Summarize Data aus „may include available beat-to-beat readings“ mit
  Epoch-Zeitstempeln [HC-MET], [HC-FMT]. Feldnamen dafür: **unverifiziert** (nicht dokumentiert) →
  zusätzliche unbekannte Felder im HRV-Punkt tolerieren.
- Weitere dokumentierte Sonderformen [WIKI-JSON]: `blood_glucose` (+`mealTime`), `sexual_activity`,
  `handwashing`/`toothbrushing` (+`value`), `insulin_delivery` (+`reason`). Für uns irrelevant.

## 3. Benötigte Metriknamen und Einheiten

Namen aus [SRV] `MetricName.ts` (Hersteller-Referenzserver für genau diesen REST-Export),
gegengeprüft mit [MCP] und [HC-MET].

| Zweck | HAE `name` | Beleg Name | `units` | Beleg Einheit |
|---|---|---|---|---|
| HRV (SDNN) | `heart_rate_variability` | [SRV], [MCP] | `ms` | **unverifiziert** (HealthKit-SDNN ist ms; [HC-SUP] nennt nur „SDNN“) |
| Ruhepuls | `resting_heart_rate` | [SRV], [MCP] | `count/min` | **unverifiziert** (analog `heart_rate` = `count/min` [HC-MET]; [FR] schreibt `bpm`) |
| Herzfrequenz | `heart_rate` | [SRV], [MCP], [HC-MET] | `count/min` | [HC-MET] |
| Schritte | `step_count` | [SRV], [MCP], [HC-MET] | `count` | [HC-MET] |
| Aktive Energie | `active_energy` | [SRV], [MCP], [HC-MET] | `kcal` oder `kJ` | [HC-MET] (`kcal`), [AHI] (`kJ`) |
| VO2max | `vo2max` **oder** `vo2_max` | **widersprüchlich**: [SRV] `vo2max`, [MCP]/[FR] `vo2_max` | `ml/(kg·min)` | **unverifiziert** |
| Atemfrequenz | `respiratory_rate` | [SRV], [MCP] | `count/min` | **unverifiziert** |
| Schlaf | `sleep_analysis` | [SRV], [MCP], [HC-MET] | `hr` | [HC-MET] |
| Achtsamkeit | `mindful_minutes` | [SRV], [MCP] | `min` | **unverifiziert** |

Empfehlung: Mapping-Tabelle in `ingest/hae.py` nimmt für VO2max **beide** Schreibweisen
(`vo2max`, `vo2_max`) an. Einheiten werden aus `units` gelesen und auf interne Einheit
umgerechnet (mind. `kJ`→`kcal`); bei unbekannter Einheit loggen (Metrikname + Einheit, keine Werte)
und verwerfen. Hinweis: [MCP] und [SRV] weichen auch bei anderen Namen ab (z.B.
`walk_run_distance` vs. `walking_running_distance`, `body_mass` vs. `weight_body_mass`) – die
Namensliste ist also nicht über alle Hersteller-Produkte konsistent. Mit einer echten Payload
von Max' Gerät gegenprüfen.

## 4. Workout-Objekt (Version 2) [HC-WO], [WIKI-JSON], [SRV]

Pflichtfelder: `id` (String, „Unique identifier for the workout“, Beispiel im UUID-Format),
`name` (z.B. `"Running"`), `start`, `end` (Zeitformat oben), `duration` (Number, **Sekunden**).

Optionale Felder (Auswahl, alle Mengen als `{ "qty": <Number>, "units": <String> }`):
- `source`: Objekt `{ "name", "identifier" }` (App/Gerät des Workouts) – anders als bei Metriken
  (dort String) [HC-WO]. Nur im Help Center, nicht im alten Wiki.
- `location` (`"Indoor" | "Outdoor" | "Pool" | "Open Water"`), `isIndoor` (Boolean).
- `activeEnergyBurned`, `totalEnergy` (`kcal`/`kJ`), `intensity` (Help Center: units
  `"kcal/hr·kg"`; altes Wiki: `"MET"`).
- `distance` (`mi`|`km`), `speed`, `avgSpeed`, `maxSpeed` (`mph`|`kmph`), `elevationUp`,
  `elevationDown` (`ft`|`m`), `temperature` (`degF`|`degC`), `humidity` (`%`).
- Herz: `heartRate` = `{ "min": {qty,units}, "avg": {…}, "max": {…} }`, `avgHeartRate`,
  `maxHeartRate` (je `{qty,units}`, units `count/min`), `heartRateData[]` und `heartRateRecovery[]`
  mit Punkten `{ date, Min, Avg, Max, units, source? }` (Recovery = 2 min nach Workout-Ende).
- Zeitreihen (bei „Include Workout Metrics“): `activeEnergy`, `basalEnergy`, `stepCount`,
  `walkingAndRunningDistance`, `cyclingCadence`, `cyclingDistance`, `cyclingPower`, `cyclingSpeed`,
  `swimDistance`, `swimStroke` – je Array `{ date, qty, units, source? }`.
- `stepCadence`, `flightsClimbed`, Schwimmfelder, `route[]` (`latitude`, `longitude`, `altitude`,
  `course`, …, `timestamp`, `speed`), `metadata`, `events`/`segments`/`laps`/`activities`,
  `effortScore`/`estimatedEffortScore`.

**Version 1 (Legacy):** kein `id`, kein `duration`, `activeEnergy` als Objekt statt
`activeEnergyBurned`, `heartRateData` mit `qty`/`units` statt `Min/Avg/Max`, Route mit `lat`/`lon`
[HC-WO], [WIKI-JSON]. → Wir verlangen in der Setup-Doku **Export Version 2**; v1-Workouts ohne `id`
mit Fallback-Key verarbeiten oder ablehnen (Entscheidung beim Implementieren).

## 5. Stabile IDs / `source_id`

- **Metriken:** Datenpunkte haben **keine ID** [HC-MET], [WIKI-JSON]. Der Hersteller-Server
  dedupliziert je Metrik über `(date, source)` per Upsert (Unique-Index `{date, source}`) [SRV
  `Metric.ts`, `controllers/metrics.ts`].
  Empfehlung `source_id` (deterministisch):
  - Standard/`heart_rate`: `sha256("hae|" + name + "|" + date + "|" + (source or ""))`
  - `sleep_analysis` aggregiert: wie oben mit `date` (Datum des Schlaftags).
  - `sleep_analysis` unaggregiert: `name|startDate|endDate|value|source`.
  - `date` vorher auf UTC-ISO normalisieren, damit Offset-Schreibweisen nicht zu Duplikaten führen.
  - Upsert **mit Wert-Update** (nicht insert-ignore): Bei Period `Default`/`Today` wird der laufende
    Tag mehrfach mit wachsenden Werten gesendet.
  - Achtung: Die Time-Grouping-Einstellung bestimmt die Zeitstempel. Ändert Max die Gruppierung,
    entstehen andere Keys für dieselben Rohdaten → Gruppierung in der Setup-Doku fest vorgeben
    (Header `automation-aggregation` kann mitgeloggt werden).
- **Workouts (v2):** `id` vorhanden und vom Hersteller-Server als eindeutiger Key (`workoutId`,
  unique) verwendet [SRV `Workout.ts`] → als `source_id` nutzen. Ob `id` die HealthKit-UUID des
  Workouts und über Exporte hinweg stabil ist: **unverifiziert** (Doku sagt nur „Unique identifier“;
  Beispiel ist UUID-Format; die Nutzung als Upsert-Key durch den Hersteller spricht für Stabilität).
  Fallback (v1/fehlende id): `name|start|end`.

## Fixtures (`server/tests/fixtures/hae/`)

Alle drei Dateien sind **synthetisch** (keine echten Personendaten, `source` generisch),
Zeitzone `+0100`, Export Version 2, Summarize Data an.

| Datei | Inhalt | Modelliert nach |
|---|---|---|
| `metrics_v2.json` | `heart_rate_variability` (2 Punkte), `resting_heart_rate`, `step_count` (inkl. gleicher Zeitstempel aus zwei Quellen → Dedupe-Test), `heart_rate` (Min/Avg/Max), `sleep_analysis` aggregiert, unbekannte Metrik `time_in_daylight` (echter HAE-Name [SRV], aber nicht in unserem Mapping) | synthetic, modelled on [HC-MET] https://help.healthyapps.dev/en/health-auto-export/export-format/health-metrics; Namen aus [SRV] https://github.com/HealthyApps/health-auto-export-server/blob/main/server/src/models/MetricName.ts. Einheiten `ms`/`count/min` für HRV/Ruhepuls und `min` für `time_in_daylight` sind **unverifiziert**. |
| `workouts_v2.json` | 2 Workouts: `Running` (outdoor, Distanz km, `heartRate`-Summary, `heartRateData`, `heartRateRecovery`, `stepCount`, `source`-Objekt) und `Traditional Strength Training` (indoor, nur Energie + HF-Summary, ohne `source`) | synthetic, modelled on [HC-WO] https://help.healthyapps.dev/en/health-auto-export/export-format/workouts |
| `combined_example.json` | Metrics + Workouts in einer Payload, übrige Top-Level-Arrays leer | synthetic, modelled on the top-level structure in [HC-FMT] https://help.healthyapps.dev/en/health-auto-export/export-format. Hinweis: REST-Automationen senden typischerweise nur einen Datentyp; kombiniert ist v.a. Manual Export. Ingest muss beides können. |
| `sleep_unaggregated.json` | `sleep_analysis` mit Summarize Data aus: Nacht aus Core/Deep/REM/Awake/Core-Segmenten (lückenlos) + Nickerchen 14:00–14:40 (Lücke > 60 min → zweite Session) | synthetic, modelled on [HC-MET] https://help.healthyapps.dev/en/health-auto-export/export-format/health-metrics (Felder `startDate`/`endDate`/`qty`/`value`/`source`) |
| `workouts_v1.json` | 1 Workout Export Version 1 (kein `id`, kein `duration`, `activeEnergy` statt `activeEnergyBurned`, `heartRateData` mit `qty`) | synthetic, modelled on [HC-WO] https://help.healthyapps.dev/en/health-auto-export/export-format/workouts (Abschnitt Version 1) und [WIKI-JSON] |
| `active_energy_kj.json` | `active_energy` in `kJ` (418.4 kJ = 100 kcal) und ein v2-Workout mit `activeEnergyBurned` in `kJ` (836.8 kJ = 200 kcal) | synthetic; Einheit `kJ` wie in der [AHI]-Testpayload https://github.com/irvinlim/apple-health-ingester/blob/main/pkg/healthautoexport/marshal_test.go |
| `bad_unit.json` | `resting_heart_rate` mit unerwarteter Einheit `mmHg` (→ verwerfen) neben gültigem `step_count` | synthetic, Struktur nach [HC-MET]; Einheit absichtlich falsch |

## Offene / unverifizierte Punkte (Zusammenfassung)

1. Einheiten von `heart_rate_variability`, `resting_heart_rate`, `vo2max`, `respiratory_rate`,
   `mindful_minutes` – nicht offiziell dokumentiert.
2. VO2max-Name: `vo2max` ([SRV]) vs. `vo2_max` ([MCP], [FR]) – beide akzeptieren.
3. Ob Workout-`id` = HealthKit-UUID und stabil über Exporte.
4. Feldnamen der HRV-Beat-to-Beat-Werte (Summarize Data aus).
5. Batch-Split-Kriterium, `session-id`-Verhalten über Batches, erwartete Statuscodes, Retry-Verhalten.
6. Konkrete Wertformate der Header `automation-aggregation` / `automation-period`.
7. Vollständige aktuelle Liste der Time-Grouping-Optionen.
8. Stabilität des `source`-Strings unter Summarize Data bzw. bei wechselnden Geräte-Sets: Der
   Dedupe-Key enthält `source`, ein geänderter String erzeugt Dubletten. Mit einer echten Payload
   prüfen (C8).
9. `asleep_min` ohne `totalSleep` ist eine Ableitung (core+deep+rem+asleep), nicht verifiziert.

Empfehlung: Sobald Max HAE eingerichtet hat, eine echte Payload (lokal, **nicht committen**) gegen
diese Doku prüfen und die Punkte 1–2 abhaken.
