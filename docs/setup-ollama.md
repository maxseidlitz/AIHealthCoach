# Coach mit Ollama statt Anthropic

Der Coach spricht die Anthropic-Messages-API. [Ollama](https://ollama.com) bietet dieselbe Schnittstelle unter `/v1/messages` an ([Ollama: Anthropic compatibility](https://docs.ollama.com/api/anthropic-compatibility)). Deshalb reicht es, die Adresse in `deploy/.env` umzustellen. Das SDK liest `ANTHROPIC_BASE_URL` selbst.

Beispiel-Aufbau: Ollama läuft auf einem Windows-PC mit Grafikkarte im Heimnetz. Der PC ist nicht dauernd an. Ist er aus, meldet der Coach-Chat „nicht erreichbar“, und Hintergrundjobs wie das Morgen-Briefing fallen an dem Tag aus.

## Was Ollama anders macht

Laut der verlinkten Doku gilt:

- `tool_choice` wird nicht unterstützt. In der letzten Runde einer Tool-Schleife steht deshalb zusätzlich ein kurzer Satz im Prompt, dass keine Tools mehr aufgerufen werden sollen (`app/coach/client.py`, `final_round`).
- `cache_control` (Prompt-Caching) fällt weg. Das ist harmlos, kostet nur Rechenzeit.
- Der Server prüft keinen API-Schlüssel. Ein Platzhalter genügt.

Das Modell muss Tool-Calls können, denn der Coach liest deine Daten nur über Tools. In der [Ollama-Bibliothek](https://ollama.com/search?c=tools) tragen solche Modelle die Marke „tools“.

## 1. Feste IP-Adressen

Im Router zwei feste Adressen (DHCP-Reservierung) vergeben:

- für den Ollama-PC, zum Beispiel `192.168.178.50`,
- für das ZimaBoard, zum Beispiel `192.168.178.20`.

## 2. Ollama auf Windows einrichten

1. Ollama für Windows installieren ([Download](https://ollama.com/download/windows)).
2. PowerShell öffnen (normal, ohne Admin) und die Umgebungsvariablen setzen ([Ollama FAQ: Server konfigurieren](https://docs.ollama.com/faq)):

   ```powershell
   [Environment]::SetEnvironmentVariable("OLLAMA_HOST", "0.0.0.0:11434", "User")
   [Environment]::SetEnvironmentVariable("OLLAMA_CONTEXT_LENGTH", "16384", "User")
   ```

   `OLLAMA_HOST` öffnet Ollama fürs Netz. `OLLAMA_CONTEXT_LENGTH` sorgt dafür, dass Systemprompt, Tool-Beschreibungen und Verlauf ins Kontextfenster passen.
3. Ollama im Tray beenden („Quit Ollama“) und neu starten, damit die Variablen greifen.
4. Optional: Wenn Ollama nicht mit Windows starten soll, unter Einstellungen → Apps → Autostart „Ollama“ ausschalten. Danach startet ein Klick auf Ollama den Server.

## 3. Firewall: nur das ZimaBoard darf zugreifen

Ollama hat keinen Passwortschutz. Deshalb darf nur das ZimaBoard Port 11434 erreichen. PowerShell **als Administrator**:

```powershell
New-NetFirewallRule -DisplayName "Ollama nur ZimaBoard" -Direction Inbound -Protocol TCP `
  -LocalPort 11434 -RemoteAddress 192.168.178.20 -Action Allow -Profile Any
```

Wenn Windows beim ersten Start fragt, ob Ollama „im Netzwerk kommunizieren“ darf, legt es eigene Regeln für `ollama.exe` an. Die müssen weg, sonst ist Ollama für alle Geräte offen (Allow) oder ganz gesperrt (Block hat Vorrang):

```powershell
Get-NetFirewallRule -Direction Inbound | Where-Object DisplayName -like "*ollama*" |
  Select-Object Name, DisplayName, Action, Enabled
# alle Treffer außer "Ollama nur ZimaBoard" entfernen:
Remove-NetFirewallRule -Name "<Name aus der Liste>"
```

Die Verbindung im Heimnetz ist unverschlüsselt (HTTP). Wer im WLAN mitlesen kann, sieht die Anfragen des Coaches. Für ein privates Heimnetz ist das vertretbar.

## 4. Modell laden und testen

Auf dem PC:

```powershell
ollama pull qwen3:30b-a3b
ollama show qwen3:30b-a3b      # unter "Capabilities" muss "tools" stehen
```

Das Modell soll ganz in den Grafikspeicher passen. Mit 24 GB VRAM passen Modelle bis etwa 20 GB Dateigröße plus Kontext. Kleinere Alternative: `qwen3:14b`.

Vom ZimaBoard aus prüfen, ob Ollama erreichbar ist und Tool-Calls über die Anthropic-Schnittstelle liefert:

```bash
curl -s http://192.168.178.50:11434/api/version

curl -s http://192.168.178.50:11434/v1/messages \
  -H 'content-type: application/json' -H 'x-api-key: ollama' \
  -d '{"model":"qwen3:30b-a3b","max_tokens":512,"thinking":{"type":"disabled"},
       "tools":[{"name":"get_weather","description":"Wetter für eine Stadt",
                 "input_schema":{"type":"object","properties":{"city":{"type":"string"}},"required":["city"]}}],
       "messages":[{"role":"user","content":"Wie ist das Wetter in Berlin?"}]}'
```

In der Antwort sollte ein Block `"type":"tool_use"` mit `"name":"get_weather"` und `"stop_reason":"tool_use"` stehen.

## 5. `deploy/.env` setzen

```
ANTHROPIC_BASE_URL=http://192.168.178.50:11434
ANTHROPIC_API_KEY=ollama
COACH_MODEL=qwen3:30b-a3b
CHEAP_MODEL=qwen3:30b-a3b
LLM_DISABLE_THINKING=true
LLM_TIMEOUT_SECONDS=180
```

- Für Chat und Hintergrundjobs dasselbe Modell nehmen, sonst verdrängen sich zwei Modelle im Grafikspeicher.
- `LLM_DISABLE_THINKING=true` schickt `thinking: disabled`. Sonst verbraucht ein Denkmodell die 1024 Antwort-Tokens fürs Nachdenken.
- `LLM_TIMEOUT_SECONDS` gibt dem PC Zeit, das Modell beim ersten Aufruf in den Grafikspeicher zu laden (Standard 60).

Danach den Stack neu starten:

```bash
docker compose -f deploy/docker-compose.yml up -d --force-recreate api
```

## 6. Coach testen

In der PWA im Coach-Chat zum Beispiel „Wie habe ich letzte Nacht geschlafen?“ fragen. Während der Antwort erscheint ein Hinweis auf den Tool-Aufruf, danach kommt eine Antwort mit deinen Werten. Wenn der Chat „nicht erreichbar“ meldet: läuft Ollama, stimmt die IP, greift die Firewall-Regel (Schritt 3)?
