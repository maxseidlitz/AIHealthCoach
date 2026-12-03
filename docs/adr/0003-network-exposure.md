# ADR 0003 – Netzwerkexposition

Status: angenommen (M0, 2026-12-03)

## Kontext
Brief §13: Server nur im Tailnet, keine Port-Freigabe am Router. HTTPS (für Service Worker/Web Push) über `tailscale serve`.

## Entscheidung
- `docker-compose.yml` veröffentlicht Ports nur auf `127.0.0.1` des ZimaBoards. `tailscale serve` auf dem Host leitet `https://<host>.ts.net` an `127.0.0.1:8000` weiter.
- Läuft Tailscale auf ZimaOS selbst als Container, wird es mit `network_mode: host` betrieben, damit es `127.0.0.1` erreicht (Doku in `docs/setup-zimaboard.md`, M8).
- Nur `/health` ist ohne Authentifizierung erreichbar.

## Konsequenzen
Kein Zugriff aus dem LAN ohne Tailscale. Für lokale Entwicklung genügt `http://127.0.0.1:8000`.
