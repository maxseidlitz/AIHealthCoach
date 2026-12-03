# ADR 0002 – Zeit- und Identitätsmodell

Status: angenommen (M0, 2026-12-03)

## Kontext
Brief §6: alle Zeiten UTC, Anzeige Europe/Berlin; jede importierte Zeile hat `source` + eindeutige `source_id` für idempotente Upserts. Zwei Quellen (HAE, iOS) liefern dieselben Messungen.

## Entscheidung
- Spalten `DateTime(timezone=True)`; die Anwendung schreibt und liest nur tz-aware UTC-Werte. Umrechnung nach `Europe/Berlin` ausschließlich an der Darstellungs-/Tagesgrenzen-Logik (`TIMEZONE`-Setting).
- Eindeutigkeit über **(source, source_id)** statt `source_id` allein: zwei Quellen können sich nicht gegenseitig Schlüssel blockieren; die Quellen-übergreifende Dublettenerkennung (§7.2) ist separate Logik in M2.
- `calendar_events.uid` und `insights.dedupe_key` sind eindeutig.

## Konsequenzen
Upserts nutzen `ON CONFLICT (source, source_id)`. Tagesaggregation (M1) muss Tagesgrenzen in Europe/Berlin berechnen, inklusive Sommerzeitwechsel.
