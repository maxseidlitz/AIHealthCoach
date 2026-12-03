# Baseline – persönlicher Health-Coach mit lokalem Daten-Agent

> Arbeitsname. Stand: Konzept / Planungsdokument, Dezember 2026.

---

## 1. Planung im Überblick

### Ziel

Eine App, die Gesundheitsdaten (Apple Health / Apple Watch) **im Kontext des echten Lebens** auswertet – Termine, Arbeitszeit, Stressgefühl, Schlaf, Training – und daraus **proaktiv** Hinweise, Auswertungen und Pläne ableitet. Kein weiteres Dashboard, das man selbst interpretieren muss, sondern ein Coach, der sich die Daten selbst holt, Muster erkennt und sagt, was als Nächstes sinnvoll ist.

Leitprinzipien:

- **Local first:** Rohdaten bleiben auf eigenen Geräten (iPhone → eigener Server/Mac). An die KI gehen nur die Ausschnitte, die für eine Frage nötig sind.
- **Agent-ready:** Ein lokaler MCP-Server macht die Daten für Claude (Desktop, Code, API) und andere Agenten abfragbar.
- **Proaktiv statt reaktiv:** Ein Agent schaut regelmäßig selbst auf neue Daten und meldet sich, wenn etwas relevant ist.
- **Erst Apple-Nutzer**, Architektur aber so, dass später andere Quellen (Garmin, WHOOP, Oura) andocken können.

### Kern-Features (aus der Idee)

| Feature | Kurzbeschreibung |
|---|---|
| Daten-Sync | Zieht automatisch neue Health-Daten (Schlaf, HRV, Ruhepuls, Schritte, Workouts, VO2max …). |
| Kontext-Daten | Bezieht Termine, Arbeitszeit, subjektiven Stress und Energie mit ein. |
| Health-Checks | Fordert gezielt neue Messungen an („Mach heute Abend eine 1-Min-Atmung mit der Watch, damit ich eine frische HRV habe“). |
| KI-Auswertungen | Erkennt Zusammenhänge (z. B. „Nach Tagen mit > 6 h Terminen sinkt deine HRV am Folgetag im Schnitt um X“). |
| Proaktive Insights | Meldet sich selbst – Morgen-Briefing, Warnungen, Wochenrückblick. |
| Coach-Chat | Chat mit einem Coach, der alle Daten kennt und Trainings-, Wellness- und Erholungspläne erstellt und anpasst. |

### Zusätzliche Convenience-Features

- **Readiness-Score am Morgen** mit einem Satz Begründung statt nur einer Zahl.
- **Kalender-Awareness:** Erkennt stressige Wochen im Voraus und plant Training/Erholung drumherum.
- **Quick-Check-in** per Widget, Watch-Komplikation oder Lock-Screen (Stress/Energie/Stimmung in 2 Taps).
- **Experimente:** „Teste 2 Wochen lang kein Koffein nach 14 Uhr“ – App misst Effekt vorher/nachher.
- **Plan → Kalender:** Trainingseinheiten landen direkt als Termine im Kalender.
- **Arzt-/Export-Report:** PDF-Zusammenfassung für Arzttermin oder Trainer.
- **Ziele & Streaks** mit realistischen, datenbasierten Zielwerten.
- **Gedächtnis des Coaches:** Merkt sich Verletzungen, Vorlieben, Ziele und frühere Pläne.

### User Stories

**Daten & Überblick**
- Als Nutzer will ich, dass meine Health-Daten ohne mein Zutun im System landen, damit ich nie manuell exportieren muss.
- Als Nutzer will ich morgens auf einen Blick sehen, wie erholt ich bin und warum, damit ich meinen Tag entsprechend plane.
- Als Nutzer will ich meinen Stress in Sekunden eintragen können, damit subjektive Daten nicht fehlen.

**Proaktivität**
- Als Nutzer will ich eine Nachricht bekommen, wenn sich ein Trend verschlechtert (z. B. 5 Tage sinkende HRV), damit ich gegensteuern kann, bevor ich krank werde.
- Als Nutzer will ich, dass die App mir sagt, welche Messung gerade fehlt, damit die Auswertungen auf aktuellen Daten beruhen.
- Als Nutzer will ich vor einer vollen Kalenderwoche einen angepassten Plan vorgeschlagen bekommen.

**Coach**
- Als Nutzer will ich dem Coach schreiben „Ich habe 3x 45 Min pro Woche, Ziel Halbmarathon im April“, und einen Plan bekommen, der meine Termine berücksichtigt.
- Als Nutzer will ich fragen „Warum schlafe ich seit zwei Wochen schlechter?“ und eine Antwort mit echten Zahlen bekommen.
- Als Nutzer will ich, dass der Coach Pläne automatisch anpasst, wenn ich krank war oder eine Einheit ausgefallen ist.

**Agent / Integration**
- Als Nutzer will ich in Claude Desktop oder Claude Code fragen können „Wie war meine Erholung diese Woche?“, ohne die App zu öffnen.
- Als Nutzer will ich, dass ein Agent jeden Morgen selbstständig ein Briefing erzeugt und mir schickt.

**Datenschutz**
- Als Nutzer will ich sehen und steuern, welche Daten an ein Cloud-Modell gehen, damit sensible Daten lokal bleiben.

---

## 2. Tech-Stack

### Architektur

```
┌──────────────┐   HealthKit / EventKit   ┌────────────────────────┐
│ iPhone/Watch │ ───── Sync (Tailscale) ─▶│  Lokaler Server        │
│ SwiftUI-App  │◀──── Push / Insights ────│  (Mac oder ZimaBoard)  │
└──────────────┘                          │                        │
                                          │  Ingest-API (FastAPI)  │
                                          │  DB (SQLite/DuckDB)    │
                                          │  Analytics-Jobs        │
                                          │  Agent-Scheduler       │
                                          │  MCP-Server  ◀─────────┼── Claude Desktop / Code
                                          └───────────┬────────────┘
                                                      │ nur nötige Ausschnitte
                                                      ▼
                                          Claude API  /  lokales LLM (Ollama)
```

### Komponenten

| Schicht | Empfehlung | Warum |
|---|---|---|
| iOS-/Watch-App | SwiftUI (iOS 26, Liquid-Glass-Materialien), HealthKit, EventKit, WidgetKit | Nativ, einziger Weg an Live-HealthKit-Daten; Widgets/Watch für Quick-Check-ins |
| Netz | Tailscale | Server aus dem Heimnetz von überall erreichbar, ohne Ports zu öffnen |
| Ingest-API | Python + FastAPI | Nimmt Sync-Pakete entgegen, normalisiert Daten |
| Datenbank | SQLite (Rohdaten, Konfiguration) + DuckDB (Analysen) | Eine Datei, kein DB-Server, schnelle Zeitreihen-Abfragen. Später optional Postgres/TimescaleDB |
| Analytics | pandas/polars, einfache Statistik (Baselines, rollierende Mittel, Korrelationen) | Deterministische Zahlen; die KI interpretiert, rechnet aber nicht selbst |
| MCP-Server | Python MCP-SDK (FastMCP), stdio lokal + Streamable HTTP über Tailscale | Claude Desktop/Code greifen direkt auf die Daten zu |
| Agent / Proaktivität | Scheduler (APScheduler oder cron/launchd) + Agent-Loop mit Tool-Calls auf dieselben MCP-Tools | Morgen-Briefing, Trend-Checks, Wochenrückblick |
| LLM | Claude API für Coach und tiefe Analysen; optional lokales Modell (Ollama, z. B. Qwen3) für günstige Routine-Zusammenfassungen | Qualität dort, wo es zählt; Kosten und Datenabfluss gering halten |
| Benachrichtigungen | APNs (mit Developer-Account) oder selbst gehostetes ntfy / Telegram-Bot | ntfy/Telegram kosten nichts und funktionieren auch ohne eigene App |
| Coach-Gedächtnis | Markdown-/JSON-Profil in der DB (Ziele, Verletzungen, Vorlieben, aktive Pläne) | Transparent und editierbar |

### MCP-Tools (Beispiele)

| Tool | Zweck |
|---|---|
| `get_daily_summary(date)` | Schlaf, HRV, Ruhepuls, Aktivität, Termine, Stress eines Tages |
| `get_trend(metric, days)` | Zeitreihe + Baseline + Abweichung |
| `get_calendar_load(range)` | Anzahl/Dauer Termine, Arbeitszeit, Lücken |
| `log_checkin(stress, energy, note)` | Subjektive Daten schreiben |
| `find_correlations(metric_a, metric_b)` | Vorberechnete Zusammenhänge |
| `request_measurement(type, reason)` | Health-Check beim Nutzer anstoßen (Push) |
| `get_plan` / `update_plan` | Trainings- und Wellnesspläne lesen/anpassen |
| `create_calendar_block(...)` | Einheiten als Termin vorschlagen |

Grundregel: Tools liefern **Aggregate statt Rohdaten**. Das spart Tokens und begrenzt, was an ein Cloud-Modell geht.

### Proaktive Agent-Jobs

| Wann | Was |
|---|---|
| Morgens nach dem Aufwachen (erste Sync nach Schlafende) | Readiness + Tagesempfehlung unter Berücksichtigung der Termine |
| Stündlich (leichtgewichtig, ohne LLM) | Regelbasierte Checks: fehlende Messungen, Ausreißer |
| Bei Auffälligkeit | LLM-Analyse + Push („HRV 4 Tage unter Baseline, morgen 7 h Termine → heute Zone 2 statt Intervalle“) |
| Sonntagabend | Wochenrückblick + Vorschau auf die Kalenderwoche + Planupdate |

---

## 3. Datenzugang bei Apple

**Ausgangslage:** HealthKit-Daten liegen nur auf dem Gerät. Es gibt keine Apple-Cloud-API dafür. Irgendeine App auf dem iPhone muss die Daten lesen und weiterschicken. Zusätzlich gilt: Ist das iPhone gesperrt, sind Health-Daten verschlüsselt und nicht lesbar; Hintergrund-Updates gibt iOS nur gedrosselt frei. „Echtzeit“ heißt realistisch: einige Male pro Stunde bis wenige Male am Tag.

### Option A – Optimal (für den Agenten)

**Eigene iOS-/watchOS-App mit HealthKit**

- Apple Developer Program: **99 €/Jahr** (nötig für stabile HealthKit-Entitlements, TestFlight, Push-Benachrichtigungen; mit kostenlosem Account laufen selbst signierte Apps nur 7 Tage und HealthKit ist dort unzuverlässig).
- `HKObserverQuery` + `enableBackgroundDelivery` → App wird bei neuen Daten im Hintergrund geweckt; `HKAnchoredObjectQuery` holt nur das Delta.
- EventKit für Kalender, eigene Check-in-UI, Widgets, Watch-Komplikation.
- Sync per HTTPS über Tailscale an den eigenen Server.
- APNs-Push für proaktive Coach-Nachrichten und Health-Check-Aufforderungen.
- Watch-App kann gezielt Messungen starten (z. B. Atem-Session für frische HRV).

| + | – |
|---|---|
| Volle Kontrolle, alle Datentypen, Delta-Sync | Höchster Entwicklungsaufwand (Swift) |
| Echte Proaktivität inkl. „mach jetzt Messung X“ | 99 €/Jahr |
| Basis für ein echtes Produkt (App Store) | Hintergrund-Timing liegt bei iOS |

**Laufende Kosten:** 99 €/Jahr + Claude-API nach Nutzung (bei Aggregaten statt Rohdaten im niedrigen Euro-Bereich pro Monat für eine Person) + Server, den du schon hast.

### Option B – Optimal & kostengünstig (schneller Start ohne eigene iOS-App)

**Health Auto Export + eigener Server**

- App „Health Auto Export“ (Premium als Abo oder Einmalkauf) exportiert automatisch 100+ Metriken und Workouts als JSON per POST an einen eigenen REST-Endpoint, also an die FastAPI über Tailscale.
- Kalender: iCloud-Kalender per CalDAV (app-spezifisches Passwort) direkt vom Server lesen. Kein iPhone nötig.
- Stress-/Energie-Check-in: Kurzbefehl (Shortcuts) mit 2 Fragen → POST an den Server; als Widget oder per Automation abends.
- Benachrichtigungen: ntfy (selbst gehostet) oder Telegram-Bot statt APNs.
- Historische Daten: einmaliger XML-Export aus der Health-App für den Backfill.
- Coach-Chat zunächst über Claude Desktop/Mobile mit dem MCP-Server oder über einen Telegram-Bot.

| + | – |
|---|---|
| Kein Developer-Account, in einem Wochenende lauffähig | Abhängigkeit von einer Drittanbieter-App |
| Backend, DB und MCP-Server sind identisch zu Option A | Sync-Intervall weniger steuerbar |
| Validiert die Idee, bevor Swift-Aufwand anfällt | Keine eigene Liquid-Glass-App, keine gezielten Watch-Messungen |

**Laufende Kosten:** Health-Auto-Export-Premium + Claude-API nach Nutzung.

### Empfehlung

**Mit Option B starten und auf Option A umsteigen.** Backend, Datenmodell, MCP-Server und Agent-Jobs sind in beiden Varianten dieselben. Nur die Datenquelle wird später von „Health Auto Export → REST“ auf „eigene App → REST“ getauscht. So lässt sich der Nutzen der proaktiven Auswertungen testen, bevor 99 € und Swift-Wochen investiert werden.

---

## 4. Roadmap (grob)

| Phase | Inhalt | Ergebnis |
|---|---|---|
| 0 – Fundament | FastAPI-Ingest, SQLite/DuckDB-Schema, XML-Backfill | Historische Daten abfragbar |
| 1 – Datenfluss (Option B) | Health Auto Export → REST, CalDAV, Shortcut-Check-in | Täglich frische Daten ohne Handarbeit |
| 2 – MCP | MCP-Server mit Kern-Tools, Anbindung an Claude Desktop/Code | „Wie war meine Woche?“ in Claude beantwortbar |
| 3 – Proaktiv | Scheduler, Morgen-Briefing, Trend-Alerts, ntfy/Telegram | Coach meldet sich selbst |
| 4 – Coach & Pläne | Coach-Prompt, Gedächtnis, Trainings-/Wellnesspläne, Kalender-Blocks | Pläne, die Termine berücksichtigen |
| 5 – Native App (Option A) | SwiftUI-App mit Liquid Glass, HealthKit-Background-Sync, Watch, APNs | Vollwertiges Produkt |

---

## 5. Risiken & offene Punkte

- **Kein Medizinprodukt:** Klare Grenze ziehen – Coaching und Muster, keine Diagnosen. Bei Warnsignalen auf Ärzt:innen verweisen.
- **Datenschutz:** Gesundheitsdaten sind besonders sensibel (DSGVO Art. 9). Für eigenen Gebrauch unkritisch; bei einem Produkt für andere braucht es Einwilligung, Auftragsverarbeitung mit dem LLM-Anbieter und Datenminimierung.
- **iOS-Hintergrundlimits:** Proaktivität hängt davon ab, wann iOS Daten freigibt. Agent muss mit Lücken umgehen.
- **Datenqualität:** Watch-HRV ist stichprobenartig; Baselines über mehrere Wochen statt Einzelwerte bewerten.
- **Kosten-Kontrolle:** LLM nur bei Auffälligkeiten und Chat, Routine-Checks regelbasiert oder lokal.
