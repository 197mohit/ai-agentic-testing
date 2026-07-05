#!/usr/bin/env bash
# Run cursor_llm_prompt.mjs with NODE_EXTRA_CA_CERTS for corporate TLS (Zscaler).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

if [[ -f "$ROOT/.env" ]]; then
  set -a
  # shellcheck disable=SC1091
  source "$ROOT/.env"
  set +a
fi

# Always use QACopilot bundle (Zscaler + SSL_CERT_FILE). Plain /etc/ssl/cert.pem alone breaks Node fetch.
if [[ -n "${QACOPILOT_NODE_CA_BUNDLE:-}" && -f "${QACOPILOT_NODE_CA_BUNDLE}" ]]; then
  export NODE_EXTRA_CA_CERTS="${QACOPILOT_NODE_CA_BUNDLE}"
else
  export NODE_EXTRA_CA_CERTS="$("$ROOT/scripts/ensure_node_ca_bundle.sh")"
fi

exec node "$ROOT/scripts/cursor_llm_prompt.mjs" "$@"
