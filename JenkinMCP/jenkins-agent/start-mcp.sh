#!/usr/bin/env bash
# Standalone Jenkins MCP server — path-independent (uses this script's directory).
#
# Usage:
#   ./start-mcp.sh              # stdio (Cursor / Claude Desktop MCP)
#   ./start-mcp.sh --sse        # HTTP SSE on SERVER_HOST:SERVER_PORT (default 0.0.0.0:9001)
#   ./start-mcp.sh --docker     # print docker-compose hint and exit
#
# Credentials: jenkins-agent/.env only (see .env.example). No secrets in shell or MCP JSON.

set -euo pipefail

AGENT_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$AGENT_ROOT"

MODE="stdio"
for arg in "$@"; do
  case "$arg" in
    --sse|-sse|sse) MODE="sse" ;;
    --stdio|-stdio|stdio) MODE="stdio" ;;
    --docker|-docker|docker)
      REPO_ROOT="$(cd "$AGENT_ROOT/.." && pwd)"
      echo "Docker standalone (from repo root):"
      echo "  cd \"$REPO_ROOT\" && docker compose up -d"
      echo "  SSE: http://localhost:8000/sse  (see docker-compose.yml)"
      exit 0
      ;;
    -h|--help)
      sed -n '2,12p' "$0"
      exit 0
      ;;
  esac
done

if [[ -x "$AGENT_ROOT/venv/bin/python" ]]; then
  PY="$AGENT_ROOT/venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PY="$(command -v python3)"
else
  echo "error: python3 not found; run: python3 -m venv venv && pip install -r requirements.txt" >&2
  exit 1
fi

if [[ ! -f "$AGENT_ROOT/.env" ]]; then
  echo "error: missing $AGENT_ROOT/.env — copy .env.example and set Jenkins credentials" >&2
  exit 1
fi

export SERVER_TRANSPORT="$MODE"
if [[ "$MODE" == "sse" ]]; then
  export SERVER_HOST="${SERVER_HOST:-0.0.0.0}"
  export SERVER_PORT="${SERVER_PORT:-9001}"
  echo "Jenkins MCP (SSE) → http://${SERVER_HOST}:${SERVER_PORT}/sse" >&2
  echo "Health → http://127.0.0.1:${SERVER_PORT}/health" >&2
fi

exec "$PY" "$AGENT_ROOT/server.py"
