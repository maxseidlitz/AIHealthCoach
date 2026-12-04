# MCP: Claude Desktop und Claude Code anbinden

Baseline stellt die Coach-Tools (Tagesdaten, Trends, Muster, Check-ins, Plan speichern, Gedächtnis) per MCP bereit. Technik und Grenzen der Tools stehen im README, Abschnitt „MCP (Claude Desktop / Claude Code)“; diese Seite ist die Schritt-für-Schritt-Anleitung.

## 1. Token setzen

```bash
openssl rand -hex 32
```

In `deploy/.env` als `MCP_TOKEN=<Wert>` eintragen (mindestens 32 Zeichen; kürzer oder leer gilt als nicht gesetzt, `/mcp` antwortet dann mit 503) und den Stack neu starten: `docker compose -f deploy/docker-compose.yml up -d`. Das Token nie committen und nicht in Screenshots oder Chats zeigen.

## 2. Verbindung prüfen

Vom Gerät im Tailnet (mit dem Token als Umgebungsvariable `MCP_TOKEN` in deiner Shell):

```bash
curl -s -o /dev/null -w '%{http_code}\n' https://<tailscale-host>/mcp          # 401 ohne Token
curl -s -o /dev/null -w '%{http_code}\n' -H "Authorization: Bearer $MCP_TOKEN" \
  -H 'Accept: application/json, text/event-stream' -H 'Content-Type: application/json' \
  -d '{"jsonrpc":"2.0","id":1,"method":"ping"}' https://<tailscale-host>/mcp    # nicht 401/503
```

401 heißt falsches Token, 503 heißt `MCP_TOKEN` fehlt oder ist zu kurz. Jeder andere Status zeigt, dass die Authentifizierung durch ist.

## 3. Claude Code

```bash
claude mcp add --transport http baseline https://<tailscale-host>/mcp \
  --header "Authorization: Bearer <MCP_TOKEN>"
```

([Claude-Code-Doku](https://code.claude.com/docs/en/mcp), „Add a remote HTTP server“.)

## 4. Claude Desktop

Variante A (Remote per `mcp-remote`) und Variante B (lokal per stdio, gleiche Datenbank, kein Token) mit fertigen JSON-Blöcken: README, Abschnitt „MCP“. Die Konfigurationsdatei liegt unter macOS in `~/Library/Application Support/Claude/claude_desktop_config.json`, unter Windows in `%APPDATA%\Claude\`. Danach Claude Desktop vollständig neu starten.

Nicht verifiziert (bitte manuell prüfen): ob die aktuelle Claude-Desktop-Version die `mcpServers`-Datei noch so einliest und ob `mcp-remote` mit dem Tailscale-Zertifikat auf deinem Rechner funktioniert.

## 5. Schreibende Tools und Freigabe

- `save_plan`, `request_health_check` und `remember` sind standardmäßig aktiv; mit dem Setting `mcp_write_tools=false` sind sie gesperrt.
- „Tagesdaten an den Coach geben“ aus (Daten → Freigabe an die KI) sperrt `get_days`, `get_trend` und `get_checkins`.
- Das Coach-Gedächtnis ist vom Modell geschrieben und gilt als nicht vertrauenswürdig. Prüfe und lösche Einträge unter „Daten“.
- Jeder MCP-Aufruf steht als Zeile (`mcp`) im Agent-Log, ohne Werte.
