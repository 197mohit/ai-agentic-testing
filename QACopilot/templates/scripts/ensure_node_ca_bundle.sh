#!/usr/bin/env bash
# Build a CA bundle for Node (@cursor/sdk / undici) behind Zscaler or other corporate TLS inspection.
# Node ignores SSL_CERT_FILE; it needs NODE_EXTRA_CA_CERTS set before process start.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="${QACOPILOT_NODE_CA_BUNDLE:-$ROOT/.certs/node-ca-bundle.pem}"
mkdir -p "$(dirname "$OUT")"

if [[ -n "${QACOPILOT_NODE_CA_BUNDLE:-}" && -f "${QACOPILOT_NODE_CA_BUNDLE}" ]]; then
  printf '%s\n' "$QACOPILOT_NODE_CA_BUNDLE"
  exit 0
fi

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
: >"$tmp"

append_file() {
  local f="$1"
  [[ -n "$f" && -f "$f" ]] || return 0
  cat "$f" >>"$tmp"
}

# macOS: Zscaler root (common Paytm/corporate proxy)
if [[ "$(uname -s)" == "Darwin" ]]; then
  security find-certificate -c "Zscaler Root CA" -p /Library/Keychains/System.keychain >>"$tmp" 2>/dev/null || true
fi

# User-provided bundles (same as Python httpx / curl)
append_file "${SSL_CERT_FILE:-}"
append_file "${REQUESTS_CA_BUNDLE:-}"

if [[ ! -s "$tmp" ]]; then
  echo "ensure_node_ca_bundle: no CA sources found (Zscaler keychain or SSL_CERT_FILE)" >&2
  exit 1
fi

# Dedupe by writing fresh bundle (order: corporate roots first)
cp "$tmp" "$OUT"
printf '%s\n' "$OUT"
