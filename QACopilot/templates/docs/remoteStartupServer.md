# QACopilot — Remote Server Startup Guide

_Last updated: 2026-05-14 | Phase E — Hardening (barrier timeout, worktree cleanup, LLM semaphore, batch retry)_

Yeh guide ek fresh Linux server pe QACopilot deploy karne ke liye hai. Do options hain:

- **Option A — Docker Compose** (recommended for production): Kafka, orchestrator, aur workers sab automatically manage hote hain.
- **Option B — Raw Python** (no Docker): Agar server pe Docker nahi hai ya lightweight setup chahiye.

---

## Prerequisites

### Server Requirements

| Item | Minimum | Recommended |
|------|---------|-------------|
| OS | Ubuntu 20.04 / Amazon Linux 2023 | Ubuntu 22.04 LTS |
| CPU | 2 vCPU | 4 vCPU |
| RAM | 4 GB | 8 GB |
| Disk | 20 GB | 50 GB |
| Python | 3.10+ | 3.11 |
| Git | 2.x | latest |

### Ports to Open (Firewall / Security Group)

| Port | Protocol | Direction | Purpose |
|------|----------|-----------|---------|
| 8000 | TCP | Inbound | QACopilot REST API + UI |
| 22 | TCP | Inbound | SSH access |
| 9092 | TCP | Inbound (optional) | Kafka — only if debugging from laptop |

> **Security note:** Port 9092 (Kafka) typically only needs to be open between containers — not to the public internet. In docker-compose, workers and orchestrator communicate via the internal Docker network using `kafka:29092`. Only open 9092 externally if you need to produce/consume from your laptop for debugging.

---

## Option A — Docker Compose (Recommended)

### Step 1 — Install Docker on the Server

**Ubuntu 22.04:**
```bash
# Install Docker engine
sudo apt-get update
sudo apt-get install -y ca-certificates curl gnupg
sudo install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg | sudo gpg --dearmor -o /etc/apt/keyrings/docker.gpg
sudo chmod a+r /etc/apt/keyrings/docker.gpg

echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.gpg] \
  https://download.docker.com/linux/ubuntu $(lsb_release -cs) stable" | \
  sudo tee /etc/apt/sources.list.d/docker.list > /dev/null

sudo apt-get update
sudo apt-get install -y docker-ce docker-ce-cli containerd.io docker-compose-plugin

# Run Docker without sudo (logout + login required after this)
sudo usermod -aG docker $USER
newgrp docker

# Verify
docker --version            # Docker version 27.x.x
docker compose version      # Docker Compose version v2.x.x
```

**Amazon Linux 2023:**
```bash
sudo dnf install -y docker
sudo systemctl start docker
sudo systemctl enable docker
sudo usermod -aG docker $USER
newgrp docker

# Install Compose plugin
mkdir -p ~/.docker/cli-plugins
curl -SL https://github.com/docker/compose/releases/latest/download/docker-compose-linux-x86_64 \
  -o ~/.docker/cli-plugins/docker-compose
chmod +x ~/.docker/cli-plugins/docker-compose
```

---

### Step 2 — Clone the Repository

```bash
# SSH into your server
ssh user@your-server-ip

# Clone the repo (adjust URL to your actual remote)
git clone https://your-bitbucket-or-github-url/pg_automation.git /opt/qacopilot
cd /opt/qacopilot/QACopilot
```

> **Important:** The app is inside `pg_automation/QACopilot/`. All commands in this guide run from `QACopilot/`.

---

### Step 3 — Configure Environment (.env)

```bash
# Copy the example file
cp .env.example .env

# Edit with your actual values
nano .env   # or vi .env
```

**Minimum required values for a running server:**

```bash
# ── Jira ───────────────────────────────────────────────────────────────────────
JIRA_EMAIL=your-email@paytmpayments.com
JIRA_TOKEN=your-jira-api-token
JIRA_BASE_URL=https://paytmpayments.atlassian.net

# ── Bitbucket (for scaffold PR creation) ───────────────────────────────────────
BITBUCKET_USERNAME=your-username
BITBUCKET_APP_PASSWORD=your-app-password

# ── LLM Provider (at least one required) ──────────────────────────────────────
ANTHROPIC_API_KEY=sk-ant-...
# OPENAI_API_KEY=sk-...
# GEMINI_API_KEY=...

# ── Orchestrator Security ──────────────────────────────────────────────────────
# Required for DELETE /workflow endpoints
QACOPILOT_ORCHESTRATOR_API_KEY=generate-a-strong-random-key-here

# ── Java scaffold (only needed if scaffold stage is used) ──────────────────────
# PGP_AUTOMATION_ROOT=/opt/pg_automation/pgp_automation

# ── Deployment env vars (docker-compose sets these automatically) ──────────────
# KAFKA_BOOTSTRAP_SERVERS is set to kafka:29092 in docker-compose.yml
# QACOPILOT_DB_PATH is set to /app/data/qacopilot.db in docker-compose.yml
# GIT_CHECKOUT_ROOT is set to /app/repos in docker-compose.yml
# Do NOT set these manually when using docker-compose

# ── Batch + Hardening (Phase E, all optional) ─────────────────────────────────
# LLM_MAX_CONCURRENCY=5          # Max concurrent LLM API calls (default: 5)
# BATCH_BARRIER_TIMEOUT_HOURS=2  # Auto-fail batches stuck in context_building > N hours
# WORKTREE_MAX_AGE_HOURS=6       # Stale git worktree cleanup age threshold
# HOUSEKEEPING_TICK_SECONDS=300  # Housekeeping loop frequency (default: 5 min)
```

> **How to generate a strong API key:**
> ```bash
> python3 -c "import secrets; print(secrets.token_urlsafe(32))"
> ```

---

### Step 4 — Build Docker Images

```bash
cd /opt/qacopilot/QACopilot

# Build the qacopilot image (first time ~2-3 min)
docker compose build

# Verify the image was created
docker images | grep qacopilot
```

---

### Step 5 — Start All Services

```bash
# Start in detached mode (background)
docker compose up -d

# Watch startup logs (Ctrl+C to stop watching, services keep running)
docker compose logs -f
```

**Expected startup sequence:**

```
qacopilot-kafka       | Kafka Server started
qacopilot-orchestrator| QACopilot Orchestrator starting on http://0.0.0.0:8000
qacopilot-orchestrator| INFO:     Application startup complete.
qacopilot-workers     | Kafka: kafka:29092
qacopilot-workers     | Starting 8 worker(s): jira, repo, diff, qa, scaffold, memory, deployment, deployment_manual
qacopilot-workers     |   ✓ jira-worker started
qacopilot-workers     |   ✓ repo-worker started
qacopilot-workers     |   ✓ diff-worker started
qacopilot-workers     |   ✓ qa-worker started
qacopilot-workers     |   ✓ scaffold-worker started
qacopilot-workers     |   ✓ memory-worker started
qacopilot-workers     |   ✓ deployment-worker started
qacopilot-workers     |   ✓ deployment_manual-worker started
qacopilot-workers     | All workers running. Press Ctrl+C to stop.
```

> **Note:** Kafka takes ~30 seconds to be ready. The orchestrator and workers wait for it via the `depends_on: service_healthy` condition.

---

### Step 6 — Verify Health

```bash
# From the server itself
curl http://localhost:8000/health
# → {"status":"ok","version":"2.0.0"}

# From your laptop (replace with your server IP)
curl http://your-server-ip:8000/health

# Check all containers are running
docker compose ps
```

Expected `docker compose ps` output:
```
NAME                      STATUS          PORTS
qacopilot-kafka           Up (healthy)    0.0.0.0:9092->9092/tcp
qacopilot-orchestrator    Up              0.0.0.0:8000->8000/tcp
qacopilot-workers         Up
```

**Swagger UI:** `http://your-server-ip:8000/docs`
**Pipeline UI:** `http://your-server-ip:8000/ui`

---

### Step 7 — Clone Service Repos

Workers need service repos to generate diffs. Clone them into the `repos` volume:

```bash
# Enter the workers container
docker compose exec workers bash

# Inside the container — clone your services
python main.py repo clone merchant-status
python main.py repo clone refund
python main.py repo clone subscription-service
# ... add more as needed

exit
```

These repos are stored in the `repos` named volume (`/app/repos` in the container) and survive container restarts.

**Alternatively**, if you have repos already cloned on the host machine, mount the host directory instead of using the named volume. In `docker-compose.yml`, replace the `repos` volume mount:

```yaml
# In orchestrator and workers services, replace:
- repos:/app/repos
# With:
- /path/to/your/pgRepos:/app/repos:ro
```

And remove `repos:` from the `volumes:` section at the bottom.

---

### Step 8 — Trigger Your First Run

```bash
# From your laptop or the server
curl -X POST http://your-server-ip:8000/workflow \
  -H 'Content-Type: application/json' \
  -d '{
    "jira_id": "PG-2157",
    "service": "merchant-status",
    "llm": "claude"
  }'

# Response:
# {"run_id": "abc123-...", "status": "queued", "mode": "kafka"}

# Poll status
curl http://your-server-ip:8000/workflow/abc123-.../
```

**From the CLI (if you have the venv active locally):**
```bash
QACOPILOT_ORCHESTRATOR_URL=http://your-server-ip:8000 python main.py run PG-2157
```

---

## Option B — Raw Python (No Docker)

Use this if Docker is not available on the server, or for a lightweight single-machine setup.

### Step 1 — Install System Dependencies

```bash
# Ubuntu
sudo apt-get update
sudo apt-get install -y python3.11 python3.11-venv git

# Amazon Linux 2023
sudo dnf install -y python3.11 git
```

### Step 2 — Clone Repo and Create venv

```bash
git clone https://your-bitbucket-url/pg_automation.git /opt/qacopilot
cd /opt/qacopilot/QACopilot

python3.11 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

### Step 3 — Configure .env

Same as Option A, Step 3. Additionally, set Kafka address:

```bash
# In .env — set your Kafka broker address
KAFKA_BOOTSTRAP_SERVERS=localhost:9092

# Or if running Kafka on a separate machine:
KAFKA_BOOTSTRAP_SERVERS=kafka-host.internal:9092
```

### Step 4 — Start Kafka

**Option B1 — Run Kafka via Docker (just the broker):**
```bash
docker run -d \
  --name qacopilot-kafka \
  -p 9092:9092 \
  apache/kafka:3.7.0
```

**Option B2 — Install Kafka natively:**
```bash
# Download Kafka 3.7.0
wget https://downloads.apache.org/kafka/3.7.0/kafka_2.13-3.7.0.tgz
tar -xzf kafka_2.13-3.7.0.tgz
cd kafka_2.13-3.7.0

# Format storage (KRaft mode — one time)
KAFKA_CLUSTER_ID=$(./bin/kafka-storage.sh random-uuid)
./bin/kafka-storage.sh format -t "$KAFKA_CLUSTER_ID" -c config/kraft/server.properties

# Start broker
./bin/kafka-server-start.sh config/kraft/server.properties &
```

Verify Kafka is up:
```bash
sleep 10
# For Docker Kafka:
docker logs qacopilot-kafka 2>&1 | grep "started"
# For native:
cat /tmp/kraft-combined-logs/server.log | grep "started"
```

### Step 5 — Enable Kafka in Config

```bash
# Edit configs/kafka.yaml
# Set: enabled: true
# broker.bootstrap_servers is read from KAFKA_BOOTSTRAP_SERVERS env var
sed -i 's/enabled: false/enabled: true/' configs/kafka.yaml
```

Or manually:
```yaml
# configs/kafka.yaml — change this line:
enabled: true
```

### Step 6 — Start Workers and Orchestrator

Use 2 terminals (or systemd — see Systemd section below):

**Terminal 1 — Workers:**
```bash
cd /opt/qacopilot/QACopilot
source .venv/bin/activate
python main.py workers start
```

**Terminal 2 — Orchestrator:**
```bash
cd /opt/qacopilot/QACopilot
source .venv/bin/activate
python main.py serve --host 0.0.0.0 --port 8000
```

Verify:
```bash
curl http://localhost:8000/health
```

---

## Running as a Persistent Service (systemd)

For servers that must survive reboots without Docker.

### Orchestrator Service

```bash
sudo tee /etc/systemd/system/qacopilot-orchestrator.service > /dev/null <<EOF
[Unit]
Description=QACopilot Orchestrator
After=network.target

[Service]
Type=simple
User=$(whoami)
WorkingDirectory=/opt/qacopilot/QACopilot
EnvironmentFile=/opt/qacopilot/QACopilot/.env
ExecStart=/opt/qacopilot/QACopilot/.venv/bin/python main.py serve --host 0.0.0.0 --port 8000
Restart=on-failure
RestartSec=10

[Install]
WantedBy=multi-user.target
EOF
```

### Workers Service

```bash
sudo tee /etc/systemd/system/qacopilot-workers.service > /dev/null <<EOF
[Unit]
Description=QACopilot Workers
After=network.target qacopilot-orchestrator.service

[Service]
Type=simple
User=$(whoami)
WorkingDirectory=/opt/qacopilot/QACopilot
EnvironmentFile=/opt/qacopilot/QACopilot/.env
ExecStart=/opt/qacopilot/QACopilot/.venv/bin/python main.py workers start
Restart=on-failure
RestartSec=15

[Install]
WantedBy=multi-user.target
EOF
```

### Enable and Start

```bash
sudo systemctl daemon-reload

sudo systemctl enable qacopilot-orchestrator qacopilot-workers
sudo systemctl start qacopilot-orchestrator qacopilot-workers

# Check status
sudo systemctl status qacopilot-orchestrator
sudo systemctl status qacopilot-workers

# View logs
sudo journalctl -u qacopilot-orchestrator -f
sudo journalctl -u qacopilot-workers -f
```

---

## Day-to-Day Operations

### Docker Compose

```bash
# View live logs (all services)
docker compose logs -f

# View logs for one service
docker compose logs -f orchestrator
docker compose logs -f workers
docker compose logs -f kafka

# Restart a specific service
docker compose restart workers
docker compose restart orchestrator

# Stop everything (data is preserved in volumes)
docker compose down

# Full cleanup including volumes (CAUTION: deletes all run data and repos)
docker compose down -v

# Update after code changes
git pull
docker compose build
docker compose up -d
```

### Check Pipeline State

```bash
# List recent runs
curl http://your-server-ip:8000/workflow?limit=10 | python3 -m json.tool

# Get specific run details
curl http://your-server-ip:8000/workflow/<run_id>

# Get stage events for a run
curl http://your-server-ip:8000/workflow/<run_id>/events

# View DLQ (dead-letter failed events)
curl http://your-server-ip:8000/dlq
```

### Delete a Stale Run (Requires API Key)

```bash
# Delete by run_id
curl -X DELETE http://your-server-ip:8000/workflow/<run_id> \
  -H "Authorization: Bearer your-api-key"

# Delete the last run
curl -X POST http://your-server-ip:8000/workflow/delete \
  -H "Authorization: Bearer your-api-key" \
  -H "Content-Type: application/json" \
  -d '{"delete_last": true}'
```

### Retry a Failed Run

```bash
curl -X POST http://your-server-ip:8000/workflow/<run_id>/retry
# → {"run_id": "...", "status": "queued", "mode": "kafka"}
```

---

## Troubleshooting

### Kafka Not Ready — Workers Crash on Startup

**Symptom:** `workers` container exits immediately with `Connection refused` to Kafka.

**Cause:** Kafka takes ~30s to initialize. The `service_healthy` condition waits for Kafka's healthcheck, but the first pull can be slow.

**Fix:**
```bash
# Check if Kafka is healthy
docker compose ps kafka
# If status is "starting" — wait 30-60 more seconds, then:
docker compose restart workers
```

### `bootstrap_servers` Still Shows 127.0.0.1 in Logs

**Symptom:** Workers log `Kafka: 127.0.0.1:9092` instead of `kafka:29092`.

**Cause:** `KAFKA_BOOTSTRAP_SERVERS` env var not being picked up — likely `.env` file missing or wrong path.

**Fix:**
```bash
# Verify env is loaded in the container
docker compose exec workers env | grep KAFKA
# Should show: KAFKA_BOOTSTRAP_SERVERS=kafka:29092
```

### Orchestrator API Returns 503 on Delete Endpoints

**Symptom:** `DELETE /workflow/<id>` returns 503.

**Fix:** Check `QACOPILOT_ORCHESTRATOR_API_KEY` is set in `.env`. Missing key → 403 (not 503). If you see 503, check if the orchestrator itself is crashing.

### DB Lost After Container Restart

**Symptom:** `GET /workflow` returns empty list after restart.

**Cause:** The `qacopilot-data` volume is not mounted, or `QACOPILOT_DB_PATH` is pointing to a non-volume path inside the container.

**Fix:**
```bash
# Check volume is mounted
docker compose exec orchestrator ls /app/data/
# Should show: qacopilot.db

# Check env var
docker compose exec orchestrator env | grep DB_PATH
# Should show: QACOPILOT_DB_PATH=/app/data/qacopilot.db
```

### Service Repo Not Found — Diff Stage Fails

**Symptom:** DiffWorker logs `FileNotFoundError: /app/repos/merchant-status not found`.

**Fix:**
```bash
docker compose exec workers python main.py repo clone merchant-status
```

Or mount host repos directly (see Step 7 under Option A).

### Workers Start But Jobs Stuck in `queued`

**Symptom:** Run is created, status stays `queued` forever, no worker picks it up.

**Cause:** Kafka topic not yet created, or workers are subscribed to wrong topic name.

**Fix:**
```bash
# Check worker logs for subscription confirmation
docker compose logs workers | grep "subscribed\|topic"

# Verify Kafka topics exist
docker compose exec kafka /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 --list | grep qacopilot
```

If topics are missing, they're created automatically when the first message is produced. Trigger a test run and check again after 5-10 seconds.

### `PGP_AUTOMATION_ROOT` Error — Scaffold Stage Fails

**Symptom:** Scaffold worker logs `FileNotFoundError: Could not resolve pgp_automation root`.

**Fix:** The Java Maven module needs to be accessible. Either:

1. Mount it into the workers container:
   ```yaml
   # In docker-compose.yml workers.volumes:
   - /path/to/pgp_automation:/app/pgp_automation:ro
   ```
   And set in `.env`:
   ```
   PGP_AUTOMATION_ROOT=/app/pgp_automation
   ```

2. Or skip scaffold on this server by not passing `full: true` in workflow requests. Scaffold only runs when `full=true`.

---

## Data Locations (Docker Compose)

| Data | Volume | Container Path |
|------|--------|---------------|
| SQLite DB | `qacopilot-data` | `/app/data/qacopilot.db` |
| Run artifacts (JSON) | `qacopilot-outputs` | `/app/outputs/runs/<run_id>/` |
| Service memory files | `qacopilot-memory` | `/app/memory/<service>.md` |
| Service repo clones | `repos` | `/app/repos/<service>/` |

**Backup volumes:**
```bash
# Backup SQLite DB
docker compose exec orchestrator sqlite3 /app/data/qacopilot.db ".backup '/app/data/qacopilot.backup.db'"
docker compose cp orchestrator:/app/data/qacopilot.backup.db ./qacopilot.backup.db

# Backup outputs
docker run --rm \
  -v qacopilot-outputs:/data \
  -v $(pwd):/backup \
  alpine tar czf /backup/qacopilot-outputs-$(date +%Y%m%d).tar.gz /data
```

---

## Quick Reference Card

```
Start:       docker compose up -d
Stop:        docker compose down
Logs:        docker compose logs -f [orchestrator|workers|kafka]
Health:      curl http://localhost:8000/health

Single run:  curl -X POST http://localhost:8000/workflow \
               -H 'Content-Type: application/json' \
               -d '{"jira_id":"PG-XXX","service":"merchant-status"}'

Batch run:   curl -X POST http://localhost:8000/batch \
               -H 'Content-Type: application/json' \
               -d '{"jira_ids":["PG-1","PG-2","PG-3"],"on_context_failure":"best_effort"}'

Retry batch: curl -X POST http://localhost:8000/batch/<batch_id>/retry

Status:      curl http://localhost:8000/workflow/<run_id>
Batch:       curl http://localhost:8000/batch/<batch_id>

UI:          http://your-server-ip:8000/ui          (runs + batches)
Docs:        http://your-server-ip:8000/docs
Update:      git pull && docker compose build && docker compose up -d
```

**Phase E env vars (add to `.env` to tune):**
```bash
LLM_MAX_CONCURRENCY=5          # cap concurrent LLM calls (default 5)
BATCH_BARRIER_TIMEOUT_HOURS=2  # fail stuck batches after N hours (default 2)
WORKTREE_MAX_AGE_HOURS=6       # clean up orphan worktrees after N hours (default 6)
HOUSEKEEPING_TICK_SECONDS=300  # housekeeping loop frequency in seconds (default 300)
```
