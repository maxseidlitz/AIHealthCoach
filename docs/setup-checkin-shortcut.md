# Check-in per iOS-Kurzbefehl

Mit einem Kurzbefehl trägst du Stress, Energie und optional Stimmung und Notiz in wenigen
Sekunden ein. Der Kurzbefehl schickt die Werte per `POST /ingest/checkin` an Baseline
(Brief §7.4). Der Server ist nur im Tailnet erreichbar
([ADR 0003](adr/0003-network-exposure.md)); das iPhone muss also mit Tailscale verbunden sein.

## Voraussetzungen

- `INGEST_TOKEN` ist in `deploy/.env` gesetzt (ohne Token antwortet der Endpoint mit `503`).
  Zum Erzeugen z. B. `openssl rand -hex 32`.
- Die Tailscale-App läuft auf dem iPhone, `tailscale serve` auf dem Server
  (siehe README, Abschnitt „Zugriff über Tailscale“).

## Anfrage

```
POST https://<tailscale-host>/ingest/checkin
Authorization: Bearer <INGEST_TOKEN>
Content-Type: application/json
```

Beispiel-Body:

```json
{
  "stress": 3,
  "energy": 4,
  "mood": 4,
  "note": "Kurz spazieren gewesen"
}
```

| Feld | Pflicht | Wert |
|---|---|---|
| `stress` | ja | ganze Zahl 1–5 |
| `energy` | ja | ganze Zahl 1–5 |
| `mood` | nein | ganze Zahl 1–5 |
| `note` | nein | Text, höchstens 500 Zeichen |
| `at` | nein | Zeitpunkt mit Zeitzone, z. B. `2026-12-03T18:30:00+01:00`; fehlt er, gilt der Empfangszeitpunkt |

Andere Felder werden abgelehnt. Antworten:

- `201 {"id": 123}` – gespeichert; die Tageswerte (`daily_summary`) werden sofort neu berechnet.
- `401` – Token fehlt oder ist falsch.
- `422` – Wert außerhalb des Bereichs oder unbekanntes Feld.
- `503` – `INGEST_TOKEN` ist auf dem Server nicht gesetzt.

## Kurzbefehl anlegen

Grundlage: Apple-Anleitung zu „Inhalte von URL abrufen“
([Kurzbefehle-Benutzerhandbuch](https://support.apple.com/guide/shortcuts/request-your-first-api-apd58d46713f/ios)).

1. App **Kurzbefehle** → **+** → Name z. B. „Check-in“.
2. Aktion **Aus Menü auswählen** oder **Nach Eingabe fragen** (Typ *Zahl*) mit der Frage
   „Stress (1–5)?“. Ergebnis in eine Variable `Stress` übernehmen (**Variable konfigurieren**).
3. Dasselbe für `Energie` und optional `Stimmung` sowie **Nach Eingabe fragen** (Typ *Text*)
   für `Notiz`.
4. Aktion **Inhalte von URL abrufen**:
   - URL: `https://<tailscale-host>/ingest/checkin`
   - **Methode**: `POST`
   - **Header**: `Authorization` = `Bearer <INGEST_TOKEN>`
   - **Anfragetext**: `JSON` mit den Feldern `stress` (Zahl → Variable `Stress`),
     `energy` (Zahl → `Energie`), `mood` (Zahl → `Stimmung`), `note` (Text → `Notiz`).
     Optionale Felder, die du nicht nutzt, einfach weglassen.
5. Optional **Mitteilung anzeigen** mit dem Ergebnis von „Inhalte von URL abrufen“, um die
   Antwort zu sehen.

Tipp: Den Kurzbefehl über **Automation** (z. B. täglich 18 Uhr) als Erinnerung starten lassen
oder auf den Home-Bildschirm legen.

## Hinweise

- Das Token steht im Kurzbefehl im Klartext. Kurzbefehl deshalb nicht teilen; bei Verdacht
  `INGEST_TOKEN` neu erzeugen und in Server und Kurzbefehl ersetzen.
- Werte werden zur Fehlersuche nicht geloggt.

Test vom Rechner im Tailnet:

```bash
curl -fsS -X POST "https://<tailscale-host>/ingest/checkin" \
  -H "Authorization: Bearer $INGEST_TOKEN" \
  -H "Content-Type: application/json" \
  -d '{"stress": 3, "energy": 4}'
```
