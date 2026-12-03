# ADR 0002 – Zeit- und Identitätsmodell

Status: angenommen (M0, 2026-12-03)

## Kontext
Brief §6: alle Zeiten UTC, Anzeige Europe/Berlin; jede importierte Zeile hat `source` + eindeutige `source_id` für idempotente Upserts. Zwei Quellen (HAE, iOS) liefern dieselben Messungen.

## Entscheidung
- Spalten `DateTime(timezone=True)`; die Anwendung schreibt und liest nur tz-aware UTC-Werte. Umrechnung nach `Europe/Berlin` ausschließlich an der Darstellungs-/Tagesgrenzen-Logik (`TIMEZONE`-Setting).
- Eindeutigkeit über **(source, source_id)** statt `source_id` allein: zwei Quellen können sich nicht gegenseitig Schlüssel blockieren; die Quellen-übergreifende Dublettenerkennung (§7.2) ist separate Logik in M2.
- `insights.dedupe_key` ist eindeutig.
- Kalender-Identität: siehe unten, eindeutig ist **(uid, recurrence_id)**.

## Kalender-Identität (CalDAV / iCalendar)
Nach [RFC 5545 §3.8.4.7](https://www.rfc-editor.org/rfc/rfc5545#section-3.8.4.7) teilen sich alle
Instanzen einer Serie dieselbe `UID`; eine einzelne Instanz (auch eine geänderte Ausnahme) wird
erst zusammen mit `RECURRENCE-ID` ([§3.8.4.4](https://www.rfc-editor.org/rfc/rfc5545#section-3.8.4.4))
eindeutig. `uid` allein als Unique-Key würde jede Serie auf eine Zeile kollabieren lassen.

- `calendar_events.recurrence_id` ist `NOT NULL`: `''` für Einzeltermine (und den Serien-Master),
  sonst die `RECURRENCE-ID` der Instanz als UTC-ISO-8601-String (z. B. `2026-12-07T09:00:00+00:00`).
  Leerstring statt `NULL`, weil SQL `NULL`s in Unique-Constraints als verschieden gelten und
  Doppel-Einträge sonst nicht verhindert würden.
- Unique-Constraint `(uid, recurrence_id)`; Upserts in M3 nutzen `ON CONFLICT (uid, recurrence_id)`.
- Vorläufig: Max bestätigt die Variante noch (Stoppregel S2, Datenmodell).

## Konsequenzen
Upserts nutzen `ON CONFLICT (source, source_id)`. Tagesaggregation (M1) muss Tagesgrenzen in Europe/Berlin berechnen, inklusive Sommerzeitwechsel.
