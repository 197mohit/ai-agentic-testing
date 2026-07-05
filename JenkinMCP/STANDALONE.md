# Jenkins MCP — Standalone Server

Path-independent MCP server. **Ek hi folder:** `jenkins-agent/`. Credentials sirf `jenkins-agent/.env` mein.

## Start (local)

```bash
cd jenkins-agent
cp .env.example .env   # pehli baar — .env edit karo
chmod +x start-mcp.sh

# MCP clients (Cursor, Claude Desktop) — stdio
./start-mcp.sh

# HTTP agents / QACopilot-style remote clients — SSE
./start-mcp.sh --sse
# → http://127.0.0.1:9001/sse  (PORT via SERVER_PORT in .env)
```

## Start (Docker)

```bash
# JenkinMCP repo root
cp jenkins-agent/.env.example jenkins-agent/.env   # fill Jenkins vars
docker compose up -d
# → http://localhost:8000/sse
```

## MCP client config (optional)

Machine-specific paths mat likho. Example: `mcp.client.example.json`.

- **JenkinMCP repo** as workspace: `"command": "${workspaceFolder}/jenkins-agent/start-mcp.sh"`
- **pg_automation monorepo**: `"${workspaceFolder}/JenkinMCP/jenkins-agent/start-mcp.sh"`

Secrets **mcp.json mein mat daalo** — `server.py` `.env` load karta hai.

## QACopilot

Deploy workers ab bhi **in-process** `PipelineManager` use karte hain (same `jenkins-agent` code + `.env`). Alag SSE server chalana optional hai — Cursor/agents ke liye.

## Verify

```bash
curl -s http://127.0.0.1:9001/health    # after --sse
python examples/connect_agent.py        # SSE demo (edit SERVER_URL if port differs)
```
