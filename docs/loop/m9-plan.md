# M9 – Plan: Ruhigeres Design der PWA

Auftrag von Max (2026-12-19): Das Liquid-Glass-Design ist ihm „zu verspielt und nicht gut geordnet“.
Neue UI-Referenz ist der Entwurf in `docs/design/2026-12-redesign/` (HTML + PNG je Screen,
Vorbild: die Struktur der App OpenStrap/edge, kein Code übernommen). Er ersetzt für das
**Aussehen** `docs/prototype/index.html`; Verhalten und Flows des Prototyps bleiben gültig.

Scope: nur `web/` (plus Doku). **Keine Backend-Änderung, keine neue API**, kein Datenmodell.
Alle Inhalte kommen aus den bestehenden Endpunkten (Vertrag in `m5-plan.md`).

## Designsprache (verbindlich)

| Token | Wert | Verwendung |
|---|---|---|
| `--bg` | `#0B1017` | Seitenhintergrund, flach (keine Orbs, keine Verläufe, kein `backdrop-filter`) |
| `--card` | `#151C26`, Rand `1px solid #1F2835`, Radius 18px | Karten |
| `--card2` | `#1D2632`, Rand `#2A3442` | Sekundär-Buttons, Eingaben, inaktive Chips |
| `--line` | `#232C39` | Trennlinien in Listen |
| `--ink` | `#E8ECF1` | Text |
| `--ink2` | `#C9D1DB` | Fließtext in Karten |
| `--mut` | `#9AA4B2` | Hilfstext, Labels |
| `--teal` | `#5EEAD4` | Aktiv, positiv, Links, Fortschritt |
| `--ind` | `#A5B4FC` | Coach/KI, Schlaf, Wellness-Tag |
| `--amber` | `#FBBF24` | Abweichung zur Baseline (schlechter), Readiness niedrig |
| `--rose` | `#FB7185` | Herz-Icon |
| `--sky` | `#7DD3FC` | Kalender-Icon |
| `--danger` | `#FCA5A5` auf Rand `#5A2A2A` | Destruktive Aktionen |

- Schrift Inter (nur wenn installiert, keine externen Font-Requests wegen CSP), sonst System-Font. `font-variant-numeric: tabular-nums` für Zahlen.
- Überschriften: Screen-Titel 28px/700; Abschnitt 17px/600 **außerhalb** der Karte; Mini-Label 11px/600, Großbuchstaben, Sperrung .08em, `--mut`.
- Farbe nur mit Bedeutung: Abweichungen in `--amber` mit Pfeil (↓/↑), sonst `--mut`. Typ-Tags: Training = `#13302C`/`--teal`, Wellness = `#23254A`/`--ind`.
- Listen statt Kachelstapel: Zeilen mit Uhrzeit-Spalte (52px, `--mut`) und Trennlinie `--line`.
- Tab-Leiste **unten angedockt** (volle Breite, Hintergrund `#0F151E`, Rand oben `#1F2835`, Safe-Area unten), aktiv `--teal`, inaktiv `#8B95A3`. Inhalt bekommt genug Abstand unten, dass nichts unter der Leiste liegt.
- Touch-Ziele ≥ 44px, Kontrast Text ≥ 4,5:1, `prefers-reduced-motion` weiter respektieren.
- Nutzer sieht nie interne Bezeichner (`breathing_1min`, `heavy_week`, Tool-Namen roh, Job-Namen roh): immer deutsche Anzeigenamen.

## Screens (siehe PNG/HTML im Designordner)

- **Heute:** Kopf (Datum, „Guten Morgen/Tag/Abend“, runder Coach-Button → Coach). Hero-Karte: Readiness-Ring (Farbe nach Label: good `--teal`, limited `--amber`, low `--amber`), Label, ein Satz Lage aus den Werten; darunter, falls vorhanden, erste Zeile des heutigen Briefings mit Funkel-Icon. „Auf einen Blick“: 2×2 HRV, Ruhepuls, Schlaf, Termine mit Icon, Wert, Delta. „Heute dran“: heutige Pläne + offene Health-Checks als Liste (Health-Check-Zeile mit Button „Starten“ → bestehendes Overlay), Link „Alle Pläne“. Check-in (bestehend) als eigene Karte im neuen Stil. Insights als Liste. „Coach-Briefing“: Text oder Button „Briefing erstellen“. Fußzeile: Sync-Status „Apple Health synchronisiert · vor X Min“ aus `/api/status` (Quelle `hae`, sonst neueste Quelle). Leerer Zustand sauber.
- **Trends:** Messwert-Chips einzeilig horizontal scrollbar; Karte mit Segment-Control 14/30/60/90 T, Statistik-Zeile (Schnitt/Min/Max als Mini-Labels), Linienchart (bestehende Skalierungsfunktion, Linie `--teal`, Baseline gestrichelt `#3A4556`, letzter Punkt markiert), Achsenbeschriftung. „Muster erkannt“, „Workouts“ (Liste), Kalender wie bisher im neuen Stil.
- **Coach:** Kopf mit „Läuft auf …“ entfällt, stattdessen Untertitel „X von Y Anfragen heute“ aus `/api/settings`. Vorschlags-Chips einzeilig scrollbar. Nachrichten: eigene hell rechts, Coach als Karte links. Tool-Status als graue Zeile mit Uhr-Icon und deutschem Namen. Eingabezeile über der Tab-Leiste angedockt. Leerer/503-Zustand im neuen Stil.
- **Pläne:** Fortschrittskarte (Erledigt X von Y, Balken `--teal`, Link „Vom Coach anpassen lassen →“). Je Tag ein Mini-Label („Heute · Fr 4.12.“, „Sonntag 6.12.“) und eine Listenkarte: Abhak-Kreis, Uhrzeit, Titel + Unterzeile, Typ-Tag; Löschen bleibt erreichbar (z. B. Icon-Button mit `aria-label`), Bestätigung wie bisher.
- **Daten:** „Quellen“ (Liste mit Status-Punkt), „Benachrichtigungen“ (Push als Switch mit `role="switch"`, iOS-Hinweis), „Coach“ (Freigabe, Ziel, Memory, Tageslimit), „Was der Coach getan hat“ (Agent-Log mit deutschen Job-/Aktionsnamen), Export, Abmelden, „Daten löschen …“ als Danger-Button. Alle bestehenden Funktionen bleiben.
- **Login, Health-Check-Overlay, Fehler-/Ladezustände:** gleiche Tokens, flach.

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| R1 | Tokens wie oben in `styles.css`; keine Orbs, kein `backdrop-filter`, keine Verläufe mehr | `web/src/theme.test.ts` (liest `styles.css`: Pflicht-Tokens vorhanden, `backdrop-filter`/`gradient`/`.orb` fehlen) |
| R2 | Text-Token-Paare erfüllen 4,5:1 (`--ink`, `--ink2`, `--mut`, `--teal`, `--ind`, `--amber` jeweils auf `--bg`, `--card`, `--card2`; Tab inaktiv auf Tab-Hintergrund) | `theme.test.ts` (WCAG-Formel) |
| R3 | Anzeigenamen für Health-Check-Arten, Insight-Arten, Tools und Agent-Jobs/-Aktionen; unbekannte Werte → neutraler Fallback ohne Unterstrich | `web/src/labels.test.ts` |
| R4 | Begrüßung nach Tageszeit, relative Zeit („vor 12 Min“, „vor 3 h“, „gestern“), Datumslabels der Plan-Gruppen | `labels.test.ts` / `format.test.ts` |
| R5 | Tab-Leiste angedockt; am Seitenende überlappt kein Inhalt die Leiste (alle 5 Screens, iPhone-Viewport) | `web/e2e/run.mjs` (neue Prüfung über `getBoundingClientRect`) |
| R6 | Kein sichtbarer Text mit internen Bezeichnern (`/\b[a-z]+_[a-z0-9_]+\b/` im `innerText` aller Screens) | `web/e2e/run.mjs` |
| R7 | Alle bestehenden Flows grün (Login, Check-in, Health-Check, Trends-Wechsel, Chat, Pläne, Daten, Logout) | `web/e2e/run.mjs` komplett grün, Screenshots iPhone + Desktop nach `$TMPDIR` |
| R8 | Screens entsprechen dem Entwurf (Abschnitte, Reihenfolge, Stil) | Orchestrator vergleicht E2E-Screenshots mit `docs/design/2026-12-redesign/*.png`, Befund im PR |
| R9 | Gate grün (`tsc`, `vitest`, `vite build`, Rest unverändert) | `scripts/gate.sh` |
| R10 | Doku: Brief §12.1 + CLAUDE.md verweisen auf neue UI-Referenz; ADR 0008 (Designwechsel) | Dateien |

## Arbeitspakete

| P | Inhalt | Dateien | Abhängig |
|---|---|---|---|
| P1 | Tokens + Shell: `styles.css` neu, Orbs raus, Tab-Leiste angedockt, `Common.tsx` (Section-Komponente mit Überschrift, Listenzeile, Tag, Icon-Set), Login, Overlay, `labels.ts` (Anzeigenamen, Begrüßung, relative Zeit) | `web/src/styles.css`, `App.tsx`, `components/*`, `screens/Login.tsx`, `src/labels.ts` | – |
| P2 | Heute + Trends nach Entwurf | `screens/Heute.tsx`, `screens/Trends.tsx`, ggf. `components/Chart.tsx` | P1 |
| P3 | Coach + Pläne + Daten nach Entwurf | `screens/Coach.tsx`, `screens/Plaene.tsx`, `screens/Daten.tsx` | P1 |
| P4 | E2E-Erweiterung (R5, R6) + Doku (R10) | `web/e2e/run.mjs`, `docs/AGENT_BRIEF.md`, `CLAUDE.md`, `docs/adr/0008-*.md` | P2, P3 |
| T | Tests aus der Spezifikation: `theme.test.ts`, `labels.test.ts` | `web/src/*.test.ts` | parallel zu P1 |

P2 ‖ P3 laufen parallel (keine gemeinsamen Dateien). Neue gemeinsame Hilfen nur in P1.
