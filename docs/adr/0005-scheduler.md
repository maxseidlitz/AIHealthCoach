# ADR 0005 – Scheduler für Agent-Jobs

Status: angenommen (M6, 2026-12-04)

## Kontext
Brief §4/§11 sieht APScheduler mit persistentem Job-Store vor. Baseline läuft als ein Uvicorn-Worker (ADR 0003, Chat-Lock und Login-Limit sind prozesslokal). Die Jobs sind fest und klein: Morgen-Briefing, stündliche Regeln, Wochenrückblick, Wartung.

## Entscheidung
- **APScheduler 3.11.3** (`BackgroundScheduler`, Thread-Pool mit 3 Workern, Zeitzone `TIMEZONE`, Cron-Trigger DST-korrekt). Nicht die 4.x-Alpha. Läuft im FastAPI-Lifespan (Start/Stop), abschaltbar mit `SCHEDULER_ENABLED=false` (Tests, Einmal-Skripte).
- **Kein persistenter Job-Store** (Abweichung von Brief §4): alle Jobs werden beim Start fest registriert (`replace_existing`). Zustand („Briefing heute schon erzeugt“) steht in `settings["brief"]` bzw. `agent_log`, nicht im Store. Verpasste Läufe holt der 15-Minuten-Takt des Briefings nach (bis 12:00); `misfire_grace_time` 10 min, `coalesce=True`, `max_instances=1` je Job.
- **Jobs sind reine Funktionen** (`app/agent/jobs.py`: `job_xyz(session_factory, now, client_factory, ...)`); der Scheduler ruft sie nur dünn auf. Zeit und Anthropic-Client sind injizierbar.
- **Fehler** in einem Job werden mit Exception-Typ geloggt und als `agent_log`-Zeile `error` festgehalten; sie beenden den Scheduler nicht. `agent_log` enthält nur Metadaten (Zähler, Flags), nie Briefing-/Chat-Texte oder Werte.
- **LLM-Aufrufe** teilen sich Tageslimit (`llm_daily_limit`) und Coach-Lock mit Chat und Briefing-API (Zähler ist ein prozesslokales Read-Modify-Write). Ist der Lock belegt, überspringt der Job und loggt `skipped`.
- **Zeitplan** (lokal): Briefing alle 15 min von 04:00 bis 11:45 (Catch-up; idempotent über `already_done`; vor 08:00 nur mit Schlafdaten, ab 08:00 auch ohne; ein separater 08:00-Job entfällt); Regeln + Follow-up stündlich 07–22 Uhr (Minute 5); `expire_checks` stündlich (Minute 20); Wochenrückblick So 18:00; Backup 03:00; Roh-Payload-Bereinigung 03:30; CalDAV alle 15 min (nur bei konfiguriertem CalDAV).

## Konsequenzen
- Genau ein Worker ist Voraussetzung: bei mehreren Prozessen liefen Jobs doppelt.
- Ein Container-Neustart verliert keine Zustände; ein Lauf, der während eines Neustarts fällig war, wird nur durch den nächsten Takt (Briefing) oder gar nicht (Wochenrückblick, innerhalb der Grace-Zeit nachgeholt) ausgeführt.
- Zusätzliche Abhängigkeit `apscheduler` (pure Python, `tzlocal`).

## Ergänzungen Fix-Runde 1 (Security-/Code-Review M6)

- **Schreib-Tools autonomer Jobs**: Briefing und Wochenrückblick dürfen nur `save_plan` und `request_health_check` schreiben (`JOB_WRITE_TOOLS`), nie `remember` – Kalendertitel/Insight-Text könnten per Prompt-Injection Memory vergiften, das jeder spätere Chat liest. Das Tool-Set wird dem Modell nicht angeboten und zusätzlich beim Ausführen erzwungen. Kalendertitel werden in `get_calendar` auf 100 Zeichen gekürzt, `<`/`>` ersetzt; die Task-Prompts nennen Kalendertitel, Insight-Texte und Memory ausdrücklich Daten.
- **Kosten**: (a) höchstens 2 fehlgeschlagene LLM-Versuche (`AgentError`, aus `agent_log`) je Job und lokalem Tag (Follow-up: je Regel), danach `skipped`/`error_cooldown` bis zum nächsten Tag. (b) Chat-Reserve: Agent-Jobs laufen nicht mehr, wenn `calls_today >= llm_daily_limit - 20` (Limit ≤ 20: Reserve = Limit // 2) → `skipped`/`chat_reserve`; das Follow-up pusht dann wie ohne Key den Titel direkt. (c) Gesamt-Deadline 180 s je Task (geprüft zwischen den Runden; ein einzelner Aufruf wird vom SDK-Timeout begrenzt).
- **Worst-Case-Dauer des Coach-Locks**: Der Lock wird je Job-Lauf gehalten. Ein Task hat höchstens `max_rounds + 1` Aufrufe (Briefing 5, Wochenrückblick 7, Follow-up 3) und bricht nach 180 s zwischen den Runden ab; zuzüglich eines laufenden Aufrufs also grob 180 s plus SDK-Timeout. Ein Chat-Request in dieser Zeit erhält 409 („busy“), das ist bewusst akzeptiert.
- **Shutdown**: `stop_scheduler` ruft `shutdown(wait=True)` in einem Hilfsthread und wartet höchstens 30 s. Läuft ein Job länger, wird er aufgegeben (Warnung im Log); der Lauf kann dann gegen eine schließende DB laufen, sein Fehler landet höchstens als `error` im Log. Kein Datenverlust, da Jobs je Schritt committen.
- **Worker**: Beim Start warnt `main.py`, wenn `WEB_CONCURRENCY` > 1 (Scheduler, Lock und Limit-Zähler setzen genau einen Worker voraus).
- **Abhängigkeiten**: `pywebpush` zieht `aiohttp` samt `aiohappyeyeballs`, `aiosignal`, `frozenlist`, `multidict`, `propcache`, `yarl` nach (7 Pakete in `server/.venv`, zusammen ca. 12 MB in site-packages: aiohttp 7,8 MB, multidict 1,8 MB, propcache 0,9 MB, frozenlist 0,8 MB, yarl 0,4 MB, Rest < 0,2 MB). Bewusst akzeptiert; verwendet wird nur der synchrone Pfad.
- **Randfälle Push**: Stirbt der Prozess zwischen Push und Setzen von `delivered_at`, wird der Hinweis nach dem Neustart erneut gepusht (Duplikat möglich, at-least-once). Ein Briefing, das in den Quiet Hours entsteht, wird nicht nachgepusht (es steht in der App); nur Insights werden nach Ende der Quiet Hours nachgestellt (Abweichung von m6-plan F3).
