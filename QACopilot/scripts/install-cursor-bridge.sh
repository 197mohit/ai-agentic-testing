#!/usr/bin/env bash
# Install @cursor/sdk + sqlite3 native bindings for cursor_auto LLM chain.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

echo "Installing @cursor/sdk..."
npm install

if [[ ! -f node_modules/sqlite3/build/Release/node_sqlite3.node ]] \
  && [[ ! -f node_modules/sqlite3/build/node_sqlite3.node ]]; then
  echo "sqlite3 bindings missing — running prebuild-install..."
  if ! (cd node_modules/sqlite3 && npx prebuild-install -r napi); then
    echo "prebuild failed (often corporate SSL). Retrying with NODE_TLS_REJECT_UNAUTHORIZED=0 ..."
    (cd node_modules/sqlite3 && NODE_TLS_REJECT_UNAUTHORIZED=0 npx prebuild-install -r napi)
  fi
fi

bash scripts/ensure_node_ca_bundle.sh >/dev/null && echo "✓ Node CA bundle ready (.certs/node-ca-bundle.pem)"

node -e "import('@cursor/sdk').then(() => console.log('✓ @cursor/sdk import OK'))"
node --check scripts/cursor_llm_prompt.mjs && echo "✓ bridge script syntax OK"
