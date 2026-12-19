# ADR 0008 – Ruhiges, flaches Design der PWA

Status: angenommen (M9, 2026-12-19)

## Kontext
Das Liquid-Glass-Design aus dem Prototyp (Glas, farbige Orbs, schwebende Tab-Leiste) war Max „zu verspielt und nicht gut geordnet“. Die schwebende Tab-Leiste lag außerdem über Inhalten, und einzelne Screens zeigten interne Bezeichner (z. B. `breathing_1min`). Als Vorbild für Ordnung und Ruhe diente die App OpenStrap/edge (AGPL-3.0). Von dort ist **kein Code** übernommen, nur die gestalterische Richtung (flache dunkle Karten, Abschnittsüberschriften, Listen).

## Entscheidung
- Neue Referenz für das Aussehen: `docs/design/2026-12-redesign/` (HTML + PNG je Screen und für die Widgets). Für Verhalten und Flows bleibt `docs/prototype/index.html` gültig.
- Tokens zentral in `web/src/styles.css` (`:root`), Werte und Regeln in `docs/loop/m9-plan.md`. Keine Orbs, kein `backdrop-filter`, keine Verläufe; das prüft `web/src/theme.test.ts` mitsamt WCAG-Kontrast ≥ 4,5:1 für alle Text-Tokens.
- Tab-Leiste unten angedockt; die E2E-Prüfung stellt sicher, dass kein Inhalt darunter liegt.
- Alle Anzeigenamen für interne Werte (Health-Check-Arten, Insights, Tools, Agent-Jobs/-Aktionen) laufen über `web/src/labels.ts`; die E2E-Prüfung schlägt an, wenn ein Bezeichner mit Unterstrich sichtbar wird.
- Keine Backend- oder API-Änderung.

## Folgen
- Neue Screens oder Komponenten nutzen die Bausteine in `web/src/components/Common.tsx` und die Tokens, keine Inline-Farben außerhalb der Token-Palette.
- Ein neuer interner Wert im Server (z. B. eine neue Regel oder ein neues Tool) braucht einen Eintrag in `labels.ts`, sonst greift der neutrale Fallback.
