# JenkinMCP — Hosting Guide (SSE Mode)

> **Goal:** Jenkins MCP server ko ek port pe host karo taaki koi bhi HTTP agent
> (Python script, LangChain, Claude API, custom pipeline) MCP tools use kar sake —
> sirf Cursor / Claude Desktop tak limited nahi rehna padega.

---

## Table of Contents

1. [SSE vs stdio — Kya Fark Hai](#1-sse-vs-stdio--kya-fark-hai)
2. [How SSE Transport Kaam Karta Hai](#2-how-sse-transport-kaam-karta-hai)
3. [MCP_AUTH_TOKEN — Kya Hai, Kaise Banao](#3-mcp_auth_token--kya-hai-kaise-banao)
4. [Code Changes — Kya Kya Badlega](#4-code-changes--kya-kya-badlega)
5. [New Files — Kya Banana Padega](#5-new-files--kya-banana-padega)
6. [Environment Variables](#6-environment-variables)
7. [How to Run — All Modes](#7-how-to-run--all-modes)
8. [How Other Agents Connect](#8-how-other-agents-connect)
9. [Health Check](#9-health-check)
10. [Security Considerations](#10-security-considerations)
11. [Implementation Checklist](#11-implementation-checklist)

---

## 1. SSE vs stdio — Kya Fark Hai

| | **stdio (Current)** | **SSE (Hosted)** |
|---|---|---|
| Transport | stdin/stdout | HTTP (port pe) |
| Clients | Sirf Cursor, Claude Desktop | Koi bhi HTTP agent |
| Process | Local only | Network pe accessible |
| Auth | Nahi (local trust) | Bearer token |
| Multi-client | Nahi | Haan |
| Docker | Kaam nahi karta | Kaam karta hai |

**Abhi ka problem:** `server.py` sirf stdio pe chalta hai. Koi doosra Python agent, LangChain pipeline, ya Claude API agent seedha Jenkins tools nahi call kar sakta.

**Fix:** `SERVER_TRANSPORT=sse` set karo — same server, same 20 tools, ab HTTP port pe available.

---

## 2. How SSE Transport Kaam Karta Hai

```
Other Agent (Python / LangChain / Claude API / Custom)
        │
        │  Step 1: GET http://host:8000/sse
        │  ← Persistent SSE connection establish hoti hai
        │  ← Server messages_endpoint URL bhejta hai response mein
        │
        │  Step 2: POST http://host:8000/messages/?session_id=<uuid>
        │  → Tool calls, list_tools, initialize — yahan jaate hain
        │  ← Results SSE stream pe wapas aate hain
        │
        ▼
Jenkins MCP Server (port 8000)
        │
        ├── _BearerAuthMiddleware    ← Bearer token check (agar MCP_AUTH_TOKEN set hai)
        │
        ├── GET  /sse               ← SSE stream establish karo
        ├── POST /messages/         ← MCP JSON-RPC messages receive karo
        ├── GET  /health            ← Liveness check (auth bypass — always public)
        │
        └── 24 @mcp.tool() functions
              └── JenkinsClient → Jenkins REST API (10.170.2.137:8080)
```

### SSE Connection Lifecycle

```
Client                          Server
  │                               │
  │── GET /sse ─────────────────► │
  │◄── SSE stream open ─────────  │
  │◄── event: endpoint ─────────  │  (e.g. /messages/?session_id=abc123)
  │                               │
  │── POST /messages/?session_id= │
  │     {"method": "initialize"}  │
  │◄── SSE: initialized ────────  │
  │                               │
  │── POST /messages/?session_id= │
  │     {"method": "tools/call",  │
  │      "params": {              │
  │        "name": "list_jobs"}}  │
  │◄── SSE: tool result ────────  │
  │                               │
  │── connection close ─────────► │
```

---

## 3. MCP_AUTH_TOKEN — Kya Hai, Kaise Banao

`MCP_AUTH_TOKEN` **aap khud banate ho** — koi external service se nahi milta. Yeh bas ek secret string hai jo server aur clients ke beech shared secret ka kaam karta hai.

### Generate Karne Ke Tarike

**Option A — Recommended (cryptographically random):**
```bash
# macOS / Linux
openssl rand -hex 32

# Output example:
# a3f8c2d1e9b4f6a7c8d2e1f3a4b5c6d7e8f9a0b1c2d3e4f5a6b7c8d9e0f1a2b3
```

```bash
# Python se
python -c "import secrets; print(secrets.token_hex(32))"
```

**Option B — UUID (simpler, fine for internal use):**
```bash
python -c "import uuid; print(uuid.uuid4())"

# Output example:
# 550e8400-e29b-41d4-a716-446655440000
```

**Option C — Meaningful string (internal network ke liye okay):**
```
pgp-qa-jenkins-mcp-2026
paytm-jenkins-agent-internal
```

### Rules

| Rule | Detail |
|---|---|
| Kahan store karo | `.env` file mein — `MCP_AUTH_TOKEN=your-generated-value` |
| Clients ko kaise dena | Manually share karo (jaise password share karte ho) |
| Empty rakhna | `MCP_AUTH_TOKEN=` empty = no auth (internal trusted network ke liye okay) |
| Rotate kab karo | Koi team member alag ho, ya token suspect ho |
| Commit karna | **Kabhi nahi** — `.env` already gitignored hai |

### Kaise Kaam Karta Hai

```
Server side:  MCP_AUTH_TOKEN=abc123  ← .env mein set karo
                     │
                     ▼
              _BearerAuthMiddleware
              request headers check karta hai:
              "Authorization: Bearer abc123" match hona chahiye

Client side:  headers={"Authorization": "Bearer abc123"}
              ← yahi value request mein bhejo
```

---

## 4. Code Changes — Kya Kya Badlega

### `config.py` — Naya `ServerConfig` Dataclass

```python
@dataclass
class ServerConfig:
    host:       str = field(default_factory=lambda: os.getenv("SERVER_HOST", "0.0.0.0"))
    port:       int = field(default_factory=lambda: _safe_int(os.getenv("SERVER_PORT", "8000"), 8000))
    transport:  str = field(default_factory=lambda: os.getenv("SERVER_TRANSPORT", "stdio"))
    auth_token: str = field(default_factory=lambda: os.getenv("MCP_AUTH_TOKEN", ""))

@dataclass
class AppConfig:
    jenkins: JenkinsConfig = field(default_factory=JenkinsConfig)
    gemini:  GeminiConfig  = field(default_factory=GeminiConfig)
    safety:  SafetyConfig  = field(default_factory=SafetyConfig)
    server:  ServerConfig  = field(default_factory=ServerConfig)  # ← new
```

---

### `server.py` — Teen Changes

**Change A — `FastMCP()` constructor mein host/port:**
```python
# Before:
mcp = FastMCP("jenkins-agent", instructions="...")

# After:
mcp = FastMCP(
    "jenkins-agent",
    instructions="...",
    host=cfg.server.host,
    port=cfg.server.port,
)
```

**Change B — Auth Middleware add karo:**
```python
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

class _BearerAuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, token: str):
        super().__init__(app)
        self._token = token

    _PUBLIC_PATHS = {"/health", "/tools", "/ui"}

    async def dispatch(self, request, call_next):
        # /health, /tools, /ui public — read-only schema info, no sensitive data
        if request.url.path in self._PUBLIC_PATHS:
            return await call_next(request)
        auth = request.headers.get("Authorization", "")
        if auth != f"Bearer {self._token}":
            return JSONResponse({"error": "Unauthorized"}, status_code=401)
        return await call_next(request)
```

**Change C — `/health` endpoint + transport-aware `main()`:**
```python
@mcp.custom_route("/health", methods=["GET"])
async def health(request) -> JSONResponse:
    ok = client.ping()
    return JSONResponse({
        "status":  "ok" if ok else "degraded",
        "jenkins": "reachable" if ok else "unreachable",
        "transport": "sse",
    }, status_code=200 if ok else 503)


def main():
    if cfg.server.transport == "stdio":
        mcp.run()                    # existing behavior — unchanged
        return

    # SSE mode
    import uvicorn
    app = mcp.sse_app()              # Starlette instance milta hai

    if cfg.server.auth_token:
        app.add_middleware(_BearerAuthMiddleware, token=cfg.server.auth_token)
        logger.info("Auth enabled — Bearer token required")
    else:
        logger.warning("Server starting WITHOUT authentication — internal use only")

    logger.info("Jenkins MCP server → http://%s:%d/sse", cfg.server.host, cfg.server.port)
    uvicorn.run(app, host=cfg.server.host, port=cfg.server.port)
```

---

### `.env.example` — Naye Vars Add Karo

```env
# ── Server Hosting (SSE mode) ────────────────────────────────────
SERVER_TRANSPORT=stdio          # stdio (default) | sse
SERVER_HOST=0.0.0.0             # 0.0.0.0 = all interfaces
SERVER_PORT=8000                # Port to listen on
MCP_AUTH_TOKEN=                 # Bearer token — khud generate karo
                                # openssl rand -hex 32
                                # empty = no auth (internal network ke liye)
```

---

## 5. New Files — Kya Banana Padega

### `Dockerfile`

```dockerfile
FROM python:3.11-slim

WORKDIR /app

# Dependencies pehle copy karo (layer caching ke liye)
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Source code copy karo (.env mat copy karo — runtime mein inject karo)
COPY *.py ./
COPY *.json ./

# Port expose karo
EXPOSE 8000

# Default SSE mode mein chalo
ENV SERVER_TRANSPORT=sse
ENV SERVER_HOST=0.0.0.0
ENV SERVER_PORT=8000

CMD ["python", "server.py"]
```

---

### `docker-compose.yml`

```yaml
services:
  jenkins-mcp:
    build:
      context: ./jenkins-agent
    container_name: jenkins-mcp-server
    ports:
      - "8000:8000"
    environment:
      SERVER_TRANSPORT:          sse
      SERVER_HOST:               "0.0.0.0"
      SERVER_PORT:               "8000"
      JENKINS_URL:               ${JENKINS_URL}
      JENKINS_USER:              ${JENKINS_USER}
      JENKINS_API_TOKEN:         ${JENKINS_API_TOKEN}
      AWS_ACCOUNT_ID:            ${AWS_ACCOUNT_ID}
      PROTECTED_JOBS:            ${PROTECTED_JOBS:-Preprod-BnR/Deploy-All-Services}
      MAX_TRIGGERS_PER_MINUTE:   ${MAX_TRIGGERS_PER_MINUTE:-10}
      MCP_AUTH_TOKEN:            ${MCP_AUTH_TOKEN:-}
      LOG_LEVEL:                 ${LOG_LEVEL:-INFO}
    healthcheck:
      test: ["CMD", "python", "-c",
        "import urllib.request; urllib.request.urlopen('http://localhost:8000/health')"]
      interval: 30s
      timeout:  10s
      retries:  3
      start_period: 10s
    restart: unless-stopped
    volumes:
      - ./jenkins-agent/runs.db:/app/runs.db   # SQLite persistence
```

---

### `examples/connect_agent.py`

Complete working example — kisi bhi Python agent ke liye:

```python
"""
JenkinsMCP server se connect karo aur tools call karo.

Prerequisites:
    pip install mcp

Server pehle start hona chahiye:
    SERVER_TRANSPORT=sse python server.py
    ya
    docker-compose up
"""

import asyncio
from mcp import ClientSession
from mcp.client.sse import sse_client

# ── Config ────────────────────────────────────────────────────────
SERVER_URL  = "http://localhost:8000/sse"
AUTH_TOKEN  = ""   # MCP_AUTH_TOKEN se match karna chahiye; empty = no auth


async def connect() -> ClientSession:
    """SSE connection establish karo aur initialized session return karo."""
    headers = {"Authorization": f"Bearer {AUTH_TOKEN}"} if AUTH_TOKEN else {}
    read, write = await sse_client(SERVER_URL, headers=headers).__aenter__()
    session = ClientSession(read, write)
    await session.__aenter__()
    await session.initialize()
    return session


async def demo():
    headers = {"Authorization": f"Bearer {AUTH_TOKEN}"} if AUTH_TOKEN else {}

    async with sse_client(SERVER_URL, headers=headers) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            print("✓ Connected to Jenkins MCP Server\n")

            # ── 1. Available tools list karo ─────────────────────
            tools = await session.list_tools()
            print(f"Available tools ({len(tools.tools)}):")
            for t in tools.tools:
                print(f"  • {t.name}")
            print()

            # ── 2. Service lookup ─────────────────────────────────
            result = await session.call_tool(
                "lookup_service_tool",
                {"service_name": "theia"}
            )
            print("Theia service info:")
            print(" ", result.content[0].text)
            print()

            # ── 3. Find which branch is on qa12 ──────────────────
            result = await session.call_tool(
                "find_builds_by_param",
                {
                    "job_name":    "Preprod-BnR/Deploy-theia-service-e2e",
                    "param_name":  "Profile",
                    "param_value": "qa12"
                }
            )
            print("Recent qa12 deploys for theia:")
            print(" ", result.content[0].text)
            print()

            # ── 4. Regression run karo ────────────────────────────
            # result = await session.call_tool(
            #     "run_regression",
            #     {"profile": "qa12", "branch": "RU_2_Feb_2026"}
            # )
            # run_id = result.content[0].text  # parse JSON se
            # print("Regression started:", run_id)


asyncio.run(demo())
```

---

## 6. Environment Variables

SSE mode ke liye ye vars set karo (`.env` ya docker-compose mein):

| Variable | Required | Default | Description |
|---|---|---|---|
| `SERVER_TRANSPORT` | No | `stdio` | `stdio` ya `sse` |
| `SERVER_HOST` | No | `0.0.0.0` | Listen address |
| `SERVER_PORT` | No | `8000` | Port number |
| `MCP_AUTH_TOKEN` | No | `""` (empty = no auth) | Bearer token — `openssl rand -hex 32` se banao |
| `JENKINS_URL` | Yes | — | Jenkins base URL |
| `JENKINS_USER` | Yes | — | Jenkins username |
| `JENKINS_API_TOKEN` | Yes | — | Jenkins API token |
| `AWS_ACCOUNT_ID` | No | `""` | Cascade param ke liye |
| `PROTECTED_JOBS` | No | `""` | Comma-separated protected job names |
| `MAX_TRIGGERS_PER_MINUTE` | No | `10` | Rate limit |
| `LOG_LEVEL` | No | `INFO` | `DEBUG` / `INFO` / `WARNING` |

---

## 7. How to Run — All Modes

### Mode 1: Direct Python (SSE, no auth)
```bash
cd jenkins-agent
source venv/bin/activate

SERVER_TRANSPORT=sse python server.py
# Server starts at: http://0.0.0.0:8000/sse
```

### Mode 2: Direct Python (SSE, with auth)
```bash
SERVER_TRANSPORT=sse \
SERVER_PORT=8000 \
MCP_AUTH_TOKEN=a3f8c2d1e9b4f6a7c8d2e1f3a4b5c6d7 \
python server.py
```

### Mode 3: Via .env file
```env
# .env mein add karo:
SERVER_TRANSPORT=sse
SERVER_PORT=8000
MCP_AUTH_TOKEN=a3f8c2d1e9b4f6a7c8d2e1f3a4b5c6d7
```
```bash
python server.py   # .env auto-load hogi
```

### Mode 4: Docker (standalone)
```bash
cd jenkins-agent

# Image build karo
docker build -t jenkins-mcp:latest .

# Run karo
docker run -d \
  --name jenkins-mcp \
  -p 8000:8000 \
  -e JENKINS_URL=http://10.170.2.137:8080/ \
  -e JENKINS_USER=mohit197 \
  -e JENKINS_API_TOKEN=your-token \
  -e AWS_ACCOUNT_ID=929265682896 \
  -e MCP_AUTH_TOKEN=a3f8c2d1e9b4f6a7c8d2e1f3 \
  -v $(pwd)/runs.db:/app/runs.db \
  jenkins-mcp:latest

# Logs dekho
docker logs -f jenkins-mcp
```

### Mode 5: Docker Compose (recommended for team)
```bash
# .env fill karo
cp .env.example .env
# MCP_AUTH_TOKEN generate karo:
echo "MCP_AUTH_TOKEN=$(openssl rand -hex 32)" >> .env

# Start karo
docker-compose up -d

# Status dekho
docker-compose ps
docker-compose logs -f
```

### Mode 6: stdio (existing — Cursor/Claude Desktop ke liye)
```bash
python server.py   # SERVER_TRANSPORT default stdio hai
```
Existing behavior unchanged.

---

## 8. How Other Agents Connect

Sab examples mein replace karo:
- `http://localhost:8000` → actual server IP/hostname
- `your-token-here` → `MCP_AUTH_TOKEN` ki value

---

### Type A: Python Agent (mcp library)

```bash
pip install mcp
```

```python
import asyncio
from mcp import ClientSession
from mcp.client.sse import sse_client

async def run():
    async with sse_client(
        "http://localhost:8000/sse",
        headers={"Authorization": "Bearer your-token-here"}
    ) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # Tools list karo
            tools = await session.list_tools()

            # Koi bhi tool call karo
            result = await session.call_tool("list_jobs", {})
            print(result.content[0].text)

asyncio.run(run())
```

---

### Type B: Claude API Agent (Anthropic SDK)

```bash
pip install anthropic
```

```python
import anthropic

client = anthropic.Anthropic(api_key="your-anthropic-key")

response = client.beta.messages.create(
    model="claude-opus-4-7",
    max_tokens=4096,
    betas=["mcp-client-2025-04-04"],
    mcp_servers=[
        {
            "type":                "url",
            "url":                 "http://localhost:8000/sse",
            "name":                "jenkins",
            "authorization_token": "your-token-here",
        }
    ],
    messages=[
        {
            "role":    "user",
            "content": "qa12 pe theia ka kaunsa branch deployed hai?"
        }
    ]
)

print(response.content[-1].text)
```

> Claude API automatically tools discover karta hai, decide karta hai kaunsa tool call karna hai, aur final answer return karta hai. Aapko manually tool call nahi karna.

---

### Type C: LangChain Agent

```bash
pip install langchain-mcp-adapters langchain-anthropic
```

```python
import asyncio
from mcp import ClientSession
from mcp.client.sse import sse_client
from langchain_mcp_adapters.tools import load_mcp_tools
from langchain_anthropic import ChatAnthropic
from langgraph.prebuilt import create_react_agent

async def run():
    async with sse_client(
        "http://localhost:8000/sse",
        headers={"Authorization": "Bearer your-token-here"}
    ) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()

            # MCP tools ko LangChain tools mein convert karo
            tools = await load_mcp_tools(session)

            # Agent banao
            model = ChatAnthropic(model="claude-opus-4-7")
            agent = create_react_agent(model, tools)

            # Run karo
            response = await agent.ainvoke({
                "messages": [("user", "run regression on qa12 with branch RU_2_Feb_2026")]
            })
            print(response["messages"][-1].content)

asyncio.run(run())
```

---

### Type D: Curl (quick test / debugging)

```bash
# Health check (no auth needed)
curl http://localhost:8000/health

# SSE connection test (auth required)
curl -N \
  -H "Authorization: Bearer your-token-here" \
  -H "Accept: text/event-stream" \
  http://localhost:8000/sse
```

---

### Type E: Koi bhi Custom Agent (raw HTTP)

```
Endpoints:
  GET  http://host:8000/sse              ← SSE stream establish karo
  POST http://host:8000/messages/?session_id=<uuid>  ← MCP messages bhejo
  GET  http://host:8000/health           ← Health check (no auth)

Headers (required jab auth on ho):
  Authorization: Bearer <MCP_AUTH_TOKEN>
  Accept: text/event-stream  (GET /sse ke liye)
  Content-Type: application/json  (POST /messages ke liye)

Protocol:
  MCP JSON-RPC 2.0 over SSE
```

---

## 9. Health Check

`/health` endpoint auth-free hai — monitoring tools ke liye:

```bash
curl http://localhost:8000/health
```

**Response (Jenkins reachable):**
```json
{
    "status": "ok",
    "jenkins": "reachable",
    "transport": "sse"
}
```

**Response (Jenkins down):**
```json
{
    "status": "degraded",
    "jenkins": "unreachable",
    "transport": "sse"
}
```
HTTP 503 return hota hai jab Jenkins unreachable ho.

---

## 10. Security Considerations

| Risk | Mitigation |
|---|---|
| Unauthorized tool triggers | `MCP_AUTH_TOKEN` set karo — sab requests header check se guzarte hain |
| Token in logs | Middleware kabhi token log nahi karta |
| `/health` public | Intentional — liveness check ke liye auth nahi chahiye; sensitive info nahi expose hoti |
| Internal IP expose | `0.0.0.0` sirf internal network pe bind karo — public internet pe mat rakhna |
| HTTPS nahi | Internal network ke liye acceptable; external access ke liye nginx + TLS lagao |
| Rate limiting | `MAX_TRIGGERS_PER_MINUTE` set karo — Guardrails already handle karta hai |
| Protected jobs | `PROTECTED_JOBS` set karo — MCP mode mein auto-deny hoti hain |
| Empty auth token | Allowed — internal trusted network ke liye; warning log hoti hai |

### Network Isolation (Recommended Setup)

```
Internet
    │
    │  (blocked — no public access)
    │
Internal Network (10.170.x.x)
    │
    ├── Dev machines / CI servers ──► http://mcp-host:8000/sse
    │                                  (with Bearer token)
    │
    └── MCP Server (port 8000)
              │
              └── Jenkins (10.170.2.137:8080)
```

---

## 11. Implementation Checklist

Yeh sab changes implement karne ke baad hosted mode ready ho jaayega:

### Code Changes
- [ ] `config.py` — `ServerConfig` dataclass add karo (`SERVER_HOST`, `SERVER_PORT`, `SERVER_TRANSPORT`, `MCP_AUTH_TOKEN`)
- [ ] `server.py` — `FastMCP()` mein `host`/`port` pass karo
- [ ] `server.py` — `_BearerAuthMiddleware` class add karo
- [ ] `server.py` — `/health` endpoint add karo (`@mcp.custom_route`)
- [ ] `server.py` — `main()` transport-aware banao (stdio vs sse branch)
- [ ] `.env.example` — naye server vars add karo

### New Files
- [ ] `Dockerfile` — python:3.11-slim base, expose 8000
- [ ] `docker-compose.yml` — service definition with env vars + healthcheck + volume for runs.db
- [ ] `examples/connect_agent.py` — working Python agent example

### Dependencies
- [ ] `requirements.txt` — `uvicorn>=0.30.0` add karo (already installed via mcp[cli], explicit pin karo)

### Testing
- [ ] `python server.py` — verify stdio mode still works
- [ ] `SERVER_TRANSPORT=sse python server.py` — verify SSE starts on port 8000
- [ ] `curl http://localhost:8000/health` — verify health endpoint
- [ ] `python examples/connect_agent.py` — verify tool calls work
- [ ] Auth ke saath test karo — wrong token 401 return kare
- [ ] Auth ke bina `/health` — 200 return kare even with wrong/no token
- [ ] Docker build + run — verify container works

### Documentation
- [ ] `JenkinsCommands.md` — SSE mode commands add karo

---

## Quick Reference

```bash
# Token generate karo
openssl rand -hex 32

# SSE mode start karo (direct)
SERVER_TRANSPORT=sse MCP_AUTH_TOKEN=<token> python server.py

# Docker Compose se start karo
docker-compose up -d

# Health check
curl http://localhost:8000/health

# Test connection (Python)
python examples/connect_agent.py

# Logs dekho (Docker)
docker-compose logs -f jenkins-mcp
```

---

*Yeh document JenkinMCP SSE hosting approach ka complete reference hai.*
*Implementation ke liye checklist item by item follow karo.*
