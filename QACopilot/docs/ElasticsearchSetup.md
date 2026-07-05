# Elasticsearch + RAG Layer Setup Runbook

_Tested on: macOS (Apple Silicon / aarch64) — 2026-05-24, embedding model updated 2026-06-24_
_ES: **8.13.0** (Docker, recommended) | elasticsearch-py: 8.x | sentence-transformers: 5.5.1 | transformers: 4.52–4.x (pinned, <5)_

Yeh runbook QACopilot ka RAG retrieval layer setup karta hai — Elasticsearch + Python embedding model.

> **2026-06-24 update:** Default embedding model `all-MiniLM-L6-v2` (384 dims, general text) se
> `jinaai/jina-embeddings-v2-base-code` (768 dims, code-trained) pe migrate kiya gaya — Java
> identifier matching ke liye better. Iske saath `transformers` ko `<5` pin karna zaroori hai
> (Jina ka `trust_remote_code` model v5 pe break hota hai — `find_pruneable_heads_and_indices`
> ImportError). Purane steps (384-dim, all-MiniLM) reference ke liye neeche rakhe hain, lekin
> current `.env` ab Jina model use karta hai — Step 5/6/Verify sections mein dono noted hain.

> **Important:** Retrieval queries use ES **8.0+** DSL (`knn`, optional `rank.rrf`). ES **7.17** will fail with `Unknown key for a START_OBJECT in [knn]`.

---

## Quick start — ES 8 (Docker, recommended)

```bash
cd /Users/mohitkhare/pg_automation/QACopilot

# Stop brew ES 7 if it owns :9200
brew services stop elastic/tap/elasticsearch-full 2>/dev/null || true

# Start ES 8, drop old indices, reindex all skills
bash scripts/es8-migrate.sh

# Or manually:
docker compose up -d elasticsearch
python main.py skill reindex --all
```

Verify:

```bash
curl -s http://127.0.0.1:9200/ | python3 -c "import sys,json; print(json.load(sys.stdin)['version']['number'])"
# → 8.13.0
```

`.env` flags (no `.env.example` ships in this repo — copy the block below into `QACopilot/.env` directly, or see the full flag list in `platform/qacopilot/retrieval/config.py`'s module docstring):

```ini
QACOPILOT_RETRIEVAL_ENABLED=true
QACOPILOT_ES_HOST=localhost:9200
QACOPILOT_RETRIEVAL_TIMEOUT_MS=2000
# QACOPILOT_ES_USE_RRF=false   # true only with paid Elastic license
```

---

## Legacy — Elasticsearch 7.17 (Homebrew, deprecated)

The steps below are kept for reference only. **Do not use ES 7.17 with current retrieval code.**

---

## Prerequisites (legacy brew path)

- macOS (Apple Silicon)
- Homebrew installed
- Java 11 installed (`brew install openjdk@11` or any JDK 11+)
- Python venv active: `QACopilot/.venv/` (`python -m venv .venv && .venv/bin/pip install -r requirements.txt`)
- Corporate Zscaler proxy allowed (macOS keychain me Zscaler Root CA trusted hai)

---

## Step 1 — Elasticsearch 7.17.4 Install karo

```bash
brew tap elastic/tap
brew install elastic/tap/elasticsearch-full
```

> **Note:** `elasticsearch` (without `-full`) 7.x nahi milta homebrew default tap se. `elastic/tap/elasticsearch-full` use karo.

---

## Step 2 — JDK Symlink Fix (Apple Silicon only)

ES bundled JDK `libexec/jdk.app/Contents/Home` pe dhundta hai. Agar wahan nahi mila toh crash ho jata hai.

```bash
ES_HOME=$(brew --prefix elasticsearch-full)/libexec
sudo mkdir -p "$ES_HOME/jdk.app/Contents/Home/bin"
sudo mkdir -p "$ES_HOME/jdk.app/Contents/Home/lib"

# Find your Java 11 home
JAVA_HOME=$(/usr/libexec/java_home -v 11)

# Symlink bin and lib
sudo ln -sfn "$JAVA_HOME/bin" "$ES_HOME/jdk.app/Contents/Home/bin"
sudo ln -sfn "$JAVA_HOME/lib" "$ES_HOME/jdk.app/Contents/Home/lib"
```

Verify:
```bash
"$ES_HOME/jdk.app/Contents/Home/bin/java" -version
```

---

## Step 3 — ES Config: ML disable + localhost bind

```bash
ESCONF=/opt/homebrew/etc/elasticsearch/elasticsearch.yml
```

Add these two lines to the config:

```yaml
# Disable ML plugin (crashes on ARM — native code not available)
xpack.ml.enabled: false

# Bind to localhost only (no external exposure)
network.host: 127.0.0.1
```

Quick one-liner (idempotent):
```bash
grep -q "xpack.ml.enabled" /opt/homebrew/etc/elasticsearch/elasticsearch.yml || \
  echo -e "\nxpack.ml.enabled: false\nnetwork.host: 127.0.0.1" >> /opt/homebrew/etc/elasticsearch/elasticsearch.yml
```

---

## Step 4 — ES Start karo

```bash
# Start with reduced heap (dev use)
ES_JAVA_OPTS="-Xms512m -Xmx512m" /opt/homebrew/bin/elasticsearch -d -p /tmp/es.pid
```

Verify running:
```bash
curl -s http://localhost:9200 | python3 -m json.tool
```

Expected response snippet:
```json
{
    "name": "...",
    "version": { "number": "7.17.4" },
    "tagline": "You Know, for Search"
}
```

Stop ES:
```bash
kill $(cat /tmp/es.pid) 2>/dev/null
```

---

## Step 5 — Python Packages Install karo

```bash
cd /Users/mohitkhare/pg_automation/QACopilot
source .venv/bin/activate   # ya .venv/bin/pip directly use karo

.venv/bin/pip install "elasticsearch>=8.0.0,<8.14.0"  # matches requirements.txt — capped below 8.14 because
                                                        # 8.14+ sends a compatible-with=9 header the ES 8.13.0
                                                        # server (docker-compose.yml) doesn't like. Actually
                                                        # installed: 8.13.2 (verified via pip show, 2026-07-01).
.venv/bin/pip install sentence-transformers       # 5.5.1 actually installed (requirements.txt floor: >=2.7.0)
.venv/bin/pip install "transformers>=4.52,<5"     # Jina embedding model breaks on transformers v5
.venv/bin/pip install pip-system-certs            # see Zscaler SSL fix below — recommended over manual certifi append
```

> **Zscaler SSL fix (recommended — `pip-system-certs`):** Verified 2026-06-24 — `pip install
> pip-system-certs` patches Python to read the **macOS Keychain / system trust store** instead of
> `certifi`'s bundled CA list. Since `curl` already trusts Zscaler's intercepting cert (it uses
> the OS trust store), this fixes Hugging Face downloads with **zero manual cert extraction**.
> Confirmed working for `jinaai/jina-embeddings-v2-base-code` download + load.
>
> **Older manual method (still works, more brittle — cert must be re-extracted if Zscaler rotates
> it):** huggingface model download ke liye Zscaler intermediate certs ko certifi bundle me add karna pada:
> ```bash
> # Get Zscaler certs from TLS chain and append to certifi
> echo | openssl s_client -connect huggingface.co:443 -showcerts 2>/dev/null > /tmp/hf_chain.txt
> python3 -c "
> with open('/tmp/hf_chain.txt') as f: data = f.read()
> certs = []
> for part in data.split('-----BEGIN CERTIFICATE-----')[1:]:
>     end = part.find('-----END CERTIFICATE-----')
>     if end >= 0: certs.append('-----BEGIN CERTIFICATE-----' + part[:end+25])
> import certifi
> with open(certifi.where(), 'a') as f:
>     for c in certs[1:]: f.write(c + '\n')
> print('done')
> " 2>/dev/null
> ```
> After adding certs, first-time model download:
> ```bash
> .venv/bin/python3 -c "from sentence_transformers import SentenceTransformer; SentenceTransformer('all-MiniLM-L6-v2')"
> ```
> Model is cached ke baad `HF_HUB_OFFLINE=1` set hai `.env` me — network check skip hota hai.

---

## Step 6 — .env flags enable karo

`.env` me yeh already set hai:

```ini
QACOPILOT_RETRIEVAL_ENABLED=true
QACOPILOT_RETRIEVAL_COMPILE_REPAIR_ENABLED=true
QACOPILOT_RETRIEVAL_JAVA_API_ENABLED=true
QACOPILOT_RETRIEVAL_COOKBOOK_ENABLED=true
QACOPILOT_RETRIEVAL_EXAMPLES_ENABLED=true
QACOPILOT_RETRIEVAL_PROVIDER_ENABLED=true
QACOPILOT_RETRIEVAL_COVERAGE_ENABLED=true

QACOPILOT_ES_HOST=localhost:9200
QACOPILOT_ES_SCHEME=http
QACOPILOT_RETRIEVAL_TIMEOUT_MS=2000
QACOPILOT_RETRIEVAL_FALLBACK_ON_TIMEOUT=true

QACOPILOT_EMBEDDING_MODEL=jinaai/jina-embeddings-v2-base-code   # 768 dims, code-trained (was all-MiniLM-L6-v2, 384 dims, until 2026-06-24)
HF_HUB_OFFLINE=1
TRANSFORMERS_OFFLINE=1
REQUESTS_CA_BUNDLE=/etc/ssl/cert.pem
SSL_CERT_FILE=/etc/ssl/cert.pem
```

> First time a new embedding model is set, temporarily flip `HF_HUB_OFFLINE=0` and
> `TRANSFORMERS_OFFLINE=0` so the model can download — then restore both to `1` once it's cached
> under `~/.cache/huggingface` (confirmed: offline reload from cache works after restore).

---

## Step 7 — Skill Index karo

> **Embedding model badalne ke baad (e.g. all-MiniLM-L6-v2 → jina-embeddings-v2-base-code):**
> dims change hone se ES `dense_vector` mapping ko **force-recreate** karna padega (384→768 in-place
> resize nahi hota). Iska matlab — saare 5 indices delete + dobara banenge. Skill/cookbook/Java-API/
> example chunks disk se deterministically regenerate ho jaate hain, par `coverage_graph` ke
> `run_ids_covered` (kaunsa run ne kaunsa scenario cover kiya) **disk se recoverable nahi hai** —
> reindex se pehle iska backup le lo (`outputs/es_backups/`).

ES 8 start hone ke baad indices rebuild karo (7→8 upgrade ke baad **required**):

```bash
cd /Users/mohitkhare/pg_automation/QACopilot
set -a && source .env && set +a

python main.py skill reindex --all
# or per service:
# python main.py skill reindex insta
```

Legacy per-service index (ES 7 era):

```bash
.venv/bin/python main.py skill index pgp-automation
.venv/bin/python main.py skill index merchant-status --coverage
```

Expected output (per-service examples, 2026-05-24):
```
Indexing skill: pgp-automation
  cookbook chunks:  15
  flow chunks:      10
  java_api chunks:  977
  example chunks:   0    ← pgp-automation is framework, not a service; OK

Indexing skill: insta
  cookbook chunks:  12
  flow chunks:       9
  java_api chunks: 1200+
  example chunks:  200+

Indexing skill: upi-psp-processor
  cookbook chunks:  11
  flow chunks:      10
  java_api chunks: 1165
  example chunks:  116

Indexing skill: UI
  cookbook chunks:  14
  flow chunks:      12
  java_api chunks:  458
  example chunks:  710
```

---

## Verify — Connectivity Test

```bash
cd /Users/mohitkhare/pg_automation/QACopilot
set -a && source .env && set +a
.venv/bin/python3 -c "
import sys; sys.path.insert(0, 'platform')
from qacopilot.retrieval.config import RetrievalConfig
from qacopilot.retrieval.es_client import is_available
from qacopilot.retrieval.embedder import embed
print('Retrieval enabled:', RetrievalConfig.is_enabled())
print('ES available:', is_available())
v = embed('rest assured api call')
print('Dense embedding (non-zero dims):', sum(1 for x in v if x != 0.0))
"
```

Expected (current — Jina model, 768 dims, since 2026-06-24):
```
Retrieval enabled: True
ES available: True
Dense embedding (non-zero dims): 768   ← jina-embeddings-v2-base-code loaded
```

(Historical — all-MiniLM-L6-v2, 384 dims, before 2026-06-24: same check, `non-zero dims: 384`.)

---

## Troubleshooting

| Problem | Fix |
|---------|-----|
| ES crashes on start (ARM) | `xpack.ml.enabled: false` config me add karo (Step 3) |
| `libexec/jdk.app` not found | JDK symlink banao (Step 2) |
| SSL error on model download | Zscaler certs certifi me add karo (Step 5) + `HF_HUB_OFFLINE=1` set karo |
| `ModuleNotFoundError: 'platform' is not a package` | `sys.path.insert(0, 'platform')` use karo; `QACopilot/` se run karo |
| ES security warning in logs | Normal for 7.17 without X-Pack auth — ignore karo (dev only) |
| `example chunks: 0` for pgp-automation | Expected — service-specific tests nahi hote framework skill me |

---

## ES Auto-start (optional)

Machine restart pe ES auto-start ke liye:

```bash
# Create launchd plist
cat > ~/Library/LaunchAgents/homebrew.mxcl.elasticsearch-full.plist << 'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>homebrew.mxcl.elasticsearch-full</string>
  <key>ProgramArguments</key>
  <array>
    <string>/opt/homebrew/bin/elasticsearch</string>
  </array>
  <key>EnvironmentVariables</key>
  <dict>
    <key>ES_JAVA_OPTS</key>
    <string>-Xms512m -Xmx512m</string>
  </dict>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <false/>
  <key>StandardOutPath</key>
  <string>/tmp/elasticsearch.stdout.log</string>
  <key>StandardErrorPath</key>
  <string>/tmp/elasticsearch.stderr.log</string>
</dict>
</plist>
EOF

launchctl load ~/Library/LaunchAgents/homebrew.mxcl.elasticsearch-full.plist
```
