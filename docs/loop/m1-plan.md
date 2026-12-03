# M1 – Plan

Brief §15: *Analytik + Regeln + `daily_summary`*. Fertig, wenn Unit-Tests alle Formeln aus §8 inkl. Randfälle (fehlende Tage, < 10 Datentage) abdecken.

## Abnahmekriterien → Beleg

| # | Kriterium | Beleg |
|---|---|---|
| B1 | Baseline (30 Tage ohne heute, ≥ 10 Datentage, sonst None) | `tests/analytics/test_baselines.py` |
| B2 | Readiness-Formel als Konstante, Clamp 5–99 | `tests/analytics/test_readiness.py` |
| B3 | HRV-Streak, Schlafdefizit, Termin-Effekt (≥ 8 je Gruppe), Vorschau-Last | `tests/analytics/test_patterns.py` |
| B4 | Regeln erzeugen `insights` mit `dedupe_key`, max. 1 je Regel und Tag | `tests/analytics/test_rules.py` |
| B5 | `daily_summary` wird für betroffene Tage neu berechnet | `tests/analytics/test_summary.py` (inkl. Seed-Daten, Sommerzeit, Idempotenz) |
| B6 | Randfälle: fehlende Tage, < 10 Datentage, leere DB | in allen obigen Tests |

## Definitionen (präzisiert, Quelle: Brief §6/§8 + `stats()`/`alerts()` im Prototyp)

Alle Tagesgrenzen in `settings.timezone` (Europe/Berlin). Pure Funktionen arbeiten auf einfachen Datenstrukturen (`DayValues`-Dataclass bzw. `dict[date, float | None]`), die DB-Schicht liegt getrennt in `analytics/summary.py`.

**Tageswerte (`daily_summary`, Tag D):**
- `sleep_h`: Σ `asleep_min` der Schlafsessions, deren `end` lokal auf D fällt, / 60; keine → None.
- `hrv_ms`: Median der `hrv`-Samples mit lokalem `start` in [D 00:00, D 10:00); keine → erster `hrv`-Wert nach dem Ende der Hauptschlafsession (längste `asleep_min`), die auf D endet (am selben Tag); sonst None.
- `rhr`: Mittelwert der `resting_hr`-Samples mit lokalem `start` an D; keine → None.
- `steps`: Σ `steps`-Samples an D (int); keine → None.
- `cal_h`: Dauer der Vereinigung aller nicht-ganztägigen Events, auf D zugeschnitten (überlappende zusammengeführt); keine Events → 0.0.
- `meetings`: Anzahl nicht-ganztägiger Events, die D überlappen.
- `work_h`: wie `cal_h`, nur Events aus `WORK_CALENDARS`; leer → 0.0 (Brief §18).
- `workout_min`: Σ `duration_min` der Workouts mit lokalem `start` an D; keine → 0.0.
- `stress`, `energy`: Mittelwert der Check-ins an D (1 Nachkommastelle); keine → None.
- `readiness`: Formel unten; fehlt hrv, sleep_h, rhr oder eine der Baselines → None.
- Rundung: Stunden auf 2 Nachkommastellen, ms/bpm auf 1.

**Baseline(metric, D):** Mittelwert der nicht-leeren Tageswerte im Fenster [D−30, D−1]; < 10 Werte → None.

**Readiness:** `round(clamp(62 + (hrv−baseHRV)·1.6 + (sleep_h−7.4)·9 − (rhr−baseRHR)·2 − max(0, cal_h−4)·2.5, 5, 99))`. Koeffizienten in `READINESS = ReadinessParams(...)` (frozen dataclass) in `analytics/readiness.py`.

**HRV-Streak (heute T):** Anzahl aufeinanderfolgender Tage rückwärts ab T mit `hrv < baseHRV(T) − 3` (Baseline von heute, wie Prototyp). Hat T noch keinen HRV-Wert, beginnt die Zählung bei T−1. Fehlender Wert unterbricht. Keine Baseline → 0.

**Schlafdefizit:** Σ max(0, 7.5 − sleep_h) über [T−6, T]; fehlende Tage zählen 0. Rundung 1 Nachkommastelle.

**Termin-Effekt:** Paare (D, D+1) der letzten 90 Tage bis T mit `cal_h(D)` und `hrv(D+1)` vorhanden. Gruppe „hoch“ cal_h > 5, „normal“ ≤ 5. Beide ≥ 8 → `{mean_hrv_high, mean_hrv_normal, diff = normal − high, n_high, n_normal}`, sonst None.

**Vorschau-Last:** Tage T+1 … T+5; Σ `cal_h` (gleiche Vereinigungslogik) und Anzahl nicht-ganztägiger Events.

**Regeln (`analytics/rules.py`, `evaluate_rules(session, now) -> list[Insight]`):** `dedupe_key = f"{rule}:{T.isoformat()}"`, vorhandener Key → kein neues Insight.

| Regel | Bedingung | Severity |
|---|---|---|
| `hrv_streak` | Streak ≥ 3 | medium (≥ 5: high) |
| `sleep_debt` | Defizit ≥ 3 h | medium |
| `heavy_week` | Vorschau-Last ≥ 24 h | medium |
| `missing_checkin` | lokale Zeit ≥ 19:00 und kein Check-in an T | low |
| `missing_measurement` | offener Health-Check mit `due_at` < now | low |

Titel/Texte deutsch, deterministisch, nach `alerts()` im Prototyp. Keine Logs mit Werten.

**Recompute (`analytics/summary.py`):** `recompute_days(session, dates, now)` berechnet die genannten Tage und alle Folgetage bis T neu (Baselines/Readiness hängen von Vortagen ab), aufsteigend, Upsert auf `date`; `recompute_all(session, now)` für den gesamten Datenbereich. Idempotent. `computed_at = now`.
Seed-Skript ruft am Ende `recompute_all` auf (Seed-Tests erwarten dann `daily_summary` gefüllt – Test `test_daily_summary_not_written_in_m0` wird angepasst).

## Arbeitspakete

| P | Inhalt | Rolle |
|---|---|---|
| P1 | `analytics/{__init__,timeutil,baselines,readiness,patterns}.py` (pure) | implementer |
| P2 | `analytics/summary.py` (DB → Tageswerte → Upsert), `analytics/rules.py`, Seed-Anbindung | implementer (nach P1) |
| T | Tests aus dieser Spezifikation, Erwartungswerte von Hand | test-writer (parallel zu P1) |

## Festgelegte Schnittstellen (implementer und test-writer)

```python
# app/analytics/timeutil.py
def local_day(ts: datetime, tz: ZoneInfo) -> date
def day_bounds(d: date, tz: ZoneInfo) -> tuple[datetime, datetime]   # UTC [start, end), DST-korrekt
def merged_hours(intervals: Iterable[tuple[datetime, datetime]], start: datetime, end: datetime) -> float

# app/analytics/baselines.py
BASELINE_WINDOW_DAYS = 30; BASELINE_MIN_DAYS = 10
def baseline(values: Mapping[date, float | None], day: date) -> float | None

# app/analytics/readiness.py
@dataclass(frozen=True) class ReadinessParams: base=62.0, hrv=1.6, sleep_ref=7.4, sleep=9.0, rhr=2.0, cal_free=4.0, cal=2.5, lo=5, hi=99
READINESS = ReadinessParams()
def readiness(hrv: float | None, base_hrv: float | None, sleep_h: float | None, rhr: float | None,
              base_rhr: float | None, cal_h: float | None, params: ReadinessParams = READINESS) -> int | None
              # cal_h None -> 0

# app/analytics/patterns.py
def hrv_streak(hrv: Mapping[date, float | None], today: date) -> int          # Baseline intern via baseline(hrv, today)
def sleep_debt(sleep_h: Mapping[date, float | None], today: date) -> float
@dataclass(frozen=True) class LoadEffect: mean_hrv_high: float; mean_hrv_normal: float; diff: float; n_high: int; n_normal: int
def load_effect(cal_h: Mapping[date, float | None], hrv: Mapping[date, float | None], today: date) -> LoadEffect | None
@dataclass(frozen=True) class Preview: hours: float; events: int
def preview_load(events: Iterable[tuple[datetime, datetime, bool]], today: date, tz: ZoneInfo, days: int = 5) -> Preview
                 # (start, end, all_day)

# app/analytics/summary.py
def compute_day(session: Session, day: date, tz: ZoneInfo, work_calendars: Sequence[str]) -> dict[str, Any]  # Rohwerte ohne readiness
def recompute_days(session: Session, days: Iterable[date], now: datetime) -> int   # Anzahl geschriebener Tage
def recompute_all(session: Session, now: datetime) -> int

# app/analytics/rules.py
def evaluate_rules(session: Session, now: datetime) -> list[Insight]   # nur neu angelegte; liest daily_summary + events + checkins + health_checks
```
Settings-Erweiterung: keine neue (nutzt `timezone`, `work_calendars` (kommagetrennter String → Liste per Helper `parse_csv`)).

## Präzisierungen während der Umsetzung
- Rundung von `readiness`: half-up wie `Math.round` im Prototyp (nicht Banker's Rounding).
- Termin-Effekt-Fenster: Folgetag D+1 in [T−89, T].
- Vorschau-Last: Kalendertage T+1…T+5 (Wortlaut Brief §8), nicht „nächste 5 Tage mit Terminen“ wie im Prototyp. Ein Event über Mitternacht zählt einmal.
- `recompute_all` schreibt jeden Tag vom frühesten Datenpunkt bis T, auch Tage ohne Daten (Werte None, `cal_h` 0). Keine Zeilen für zukünftige Tage.
- HRV-Fallback: erster Wert mit `start ≥ Ende` der Hauptschlafsession des Tages = längste Session (`asleep_min`, bei Gleichstand die spätere), die auf D endet. Ein Nachmittagsschlaf verschiebt den Wert nicht (Review M1).
- Recompute-Bereich hart begrenzt: erster Tag ≥ T − `MAX_RECOMPUTE_DAYS` (730), auch bei uralten Datenpunkten (Review M1).
- `sleep_debt` rundet half-up auf 1 Nachkommastelle (0.25 → 0.3), gemeinsamer Helper `analytics/rounding.py` mit `readiness` (Review M1).
- Regeln laden `daily_summary` nur für [T − 61, T] (`BASELINE_WINDOW_DAYS + 31`); der HRV-Streak ist entsprechend gedeckelt (Review M1).
