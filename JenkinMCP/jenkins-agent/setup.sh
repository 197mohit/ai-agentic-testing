#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────
#  Jenkins AI Agent — One-Command Setup
#
#  Usage:
#    chmod +x setup.sh
#    ./setup.sh
#
#  This script will:
#   1. Create a Python virtual environment
#   2. Install all dependencies
#   3. Prompt for your Jenkins credentials
#   4. Generate .env file
#   5. Configure Cursor MCP integration
#   6. Verify connectivity
# ──────────────────────────────────────────────────────────────

set -e

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
VENV_DIR="$SCRIPT_DIR/venv"
ENV_FILE="$SCRIPT_DIR/.env"
PYTHON_BIN="$VENV_DIR/bin/python"
SERVER_PY="$SCRIPT_DIR/server.py"

GREEN='\033[0;32m'
YELLOW='\033[1;33m'
RED='\033[0;31m'
CYAN='\033[0;36m'
BOLD='\033[1m'
NC='\033[0m'

echo ""
echo -e "${CYAN}${BOLD}═══════════════════════════════════════════════════════${NC}"
echo -e "${CYAN}${BOLD}    Jenkins AI Agent — Setup                          ${NC}"
echo -e "${CYAN}${BOLD}    MCP Server with 13 tools, 39 services             ${NC}"
echo -e "${CYAN}${BOLD}═══════════════════════════════════════════════════════${NC}"
echo ""

# ── Step 1: Check Python ──────────────────────────────────────

echo -e "${BOLD}[1/6] Checking Python...${NC}"

PYTHON_CMD=""
for cmd in python3 python; do
    if command -v "$cmd" &>/dev/null; then
        version=$("$cmd" --version 2>&1 | grep -oE '[0-9]+\.[0-9]+')
        major=$(echo "$version" | cut -d. -f1)
        minor=$(echo "$version" | cut -d. -f2)
        if [ "$major" -ge 3 ] && [ "$minor" -ge 11 ]; then
            PYTHON_CMD="$cmd"
            break
        fi
    fi
done

if [ -z "$PYTHON_CMD" ]; then
    echo -e "${RED}  ✗ Python 3.11+ is required but not found.${NC}"
    echo "    Install it from https://www.python.org/downloads/"
    exit 1
fi

echo -e "${GREEN}  ✓ Found $($PYTHON_CMD --version)${NC}"

# ── Step 2: Create virtual environment ────────────────────────

echo -e "${BOLD}[2/6] Setting up virtual environment...${NC}"

if [ -d "$VENV_DIR" ]; then
    echo -e "${YELLOW}  → venv already exists, skipping creation${NC}"
else
    "$PYTHON_CMD" -m venv "$VENV_DIR"
    echo -e "${GREEN}  ✓ Virtual environment created${NC}"
fi

# ── Step 3: Install dependencies ──────────────────────────────

echo -e "${BOLD}[3/6] Installing dependencies...${NC}"

"$VENV_DIR/bin/pip" install --quiet --upgrade pip
"$VENV_DIR/bin/pip" install --quiet -r "$SCRIPT_DIR/requirements.txt"

echo -e "${GREEN}  ✓ All dependencies installed${NC}"

# ── Step 4: Collect credentials ───────────────────────────────

echo -e "${BOLD}[4/6] Configuring Jenkins credentials...${NC}"
echo ""

if [ -f "$ENV_FILE" ]; then
    echo -e "${YELLOW}  → .env file already exists.${NC}"
    read -p "    Overwrite with new credentials? (y/N): " overwrite
    if [[ ! "$overwrite" =~ ^[Yy]$ ]]; then
        echo -e "${YELLOW}  → Keeping existing .env${NC}"
        SKIP_CREDS=true
    fi
fi

if [ "$SKIP_CREDS" != "true" ]; then
    read -p "  Jenkins URL [http://10.170.2.137:8080/]: " JENKINS_URL
    JENKINS_URL="${JENKINS_URL:-http://10.170.2.137:8080/}"

    read -p "  Jenkins Username: " JENKINS_USER
    if [ -z "$JENKINS_USER" ]; then
        echo -e "${RED}  ✗ Username is required${NC}"
        exit 1
    fi

    read -s -p "  Jenkins API Token: " JENKINS_API_TOKEN
    echo ""
    if [ -z "$JENKINS_API_TOKEN" ]; then
        echo -e "${RED}  ✗ API token is required${NC}"
        echo "    Generate one at: ${JENKINS_URL}me/configure"
        exit 1
    fi

    read -p "  AWS Account ID [929265682896]: " AWS_ACCOUNT_ID
    AWS_ACCOUNT_ID="${AWS_ACCOUNT_ID:-929265682896}"

    cat > "$ENV_FILE" <<ENVEOF
JENKINS_URL=$JENKINS_URL
JENKINS_USER=$JENKINS_USER
JENKINS_API_TOKEN=$JENKINS_API_TOKEN
AWS_ACCOUNT_ID=$AWS_ACCOUNT_ID
ALLOWED_JOBS=
PROTECTED_JOBS=Preprod-BnR/Deploy-All-Services
MAX_TRIGGERS_PER_MINUTE=10
LOG_LEVEL=INFO
ENVEOF

    echo -e "${GREEN}  ✓ .env file created${NC}"
fi

# ── Step 5: Configure Cursor MCP ─────────────────────────────

echo -e "${BOLD}[5/6] Configuring Cursor MCP integration...${NC}"

# Source the .env file to get the values
set -a
source "$ENV_FILE"
set +a

WORKSPACE_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
CURSOR_DIR="$WORKSPACE_ROOT/.cursor"
MCP_JSON="$CURSOR_DIR/mcp.json"

mkdir -p "$CURSOR_DIR"

if [ -f "$MCP_JSON" ]; then
    if grep -q "jenkins-agent" "$MCP_JSON" 2>/dev/null; then
        echo -e "${YELLOW}  → jenkins-agent already configured in mcp.json${NC}"
        read -p "    Update with current settings? (y/N): " update_mcp
        if [[ ! "$update_mcp" =~ ^[Yy]$ ]]; then
            echo -e "${YELLOW}  → Keeping existing mcp.json${NC}"
            SKIP_MCP=true
        fi
    fi
fi

if [ "$SKIP_MCP" != "true" ]; then
    cat > "$MCP_JSON" <<MCPEOF
{
  "mcpServers": {
    "jenkins-agent": {
      "command": "$PYTHON_BIN",
      "args": ["$SERVER_PY"],
      "env": {
        "JENKINS_URL": "$JENKINS_URL",
        "JENKINS_USER": "$JENKINS_USER",
        "JENKINS_API_TOKEN": "$JENKINS_API_TOKEN",
        "AWS_ACCOUNT_ID": "$AWS_ACCOUNT_ID",
        "ALLOWED_JOBS": "",
        "PROTECTED_JOBS": "Preprod-BnR/Deploy-All-Services",
        "MAX_TRIGGERS_PER_MINUTE": "10",
        "LOG_LEVEL": "INFO"
      }
    }
  }
}
MCPEOF

    echo -e "${GREEN}  ✓ Cursor MCP config written to $MCP_JSON${NC}"
fi

# ── Step 6: Verify connectivity ───────────────────────────────

echo -e "${BOLD}[6/6] Verifying Jenkins connectivity...${NC}"

PING_RESULT=$("$PYTHON_BIN" -c "
import sys
sys.path.insert(0, '$SCRIPT_DIR')
from config import AppConfig
from jenkins_client import JenkinsClient
cfg = AppConfig()
client = JenkinsClient(cfg.jenkins)
if client.ping():
    print('OK')
else:
    print('FAIL')
" 2>/dev/null || echo "ERROR")

if [ "$PING_RESULT" = "OK" ]; then
    echo -e "${GREEN}  ✓ Jenkins is reachable and credentials are valid${NC}"
else
    echo -e "${RED}  ✗ Could not connect to Jenkins${NC}"
    echo -e "${YELLOW}    Check your JENKINS_URL, JENKINS_USER, and JENKINS_API_TOKEN in .env${NC}"
    echo -e "${YELLOW}    You can re-run this script to update credentials${NC}"
fi

# ── Done ──────────────────────────────────────────────────────

echo ""
echo -e "${CYAN}${BOLD}═══════════════════════════════════════════════════════${NC}"
echo -e "${CYAN}${BOLD}    Setup Complete!                                    ${NC}"
echo -e "${CYAN}${BOLD}═══════════════════════════════════════════════════════${NC}"
echo ""
echo -e "  ${BOLD}To use in Cursor:${NC}"
echo "    1. Open this workspace in Cursor"
echo "    2. Go to Settings → MCP"
echo "    3. Toggle 'jenkins-agent' ON"
echo "    4. Ask in chat: \"Which branch is deployed on theia qa12?\""
echo ""
echo -e "  ${BOLD}To use as CLI:${NC}"
echo "    source $VENV_DIR/bin/activate"
echo "    python $SCRIPT_DIR/main.py"
echo ""
echo -e "  ${BOLD}To run tests:${NC}"
echo "    source $VENV_DIR/bin/activate"
echo "    python -m pytest $SCRIPT_DIR/tests/ -v"
echo ""
