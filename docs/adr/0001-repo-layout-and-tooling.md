# ADR 0001 – Repo-Layout und Tooling

Status: angenommen (M0, 2026-12-03)

## Kontext
Brief §5 gibt die Struktur `server/`, `web/`, `ios/`, `deploy/`, `docs/` vor. Das ZimaBoard hat wenig RAM; Builds sollen reproduzierbar sein.

## Entscheidung
- Python-Projekt liegt in `server/` (`pyproject.toml`), verwaltet mit **uv** und eingechecktem `uv.lock`. Direkte Abhängigkeiten werden exakt gepinnt.
- Python 3.12 (Brief §4), auch im Docker-Image.
- `ruff` (Lint + Format), `mypy --strict` für das **gesamte** Paket `app`, `scripts` und `tests` (strenger als „nur Core“, vermeidet Abgrenzungsfragen), `pytest` mit Coverage.
- Ein Gate-Skript `scripts/gate.sh` ist die einzige Wahrheit für lokale Prüfung und CI.

## Konsequenzen
Neue Module müssen vollständig typisiert sein. CI und lokale Prüfung können nicht auseinanderlaufen.
