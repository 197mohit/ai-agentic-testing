#!/usr/bin/env bash
# Migrate local Elasticsearch 7.x (brew) → ES 8.x (Docker) and reindex QACopilot retrieval.
#
# Usage (from QACopilot/):
#   bash scripts/es8-migrate.sh
#   bash scripts/es8-migrate.sh --skip-reindex   # only start ES 8
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

SKIP_REINDEX=0
for arg in "$@"; do
  case "$arg" in
    --skip-reindex) SKIP_REINDEX=1 ;;
  esac
done

echo "==> Stopping brew Elasticsearch on :9200 (if any)..."
brew services stop elastic/tap/elasticsearch-full 2>/dev/null || true
brew services stop elasticsearch-full 2>/dev/null || true
pkill -f "org.elasticsearch.bootstrap.Elasticsearch" 2>/dev/null || true

echo "==> Starting Elasticsearch 8 via Docker..."
if docker compose version >/dev/null 2>&1; then
  docker compose up -d elasticsearch
elif docker-compose version >/dev/null 2>&1; then
  docker-compose up -d elasticsearch
else
  docker rm -f qacopilot-elasticsearch 2>/dev/null || true
  docker run -d \
    --name qacopilot-elasticsearch \
    -p 9200:9200 \
    -e discovery.type=single-node \
    -e xpack.security.enabled=false \
    -e xpack.security.http.ssl.enabled=false \
    -e ES_JAVA_OPTS="-Xms1g -Xmx1g" \
    docker.elastic.co/elasticsearch/elasticsearch:8.13.0
fi

echo "==> Waiting for ES 8..."
for _ in $(seq 1 60); do
  ver="$(curl -sf http://127.0.0.1:9200/ 2>/dev/null | python3 -c "import sys,json; print(json.load(sys.stdin).get('version',{}).get('number',''))" 2>/dev/null || true)"
  if [[ "$ver" == 8.* ]]; then
    echo "    Elasticsearch $ver ready"
    break
  fi
  sleep 2
done

ver="$(curl -sf http://127.0.0.1:9200/ 2>/dev/null | python3 -c "import sys,json; print(json.load(sys.stdin).get('version',{}).get('number',''))" 2>/dev/null || echo "?")"
if [[ "$ver" != 8.* ]]; then
  echo "ERROR: expected ES 8.x on :9200, got: ${ver:-unreachable}" >&2
  exit 1
fi

if [[ "$SKIP_REINDEX" -eq 1 ]]; then
  echo "==> Skipping reindex (--skip-reindex)"
  exit 0
fi

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

echo "==> Reindexing all skill services for ES 8 kNN..."
PYTHONPATH="$ROOT/platform" "$ROOT/.venv/bin/python" main.py skill reindex --all

echo "==> Verify kNN retrieval..."
PYTHONPATH="$ROOT/platform" "$ROOT/.venv/bin/python" - <<'PY'
from qacopilot.retrieval.retriever import get_cookbook_chunks

hits = get_cookbook_chunks("payment flow QC", "insta", limit=3)
print(f"kNN cookbook hits: {len(hits)}")
assert hits, "expected non-empty retrieval — run: python main.py skill reindex insta"
print("OK — retrieval working on ES 8 (RRF off unless QACOPILOT_ES_USE_RRF=true)")
PY

echo "Done."
