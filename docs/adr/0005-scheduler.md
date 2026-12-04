# ADR 0005 – Scheduler für Agent-Jobs

Status: angenommen (M6, 2026-12-04)

## Kontext
Brief §4/§11 sieht APScheduler mit persistentem Job-Store vor. Baseline läuft als ein Uvicorn-Worker (ADR 0003, Chat-Lock und Login-Limit sind prozesslokal). Die Jobs sind fest und klein: Morgen-Briefing, stündliche Regeln, Wochenrückblick, Wartung.

## Entscheidung
- **APScheduler 3.11.3** (`BackgroundScheduler`, Thread-Pool mit 3 Workern, Zeitzone `TIMEZONE`, Cron-Trigger DST-korrekt). Nicht die 4.x-Alpha. Läuft im FastAPI-Lifespan (Start/Stop), abschaltbar mit `SCHEDULER_ENABLED=false` (Tests, Einmal-Skripte).
- **Kein persistenter Job-Store** (Abweichung von Brief §4): alle Jobs werden beim Start fest registriert (`replace_existing`). Zustand („Briefing heute schon erzeugt“) steht in `settings["brief"]` bzw. `agent_log`, nicht im Store. Verpasste Läufe holt der 15-Minuten-Takt des Briefings nach; `misfire_grace_time` 10 min, `coalesce=True`, `max_instances=1` je Job.
- **Jobs sind reine Funktionen** (`app/agent/jobs.py`: `job_xyz(session_factory, now, client_factory, ...)`); der Scheduler ruft sie nur dünn auf. Zeit und Anthropic-Client sind injizierbar.
- **Fehler** in einem Job werden mit Exception-Typ geloggt und als `agent_log`-Zeile `error` festgehalten; sie beenden den Scheduler nicht. `agent_log` enthält nur Metadaten (Zähler, Flags), nie Briefing-/Chat-Texte oder Werte.
- **LLM-Aufrufe** teilen sich Tageslimit (`llm_daily_limit`) und Coach-Lock mit Chat und Briefing-API (Zähler ist ein prozesslokales Read-Modify-Write). Ist der Lock belegt, überspringt der Job und loggt `skipped`.
- **Zeitplan** (lokal): Briefing 04:00–07:45 alle 15 min + 08:00 (dann auch ohne Schlafdaten); Regeln + Follow-up stündlich 07–22 Uhr (Minute 5); `expire_checks` stündlich (Minute 20); Wochenrückblick So 18:00; Backup 03:00; Roh-Payload-Bereinigung 03:30; CalDAV alle 15 min (nur bei konfiguriertem CalDAV).

## Konsequenzen
- Genau ein Worker ist Voraussetzung: bei mehreren Prozessen liefen Jobs doppelt.
- Ein Container-Neustart verliert keine Zustände; ein Lauf, der während eines Neustarts fällig war, wird nur durch den nächsten Takt (Briefing) oder gar nicht (Wochenrückblick, innerhalb der Grace-Zeit nachgeholt) ausgeführt.
- Zusätzliche Abhängigkeit `apscheduler` (pure Python, `tzlocal`).
