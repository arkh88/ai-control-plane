**Current checkpoint:** P1 (Day 31) complete; P2 (Day 32) next — see [`production-30-day-plan.md`](production-30-day-plan.md).

| Metric | Value |
| --- | --- |
| Development sessions completed | 30 / 60 |
| Remaining sessions | 30 |
| Standard Python tests | 144 passing |
| PostgreSQL integration tests | 10 passing |
| Rego tests | 12 passing |
| Alembic revision | 0004_governance_decisions |
| Active runtime evidence backend | Native async PostgreSQL |
| Historical SQLite evidence | Preserved and backed up |
| Allow request | HTTP 200; committed PostgreSQL evidence |
| Denied request | HTTP 403; committed PostgreSQL evidence |
| PostgreSQL outage | HTTP 503; zero provider calls |
| PostgreSQL recovery | HTTP 200; evidence committed |
| Automatic SQLite fallback | Disabled |
| Architecture decisions | ADR-009 and ADR-010 |
| Next session | P1 (Day 31): repository safeguards and dependency cleanup — classification deferred to v0.2 (ADR-011) |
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

### Day 31 / P1 handoff

```text
Date: 2026-12-[DD]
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
GitHub Actions status: [green on PR #1]
Known issues: docker compose chat requests still 503 (no migration step) — P2.
Deviation from roadmap: none.
Next task: P2 — migrate service in Compose; archive historical SQLite evidence per ADR-010.
```

## Weekly review checklist

- [ ] Validate repository source against documented architecture.
- [ ] Compare actual completed work against the revised schedule and original baseline.
- [ ] Check current CI results and list the exact passing test counts.
- [ ] Verify security invariants after any authorization or persistence change.
- [ ] Note regressions, unresolved incidents, and documentation updates.
- [ ] Update this checkpoint before starting a fresh weekly conversation.
