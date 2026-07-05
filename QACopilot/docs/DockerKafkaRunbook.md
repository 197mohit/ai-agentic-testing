# Docker + Kafka Setup Runbook

_Tested on: macOS (Apple Silicon / aarch64) — 2026-05-02_
_Colima: 0.10.1 | Docker CLI: 29.4.2 | Kafka: apache/kafka:3.7.0_

Yeh runbook kisi bhi machine pe independently run ho sakta hai — corporate network ke saath bhi.

---

## Prerequisites

- macOS (Intel ya Apple Silicon dono pe kaam karta hai)
- Homebrew installed (`/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"`)
- Internet access (corporate proxy ke through bhi)

---

## Step 1 — Colima aur Docker CLI Install karo

Docker Desktop ki jagah **Colima** use karo — no sudo, no GUI, lightweight.

```bash
brew install colima docker
```

Verify:
```bash
colima --version    # colima version 0.10.1
docker --version    # Docker version 29.4.2
```

> **Docker Desktop kyun nahi?**
> Docker Desktop install karne ke liye `/usr/local/cli-plugins` banana padta hai jisme `sudo` chahiye.
> Terminal se non-interactively nahi ho sakta. Colima iska clean alternative hai.

---

## Step 2 — Colima Start karo

```bash
colima start
```

Expected output (last lines):
```
time="..." level=info msg="provisioning ..." context=docker
time="..." level=info msg="starting ..." context=docker
time="..." level=info msg=done
```

Status check:
```bash
colima list
# PROFILE   STATUS    ARCH      CPUS   MEMORY   DISK     RUNTIME   ADDRESS
# default   Running   aarch64   2      2GiB     100GiB   docker
```

Docker verify:
```bash
docker ps
# CONTAINER ID   IMAGE   COMMAND   CREATED   STATUS   PORTS   NAMES
# (empty — koi container nahi abhi)
```

> **Agar Colima already running hai:**
> ```bash
> colima stop && colima start
> ```

---

## Step 3 — Corporate CA Certificate Fix (Corporate Network pe mandatory)

Corporate networks mein SSL inspection hoti hai — Docker daemon ka Colima VM docker.io registry ka certificate verify nahi kar pata.
**Yeh step skip karo agar corporate network nahi hai.**

### 3a — macOS System CA Export karo

```bash
security export -t certs -f pemseq -k /Library/Keychains/System.keychain 2>/dev/null > /tmp/system-cas.pem
wc -l /tmp/system-cas.pem    # kuch lines honi chahiye (>100)
```

### 3b — CA Certs Colima VM mein copy karo

```bash
colima ssh -- sudo sh -c 'mkdir -p /usr/local/share/ca-certificates'
cat /tmp/system-cas.pem | colima ssh -- sudo tee /usr/local/share/ca-certificates/corporate.crt > /dev/null
colima ssh -- sudo update-ca-certificates
```

Expected output:
```
Updating certificates in /etc/ssl/certs...
1 added, 0 removed; done.
Running hooks in /etc/ca-certificates/update.d...
done.
```

### 3c — Docker Daemon Restart karo (Colima ke andar)

```bash
colima ssh -- sudo systemctl restart docker
sleep 3
echo "Docker restarted"
```

### 3d — Verify karo ki TLS ab kaam karta hai

```bash
docker pull hello-world 2>&1 | grep -E "Pull complete|Error"
# "Pull complete" dikhna chahiye, "Error" nahi
```

---

## Step 4 — Kafka Image Pull karo

```bash
docker pull apache/kafka:3.7.0
```

Expected output:
```
3.7.0: Pulling from apache/kafka
...
Status: Downloaded newer image for apache/kafka:3.7.0
docker.io/apache/kafka:3.7.0
```

> Pehli baar ~500MB download hoga. Ek baar pull hone ke baad cached rehta hai.

---

## Step 5 — Kafka Container Start karo

```bash
docker run -d \
  --name qacopilot-kafka \
  -p 9092:9092 \
  apache/kafka:3.7.0
```

Container running hai verify karo:
```bash
docker ps
# CONTAINER ID   IMAGE                PORTS                    NAMES
# a946ab3433e5   apache/kafka:3.7.0   0.0.0.0:9092->9092/tcp   qacopilot-kafka
```

Kafka startup logs check karo:
```bash
sleep 8 && docker logs qacopilot-kafka 2>&1 | grep -E "started|ERROR" | tail -5
# "[KafkaRaftServer nodeId=1] Kafka Server started" dikhna chahiye
```

---

## Step 6 — Kafka Enable karo (QACopilot config)

`QACopilot/configs/kafka.yaml` mein:

```yaml
enabled: true    # false → true
```

```bash
# Ya sed se seedha change karo
sed -i '' 's/enabled: false/enabled: true/' /path/to/QACopilot/configs/kafka.yaml
```

Verify:
```bash
cd /path/to/QACopilot && source .venv/bin/activate
python -c "
import sys; sys.path.insert(0, 'platform')
from qacopilot.core.kafka_config import is_kafka_enabled, get_bootstrap_servers
print('Kafka enabled:', is_kafka_enabled())
print('Broker:', get_bootstrap_servers())
from confluent_kafka import Producer
p = Producer({'bootstrap.servers': 'localhost:9092', 'socket.timeout.ms': 3000})
p.flush(timeout=3)
print('Producer connected OK')
"
```

Expected:
```
Kafka enabled: True
Broker: localhost:9092
Producer connected OK
```

---

## Step 7 — Workers Topic Chain Verify karo

```bash
python main.py workers list
```

Expected:
```
Available workers:

  jira      qacopilot.workflow.requested             → qacopilot.jira.fetched
  repo      qacopilot.jira.fetched                   → qacopilot.repo.ready
  diff      qacopilot.repo.ready                     → qacopilot.diff.done
  qa        qacopilot.diff.done                      → qacopilot.qa.plan.done
  memory    qacopilot.qa.plan.done                   → qacopilot.memory.updated

Kafka enabled: yes
```

---

## Step 8 — Full Stack Chalao (3 Terminals)

### Terminal 1 — Kafka Workers

```bash
cd /path/to/QACopilot && source .venv/bin/activate
python main.py workers start
```

Expected:
```
Kafka: localhost:9092
Starting 5 worker(s): jira, repo, diff, qa, memory

  ✓ jira-worker started
  ✓ repo-worker started
  ✓ diff-worker started
  ✓ qa-worker started
  ✓ memory-worker started

All workers running. Press Ctrl+C to stop.
```

### Terminal 2 — Orchestrator

```bash
cd /path/to/QACopilot && source .venv/bin/activate
python main.py serve
```

Expected:
```
QACopilot Orchestrator starting on http://127.0.0.1:8000
API docs:  http://127.0.0.1:8000/docs
DB:        outputs/qacopilot.db
INFO: Application startup complete.
```

### Terminal 3 — Pipeline Run

```bash
cd /path/to/QACopilot && source .venv/bin/activate
python main.py run PG-4737
# Scaffold + compile tuning (orchestrator/Kafka only — --full ke saath):
python main.py run PG-4737 --full --max-repair-attempts 2
python main.py run PG-4737 --full --no-compile-gate
```

Expected (Kafka mode mein, **`--full`** — scaffold stage dikhega):
```
Orchestrator detected at http://127.0.0.1:8000 — routing via server

Run ID:    <uuid>
Artifacts: outputs/runs/<uuid>/

  [jira] running...
       ✓  jira — completed
       ✓  repo — completed
       ✓  diff — completed (ya failed agar repo clone nahi)
       ✓  qa_plan — completed
       ✓  scaffold — completed
       ✓  memory — completed

Done. Run artifacts: outputs/runs/<uuid>/
```

`POST /workflow` response mein `"mode": "kafka"` dikhega (direct nahi). Body mein optional: **`"max_repair_attempts": 2`**, **`"compile_gate_enabled": true`** — yeh Kafka **`metadata`** se **ScaffoldWorker** tak jaate hain.

---

## Daily Use — Start / Stop Commands

### Roz Kafka start karo (Docker container preserved hai)

```bash
docker start qacopilot-kafka
sleep 5
docker logs qacopilot-kafka 2>&1 | grep "Kafka Server started"
```

### Roz Colima start karo (Docker runtime)

```bash
colima start
```

### Sab band karo

```bash
docker stop qacopilot-kafka    # Kafka stop
colima stop                     # Docker runtime stop
```

### Container completely delete karo (fresh start chahiye)

```bash
docker stop qacopilot-kafka && docker rm qacopilot-kafka
# Dobara Step 5 se chalao
```

---

## Troubleshooting

### Problem: `docker: command not found`
```bash
brew install docker
# Ya PATH check karo
export PATH="/opt/homebrew/bin:$PATH"
```

### Problem: `colima` not running after reboot
```bash
colima start
# Ya auto-start ke liye:
brew services start colima
```

### Problem: `x509: certificate signed by unknown authority`
Step 3 dobara chalaao. CA certs update karne ke baad `docker` restart:
```bash
colima ssh -- sudo systemctl restart docker
```

### Problem: `Connection refused` on port 9092
```bash
docker ps | grep kafka          # container running hai?
docker start qacopilot-kafka    # nahi tha to start karo
docker logs qacopilot-kafka 2>&1 | tail -20   # errors dekho
```

### Problem: Workers start nahi ho rahe — `Kafka is disabled`
```bash
grep enabled /path/to/QACopilot/configs/kafka.yaml
# enabled: true hona chahiye
```

### Problem: `LEADER_NOT_AVAILABLE` warning in logs
Normal hai — Kafka pehli baar topic auto-create karta hai. 1-2 seconds wait karo, retry karega.

---

## Topic List Verify karo (Kafka ke andar)

```bash
docker exec qacopilot-kafka /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 \
  --list
```

Topics auto-create hote hain jab pehla message publish hota hai.

Manual topic create karna ho to:
```bash
docker exec qacopilot-kafka /opt/kafka/bin/kafka-topics.sh \
  --bootstrap-server localhost:9092 \
  --create --topic qacopilot.workflow.requested \
  --partitions 1 --replication-factor 1
```

---

## Quick Reference Card

```
Machine setup (one-time):
  brew install colima docker
  colima start
  [corporate network] → Step 3 (CA cert fix)
  docker pull apache/kafka:3.7.0

Daily start sequence:
  colima start
  docker start qacopilot-kafka
  python main.py workers start     # Terminal 1
  python main.py serve             # Terminal 2
  open http://127.0.0.1:8000/ui    # optional — light-theme Runs/DLQ dashboard
  python main.py run PG-XXXX       # Terminal 3

Daily stop:
  Ctrl+C in Terminal 1 and Terminal 2
  docker stop qacopilot-kafka
  colima stop
```

---

## See also

- **[USAGE.md](USAGE.md)** — scaffold **`--no-compile-gate`**, **`--max-repair-attempts`**, **`metrics show`**
- **[OverallFlow.md](OverallFlow.md)** — full CLI pipeline including compile gate + `outputs/metrics.csv`
