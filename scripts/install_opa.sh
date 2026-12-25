#!/usr/bin/env bash
# Install a pinned, checksum-verified OPA binary (Linux x86-64) for tests.
# Keep OPA_VERSION in step with the opa image tag in compose.yaml.
# macOS developers can use `brew install opa` instead.
set -euo pipefail

OPA_VERSION="1.21.4"
OPA_SHA256="2ab571f367f293bb19523b76f92f1945bbf245003392c7f392903f95c2b9b630"
DEST="${1:-/usr/local/bin/opa}"

tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT

curl -fsSL --retry 3 -o "$tmp" \
  "https://github.com/open-policy-agent/opa/releases/download/v${OPA_VERSION}/opa_linux_amd64_static"
echo "${OPA_SHA256}  ${tmp}" | sha256sum --check --quiet

install -m 0755 "$tmp" "$DEST"
"$DEST" version | head -1
