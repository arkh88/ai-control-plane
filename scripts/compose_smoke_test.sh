#!/usr/bin/env bash
# Compose smoke test: start the full stack on a fresh database and verify
# governed behavior end to end (gateway, OPA, PostgreSQL, migrate, mock provider).
#
# Usage:   scripts/compose_smoke_test.sh
# Options (environment variables):
#   AICP_SMOKE_PROJECT   Compose project name (default: aicp-smoke)
#   AICP_SMOKE_BUILD     1 = build images first (default), 0 = use existing images
#   AICP_SMOKE_KEEP      1 = leave the stack running afterwards (default: 0)
#
# The script uses its own project name and throwaway credentials, so it never
# touches your normal stack's database volume or your .env values.
# It needs port 8000 free: stop your normal stack first (docker compose down).

set -euo pipefail

PROJECT="${AICP_SMOKE_PROJECT:-aicp-smoke}"
BUILD="${AICP_SMOKE_BUILD:-1}"
KEEP="${AICP_SMOKE_KEEP:-0}"
BASE_URL="http://127.0.0.1:8000"

cd "$(dirname "$0")/.."

compose() { docker compose -p "$PROJECT" "$@"; }
sha256() { if command -v sha256sum >/dev/null; then sha256sum; else shasum -a 256; fi | cut -d' ' -f1; }

FAILURES=0
pass() { printf '  PASS  %s\n' "$1"; }
fail() { printf '  FAIL  %s\n' "$1"; FAILURES=$((FAILURES + 1)); }
expect() { # expect <description> <expected> <actual>
  if [[ "$2" == "$3" ]]; then pass "$1 ($3)"; else fail "$1: expected $2, got $3"; fi
}

cleanup() {
  local status=$?
  if [[ $status -ne 0 || $FAILURES -gt 0 ]]; then
    echo "--- container status ---"
    compose ps -a || true
    echo "--- recent logs ---"
    compose logs --no-color --tail=40 || true
  fi
  if [[ "$KEEP" != "1" ]]; then
    compose down -v --remove-orphans >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

# Throwaway credentials. Exported variables take precedence over .env in Compose.
API_KEY="$(openssl rand -hex 32)"
DB_PASSWORD="$(openssl rand -hex 16)"
export AICP_API_KEY_SHA256="$(printf %s "$API_KEY" | sha256)"
export AICP_POSTGRES_PASSWORD="$DB_PASSWORD"
export AICP_APP_ID="demo-app"

chat() { # chat <api-key> <model>  -> prints HTTP status
  curl -s -o /dev/null -w '%{http_code}' --max-time 10 \
    -X POST "$BASE_URL/v1/chat/completions" \
    -H "Authorization: Bearer $1" -H 'Content-Type: application/json' \
    -d "{\"model\":\"$2\",\"messages\":[{\"role\":\"user\",\"content\":\"smoke test\"}]}" || true
}

sql() { compose exec -T postgres psql -U aicp -d aicp -tAc "$1"; }

exit_code() { docker inspect -f '{{.State.ExitCode}}' "$(compose ps -aq "$1")"; }

running() { docker inspect -f '{{.State.Running}}' "$(compose ps -aq "$1")" 2>/dev/null || echo false; }
ready_status() {
  curl -s -o /dev/null -w '%{http_code}' --max-time 5 "$BASE_URL/health/ready" || true
}

wait_for_gateway() {
  for _ in $(seq 1 60); do
    if curl -sf --max-time 2 "$BASE_URL/health/live" >/dev/null; then return 0; fi
    sleep 2
  done
  return 1
}

if curl -s --max-time 2 "$BASE_URL/health/live" >/dev/null 2>&1; then
  echo "Port 8000 is already in use. Stop your running stack first: docker compose down" >&2
  exit 2
fi

echo "== 1. Start a fresh stack (project: $PROJECT) =="
compose down -v --remove-orphans >/dev/null 2>&1 || true
if [[ "$BUILD" == "1" ]]; then compose build --quiet; fi
compose up -d --no-build --quiet-pull >/dev/null 2>&1 || true

if wait_for_gateway; then pass "gateway is live"; else fail "gateway did not become live"; exit 1; fi
expect "migrate service exit code" 0 "$(exit_code migrate)"
expect "schema at latest revision" "0004_governance_decisions" "$(sql 'SELECT version_num FROM alembic_version;')"
expect "readiness with all dependencies up" 200 "$(ready_status)"
# The gateway's route table and OPA must use the same policies/data.json.
data_match=$(compose exec -T gateway python -c '
import json, urllib.request
served = json.load(urllib.request.urlopen("http://opa:8181/v1/data/aicp/model_access", timeout=3))["result"]
baked = json.load(open("/app/policies/data.json"))["aicp"]["model_access"]
print("same" if served == baked else "different")
' 2>/dev/null || echo "error")
expect "gateway and OPA share policy data" same "$data_match"
# Nothing on the Compose network may rewrite OPA policy or data (threat T3).
opa_write=$(compose exec -T gateway python -c '
import urllib.request, urllib.error
req = urllib.request.Request(
    "http://opa:8181/v1/data/aicp/model_access/applications/demo-app",
    data=b"{\"models\": [\"restricted-small\"]}",
    method="PUT",
    headers={"Content-Type": "application/json"},
)
try:
    print(urllib.request.urlopen(req, timeout=3).status)
except urllib.error.HTTPError as exc:
    print(exc.code)
' 2>/dev/null || echo "error")
expect "OPA refuses runtime data writes" 401 "$opa_write"
echo "== 2. Governed requests =="
expect "allowed model returns 200" 200 "$(chat "$API_KEY" local-small)"
expect "unauthorized model returns 403" 403 "$(chat "$API_KEY" restricted-small)"
expect "unregistered model returns 404" 404 "$(chat "$API_KEY" unknown-model)"
expect "wrong API key returns 401" 401 "$(chat "wrong-key" local-small)"

echo "== 3. Evidence committed to PostgreSQL =="
expect "decision rows" 3 "$(sql 'SELECT COUNT(*) FROM decisions;')"
expect "allow evidence" 1 "$(sql "SELECT COUNT(*) FROM decisions WHERE outcome='allow' AND reason='ALLOW' AND model_id='local-small';")"
expect "deny evidence (not allowed)" 1 "$(sql "SELECT COUNT(*) FROM decisions WHERE outcome='deny' AND reason='MODEL_NOT_ALLOWED';")"
expect "deny evidence (not registered)" 1 "$(sql "SELECT COUNT(*) FROM decisions WHERE outcome='deny' AND reason='MODEL_NOT_REGISTERED';")"
expect "policy version recorded" 3 "$(sql "SELECT COUNT(*) FROM decisions WHERE policy_version='model-access/v1';")"

echo "== 4. Database outage fails closed, then recovers =="
compose stop postgres >/dev/null 2>&1
expect "allowed model with database down returns 503" 503 "$(chat "$API_KEY" local-small)"
expect "readiness with database down" 503 "$(ready_status)"
compose start postgres >/dev/null 2>&1
recovered=""
for _ in $(seq 1 30); do
  recovered="$(chat "$API_KEY" local-small)"
  [[ "$recovered" == 200 ]] && break
  sleep 2
done
expect "allowed model after recovery returns 200" 200 "$recovered"
expect "readiness after recovery" 200 "$(ready_status)"
echo "== 5. Restart keeps evidence; migrations are idempotent =="
before="$(sql 'SELECT COUNT(*) FROM decisions;')"
compose down >/dev/null 2>&1
compose up -d --no-build --quiet-pull >/dev/null 2>&1 || true
wait_for_gateway || fail "gateway did not return after restart"
expect "decision rows kept across restart" "$before" "$(sql 'SELECT COUNT(*) FROM decisions;')"
if compose run --rm --no-deps migrate >/dev/null 2>&1; then pass "re-running migrate succeeds"; else fail "re-running migrate failed"; fi

echo "== 6. Failed migration keeps the gateway down =="
compose down >/dev/null 2>&1
export AICP_POSTGRES_PASSWORD="wrong-password"
compose up -d --no-build >/dev/null 2>&1 || true
expect "migrate exit code with wrong DB password" 1 "$(exit_code migrate)"
expect "gateway not started (running)" false "$(running gateway)"
export AICP_POSTGRES_PASSWORD="$DB_PASSWORD"

echo
if [[ $FAILURES -gt 0 ]]; then
  echo "Compose smoke test FAILED: $FAILURES check(s) failed."
  exit 1
fi
echo "Compose smoke test passed."
