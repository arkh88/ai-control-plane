# AI Control Plane

An open-source gateway that enforces authorization policy on AI model
requests and records verifiable evidence of every decision.

> **Status: pre-release (v0.1 in progress).** Suitable for local,
> single-operator evaluation only. Do not expose it to untrusted networks.
> See [Known limitations](#known-limitations).

## What it does

Every `POST /v1/chat/completions` request goes through these steps in order:

1. **Authenticate** the calling application by API key (`401` if invalid).
2. **Authorize** the requested model with Open Policy Agent (`403` denied,
   `404` unknown model).
3. **Check the route** to a registered provider.
4. **Commit evidence** of the decision to PostgreSQL, *before* any inference.
5. **Forward** the request to the model provider (a mock provider for now).

The gateway fails closed. If OPA, PostgreSQL or the evidence write fails, the
request gets `503` and the provider is never called. Each decision is stored
with its request ID, outcome, reason, policy version and mapped governance
control IDs. Prompt content and credentials are never stored.

## Architecture

| Service | Role |
| --- | --- |
| `gateway` | FastAPI app: authentication, policy check, evidence, routing (port 8000, localhost only) |
| `migrate` | One-shot Alembic job; the gateway starts only after it succeeds |
| `opa` | Open Policy Agent serving `policies/model_access.rego` with `policies/data.json`; its own API is read-only (`opa/system_authz.rego`) |
| `postgres` | PostgreSQL 17: the only evidence store |
| `mock-provider` | Deterministic test model; no GPU or external API |

Design decisions are recorded in [docs/decisions.md](docs/decisions.md).

## Quick start (Docker Compose)

Requires Docker with Compose v2, Python 3 and the `opa` binary (macOS: `brew install opa`)
to build the policy bundle.

**1. Create a `.env` file** with a random database password:

```bash
echo "AICP_POSTGRES_PASSWORD=$(python3 -c 'import secrets; print(secrets.token_urlsafe(24))')" > .env
```

`.env` is git-ignored. Never commit it. API keys are not configuration: they live in the
database (step 3).

**2. Build the policy bundle and start the stack:**

```bash
python3 -m app.policy_bundle build   # writes dist/policy-bundle.tar.gz and dist/policy.env
docker compose up --build -d
docker compose ps -a   # migrate: Exited (0); gateway: healthy
```

**3. Issue an API key** for `demo-app`. It is printed once; only its SHA-256 digest is stored:

```bash
API_KEY=$(docker compose exec -T gateway python -m app.cli issue-key demo-app)
echo "$API_KEY"   # aicp_<credential id>_<secret>
```

Add `--expires-in-days 30` for a key that stops working after 30 days. The application must
be listed in `policies/data.json`.

**4. Check readiness:**

```bash
curl -s http://127.0.0.1:8000/health/ready
# {"status":"ready","checks":{"database":"ok","policy":"ok"}}
```

**5. Send an allowed and a denied request** (`demo-app` may use `local-small` only):

```bash
curl -s http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $API_KEY" -H "Content-Type: application/json" \
  -d '{"model":"local-small","messages":[{"role":"user","content":"Hello"}],"stream":false}'

curl -s -o /dev/null -w "%{http_code}\n" http://127.0.0.1:8000/v1/chat/completions \
  -H "Authorization: Bearer $API_KEY" -H "Content-Type: application/json" \
  -d '{"model":"restricted-small","messages":[{"role":"user","content":"Hello"}],"stream":false}'
# 403
```

**6. Inspect the evidence:**

```bash
docker compose exec postgres psql -U aicp -d aicp -c \
  "SELECT occurred_at, application_id, model_id, outcome, reason, policy_version, control_ids FROM decisions ORDER BY occurred_at;"
```

**Stop** with `docker compose down`. Add `-v` to also delete the evidence database.

## API

| Endpoint | Purpose |
| --- | --- |
| `GET /health/live` | Process is running (always `200` while up) |
| `GET /health/ready` | `200` only if PostgreSQL evidence storage and the OPA policy are usable; otherwise `503` |
| `POST /v1/chat/completions` | OpenAI-compatible subset: text-only, non-streaming, registered model required |
| `GET /docs` | Interactive OpenAPI documentation |
| `/admin/v1/...` | Administrator API: needs an administrator key (see below) |

Every response carries an `X-Request-ID` header. That ID is also stored in the decision record.

| Status | Meaning |
| --- | --- |
| `200` | Allowed; evidence committed, provider answered |
| `401` | Missing, invalid, revoked or expired API key (one response for all four) |
| `403` | Policy denied this application access to the model |
| `404` | Model is not registered |
| `422` | Request body failed validation |
| `502` / `504` | Provider error or timeout (the allow evidence is already committed) |
| `503` | Credential lookup, policy, evidence or route unavailable: failed closed, provider not called |

## Changing model access

`policies/data.json` is the **single source of truth** for:
- registered models
- their provider route
- which application may use which model

OPA loads it as policy data and makes every decision. The gateway reads the
same file only to route approved models. An invalid file (for example an
application granted an unregistered model, or an unknown provider) stops the
gateway from starting.

```json
"applications": {
  "demo-app": { "models": ["local-small"] }
}
```

After editing it, run `opa test -v policies opa policy_tests` and `python -m pytest -q`,
then rebuild the bundle and the stack:

```bash
python3 -m app.policy_bundle build && docker compose up --build -d
```

### Policy bundle and revision

OPA does not load loose files. It loads one **bundle**, built from exactly
`policies/data.json`, `policies/model_access.rego` and `opa/system_authz.rego`.
The bundle's **revision** is a SHA-256 digest of those files
(`python3 -m app.policy_bundle revision`). CI builds the bundle, uploads it as the
`policy-bundle` artifact and shows the revision in the run summary.

The gateway is configured with `AICP_EXPECTED_POLICY_REVISION` (Compose reads it from
`dist/policy.env`) and trusts nothing else:

| Check | If it fails |
|---|---|
| Startup: the gateway image's own copy of the files has that revision | The gateway refuses to start ("Rebuild the bundle") |
| Readiness: OPA serves that revision | `/health/ready` returns 503 |
| Every decision: OPA reports that revision and policy version | The request gets 503; the evidence row is an `error` and records which revision answered |

So a changed policy, an edited `data.json` that skipped review, or an OPA serving a stale
bundle cannot approve a request. Every decision row stores `policy_revision`, so evidence
names the exact policy that decided.

## API keys

Keys have the form `aicp_<credential_id>_<secret>`:

- The **credential ID** (16 hex characters) is not secret. The gateway uses it to look up one
  row in `api_credentials`.
- The **secret** carries 256 random bits. The gateway compares the SHA-256 digest of the
  whole key with the stored digest in constant time.
- The **application identity** comes from that row only. Request headers or body fields
  cannot change it.
- A key works only while the key and its application are active and the key has not expired.

Each application can hold several keys, so you can rotate without downtime.

### Operator commands

Run them in the gateway container. A new key is printed once, alone on standard output;
messages go to standard error. Exit code `2` means the command was refused.

```bash
docker compose exec -T gateway python -m app.cli <command>
```

| Command | Effect |
| --- | --- |
| `issue-key <app> [--expires-in-days N]` | New key for an application listed in `policies/data.json` |
| `rotate-key <credential_id> [--grace-hours N] [--expires-in-days N]` | New key for the same application. The old key is revoked now, or after `N` hours (at most 720) |
| `revoke-key <credential_id>` | The key returns 401 from the next request. The revocation time is recorded |
| `list-keys [--application <app>]` | ID, application, status (`active`, `revoked`, `expired`, `application-inactive`), created, expires. Never secrets or digests |
| `deactivate-application <app>` | Every key of that application returns 401 (incident switch) |
| `activate-application <app>` | Undo `deactivate-application` |
| `seed` | Make the `applications` and `models` tables match `policies/data.json`. Runs automatically in the `migrate` service. Adds missing rows and deactivates removed ones; never deletes |
| `issue-admin-key <name> --role admin\|auditor [--expires-in-days N]` | New administrator key (`aicpadm_...`) |
| `revoke-admin-key <credential_id>` | The administrator key returns 401 from the next request |
| `list-admin-keys` | ID, name, role, status, created, expires. Never secrets or digests |

**Rotation without downtime:**

```bash
NEW_KEY=$(docker compose exec -T gateway python -m app.cli rotate-key <credential_id> --grace-hours 24)
# Move clients to $NEW_KEY within 24 hours; the old key then stops working.
```

### Administrator API

Administrator keys (`aicpadm_<credential_id>_<secret>`) are a **separate credential type** in
a separate table:

- **Application keys get 401 on every admin route.**
- **Administrator keys get 401 for inference.**

The first administrator key can only be issued from inside the gateway container. That
container access is the trust anchor.

| Route | Role | Effect |
| --- | --- | --- |
| `GET /admin/v1/whoami` | `auditor` or `admin` | Name, role and credential ID of the presented key |
| `GET /admin/v1/credentials[?application=<app>]` | `auditor` or `admin` | Application keys and their status; never secrets |
| `POST /admin/v1/credentials/<credential_id>/revoke` | `admin` | Revoke an application key; logged with the administrator's name |

`401` means the administrator key is missing, invalid, revoked or expired. `403` means the key
is valid but its role is not allowed.

```bash
ADMIN_KEY=$(docker compose exec -T gateway python -m app.cli issue-admin-key "$USER" --role admin)
curl -s http://127.0.0.1:8000/admin/v1/credentials -H "Authorization: Bearer $ADMIN_KEY"
```

## Configuration

The gateway validates its configuration at startup and refuses to start when
anything is missing or invalid. Errors name the variable, never its value.

| Variable | Required | Default | Purpose |
| --- | --- | --- | --- |
| `AICP_GOVERNANCE_DB_HOST` / `_USER` / `_PASSWORD` / `_NAME` | Yes | | PostgreSQL connection (set by Compose) |
| `AICP_EXPECTED_POLICY_REVISION` | Yes | | `sha256:<64 hex>` revision of the reviewed policy bundle (Compose: `dist/policy.env`) |
| `OPA_URL` | No | `http://opa:8181` | OPA base URL |
| `MOCK_PROVIDER_URL` | No | `http://mock-provider:8001` | Provider base URL |
| `AICP_POLICY_TIMEOUT_SECONDS` | No | `2.0` | OPA request timeout |
| `AICP_PROVIDER_TIMEOUT_SECONDS` | No | `5.0` | Provider request timeout |

With Compose, set only `AICP_POSTGRES_PASSWORD` in `.env`. `AICP_API_KEY_SHA256` and
`AICP_APP_ID` were removed in P8; an old `.env` that still has them is ignored.

## Development

```bash
python3 -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements-dev.txt
```

`requirements.txt` holds runtime dependencies only and is what the Docker image
installs. `requirements-dev.txt` adds test, lint and audit tools.

| Check | Command |
| --- | --- |
| Lint and format | `ruff check app tests alembic && ruff format --check app tests alembic` |
| Unit and gateway tests (needs the `opa` binary) | `python -m pytest -q` |
| Dependency audit | `pip-audit -r requirements.txt --strict` |
| Rego policy tests | `opa test -v policies opa policy_tests` |
| Build the policy bundle | `python3 -m app.policy_bundle build` (prints the revision) |
| Whitespace and final newlines | `scripts/check_text_files.sh` |
| End-to-end Compose smoke test | `docker compose down && scripts/compose_smoke_test.sh` |

The **gateway tests** run against a **real OPA** serving a bundle built from `policies/`
and `opa/` (the same build as Compose), so they
need the `opa` binary: `brew install opa` on macOS, or `sudo scripts/install_opa.sh`
on Linux (the same pinned, checksum-verified version CI uses). They use an
in-memory evidence store and a mock provider, so they need no Docker. **PostgreSQL integration tests**
(`tests/test_postgres_schema.py`) run in CI against a disposable database.

The **Compose smoke test** starts the whole stack on a fresh, throwaway
database under its own project name, then checks:
- migrations
- allow, deny, 404 and 401 responses
- the evidence rows
- readiness
- that OPA serves the built bundle revision, and that a swapped, unreviewed bundle gets
  503 on readiness and on requests
- fail-closed behaviour during a database outage
- that a failed migration keeps the gateway down

It never touches your own database volume or `.env`.

CI (`.github/workflows/ci.yml`) runs all of this on every pull request.
Contributions go through a pull request with green checks.

## Known limitations

- **One application identity**, configured by environment variable. Revocable,
  database-backed API keys are planned.
- **Evidence is not yet tamper-evident.** A hash chain, insert-only database
  role and offline verification are planned.
- **Only the mock provider** is supported. No TLS termination, rate limiting,
  streaming or metrics yet.

The full plan is in [docs/production-30-day-plan.md](docs/production-30-day-plan.md),
and session-by-session progress is in [docs/progress.md](docs/progress.md).

## Security

The threat model, with each threat's status and the session that addresses it, is in
[docs/threat-model.md](docs/threat-model.md). Report vulnerabilities privately; see
[SECURITY.md](SECURITY.md).

## License

[Apache License 2.0](LICENSE)
