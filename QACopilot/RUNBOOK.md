# QACopilot + JenkinsMCP — New Environment Setup Runbook

## Prerequisites

| Tool | Version | Check |
|------|---------|-------|
| Python | 3.11+ | `python --version` |
| Node.js | 18+ | `node --version` |
| Docker | any | `docker --version` |
| Git | any | `git --version` |
| Java | 11+ | `java -version` (for pgp_automation build) |
| Maven | 3.x | `mvn --version` |

---

## Step 1 — Clone Repos

```bash
# QACopilot (this repo)
cd ~/pg_automation   # or wherever you keep it
git clone <qacopilot-repo-url>

# JenkinsMCP
cd ~/pg_automation
git clone <jenkinsmcp-repo-url> jenkinsmcp

# pgp_automation (test project — needed for scaffold)
mkdir -p ~/pgRepos
cd ~/pgRepos
# clone via ssh (Bitbucket)
git clone git@bitbucket.org:ppslteam/pgp_automation.git
cd pgp_automation && git checkout sdlc_automation_branch
# Note (2026-07-01): the actual branch name in configs/integrations.yaml at time of writing
# is "upipsp_auto_branch", not "sdlc_automation_branch". Check configs/integrations.yaml
# (pgp_automation.base_branch) and update Step 5a accordingly for your setup.

# Service repos (clone only what you need)
# git clone git@bitbucket.org:ppslteam/instaproxy.git ~/pgRepos/instaproxy
# git clone git@bitbucket.org:ppslteam/theia.git      ~/pgRepos/theia
# git clone git@bitbucket.org:ppslteam/merchant_status.git ~/pgRepos/merchant_status
# etc. — see configs/services.yaml for all repo URLs

# Automation repos (sibling to QACopilot under pg_automation — see configs/automation_repos.yaml)
cd ~/pg_automation
git clone git@bitbucket.org:ppslteam/promotions-automation-suite.git   # promo (Java 21)
git clone git@bitbucket.org:ppslteam/promotions-client.git             # promo-web (Java 21)
git clone git@bitbucket.org:ppslteam/pg2_settlements_automation.git    # ads, aps, settlement, sts (Java 8)
git clone git@bitbucket.org:ppslteam/aoa-automation-qa.git           # ats, avs (Java 11)
cd aoa-automation-qa && git checkout EMI-QA-MASTER

# After cloning a new automation repo, incrementally index affected services (no full reindex):
# cd ~/pg_automation/QACopilot
# python main.py skill index ads --examples
# python main.py skill index aps settlement sts ats avs --examples   # one service per invocation

# Config property repos
git clone git@bitbucket.org:ppslteam/resources_qa.git ~/pgRepos/resources_qa
git clone git@bitbucket.org:ppslteam/middleware_pgp_qa.git ~/pgRepos/middleware_pgp_qa
git clone git@bitbucket.org:paytmteam/config-resource-server.git ~/pgRepos/config-resource-server
```

---

## Step 2 — QACopilot Python Setup

```bash
cd ~/pg_automation/QACopilot

# Create venv
python -m venv .venv
source .venv/bin/activate      # Linux/Mac
# .venv\Scripts\activate       # Windows

# Install all dependencies
pip install -r requirements.txt
```

---

## Step 3 — JenkinsMCP Python Setup

```bash
cd ~/pg_automation/jenkinsmcp/jenkins-agent

python -m venv venv
source venv/bin/activate

pip install -r requirements.txt
```

---

## Step 4 — Configure .env Files

### 4a. QACopilot/.env

```bash
# No .env.example ships in this repo (confirmed 2026-07-01 — file does not exist).
# Create .env from scratch:
touch ~/pg_automation/QACopilot/.env
# then add the keys listed below.
```

Required keys in `QACopilot/.env`:

```env
# ── Jira ─────────────────────────────────────────────────────────
JIRA_EMAIL=you@paytmpayments.com
JIRA_TOKEN=<your-jira-api-token>
JIRA_BASE_URL=https://paytmpayments.atlassian.net

# ── Bitbucket ─────────────────────────────────────────────────────
BITBUCKET_USERNAME=you@paytmpayments.com
BITBUCKET_APP_PASSWORD=<your-bitbucket-app-password>
# Note: BITBUCKET_WORKSPACE is NOT a recognised env var in the code (corrected 2026-07-01).
# Verified platform/qacopilot/core/bitbucket_client.py — only BITBUCKET_USERNAME and
# BITBUCKET_APP_PASSWORD are read via os.getenv(). Workspace is auto-derived from the
# git remote URL of pgp_automation at PR-creation time. Remove BITBUCKET_WORKSPACE from .env.

# ── LLM providers (install at least one) ─────────────────────────
ANTHROPIC_API_KEY=<key>        # for claude
# OPENAI_API_KEY=<key>         # for openai
# GEMINI_API_KEY=<key>         # for gemini
GEMINI_MODEL=gemini-2.5-flash-lite

# ── pgp_automation paths ──────────────────────────────────────────
PGP_AUTOMATION_ROOT=/Users/<you>/pgRepos/pgp_automation   # absolute path
# PGP_AUTOMATION_BASE_BRANCH=sdlc_automation_branch       # override integrations.yaml

# ── Elasticsearch ─────────────────────────────────────────────────
QACOPILOT_ES_HOST=localhost:9200
QACOPILOT_RETRIEVAL_ENABLED=true
QACOPILOT_RETRIEVAL_COMPILE_REPAIR_ENABLED=true
QACOPILOT_RETRIEVAL_JAVA_API_ENABLED=true
QACOPILOT_RETRIEVAL_COOKBOOK_ENABLED=true
QACOPILOT_RETRIEVAL_EXAMPLES_ENABLED=true
QACOPILOT_RETRIEVAL_PROVIDER_ENABLED=true
QACOPILOT_RETRIEVAL_COVERAGE_ENABLED=true

# Embedding model (since 2026-06-24 — see docs/ES_Indexing_Rulebook.md §6)
QACOPILOT_EMBEDDING_MODEL=jinaai/jina-embeddings-v2-base-code
HF_HUB_OFFLINE=1             # flip to 0 only for first-time model download (Step 8), restore to 1 after
TRANSFORMERS_OFFLINE=1       # same
REQUESTS_CA_BUNDLE=/etc/ssl/cert.pem
SSL_CERT_FILE=/etc/ssl/cert.pem

# ── Poller config ─────────────────────────────────────────────────
POLLER_TASK_ASSIGNEE=you@paytmpayments.com
POLLER_EPIC_ASSIGNEE=deepak7.verma@paytmpayments.com
POLLER_ENV=ite                 # deployment environment: ite | qa8 | qa12 etc.

# ── Orchestrator security ─────────────────────────────────────────
QACOPILOT_ORCHESTRATOR_API_KEY=<generate-random-64-char-string>

# ── JenkinsMCP path ───────────────────────────────────────────────
JENKINSMCP_ROOT=../jenkinsmcp
```

### 4b. JenkinsMCP/.env

```bash
# Create: ~/pg_automation/jenkinsmcp/jenkins-agent/.env
```

```env
JENKINS_URL=https://your-jenkins.paytmpayments.com
JENKINS_USER=your.email@paytmpayments.com
JENKINS_API_TOKEN=<jenkins-api-token>
GEMINI_API_KEY=<key>                   # if using gemini for jenkins agent
GEMINI_MODEL=gemini-2.5-flash-lite
ALLOWED_JOBS=PGP_OnDemand_Regression,Preprod-BnR
PROTECTED_JOBS=
MAX_TRIGGERS_PER_MINUTE=10
AWS_ACCOUNT_ID=929265682896
```

---

## Step 5 — Update Config Files

### 5a. `QACopilot/configs/integrations.yaml`

```yaml
pgp_automation:
  root: ~/pgRepos/pgp_automation          # ← update to your path
  base_branch: sdlc_automation_branch     # ← update if different
  # Note (2026-07-01): actual value in this repo is currently "upipsp_auto_branch"
  # (verified from configs/integrations.yaml). "sdlc_automation_branch" shown here
  # is the documented default for fresh setups; adjust to your team's branch convention.

git:
  checkout_root: ~/pgRepos               # ← where service repos are cloned
```

### 5b. `QACopilot/configs/jenkins.yaml`

```yaml
jenkinsmcp:
  root: "../JenkinMCP"          # ← path to JenkinsMCP relative to QACopilot/
  # Note (2026-07-01): actual value in configs/jenkins.yaml is "../JenkinMCP" (capital M, capital C).
  # Updated from "../jenkinsmcp" (all-lowercase) to match the real file. Case matters on Linux.

jenkins:
  default_environment: "ite"             # ← your default env
  # (The real jenkins.yaml has many more fields — only the fields you'd customise
  #  for a new environment are shown here; leave all others at their defaults.)
```

### 5c. `QACopilot/configs/services.yaml`

Update `local_path` for any services you've cloned to a different location.

---

## Step 6 — Start Kafka (Docker)

```bash
# Start Kafka container
docker run -d --name qacopilot-kafka \
  -p 9092:9092 \
  apache/kafka:3.7.0

# Verify
docker ps | grep kafka

# Create all Kafka topics
cd ~/pg_automation/QACopilot
source .venv/bin/activate
python main.py workers init-topics
```

---

## Step 7 — Start Elasticsearch (Docker)

```bash
docker run -d --name qacopilot-elasticsearch \
  -p 9200:9200 \
  -e "discovery.type=single-node" \
  -e "xpack.security.enabled=false" \
  docker.elastic.co/elasticsearch/elasticsearch:8.13.0

# Verify
curl http://localhost:9200
```

---

## Step 8 — Index Skills into Elasticsearch

> **First time only:** the embedding model (`jinaai/jina-embeddings-v2-base-code`, ~330M params)
> downloads from Hugging Face on first use. Temporarily set `HF_HUB_OFFLINE=0` and
> `TRANSFORMERS_OFFLINE=0` in `.env` before this step, then restore both to `1` once indexing
> completes (model is cached under `~/.cache/huggingface` — no network needed after that).
> If you're behind a corporate proxy (Zscaler etc.) and see `SSL: CERTIFICATE_VERIFY_FAILED`,
> see Troubleshooting below — `requirements.txt` already includes `pip-system-certs` for this.

```bash
cd ~/pg_automation/QACopilot
source .venv/bin/activate

# Index all skills — current count is 28 (corrected 2026-07-01; was "19").
# Verified: ls skills/services/*/ | wc -l = 28 (excluding _template/_shared).
# The number grows as new services are onboarded.
python main.py skill index --all

# Verify
python main.py skill retrieval-stats
```

> **Recommended — use `reindex --all --full` instead of manual KIL steps:**
>
> ```bash
> # Complete rebuild: skill + java_api + examples + KIL + service_code
> # Preserves runtime-learned repair_patterns (add --wipe-repair-patterns after embedding model change)
> python main.py skill reindex --all --full
> ```
>
> **Important — plain `skill reindex --all` does NOT cover KIL or service code.**
> Confirmed 2026-06-29: per-service skill indexing (above) and the Phase 1/3/7 knowledge layer
> are indexed by **separate commands** unless you use `--full`. Skipping these leaves
> `java_api_chunks` without framework method contracts, `example_testcases` without golden
> test examples, `coverage_graph` without business-invariant coverage, and
> `service_code_chunks` empty — all silently empty, no error. Manual alternative:
>
> ```bash
> # Phase 1 — framework knowledge (knowledge/framework/*.yaml already in git — no re-scan needed)
> python main.py skill index-framework
>
> # Phase 3 — approved golden test examples (run_id=golden_v1)
> python main.py skill index-golden-tests
>
> # Phase 7 — business-invariant coverage ontology
> python main.py knowledge build-coverage
>
> # Phase 2 — microservice method bodies (requires repo on disk per configs/services.yaml)
> python main.py skill index-service-code refund-service --replace
> python main.py skill index-service-code --all
> ```
>
> Reference: `docs/KIL_Phase1_to_Phase4.md`, `new_doc/Phase2_Implementation_Spec.md`.
> Re-run KIL + service_code any time `skill reindex --all` is used without `--full`.

---

## Step 8c — Index microservice source code (Phase 2)

Indexes **actual microservice repos** (`configs/services.yaml` → `local_path`), **not** skill folders or automation tests.

**Prerequisite:** Service repo cloned on disk (e.g. `~/pgRepos/refund-service` for `refund-service`).

**Env:** `QACOPILOT_RETRIEVAL_SERVICE_CODE_ENABLED=true` (in `.env` with master `QACOPILOT_RETRIEVAL_ENABLED=true`).

```bash
cd ~/pg_automation/QACopilot

# Full index — one service (slow: ~32k methods × Jina embed ≈ 1–2 hours for refund-service)
.venv/bin/python main.py skill index-service-code refund-service --replace

# Incremental — only git-changed .java files vs base_branch in services.yaml
.venv/bin/python main.py skill index-service-code refund-service --incremental

# All services whose local_path repo exists on disk
.venv/bin/python main.py skill index-service-code --all

# Verify
.venv/bin/python main.py skill retrieval-stats
curl -s http://localhost:9200/qacopilot.service_code_chunks/_count
```

| Command arg | Indexes from |
|---|---|
| `refund-service` | `~/pgRepos/refund-service` (microservice Java) |
| `skill index refund-service` | `skills/services/refund-service/` + automation repo (different pipeline) |

> **Note:** Full `--replace` on large repos is long-running — do not interrupt. Partial index (~6k/32k chunks) still retrieves but misses most methods.
>
> **After plain `skill reindex --all`:** service_code is **empty** unless you use `reindex --all --full` or re-run `index-service-code` manually.

Reference: `new_doc/Phase2_Implementation_Spec.md`, `docs/ES_Indexing_Rulebook.md` §1.

---

## Step 8b — Embedding A/B eval (optional)

Compare production Jina retrieval vs MiniLM baseline on 10 representative Jira tickets.
Used to validate Phase 1 embedding migration; safe to re-run anytime.

**Prerequisites:** Step 7 (Elasticsearch up), Step 4 (Jira credentials in `.env`).

```bash
cd ~/pg_automation/QACopilot
.venv/bin/python scripts/embedding_ab_eval.py
```

Custom tickets:

```bash
cd ~/pg_automation/QACopilot
.venv/bin/python scripts/embedding_ab_eval.py --tickets PG-4737 PG-7202 PG-9728
```

Output: timestamped JSON + markdown under `outputs/embedding_ab_eval/` (gitignored).
Default ticket list and methodology: `new_doc/Phase1_Loose_Ends_2026-07-05.md`.

---

## Step 9 — Build Frontend

```bash
cd ~/pg_automation/QACopilot/frontend
npm install

# Build (use vite directly — tsc may fail on some setups)
node node_modules/vite/bin/vite.js build

# If above fails, try:
npm run build
```

---

## Step 9b — Install Cursor LLM Bridge

Required for the `cursor_auto` LLM provider (used as fallback in the chain).

```bash
cd ~/pg_automation/QACopilot

# Install @cursor/sdk + dependencies
npm install

# Verify SDK import works
node -e "import('@cursor/sdk').then(() => console.log('✓ @cursor/sdk OK')).catch(e => console.log('✗', e.message))"

# Verify bridge script syntax
node --check scripts/cursor_llm_prompt.mjs && echo "✓ bridge script syntax OK"

# Build Node CA bundle (required on Zscaler/corporate network)
bash scripts/ensure_node_ca_bundle.sh && echo "✓ CA bundle ready"
```

> **Note:** `npm install` must be run from `QACopilot/` root (not `frontend/`). The `@cursor/sdk` package lives here, not in the frontend.
>
> If `ensure_node_ca_bundle.sh` fails (no Zscaler cert found), set `SSL_CERT_FILE` or `REQUESTS_CA_BUNDLE` in `.env` pointing to your system CA bundle.

---

## Step 10 — Start Workers + Orchestrator

```bash
cd ~/pg_automation/QACopilot
source .venv/bin/activate

# Start all 17 Kafka workers (background)
# [corrected 2026-07-01 — was "16"; actual _WORKER_MAP in commands/workers_cmd.py has 17 keys]
nohup python main.py workers start > /tmp/qacopilot_workers.log 2>&1 &

# Verify all workers started
grep "✓.*worker started" /tmp/qacopilot_workers.log

# Start orchestrator API (background)
nohup python main.py serve > /tmp/qacopilot_serve.log 2>&1 &

# Verify
curl http://localhost:8000/health
```

Expected workers (17 total — verified programmatically via `python3 -c "import ast; ..."`
against `_WORKER_MAP` in `commands/workers_cmd.py`, 2026-07-01):
```
jira, repo, diff, qa, context_barrier, scaffold, memory,
deployment, deployment_manual, retrieval, design_doc,
pr_merge_wait, config_pr, config_pr_merge_wait,
deployment_verification, regression_trigger, jira_completion
```

---

## Step 11 — Start JenkinsMCP Server

```bash
cd ~/pg_automation/jenkinsmcp/jenkins-agent
source venv/bin/activate

# Start MCP server (background)
nohup python server.py > /tmp/jenkinsmcp.log 2>&1 &

# Verify
tail -5 /tmp/jenkinsmcp.log
```

---

## Step 12 — Verify End-to-End

```bash
cd ~/pg_automation/QACopilot
source .venv/bin/activate

# Test Jira connection
python main.py jira analyze PG-1234 --llm claude

# Test full pipeline (dry run — no LLM call)
python main.py run PG-1234 --dry-run

# Full run
python main.py run PG-1234 --full --llm claude
```

> **Known, confirmed behavior — first retrieval call is slow (~5-6s), not a bug.** The embedding
> model is lazy-loaded on first use, not at worker startup. The very first ticket processed after
> `workers start` will take longer on its retrieval step, and in rare cases may get a sparser
> cookbook/java_api context if the model load races a retrieval timeout. Every ticket after the
> first is fast (~100-300ms). If this matters for your workflow, run a throwaway warm-up query
> right after Step 10:
> ```bash
> .venv/bin/python -c "import sys; sys.path.insert(0,'platform'); from qacopilot.retrieval.embedder import embed; embed('warmup')"
> ```

---

## Step 13 — Start Poller (optional — for automated pickup)

```bash
cd ~/pg_automation/QACopilot/orchestrator

nohup python poller.py > /tmp/qacopilot_poller.log 2>&1 &

# Verify polling started
tail -20 /tmp/qacopilot_poller.log
```

---

## Docker Compose Alternative (Steps 6+7)

If you prefer docker-compose:

```bash
cd ~/pg_automation/QACopilot
docker compose up -d elasticsearch kafka
```

---

## Process Management — Daily Use

```bash
# Stop everything
kill $(ps aux | grep "main.py workers\|main.py serve\|poller.py\|server.py" | grep -v grep | awk '{print $2}')

# Restart workers + serve
cd ~/pg_automation/QACopilot && source .venv/bin/activate
nohup python main.py workers start > /tmp/qacopilot_workers.log 2>&1 &
nohup python main.py serve > /tmp/qacopilot_serve.log 2>&1 &

# Purge and recreate Kafka topics (if stuck/corrupted)
# 1. stop workers
# 2. delete topics via kafka container
# 3. python main.py workers init-topics
# 4. restart workers

# Check status
curl http://localhost:8000/health
docker ps
```

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| `workers init-topics` fails | Docker kafka not running — `docker start qacopilot-kafka` |
| ES connection refused | `docker start qacopilot-elasticsearch` |
| `JENKINSMCP_ROOT` error | Set `JENKINSMCP_ROOT` in `.env` or `jenkinsmcp.root` in `jenkins.yaml` |
| `tsc -b` fails on build | Use `node node_modules/vite/bin/vite.js build` directly |
| Worker stuck on qa_plan | LLM taking time — check `/tmp/qacopilot_workers.log`; cancel run if needed |
| Config PR git push fails | Check SSH key is added to Bitbucket account for `ppslteam` + `paytmteam` |
| `PGP_AUTOMATION_ROOT` missing | Set in `.env` or `integrations.yaml → pgp_automation.root` |
| `SSL: CERTIFICATE_VERIFY_FAILED` on first embedding model download | Corporate proxy (Zscaler) intercepts TLS; `certifi`'s bundled CAs don't trust it even though `curl`/OS does. Confirm `pip-system-certs` is installed (`pip install -r requirements.txt` should pull it in) — it patches Python to use the macOS Keychain instead. |
| `ImportError: cannot import name 'find_pruneable_heads_and_indices'` | `transformers` v5 installed — Jina's embedding model requires `transformers>=4.52,<5`. Run `pip install "transformers>=4.52,<5"` in the venv. |
