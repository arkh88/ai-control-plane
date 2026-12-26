**Current checkpoint:** P11 (Day 41) complete; P12 (Day 42) next — see [production-30-day-plan.md](production-30-day-plan.md).

| Metric | Value |
| --- | --- |
| Development sessions completed | 41 / 60 |
| Remaining sessions | 19 |
| Standard Python tests | 300 passing (real OPA serving the built bundle; in-memory fakes, plus SQLite end-to-end key lifecycle and admin API) |
| PostgreSQL integration tests | 13 passing |
| Rego tests | 23 passing (model access 16, OPA API access 7) |
| Alembic revision | 0008_decision_policy_revision |
| Active runtime evidence backend | Native async PostgreSQL only (SQLite code removed, P5) |
| Historical SQLite evidence | Discarded — development data only (ADR-012) |
| Allow request | HTTP 200; committed PostgreSQL evidence |
| Denied request | HTTP 403; committed PostgreSQL evidence |
| PostgreSQL outage | HTTP 503; zero provider calls |
| PostgreSQL recovery | HTTP 200; evidence committed |
| SQLite evidence code | Removed from app and gateway tests (P5) |
| Architecture decisions | ADR-009 to ADR-018 |
| Fresh `docker compose up` | migrate exits 0; allow 200, deny 403, unknown model 404, bad key 401 |
| Compose smoke test | 63 checks in CI on every PR (`scripts/compose_smoke_test.sh`) |
| Authentication | Database-backed keys `aicp_<id>_<secret>`; revocation and expiry per request (ADR-015) |
| Key lifecycle | `python -m app.cli` issue, rotate, revoke, list, deactivate; `migrate` seeds from data.json (ADR-016) |
| Administration | Separate `aicpadm_` keys, roles `auditor`/`admin`, `/admin/v1` API (ADR-017) |
| Threat model | v1 in `docs/threat-model.md`: 14 threats; 3 release blockers open (T5, T9, T11) |
| Model-access data | Single source: `policies/data.json` (ADR-013) |
| Policy bundle | Content-addressed bundle built in CI; expected revision checked at startup, readiness and per decision; recorded in evidence (ADR-018) |
| Next session | P12 (Day 42): request limits and per-application rate limit |

## Completed milestones

| Actual days | Work delivered | Verification reported |
| --- | --- | --- |
| 1–7 | Git/Python foundation; FastAPI liveness endpoint; project architecture/scope; pytest; Docker image and Compose; Ruff and CI | Gateway runs in Docker, early test suite green |
| 8–10 | Pydantic chat contracts; deterministic mock provider; HTTPX gateway forwarding | Mock inference and gateway tests |
| 11–14 | Negative/error path tests; SHA-256 API-key verification; fixed model registry and application allowlists; security regressions | **49 Python tests** by Day 14 |
| 15–16 | OPA service; Rego default-deny authorization policy and tests | **49 Python + 10 Rego** |
| 17 | Async HTTPX OPA client with strict decision validation | **59 Python + 10 Rego** |
| 18 | Enforce OPA approval before inference; reject policy errors and denied routes | **67 Python + 10 Rego**; simulated outage and CI green |
| 19 | UUID request correlation, structured policy decision logs, omission of sensitive request bodies and tokens | **76 Python + 10 Rego**; Docker log verification |
| 20 | SQLite governance evidence; commit-before-inference; persist deny/error decisions; fail-closed storage errors | **84 Python + 10 Rego**; persistence across Docker recreation |
| 21 | Full-path fail-closed acceptance tests for auth, OPA, routing, evidence, and provider errors | **94 Python + 10 Rego**; live OPA outage and evidence verification |
| 22 | `model-access/v1` OPA response; internal control catalog/mappings; SQLite migration adding policy version and control IDs | **102 Python + 12 Rego**; live OPA reload/version verified; CI green |
| 23–24 | PostgreSQL and SQLAlchemy connectivity; Alembic baseline migration | Connection and migration tests |
| 25–26 | `applications`, `api_credentials`, `models` tables; migration review; PostgreSQL CI job | Fresh, repeated and downgrade/re-upgrade migration tests |
| 27–28 | Controls, policy versions and control mappings; `decisions` table and transactional repository | Duplicate protection, readback and failure handling tests |
| 29–30 | Native async PostgreSQL evidence; cutover from SQLite (ADR-009, ADR-010) | **144 Python + 10 PostgreSQL + 12 Rego**; outage and recovery verified |
| 31 (P1) | Branch ruleset, CI triggers, runtime/dev dependency split, pip-audit, Dependabot, LICENSE, SECURITY.md | CI green (PRs #1, #5) |
| 32 (P2) | One-shot `migrate` service; PostgreSQL-only evidence; development data discarded (ADR-012) | Fresh stack: 200 / 403 / 404 / 401; fail-closed on migration error (PRs #7, #8) |
| 33 (P3) | Compose smoke test script and CI job | 18/18 checks pass (local and CI); fails against the #7 Compose file |
| 34 (P4) | Typed settings validated at startup; shared OPA/provider clients; `/health/ready` | 163 Python tests; 21 smoke checks; bad config stops startup |
| 35 (P5) | SQLite evidence path, backend switch and sync repository removed; in-memory test fake; README rewritten | 158 Python tests; PostgreSQL 10/10; smoke 21/21; README Quick start verified |
| 36 (P6) | `policies/data.json` single source for models, routes and grants; gateway tests use real OPA; pinned OPA in CI | 180 Python tests; Rego 14/14; PostgreSQL 10/10; smoke 22/22; edit-one-file and drift tests |
| 37 (P7) | Threat model v1; OPA REST API made read-only (T3 fixed); whitespace check in CI | Rego 20/20; smoke 23/23; write attack proven before and blocked after |
| 38 (P8) | Database-backed API keys; `issue-key` command; migration 0005; env key removed | 210 tests; PostgreSQL 11/11; smoke 34/34 (first reported as 35); revoked and expired keys return 401 |
| 39 (P9) | Operator commands: rotate, revoke, list, deactivate, seed; migration 0006; migrate seeds from data.json | 236 tests; PostgreSQL 12/12; smoke 43/43; revoke via CLI gives 401 on the next request |
| 40 (P10) | Administrator keys and roles; `/admin/v1` whoami, list, revoke; migration 0007 | 271 tests; PostgreSQL 13/13; smoke 55/55; application keys get 401 on admin routes |
| 41 (P11) | Policy bundle with content revision; expected revision checked at startup, readiness and per decision; migration 0008 | 300 tests; PostgreSQL 13/13; Rego 23/23; smoke 63/63; swapped bundle gets 503 |
## Confirmed functional design from reported work

- HTTP API uses FastAPI and Pydantic, including `/health/live` and `POST /v1/chat/completions`.
- Requests authenticate by Bearer API key; the application identity is established by server-side configuration.
- Logical model IDs are checked against an approved registry and provider route.
- OPA/Rego is the runtime authorization authority. Missing/invalid decisions, timeouts, denied models, and unknown routes cannot reach inference.
- The gateway generates `X-Request-ID`, uses it in structured policy logs, and stores it in evidence.
- Authorization, denial, or evaluation-error evidence is stored in SQLite. Approved inference is forwarded **only after a successful evidence transaction commit**.
- Governance records include policy reference, reported policy version (`model-access/v1` when supplied), and relevant internal control IDs.
- Original security guarantees are supported by Python, Rego, Docker, and CI checks as reported.

## Open gaps versus the *original* plan

These must remain visible rather than being treated as completed:

1. **PostgreSQL/SQLAlchemy/Alembic** and normalized governance tables (`applications`, `api_credentials`, `models`, `controls`, `policy_versions`, `decisions`) are not yet implemented.
2. **Trusted data classification** and classification-aware OPA routing from original Day 19 are deferred to revised Day 30.
3. **Policy artifact integrity:** a reported version string is not a verified deployed source digest. Original Day 31 / revised Day 31 remains open.
4. **Inference outcome events:** authorization `allow` does not mean inference succeeded; success/failure/unknown tracking remains open.
5. **Admin-only evidence lookup, audit export, hash-chain validation, formal threat model, production networking, real Ollama provider, release packaging** remain future work.
6. **SQLite is the current local prototype:** it is not the originally planned long-term relational governance store and should not be described as tamper-evident evidence.

## Next session — Revised Day 23

**Goal:** Introduce a PostgreSQL service and SQLAlchemy connectivity without affecting the existing authenticated inference gateway or SQLite commit-before-inference flow.

**Suggested 120-minute outline:**

| Time | Work |
| --- | --- |
| 0–15 min | Inspect `compose.yaml`, dependency declarations, current environment config, tests and CI. Confirm working baseline. |
| 15–45 min | Add PostgreSQL to Compose using a development-only, persistent named volume, health check, and non-public networking. |
| 45–75 min | Add SQLAlchemy and database engine/session configuration; keep it isolated from inference path. |
| 75–100 min | Add targeted connection and unavailable-database tests; test Compose startup and shutdown. |
| 100–120 min | Run Ruff and relevant/full tests; update docs; commit; check CI. |

**Acceptance criteria:** PostgreSQL starts reliably, the gateway can test a SQLAlchemy connection, credentials are not checked into Git, connection failures are handled cleanly, current 102 Python/12 Rego baseline does not regress, and SQLite evidence remains operational.

**Explicit non-goals for Day 23:** No evidence cutover, no schema migrations, no renaming Day 22 records, no new OPA policy integrity implementation. Those are scheduled later.

## Reproducible baseline commands

Adjust file paths, service names, and Python environment to the actual repository before running.

```bash
# From the repository root
ruff check app tests
ruff format --check app tests
python -m pytest -v

docker run --rm \
  -v "$PWD/policies:/policies:ro" \
  -v "$PWD/policy_tests:/policy_tests:ro" \
  openpolicyagent/opa:1.21.4 \
  test --fail-on-empty -v /policies /policy_tests

docker compose config
docker compose ps
```

`docker compose up --build -d` may require the local API-key environment variables already used by the gateway. Do not paste secrets into this file or commit `.env` files.

## Daily handoff template

Copy and complete this block at the end of each session. Keep the latest entry first.

```text
Date:
Day:
Goal:
Implemented:
Files changed:
Tests passing (Python / Rego):
Docker checks:
GitHub Actions status:
Known issues / unresolved decisions:
Deviation from roadmap (if any):
Next task:
```

### Day 22 handoff (completed, developer-reported)

```text
Date: 2026-10-29
Day: 22
Goal: Report OPA policy versions and link authorization evidence to internal controls.
Implemented: model-access/v1 response metadata, Python validation, internal control mappings,
             SQLite evidence migration preserving historic rows.
Files changed: app/main.py, app/policy_client.py, app/evidence.py,
               app/governance_controls.py, policies/model_access.rego,
               policy_tests/model_access_test.rego, tests/test_governance_mapping.py,
               and governance documentation (as described in the implementation walkthrough).
Tests passing: 102 Python / 12 Rego (user-reported).
Docker checks: OPA version reporting, SQLite migration and persistence verified (user-reported).
GitHub Actions status: green (user-reported).
Known issues: policy version is a reported label, not verified source provenance;
              PostgreSQL/Alembic and classification rules still outstanding.
Roadmap deviation: original Day 22 PostgreSQL/SQLAlchemy task deferred to revised Day 23.
Next task: Day 23 PostgreSQL/SQLAlchemy foundation, retaining SQLite inference path.
```

### Day 31 / P1 handoff

```text
Date: 2026-12-24
Day: 31 (P1)
Goal: Repository safeguards and dependency hygiene.
Implemented: main ruleset (PR required, CI checks required, no force-push/deletion);
             CI triggers limited to PRs and main; runtime/dev requirements split;
             removed unused httpx2, httpcore2, opentelemetry-api, truststore, python-dotenv;
             pip-audit in CI; Dependabot (pip, actions, docker); Apache-2.0 LICENSE;
             SECURITY.md with private vulnerability reporting.
Files changed: .github/workflows/ci.yml, .github/dependabot.yml, requirements.txt,
               requirements-dev.txt, LICENSE, SECURITY.md, README.md, docs/progress.md
Tests passing: 144 passed, 1 skipped (fresh venv); Rego tests via CI.
Docker checks: gateway image builds; no pytest/ruff in image; app imports in image.
GitHub Actions status: green (PR #1, follow-up PR #5)
Known issues: docker compose chat requests still 503 (no migration step) — P2.
Deviation from roadmap: none.
Next task: P2 — migrate service in Compose; archive historical SQLite evidence per ADR-010.
```

### Day 32 / P2 handoff

```text
Date: 2026-12-24
Day: 32 (P2)
Goal: Make a fresh docker compose up serve governed requests with PostgreSQL as the only evidence store.
Implemented: one-shot migrate service (alembic upgrade head) gating gateway startup;
             migrations included in image; SQLite evidence mount and path removed;
             development SQLite and PostgreSQL data intentionally discarded (ADR-012);
             .gitignore and progress table fixes from P1.
Files changed: .gitignore, Dockerfile, compose.yaml, docs/decisions.md, docs/progress.md
               (compose.yaml landed in follow-up PR #8; #7 missed it)
Tests passing: 144 passed, 1 skipped; 10 PostgreSQL integration; Rego 12/12 (CI on main).
Docker checks: fresh database — migrate exit 0; allow 200, deny 403, bad key 401;
               unknown model 404; decision rows persisted across restart; migrate re-run no-op;
               wrong DB password — migrate exit 1, gateway not started.
GitHub Actions status: green (PR #7, PR #8, main after merge)
Dependencies: Dependabot #6 merged — 21 minor/patch bumps incl. SQLAlchemy 2.1.10,
              FastAPI 0.168.3, httpx 0.29.0, uvicorn 0.58.0; CI and pip-audit green.
Known issues: Compose stack not yet tested in CI (P3); OPA readiness not checked (P4);
              legacy SQLite code still present until P5; Starlette warns that its
              TestClient should use httpx2 (review in P5).
Deviation from roadmap: ADR-010 retention clause superseded for development data.
Next task: P3 — CI job that starts the Compose stack and asserts allow/deny/evidence.
```

### Day 33 / P3 handoff

```text
Date: 2026-12-24
Day: 33 (P3)
Goal: Fail CI automatically when the Compose stack is broken.
Implemented: scripts/compose_smoke_test.sh (own project name, throwaway credentials,
             always tears down) and a "Compose smoke test" CI job; README section.
Checks (18): migrate exit 0 and schema at 0004; allow 200, deny 403, unknown 404,
             bad key 401; 3 evidence rows with reasons and policy version;
             database stopped -> 503, restarted -> 200; evidence kept across restart;
             migrate re-run succeeds; wrong DB password -> migrate exit 1, gateway down.
Negative test: against the PR #7 compose.yaml (no migrate service) the script fails
               (503s, no schema), proving it would have blocked that merge.
Files changed: scripts/compose_smoke_test.sh, .github/workflows/ci.yml, README.md,
               docs/progress.md
GitHub Actions status: green on PR #10 (test, PostgreSQL migration verification, Compose smoke test)
Follow-up: add "Compose smoke test" to the main ruleset's required checks.
Known issues: OPA readiness not checked (P4); legacy SQLite code until P5.
Next task: P4 — typed settings validated at startup, lifespan HTTP clients, /health/ready.
```

### Day 34 / P4 handoff

```text
Date: [today]
Day: 34 (P4)
Goal: Fail fast on bad configuration, reuse HTTP clients, and expose real readiness.
Implemented: app/settings.py (pydantic-settings; errors name variables, never values);
             lifespan validates settings and owns one OPA and one provider client;
             /health/ready checks the decisions table and the loaded OPA policy (2 s each,
             503 + "unavailable" on failure, no error details); smoke test readiness checks.
Files changed: requirements.txt, app/settings.py, app/main.py, app/policy_client.py,
               app/provider_client.py, tests/conftest.py, tests/test_settings.py,
               tests/test_readiness.py, scripts/compose_smoke_test.sh, docs/progress.md
Tests passing: 163 passed, 1 skipped; PostgreSQL 10/10; Rego 12/12; smoke 21/21.
Docker checks: /health/ready 200 healthy, 503 with OPA or PostgreSQL stopped;
               invalid AICP_API_KEY_SHA256 -> "Application startup failed", value not logged.
GitHub Actions status: [green on PR #N]
Known issues: auth.py still reads its key per request (replaced in P8);
              get_evidence_store still reads the backend per request (P5 removes SQLite).
Next task: P5 — remove the SQLite evidence path and its tests; refresh the README.
```

### Day 35 / P5 handoff

```text
Date: 2026-12-24
Day: 35 (P5)
Goal: One evidence code path (PostgreSQL) and a README that matches behavior.
Implemented: removed SQLite EvidenceStore, AICP_EVIDENCE_BACKEND, the isinstance /
             run_in_threadpool branch and the sync PostgresDecisionRepository; the
             gateway always builds the PostgreSQL engine and refuses to start without
             database settings; tests use tests/fakes.py InMemoryEvidenceWriter;
             repository tests run the async repository via aiosqlite (dev only);
             README rewritten; docs/architecture.md evidence sections updated.
Tests passing: 158 passed, 1 skipped; PostgreSQL 10/10; Rego 12/12; smoke 21/21.
GitHub Actions status: see PR
Known issues: Starlette warns TestClient should use httpx2 (no effect yet);
              policy data duplicated between Rego and model_registry.py (P6).
Next task: P6 — one source of truth for model-access data; gateway tests use real OPA.
```

### Day 36 / P6 handoff

```text
Date: 2026-12-25
Day: 36 (P6)
Goal: One file controls model access everywhere; tests run the real policy.
Implemented: policies/data.json (models, provider routes, application grants);
             Rego reads data.aicp.model_access; app/model_registry.py loads the same
             file with a strict schema (route table only; APPLICATION_MODELS removed);
             image includes data.json; OPA in Compose loads the policies/ directory;
             tests/opa_server.py starts a real OPA for gateway tests (conftest's Python
             copy of the Rego logic removed); scripts/install_opa.sh pins OPA 1.21.4
             with SHA-256 for CI; contract tests (12 app x model decisions vs data.json);
             smoke check that gateway and OPA serve identical data; ADR-013.
Tests passing: 180 passed, 1 skipped; Rego 14/14; PostgreSQL 10/10; smoke 22/22.
Proof: granting demo-app restricted-small in data.json alone flips 2 gateway tests and
       2 Rego tests; editing OPA's file without rebuilding fails the smoke test.
Developer note: gateway tests now need the opa binary (macOS: brew install opa).
Known issues: data.json is copied into the image and mounted into OPA (bundles in P11).
Next task: P7 — buffer; one-page threat model v1.
```

### Day 37 / P7 handoff

```text
Date: 2026-12-25
Day: 37 (P7, buffer)
Goal: Threat model v1, and spend buffer time on what it finds.
Implemented: docs/threat-model.md (assets, actors, trust boundaries B1-B4, threats
             T1-T14 with status and planned session).
Finding fixed (T3): any container on the Compose network could rewrite OPA data with an
             unauthenticated PUT (demo-app gained restricted-small). Now OPA runs with
             --authorization=basic and opa/system_authz.rego (read endpoints only); the
             same access policy is used by the test OPA; 6 Rego tests; smoke check
             "OPA refuses runtime data writes" (fails with 204 if the protection is removed).
Housekeeping: trailing whitespace and missing final newlines fixed; .editorconfig;
             scripts/check_text_files.sh runs in CI.
Tests passing: 180 passed, 1 skipped; Rego 20/20; PostgreSQL 10/10; smoke 23/23.
Release blockers open: T5 evidence tampering (P15-P17), T11 no TLS (P23),
             T9 no body/rate limits (P12).
Next task: P8 — database-backed API keys (credential ID + secret, revocation, expiry).
```

### Day 38 / P8 handoff

```text
Date: 2026-12-26
Day: 38 (P8)
Goal: Replace the single environment-variable key with per-application database keys.
Implemented: app/credentials.py (format aicp_<credential_id>_<secret>, DatabaseCredentialStore);
             app/auth.py (lookup by ID, constant-time digest check, active/expiry checks,
             identity from the row, 503 on lookup failure); app/cli.py issue-key;
             migration 0005_credential_expiry; AICP_API_KEY_SHA256 / AICP_APP_ID removed.
Also: P7 docs that missed the P7 merge (ADR-014, P7 handoff, README OPA notes).
Tests passing: 210 passed, 1 skipped; PostgreSQL 11/11; Rego 20/20; smoke 34/34
             (first reported as 35; corrected in P9).
Verified: tests fail (7) if revocation and expiry checks are removed.
Open: revoke/rotate need SQL until P9; no rate limit on failed attempts (P12).
Next task: P9 — admin CLI: revoke, rotate, list keys; seed applications.
```

### Day 39 / P9 handoff

```text
Date: 2026-12-26
Day: 39 (P9)
Goal: Manage the key lifecycle without SQL; keep applications and models in sync with data.json.
Implemented: app/cli.py rotate-key (grace period, one transaction), revoke-key (revoked_at,
             idempotent), list-keys (status, never secrets), deactivate-/activate-application,
             seed (adds, deactivates, never deletes); migration 0006_credential_revoked_at;
             migrate service runs "alembic upgrade head && python -m app.cli seed".
Tests: tests/test_cli.py (25, including gateway end to end on SQLite: revoke -> 401, rotate,
       grace period, deactivate); spliced-key test in test_auth.py; PostgreSQL round trip.
Tests passing: 236 passed, 1 skipped; PostgreSQL 12/12; Rego 20/20; smoke 43/43.
Verified: 5 tests fail if revoke-key stops setting is_active = false.
Correction: P8 smoke count was 34, not 35.
Open: commands trust anyone with container access (P10); no rate limit (P12).
Next task: P10 — administrator authentication.
```

### Day 40 / P10 handoff

```text
Date: 2026-12-26
Day: 40 (P10)
Goal: Administrator authentication: separate credential type and role.
Implemented: app/admin_auth.py (aicpadm_ keys, DatabaseAdminCredentialStore, require_role);
             app/admin_api.py (/admin/v1 whoami, credentials list, revoke; reuses app.cli
             functions via run_sync); CLI issue-/revoke-/list-admin-keys;
             migration 0007_admin_credentials (role CHECK constraint).
Tests: tests/test_admin.py (35): application keys 401 on every admin route, admin keys 401 for
       inference, relabelled key 401, roles (auditor 403 on revoke), revoked/expired/forged
       admin keys 401, lookup failure 503, CLI; PostgreSQL round trip incl. role constraint.
Tests passing: 271 passed, 1 skipped; PostgreSQL 13/13; Rego 20/20; smoke 55/55.
Verified: removing the role check fails test_auditor_cannot_revoke.
Open: no TLS (P23); admin actions logged, not evidence (P13); no rate limit (P12).
Next task: P11 — OPA bundle built in CI, digest checked at readiness and per decision.
```

### Day 41 / P11 handoff

```text
Date: 2026-12-26
Day: 41 (P11)
Goal: OPA bundle built in CI; digest checked at readiness and per decision.
Implemented: app/policy_bundle.py (build + revision, stdlib only); policy reports
             policy_revision from the bundle manifest; AICP_EXPECTED_POLICY_REVISION required;
             gateway checks its own files at startup, OPA's revision at readiness, and every
             decision (policy_version and policy_revision required); migration
             0008_decision_policy_revision; Compose loads dist/ bundle; CI uploads the bundle.
Tests: tests/test_policy_bundle.py (revision per file, bundle contents, CLI, a second OPA
       with a tampered data.json gets 503 and error evidence); policy client mismatch and
       missing-field tests; readiness revision tests; settings and startup tests.
Tests passing: 300 passed, 1 skipped; PostgreSQL 13/13; Rego 23/23; smoke 63/63.
Verified: removing the per-decision revision check fails 3 tests.
Open: bundles not signed (v0.2); OPA reloads only on restart; T4 review requirement (solo).
Next task: P12 — body size and message limits, provider timeout budget, per-app rate limit.
```

## Weekly review checklist

- [ ] Validate repository source against documented architecture.
- [ ] Compare actual completed work against the revised schedule and original baseline.
- [ ] Check current CI results and list the exact passing test counts.
- [ ] Verify security invariants after any authorization or persistence change.
- [ ] Note regressions, unresolved incidents, and documentation updates.
- [ ] Update this checkpoint before starting a fresh weekly conversation.
