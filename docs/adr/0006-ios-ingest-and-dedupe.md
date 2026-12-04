# ADR 0006 – iOS-Ingest und Dedupe HAE ↔ iOS

Status: angenommen (M7, 2026-12-04)

## Kontext
Brief §7.2: Die iOS-App liefert dieselben HealthKit-Daten wie Health Auto Export (HAE); bei Dubletten hat iOS Vorrang. Der Brief formuliert die Dublettenerkennung als „Toleranz auf Wert“. Das trägt nicht: HAE liefert Schritte und Energie als Zeit-Buckets (Minute/Stunde/Tag, ein Wert je Bucket), HealthKit/iOS liefert einzelne Quantity-Samples mit eigenem Intervall. Die Werte sind dadurch nicht vergleichbar, auch HRV/Puls weichen durch Rundung und Aggregation ab.

## Entscheidung
**Überlappung statt Wert-Toleranz.** Eine HAE-Zeile gilt als ersetzt, wenn eine iOS-Zeile derselben Art existiert, die sie zeitlich überlappt:
- `samples`: gleiche Metrik, Intervalle überlappen mit ±60 s Toleranz (HAE-Punkte haben `start == end`).
- `sleep_sessions`: Überlappung > 50 % der kürzeren Session.
- `workouts`: gleicher Typ (case-insensitiv) und Start innerhalb von 5 min.

Ersetzte HAE-Zeilen werden **gelöscht**, nicht markiert (Aggregationen und Tools müssen keinen Filter kennen). Das passiert in beiden Richtungen:
- iOS-Import: überlappende vorhandene HAE-Zeilen werden gelöscht, deren lokale Tage neu berechnet.
- HAE-Import: HAE-Zeilen, die eine vorhandene iOS-Zeile überlappen, werden nicht geschrieben.

Die Regeln liegen in `app/ingest/dedupe.py` und werden von `hae.py` und `ios.py` genutzt.

**iOS-Schema v1** (`POST /ingest/ios`, `app/ingest/ios.py`): `source="ios"`, `source_id` = HealthKit-UUID (Eindeutigkeit über `(source, source_id)`, ADR 0002), Upsert mit Wertaktualisierung. HealthKit-Löschungen (`deleted`, aus `HKAnchoredObjectQuery`) löschen iOS-Zeilen mit dieser UUID in `samples`, `sleep_sessions` und `workouts`. Einheiten-, Zeitfenster- und kJ→kcal-Logik ist die von `hae.py`. Schlafsegmente aggregiert die App zu Sessions (UUID = UUID des ersten Segments). Unbekannter `type`, fehlende/falsch typisierte Felder, zu lange Strings/Listen, unparsbare Zeit oder falsche `schema_version` → 422 für den ganzen Request. Eine falsche Einheit, `end < start` oder eine Zeit außerhalb von [2000-01-01, jetzt + 2 Tage] verwirft nur die einzelne Zeile (gezählt, wie bei HAE); der Request bleibt 202. Begründung: Ein 422 ist für die Swift-App ein permanenter Fehler und würde einen ganzen Batch dauerhaft blockieren, nur weil ein einzelnes HealthKit-Sample ungewöhnlich ist.

## Bekannte Grenzen
- Löscht iOS später eine Zeile per `deleted`, wird die bereits gelöschte HAE-Zeile nicht zurückgeschrieben. Sendet HAE den Zeitraum erneut, entsteht die HAE-Zeile wieder (es existiert keine iOS-Zeile mehr, die sie ersetzt).
- Grobe HAE-Buckets (z. B. Tagessumme Schritte als ein Punkt) überlappen iOS-Samples nur im ±60-s-Fenster um ihren Zeitstempel: Liegt der Punkt zufällig außerhalb aller iOS-Intervalle, bleibt er stehen und Schritte können doppelt zählen. Empfehlung: HAE für Schritte/Energie auf feine Intervalle stellen oder nach dem iOS-Start deaktivieren.
- Ein Teilüberlapp zwischen Sleep-Sessions ≤ 50 % lässt beide Sessions bestehen.
- Löschung ist an Importzeitpunkte gebunden: iOS-Daten, die vor dem HAE-Import fehlten und später nachkommen, ersetzen HAE erst beim iOS-Import.

## Schutz vor Überlängen und Limits
- iOS-Zeilen mit unplausibler Dauer werden verworfen (gezählt): Samples und Schlaf > 24 h, Workouts > 48 h. Ein falsches Riesenintervall (z. B. 2000 … heute) könnte sonst alle HAE-Zeilen verdrängen und löschen. Nur Zeilen innerhalb der Grenzen verdrängen HAE-Zeilen.
- Listenlimits je Request: `samples`, `workouts`, `deleted` ≤ 5000, `sleep` ≤ 500 (Schlaf wird per Bisect über Startzeit vorgefiltert, die 24-h-Grenze begrenzt den Kandidatenbereich).
- Client-Strings (`unit` u. Ä.) werden nicht geloggt (Log-Injection); es gibt nur Zähler und den Typ-Literal.
