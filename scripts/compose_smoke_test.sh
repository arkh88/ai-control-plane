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
    rm -rf "$BUNDLE_DIR" "$OTHER_BUNDLE_DIR"
  fi
}
trap cleanup EXIT

# Throwaway database password. Exported variables take precedence over .env.
# API keys are issued below, from the database, once the stack is up.
DB_PASSWORD="$(openssl rand -hex 16)"
export AICP_POSTGRES_PASSWORD="$DB_PASSWORD"

# The smoke test builds its own policy bundle, so your dist/ is untouched.
# Building needs the opa binary (macOS: brew install opa).
BUNDLE_DIR="dist/smoke-$PROJECT"
OTHER_BUNDLE_DIR="dist/smoke-$PROJECT-other"
export AICP_POLICY_BUNDLE_DIR="./$BUNDLE_DIR"

chat() { # chat <api-key> <model>  -> prints HTTP status
  curl -s -o /dev/null -w '%{http_code}' --max-time 10 \
    -X POST "$BASE_URL/v1/chat/completions" \
    -H "Authorization: Bearer $1" -H 'Content-Type: application/json' \
    -d "{\"model\":\"$2\",\"messages\":[{\"role\":\"user\",\"content\":\"smoke test\"}]}" || true
}

sql() { compose exec -T postgres psql -U aicp -d aicp -tAc "$1"; }

admin() { # admin <method> <path> <key>  -> prints HTTP status
  curl -s -o /dev/null -w '%{http_code}' --max-time 10 -X "$1" "$BASE_URL$2" \
    -H "Authorization: Bearer $3" || true
}

cli() { compose exec -T gateway python -m app.cli "$@" 2>/dev/null; }
issue_key() { cli issue-key "$@"; }
credential_id() { cut -d_ -f2 <<<"$1"; }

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
if ! REVISION="$(python3 -m app.policy_bundle build --output "$BUNDLE_DIR" 2>/dev/null)"; then
  echo "Could not build the policy bundle. Is opa installed? (macOS: brew install opa)" >&2
  exit 2
fi
if [[ "$BUILD" == "1" ]]; then compose build --quiet; fi
compose up -d --no-build --quiet-pull >/dev/null 2>&1 || true

if wait_for_gateway; then pass "gateway is live"; else fail "gateway did not become live"; exit 1; fi
expect "migrate service exit code" 0 "$(exit_code migrate)"
expect "migrate seeds applications from data.json" 3 "$(sql 'SELECT COUNT(*) FROM applications WHERE is_active;')"
expect "migrate seeds models from data.json" 2 "$(sql 'SELECT COUNT(*) FROM models WHERE is_active;')"
expect "schema at latest revision" "0008_decision_policy_revision" "$(sql 'SELECT version_num FROM alembic_version;')"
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
echo "== 2. Database-backed API keys =="
API_KEY="$(issue_key demo-app || true)"
FINANCE_KEY="$(issue_key finance-assistant || true)"
if [[ "$API_KEY" =~ ^aicp_[0-9a-f]{16}_[A-Za-z0-9_-]{43}$ ]]; then pass "issue-key prints a well-formed key"; else fail "issue-key output malformed"; fi
expect "only digests stored, never keys" 0 "$(sql "SELECT COUNT(*) FROM api_credentials WHERE key_sha256 LIKE 'aicp_%';")"
issue_key unregistered-app >/dev/null && refused=0 || refused=$?
expect "issue-key refuses an application not in data.json" 2 "$refused"

echo "== 3. Governed requests =="
expect "allowed model returns 200" 200 "$(chat "$API_KEY" local-small)"
expect "unauthorized model returns 403" 403 "$(chat "$API_KEY" restricted-small)"
expect "unregistered model returns 404" 404 "$(chat "$API_KEY" unknown-model)"
expect "wrong API key returns 401" 401 "$(chat "wrong-key" local-small)"

echo "== 4. Evidence committed to PostgreSQL =="
expect "decision rows" 3 "$(sql 'SELECT COUNT(*) FROM decisions;')"
expect "allow evidence" 1 "$(sql "SELECT COUNT(*) FROM decisions WHERE outcome='allow' AND reason='ALLOW' AND model_id='local-small';")"
expect "deny evidence (not allowed)" 1 "$(sql "SELECT COUNT(*) FROM decisions WHERE outcome='deny' AND reason='MODEL_NOT_ALLOWED';")"
expect "deny evidence (not registered)" 1 "$(sql "SELECT COUNT(*) FROM decisions WHERE outcome='deny' AND reason='MODEL_NOT_REGISTERED';")"
expect "policy version recorded" 3 "$(sql "SELECT COUNT(*) FROM decisions WHERE policy_version='model-access/v1';")"
expect "identity recorded from the key" 3 "$(sql "SELECT COUNT(*) FROM decisions WHERE application_id='demo-app';")"

echo "== 5. Operator commands: rotate, revoke, expire, deactivate =="
expect "finance-assistant key reaches restricted model" 200 "$(chat "$FINANCE_KEY" restricted-small)"
expect "finance-assistant evidence" 1 "$(sql "SELECT COUNT(*) FROM decisions WHERE application_id='finance-assistant' AND outcome='allow';")"
ROTATED_KEY="$(cli rotate-key "$(credential_id "$FINANCE_KEY")" || true)"
expect "old key returns 401 after rotate-key" 401 "$(chat "$FINANCE_KEY" restricted-small)"
expect "rotated key returns 200" 200 "$(chat "$ROTATED_KEY" restricted-small)"
cli revoke-key "$(credential_id "$ROTATED_KEY")" >/dev/null || true
expect "revoked key returns 401 on the next request" 401 "$(chat "$ROTATED_KEY" restricted-small)"
expect "revocation time recorded" 2 "$(sql "SELECT COUNT(*) FROM api_credentials WHERE application_id='finance-assistant' AND NOT is_active AND revoked_at IS NOT NULL;")"
listing="$(cli list-keys --application finance-assistant || true)"
expect "list-keys shows both finance keys revoked" 2 "$(grep -c $'\trevoked\t' <<<"$listing" || true)"
expect "list-keys never prints secrets or digests" 0 "$(grep -c 'aicp_\|[0-9a-f]\{64\}' <<<"$listing" || true)"
EXPIRING_KEY="$(issue_key demo-app --expires-in-days 1 || true)"
expect "key before expiry returns 200" 200 "$(chat "$EXPIRING_KEY" local-small)"
sql "UPDATE api_credentials SET expires_at=now() - interval '1 second' WHERE credential_id='$(credential_id "$EXPIRING_KEY")';" >/dev/null
expect "expired key returns 401" 401 "$(chat "$EXPIRING_KEY" local-small)"
expect "other demo-app key unaffected" 200 "$(chat "$API_KEY" local-small)"
cli deactivate-application demo-app >/dev/null || true
expect "deactivated application's key returns 401" 401 "$(chat "$API_KEY" local-small)"
cli activate-application demo-app >/dev/null || true
expect "reactivated application's key returns 200" 200 "$(chat "$API_KEY" local-small)"

echo "== 6. Administrator keys are a separate credential type =="
ADMIN_KEY="$(cli issue-admin-key smoke-admin --role admin || true)"
AUDITOR_KEY="$(cli issue-admin-key smoke-auditor --role auditor || true)"
if [[ "$ADMIN_KEY" =~ ^aicpadm_[0-9a-f]{16}_[A-Za-z0-9_-]{43}$ ]]; then pass "issue-admin-key prints a well-formed key"; else fail "issue-admin-key output malformed"; fi
TARGET_KEY="$(issue_key demo-app || true)"
TARGET_ID="$(credential_id "$TARGET_KEY")"
expect "no key on admin route returns 401" 401 "$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 "$BASE_URL/admin/v1/whoami" || true)"
expect "application key on admin route returns 401" 401 "$(admin GET /admin/v1/whoami "$TARGET_KEY")"
expect "application key cannot revoke" 401 "$(admin POST "/admin/v1/credentials/$TARGET_ID/revoke" "$TARGET_KEY")"
expect "admin key for inference returns 401" 401 "$(chat "$ADMIN_KEY" local-small)"
expect "auditor can list credentials" 200 "$(admin GET /admin/v1/credentials "$AUDITOR_KEY")"
expect "auditor cannot revoke (403)" 403 "$(admin POST "/admin/v1/credentials/$TARGET_ID/revoke" "$AUDITOR_KEY")"
expect "target key still works" 200 "$(chat "$TARGET_KEY" local-small)"
expect "admin revokes over HTTP" 200 "$(admin POST "/admin/v1/credentials/$TARGET_ID/revoke" "$ADMIN_KEY")"
expect "revoked key returns 401 on the next request" 401 "$(chat "$TARGET_KEY" local-small)"
cli revoke-admin-key "$(cut -d_ -f2 <<<"$ADMIN_KEY")" >/dev/null || true
expect "revoked admin key returns 401" 401 "$(admin GET /admin/v1/whoami "$ADMIN_KEY")"
expect "admin digests only, never keys" 0 "$(sql "SELECT COUNT(*) FROM admin_credentials WHERE key_sha256 LIKE 'aicp%';")"

echo "== 7. Only the reviewed policy bundle is trusted =="
# OPA reports the revision from the bundle manifest; the gateway expects it.
served_revision=$(compose exec -T gateway python -c '
import json, urllib.request
print(json.load(urllib.request.urlopen("http://opa:8181/v1/data/aicp/authz/policy_revision", timeout=3))["result"])
' 2>/dev/null || echo "error")
expect "OPA serves the built bundle revision" "$REVISION" "$served_revision"
expect "gateway expects the built bundle revision" "$REVISION" \
  "$(compose exec -T gateway printenv AICP_EXPECTED_POLICY_REVISION 2>/dev/null || echo error)"
expect "every decision records the bundle revision" 0 \
  "$(sql "SELECT COUNT(*) FROM decisions WHERE policy_revision IS DISTINCT FROM '$REVISION';")"
# Swap in a bundle that quietly lets demo-app use restricted-small (threat T4).
rm -rf "$OTHER_BUNDLE_DIR" && mkdir -p "$OTHER_BUNDLE_DIR/src/policies" "$OTHER_BUNDLE_DIR/src/opa"
cp policies/model_access.rego "$OTHER_BUNDLE_DIR/src/policies/"
cp opa/system_authz.rego "$OTHER_BUNDLE_DIR/src/opa/"
python3 - "$OTHER_BUNDLE_DIR/src/policies/data.json" <<'PY'
import json, sys
data = json.load(open("policies/data.json"))
data["aicp"]["model_access"]["applications"]["demo-app"]["models"].append("restricted-small")
json.dump(data, open(sys.argv[1], "w"))
PY
OTHER_REVISION="$(python3 -c '
import sys
from pathlib import Path
from app.policy_bundle import build_bundle
print(build_bundle(Path(sys.argv[1]) / "dist", root=Path(sys.argv[1]) / "src"))
' "$OTHER_BUNDLE_DIR" 2>/dev/null || echo error)"
cp "$BUNDLE_DIR/policy-bundle.tar.gz" "$OTHER_BUNDLE_DIR/reviewed.tar.gz"
cp "$OTHER_BUNDLE_DIR/dist/policy-bundle.tar.gz" "$BUNDLE_DIR/policy-bundle.tar.gz"
compose restart opa >/dev/null 2>&1
sleep 3
expect "readiness with an unreviewed bundle" 503 "$(ready_status)"
expect "unreviewed bundle cannot grant restricted-small" 503 "$(chat "$API_KEY" restricted-small)"
expect "refused decision records which policy answered" 1 \
  "$(sql "SELECT COUNT(*) FROM decisions WHERE outcome = 'error' AND policy_revision = '$OTHER_REVISION';")"
cp "$OTHER_BUNDLE_DIR/reviewed.tar.gz" "$BUNDLE_DIR/policy-bundle.tar.gz"
compose restart opa >/dev/null 2>&1
restored=""
for _ in $(seq 1 20); do
  restored="$(ready_status)"
  [[ "$restored" == 200 ]] && break
  sleep 1
done
expect "readiness with the reviewed bundle restored" 200 "$restored"
expect "restricted-small denied again by the reviewed policy" 403 "$(chat "$API_KEY" restricted-small)"

echo "== 8. Database outage fails closed, then recovers =="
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
echo "== 9. Restart keeps evidence and keys; migrations are idempotent =="
before="$(sql 'SELECT COUNT(*) FROM decisions;')"
compose down >/dev/null 2>&1
compose up -d --no-build --quiet-pull >/dev/null 2>&1 || true
wait_for_gateway || fail "gateway did not return after restart"
expect "decision rows kept across restart" "$before" "$(sql 'SELECT COUNT(*) FROM decisions;')"
expect "API key still works after restart" 200 "$(chat "$API_KEY" local-small)"
if compose run --rm --no-deps migrate >/dev/null 2>&1; then pass "re-running migrate succeeds"; else fail "re-running migrate failed"; fi

echo "== 10. Failed migration keeps the gateway down =="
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
