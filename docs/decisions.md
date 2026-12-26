# Architecture Decision Log — AI Governance & Security Control Plane

**Last updated:** 2026-12-24  
**Project status:** P2 (Day 32) complete; P3 (Day 33) next.  
**Purpose:** Preserve *why* the architecture and roadmap changed so future conversations can start from repository facts rather than reconstructing historical chat context.

## Conventions

- **Implemented / reported** means the functionality was described as completed and tested, but should be verified against current repository source and CI when connected.
- **Proposed** means a recommended direction, **not** yet implemented or conclusively approved.
- **Superseded** means replaced by a newer decision. Never silently delete a superseded decision; link to its replacement.
- Decision dates below are **recording dates** where exact original implementation timestamps are not available.
- Significant decisions should describe context, chosen approach, alternatives, consequences, security considerations, and follow-up work.

## Decision index

| ID | Decision | Status | Follow-up |
| --- | --- | --- | --- |
| ADR-001 | Build a small Python/FastAPI/HTTPX/Docker developer MVP | Implemented / reported | Revisit performance before production |
| ADR-002 | Use OPA/Rego as the runtime model-access authority; fail closed | Implemented / reported | Add trusted classification and policy integrity |
| ADR-003 | Use server-derived application identity and trusted fixed model routes | Implemented / reported | Normalize registries into PostgreSQL |
| ADR-004 | Commit governance evidence before inference; SQLite as an interim local store | Implemented / reported | Cut over safely to PostgreSQL in revised Day 29 |
| ADR-005 | Use gateway-controlled request IDs and privacy-minimized JSON policy logs | Implemented / reported | Link inference outcomes and retention rules |
| ADR-006 | Store reported policy versions and internal governance control references | Implemented / reported | Add artifact digests; tighten version contract |
| ADR-007 | Restore missing original roadmap scope and target 60 sessions, not 63 | **Proposed working revision** | Review revised Days 23–60 and record approval |
| ADR-008 | Use repository documentation and short weekly handoffs as project memory | **Proposed working method** | Connect GitHub and verify actual repository state |
| ADR-009 | Use native async SQLAlchemy/Psycopg for runtime PostgreSQL evidence | Approved — implementation in Day 29 | Controlled cutover and load testing |
| ADR-010 | Use PostgreSQL as the authoritative store for new runtime evidence | Implemented after Day 30 verification | Retention of development data superseded by ADR-012 |
| ADR-011 | Re-scope sessions 31–60 to a production-ready single-organization MVP | Approved — active plan | Follow [`production-30-day-plan.md`](production-30-day-plan.md); classification deferred to v0.2 |
| ADR-012 | One-shot migration service; PostgreSQL is the sole evidence store; development data discarded | Implemented (P2) | Compose smoke test in CI (P3) |
| ADR-013 | `policies/data.json` is the single source of truth for model access; tests use real OPA | Implemented (P6) | Signed OPA bundles (P11); database-backed applications (P8) |
| ADR-014 | OPA's REST API is read-only: only the gateway's endpoints are allowed | Implemented (P7) | Bundle signing (P11) |
| ADR-015 | API keys live in the database: `aicp_<credential_id>_<secret>`, digest only, identity from the row | Implemented (P8) | Revoke, rotate and list commands (P9); admin authentication (P10) |
| ADR-016 | Operator CLI for the key lifecycle; `migrate` seeds applications and models from `data.json` | Implemented (P9) | Admin authentication (P10); credential ID in evidence (P13) |
| ADR-017 | Administrator keys are a separate credential type with `auditor` and `admin` roles | Implemented (P10) | Admin decision lookup and export (P18); admin actions as evidence (P13) |
| ADR-018 | OPA serves one content-addressed bundle; the gateway trusts only the expected revision | Implemented (P11) | Bundle signing and a bundle server (v0.2); review requirement once there is a second maintainer |

---

## ADR-001 — Python-first, containerized development MVP

**Recorded:** 2026-10-29  
**Status:** Implemented / reported (Days 1–10)

**Context:** Development is primarily on a 16 GB Mac with a two-hour-per-session limit. The first goal is to prove the architecture and controls with minimal infrastructure.

**Decision:** Use FastAPI, Pydantic, HTTPX and pytest; run the gateway and deterministic mock model provider through Docker Compose; enforce Ruff and CI checks.

**Alternatives:** Full Kubernetes deployment, cloud-managed inference, larger microservice framework, or a real model provider from the outset.

**Consequences:** Faster iteration and deterministic tests; not a demonstration of production-scale throughput, high availability, or a real-model deployment. A real adapter is planned around Day 50.

**Verification:** Baseline gateway, Docker and test suites reported green.

## ADR-002 — OPA is authoritative; policy failures deny inference

**Recorded:** 2026-10-29  
**Status:** Implemented / reported (Days 15–18, validated Day 21)

**Context:** Static Python allowlists alone are insufficient as the eventual central authorization plane. Network failures and malformed responses must not accidentally authorize inference.

**Decision:** Evaluate an OPA/Rego default-deny rule before any provider call. Treat OPA denial as denial; treat timeouts, missing/invalid results and unsupported routes as errors that block inference. Do not silently fall back to permissive Python authorization.

**Alternatives:** Trust caller-supplied application/model claims; allow inference if OPA is unavailable; use Python allowlists as a permissive fallback.

**Consequences:** Inference availability depends on OPA health, which is intentional for the security MVP. Strict parsing and fail-closed tests are required. The static registry still supplies the trusted destination mapping.

**Future work:** Trusted data classification (revised Day 30), source/bundle integrity checks (revised Day 31), network confinement and threat model (Days 43–49).

## ADR-003 — Authenticate application identity and restrict provider routing

**Recorded:** 2026-10-29  
**Status:** Implemented / reported (Days 12–14)

**Context:** Caller-controlled identities and provider destinations would undermine centralized policy enforcement.

**Decision:** Verify a Bearer API key against a configured SHA-256 digest using constant-time comparison, derive the application identity from trusted server-side configuration, and route logical model names only through a static approved registry.

**Alternatives:** Accept an application ID from request headers, use unvalidated caller-provided URLs, or make the provider dynamically selectable.

**Consequences:** Small, testable trust boundaries. The initial one-key/configuration approach does not yet provide database-backed credential lifecycle management, revocation, or multi-tenant administration.

**Future work:** `api_credentials`, application and model tables (revised Day 25), revocation and spoofing tests (Day 44), network/egress controls (Day 47).

## ADR-004 — Persist authorization evidence before provider inference

**Recorded:** 2026-10-29  
**Status:** Implemented / reported with **SQLite as an interim implementation** (Days 20–21)

**Context:** Operational logs are not reliable durable governance evidence. The gateway should not execute an authorized inference if it cannot write the required decision record.

**Decision:** Write a structured SQLite `policy_evidence` record and commit it before sending the provider HTTPX request. If the evidence transaction fails, return HTTP 503 and do not invoke the provider. Record allows, denials and evaluation/route errors when persistence is available.

**Alternatives:** Best-effort logging, writing evidence asynchronously after inference, or immediate PostgreSQL introduction before proving the security requirement.

**Consequences:** A clear local fail-closed invariant proven with unit, integration and outage tests. However, single-node SQLite lacks the planned normalized governance schema and production-grade multi-instance behavior. A committed authorization record does not prove inference execution or exactly-once delivery.

**Future work:** Add PostgreSQL/SQLAlchemy (Day 23), Alembic (Day 24), relational decisions repository (Day 28), and **a tested evidence cutover (Day 29)**. Keep SQLite operational until PostgreSQL has passed the same fail-closed regression suite. Decide how historic records will be retained or migrated; do not quietly delete them.

## ADR-005 — Correlated, minimal operational policy logging

**Recorded:** 2026-10-29  
**Status:** Implemented / reported (Day 19)

**Context:** Debugging OPA failures and explaining security decisions requires stable correlation without exposing credentials, prompts or provider responses.

**Decision:** Generate server-controlled UUIDv4 request IDs, return them via `X-Request-ID`, and emit single-line structured JSON policy events with trusted application, logical model, outcome and reason. Do not trust caller-selected correlation IDs. Keep structured logs distinct from committed governance evidence.

**Alternatives:** Unstructured plaintext logs; user-supplied IDs; logging entire inbound/outbound AI requests; treating Docker logs as audit storage.

**Consequences:** Operational traceability and reduced sensitive-data exposure. Logs still need retention, access controls and review if deployed beyond development. A policy `allow` log does not imply inference success.

**Future work:** Separate inference outcomes (Day 33) and formal evidence export/retention rules (Days 36–42).

## ADR-006 — Record reported policy versions and internal control mappings

**Recorded:** 2026-10-29  
**Status:** Implemented / reported (Day 22)

**Context:** An access decision should be understandable in relation to the governing rule and the project's internal control model.

**Decision:** Add `model-access/v1` to OPA decision results; validate recognized values in the Python policy client; persist a reported policy version and JSON control ID list. Use internal IDs `AICP-AC-001`, `AICP-RT-001`, `AICP-FC-001` and `AICP-EV-001`. Upgrade the existing SQLite schema without falsely relabeling historic records; old rows retain `not_reported` and `[]`.

**Alternatives:** Infer policy versions from deployment dates; retroactively label all historic evidence v1; claim internal IDs correspond to external certified controls.

**Consequences:** Better explanatory evidence with a clear provenance limitation. The version is **self-reported**, not a cryptographic proof of loaded Rego source. The temporary Python `policy_version: ... | None` compatibility field permits old mocks; strict rejection of missing versions has not yet been implemented.

**Future work:** Relational control and policy tables (Day 27), digest verification (Day 31), stricter versioned deployment contracts, and reviewed external control mappings.

## ADR-007 — Reconcile original 63 numbered days to a 60-session delivery plan

**Recorded:** 2026-10-29  
**Status:** Proposed working revision; **not yet independently ratified through a repository commit**

**Context:** The original plan was advertised as 60 days but enumerated **63**. Early work stayed aligned through Day 17, then advanced OPA enforcement and evidence/logging while skipping trusted classification and the planned PostgreSQL stack. Continuing without a baseline would hide scope changes.

**Proposed decision:** Preserve the full original schedule in [`roadmap-60-days.md`](roadmap-60-days.md) and explicitly use its revised Days 23–60: PostgreSQL/SQLAlchemy (23), Alembic (24), core tables (25), review (26), governance tables (27), decisions repository (28), safe PostgreSQL cutover (29), trusted classification routing (30), policy digests (31), remaining Week 5 deliverables (32–35), original Weeks 6–8 (36–56), condensed release (57–60).

**Alternatives:** Continue ad hoc day planning; discard early work and restart the schedule; keep 63 sessions while describing it as 60.

**Consequences:** Better accountability while preserving substantial working code. Compressing release tasks increases pressure to keep documentation and security checks current throughout the project. The two-hour limit remains non-negotiable.

**Approval step:** Review the revised schedule and record the selected working roadmap in Git. Until approved, this is a documented recommendation, not an assumed completed migration of the plan.

## ADR-008 — GitHub-backed status and weekly conversation handoffs

**Recorded:** 2026-10-29  
**Status:** Proposed working method

**Context:** The original long chat is becoming difficult to audit, and historical suggestions may not match the latest committed code. Future sessions need reliable source-of-truth documents.

**Proposed decision:** Keep a canonical roadmap, progress checkpoint, architecture snapshot and decision log in `docs/`. Connect GitHub with minimal repository permissions; inspect actual source and CI at the beginning of a day; start a fresh conversation each development week with these documents as context.

**Alternatives:** Rely solely on ChatGPT conversation history; paste an entire repository in every new conversation; treat remembered code snippets as current source.

**Consequences:** Reduced context drift and fewer speculative full-file rewrites. Repository access and CI status must be **explicitly checked** when planning; a connection is not automatic continuous monitoring, and tests still need independent execution or CI evidence.

**Follow-up:** Add these four docs to the repository, connect GitHub if desired, confirm repository structure and CI, and update `progress.md` after every development session.

---

## Pending decisions to resolve as work progresses

| Target | Decision needed | Security or delivery concern |
| --- | --- | --- |
| Day 23 | SQLAlchemy sync vs async engine, connection lifecycle, and test database strategy | Avoid tying existing inference path to an unready DB |
| Day 25 | Credential hashing, credential identifiers, rotation and revocation design | Never store plaintext keys; avoid auth identity spoofing |
| Day 29 | Evidence migration/cutover approach and historic SQLite record retention | Preserve commit-before-inference and prevent evidence loss |
| Day 30 | Trusted source of data classification and downgrade handling | No untrusted request field may lower classification |
| Day 31 | Artifact packaging, trusted digest source, OPA source inspection limits | Self-reported version is not proof of deployed policy |
| Days 36–42 | Canonical serialization, checkpoint trust, export integrity | Hash chains without trusted checkpoints do not prove immutability |
| Days 43–49 | OPA management API and provider egress boundary | Limit policy modification and unauthorized outbound requests |
| Days 57–60 | Release acceptance threshold and preview fallback | Do not claim production readiness solely because CI passes |


## ADR-009 — Native Asynchronous PostgreSQL for Runtime Governance Evidence

**Recorded:** 2026-10-30  
**Status:** Approved — Day 29 implementation

### Context

The FastAPI gateway and its OPA and provider HTTPX clients already use asynchronous I/O.

Day 28 introduced a synchronous SQLAlchemy repository for PostgreSQL decisions.

Offloading synchronous database calls to a thread pool would preserve correct commit ordering, but native async database access is a more consistent choice for the intended I/O-heavy gateway architecture.

### Decision

Use SQLAlchemy `AsyncEngine` and Psycopg 3 for PostgreSQL runtime decision writes and reads.

Retain synchronous SQLAlchemy access for Alembic, development utilities, and existing regression tests where appropriate.

Create one asynchronous engine per FastAPI worker, manage it through the application lifespan, and use a bounded connection pool.

Use explicit evidence-backend configuration. Missing or unsupported configuration fails closed.

### Security requirements

- Evidence writes are awaited before approved inference.
- The database transaction must commit before the provider is called.
- Database failures raise a controlled persistence exception.
- Evidence failures prevent provider invocation.
- No automatic fallback from PostgreSQL to SQLite is permitted.
- Denials and policy-evaluation errors remain auditable when the evidence database is available.
- Existing historical SQLite evidence is retained.

### Alternatives considered

**Synchronous SQLAlchemy in a thread pool:** Correct and simpler as a transitional design, but less aligned with the long-term asynchronous request path.

**Background evidence queue:** Not selected for mandatory authorization evidence because the provider could be called before durable persistence is confirmed.

**Separate asyncpg driver:** Not required because the existing Psycopg 3 dependency supports SQLAlchemy's asynchronous PostgreSQL dialect.

### Consequences

The persistence repository and gateway dependency will support native async writes.

Regression tests will retain compatibility with the existing SQLite implementation.

Production-scale readiness still requires load testing, bounded timeout behavior, capacity planning, monitoring, security controls, and a more resilient PostgreSQL deployment.

### Roadmap impact

The project remains targeted at 60 development sessions with a maximum two-hour daily budget.

Day 29 focuses on the async PostgreSQL foundation and integration.

Day 30 completes the controlled live cutover if necessary.

The existing Day 32 review buffer absorbs any deferred data-classification or policy-integrity work.

No planned security or release feature is intentionally removed.

## How to add a new entry

```markdown
## ADR-009 — Short, action-oriented decision title

**Recorded:** YYYY-MM-DD  
**Status:** Proposed | Accepted | Implemented / reported | Superseded

**Context:** What problem requires a decision?

**Decision:** What specific design or workflow did we choose?

**Alternatives:** What other realistic options were considered?

**Consequences:** Benefits, risks, and tradeoffs.

**Security / operations:** Trust boundary, failure behavior, data or deployment implications.

**Follow-up:** Required tests, migrations, documentation, or next milestones.
```
## ADR-010 — PostgreSQL Becomes Authoritative for New Governance Evidence

**Recorded:** 2026-11-02  
**Status:** Implemented after Day 30 acceptance checks

### Context

Day 29 delivered native asynchronous SQLAlchemy/Psycopg persistence, with PostgreSQL integration tests, while preserving SQLite as the active local runtime store.

The gateway now requires a controlled transition to PostgreSQL without losing historical evidence or weakening the commit-before-inference guarantee.

### Decision

Select `AICP_EVIDENCE_BACKEND=postgres` in Docker Compose for all new runtime authorization evidence.

Retain the historical SQLite database and a verified backup. Mount the legacy SQLite evidence directory read-only inside the gateway container.

Do not automatically migrate, discard, overwrite, relabel or merge historical SQLite records as part of this cutover.

### Required security behavior

- Approved inference requires a successful PostgreSQL transaction commit.
- Denials are persisted to PostgreSQL when the database is available.
- PostgreSQL unavailability returns HTTP 503.
- A PostgreSQL outage results in zero provider calls.
- There is no automatic SQLite fallback.
- Service recovery restores normal evidence-backed inference without discarding records.

### Verification

Day 30 acceptance requires real Docker requests for allow, deny, stopped PostgreSQL and recovery, plus automated PostgreSQL integration tests and green CI.

### Consequences and limitations

PostgreSQL is authoritative for new decisions; historical SQLite evidence remains separately retained.

This is a controlled local-development cutover, not a claim of production high availability or tamper-evident evidence.

The gateway liveness endpoint does not prove database readiness.

The historical-data migration policy, database resilience, alerting, retention, export integrity and administrator access controls remain separate future work.

---

## ADR-011 — Re-scope Sessions 31–60 to a Production-Ready Single-Organization MVP


---

## ADR-012 — One-Shot Migration Service and PostgreSQL as the Sole Evidence Store

**Recorded:** 2026-12-24
**Status:** Implemented (P2 / Day 32)

### Context

A fresh `docker compose up` created no database tables, so every chat request
returned HTTP 503. The gateway also still mounted the legacy SQLite evidence
directory. ADR-010 required historical SQLite evidence to be retained.

### Decision

- A dedicated `migrate` Compose service runs `alembic upgrade head` after PostgreSQL
  is healthy, then exits. The gateway starts only after `migrate` completes
  successfully. The gateway never applies migrations itself, and no automatic
  downgrade is performed.
- PostgreSQL (`aicp-postgres-data` volume) is the **only** evidence store.
  The SQLite evidence mount and path are removed from Compose.

### Disposal of pre-production development evidence

All evidence recorded before P2 (historical SQLite records and the previous
development PostgreSQL volume) came from local development and testing only, with no
real applications or users. It was **intentionally discarded** on 2026-12-24 and the
database was recreated from migrations. This supersedes ADR-010's retention clause
for development data. Retention requirements for production evidence will be
defined with the backup and retention policy (P25).

A pre-disposal integrity record (row count, time range and SHA-256 of the SQLite file)
is kept in [`evidence-archive.md`](evidence-archive.md); the file itself no longer exists.

### Security behavior

- A failed migration prevents the gateway from starting (fail closed).
- Re-running `migrate` against an up-to-date database is a no-op.
- Evidence persists across `docker compose down` / `up`; only `down -v` deletes it.

### Limitations

- The legacy SQLite code path remained in the codebase until P5 removed it.
- Migrations and the application share one database role until P17 separates them.
- Destructive migrations still require manual review before merge.

---

## ADR-013 — `policies/data.json` as the Single Source of Truth for Model Access

**Recorded:** 2026-12-25
**Status:** Implemented (P6 / Day 36)

### Context

Model-access data was written three times: as sets inside `model_access.rego`,
as `MODEL_REGISTRY` / `APPLICATION_MODELS` in `app/model_registry.py`, and as a
Python re-implementation of the Rego logic in `tests/conftest.py`. They could drift
silently, and gateway tests never ran the real policy.

### Decision

- `policies/data.json` (`data.aicp.model_access`) holds registered models, their
  provider and per-application model grants.
- OPA loads the whole `policies/` directory, so the Rego rules read the data
  instead of embedding it. Rego keeps the logic only.
- The gateway loads the same file through a strict Pydantic schema (unknown
  fields, unknown providers and grants of unregistered models are rejected) and
  uses it only for its route table. `APPLICATION_MODELS` and the unused
  `authorize_model_access` were removed. **OPA remains the only authority for
  access decisions.**
- Gateway tests run against a real OPA server started from `policies/`
  (`tests/opa_server.py`). CI installs a pinned, SHA-256-verified OPA binary
  (`scripts/install_opa.sh`) whose version matches the Compose image.
- Contract tests compare every application × model decision from real OPA with
  what `data.json` implies. The Compose smoke test checks that the gateway's copy
  of the file equals the data OPA is serving.

### Limitations

- The image carries a copy of `data.json` while OPA reads the mounted file;
  editing without rebuilding is caught by the smoke test, not prevented.
  Signed policy bundles (P11) replace the mount.
- Applications and keys are still configured outside the database (P8).

---

## ADR-014 — OPA's REST API Restricted to the Gateway's Read Endpoints

**Recorded:** 2026-12-25
**Status:** Implemented (P7 / Day 37)

### Context

While writing the threat model (`docs/threat-model.md`, threat T3), a test showed that
any container on the Compose network could change access decisions with one
unauthenticated `PUT /v1/data/aicp/model_access/...`: `demo-app` was granted
`restricted-small` and OPA immediately allowed it. `read_only: true` does not prevent
this, because OPA keeps policy and data in memory.

### Decision

- OPA runs with `--authorization=basic` and loads `opa/system_authz.rego`
  (`package system.authz`, default deny).
- Allowed: `POST /v1/data/aicp/authz/decision`, `GET /v1/data/aicp/authz/policy_version`,
  `GET /v1/data/aicp/model_access` (smoke-test drift check) and `GET /health`.
  Everything else, including every write and broad reads of `/v1/data` or `/v1/policies`,
  returns 401.
- The test OPA (`tests/opa_server.py`) runs with the same access policy, so gateway
  tests fail if the gateway starts using an endpoint OPA refuses.
- Rego tests cover allowed and refused calls. The Compose smoke test asserts that a
  runtime data write returns 401.

### Limitations

- Callers are not authenticated, only restricted by endpoint: any container on the
  network can still *query* decisions. Token authentication can be added with bundles (P11).
- Anyone who can edit the mounted `policies/` directory on the host still controls policy
  (threat boundary B4).

---

## ADR-015 — Database-Backed Application API Keys

**Recorded:** 2026-12-26
**Status:** Implemented (P8 / Day 38)

### Context

Until P8 the gateway accepted exactly one key, configured as `AICP_API_KEY_SHA256`, and
took the caller's identity from `AICP_APP_ID`. Every client shared that identity. A leaked
key could not be revoked without restarting the gateway with new configuration, and keys
could not expire (threat T1). The `applications` and `api_credentials` tables had existed
since Day 25 but were never read.

### Decision

- **Key format:** `aicp_<credential_id>_<secret>`. The credential ID is 16 hex characters
  and is not secret. The secret is `secrets.token_urlsafe(32)`, 256 bits.
- **Storage:** only `sha256(key)` is stored, in `api_credentials.key_sha256`. The key is
  printed once by `python -m app.cli issue-key <application_id>`.
- **Lookup:** the gateway parses the credential ID and reads one row, joined to its
  application. A malformed key gets 401 without a database query. Digests are compared
  with `hmac.compare_digest`. When no row exists, the comparison runs against a fixed
  dummy digest, so unknown and known IDs take the same code path.
- **Usable only if** the credential is active, the application is active, and
  `expires_at` (new in migration `0005_credential_expiry`; NULL means no expiry) is in
  the future. These are checked on every request, so revocation takes effect on the next
  request.
- **Identity** is the row's `application_id`, never anything in the request.
- **Failures:** every authentication failure returns the same 401 body. A credential
  lookup failure returns 503 (`Gateway authentication unavailable.`) and the provider is
  not called.
- **`issue-key` refuses** applications that are not in `policies/data.json`, since OPA
  would deny them anyway. It also refuses inactive applications. If an application row
  doesn't exist yet, the command creates it.
- `AICP_API_KEY_SHA256` and `AICP_APP_ID` are removed. An old `.env` that still sets
  them is ignored.

### Alternatives considered

- **Slow hash (Argon2, bcrypt):** not needed. The secret is 256 random bits, not a
  password, and a slow hash would add latency to every request.
- **Scanning all digests without an ID:** rejected. It costs O(n) per request, and
  keys can't be named in logs or revoked individually.

### Limitations

- Revocation and rotation need SQL until the P9 commands exist.
- There is no rate limit on failed attempts (P12). The 256-bit secret makes guessing
  impractical, but failed lookups still reach the database.
- Evidence records the application, not the credential ID (P13).

---

## ADR-016 — Operator Commands for the Key Lifecycle

**Recorded:** 2026-12-26
**Status:** Implemented (P9 / Day 39)

### Context

P8 stored keys in the database but offered only `issue-key`. Revoking a leaked key meant
writing SQL by hand. There was no rotation and no way to see which keys exist. The
`applications` and `models` tables were filled only as a side effect of `issue-key`, so they
could drift from `policies/data.json`, the source of truth since ADR-013.

### Decision

- `python -m app.cli` adds `rotate-key`, `revoke-key`, `list-keys`,
  `deactivate-application`, `activate-application` and `seed`.
- **Revocation** sets `is_active = false` and records `revoked_at` (migration
  `0006_credential_revoked_at`). It is idempotent and keeps the first revocation time.
  The gateway checks on every request, so it takes effect immediately.
- **Rotation** issues the new key and retires the old one **in one transaction**. With
  `--grace-hours 0` (the default) the old key is revoked at once. Otherwise its expiry is
  moved to the end of the grace period, never later than an expiry it already had.
  Rotation refuses keys that are revoked, expired or belong to an inactive application,
  because rotating cannot be a way to revive them.
- **`list-keys`** shows the status, never the secret or the digest.
- **`deactivate-application`** is the incident switch: every key of that application gets
  401, while evidence and keys are kept.
- **`seed`** runs in the `migrate` service after `alembic upgrade head`. It adds missing
  applications and models and deactivates rows that are no longer in `data.json`, so
  removing an application from `data.json` also turns its keys off at authentication. It
  never deletes rows, and it never reactivates an application an operator deactivated.
- Output contract: a new key alone on stdout; messages on stderr; exit `2` for a refusal.

### Limitations

- The commands trust whoever can run them. Anyone with shell access to the gateway
  container is an administrator (threat boundary B4). Administrator authentication is
  planned for P10.
- Evidence records the application, not which credential made the request (P13).

---

## ADR-017 — Administrator Keys as a Separate Credential Type

**Recorded:** 2026-12-26
**Status:** Implemented (P10 / Day 40)

### Context

ADR-016 left administration to anyone with shell access to the gateway container. The plan
needs HTTP admin routes: lookup and export in P18, and revocation without shell access. They
must not be reachable with the application keys every client holds.

### Decision

- **A new table, `admin_credentials`** (migration `0007_admin_credentials`). It stores the
  credential ID, holder `name`, `role`, SHA-256 digest, active flag, created, expiry and
  revocation times. The database refuses any role other than `admin` or `auditor`.
- **A different key prefix**, `aicpadm_<credential_id>_<secret>`. Each parser accepts only
  its own prefix, and each one looks up only its own table. So the separation holds even if
  a key is relabelled: an admin ID and secret presented as `aicp_...` finds no application
  row and gets 401.
- **Roles:**
  - `auditor` reads (`whoami`, list credentials).
  - `admin` can also change data (revoke).
  - A valid key with the wrong role gets 403. Missing, invalid, revoked or expired keys get
    401. A lookup failure gets 503.
- **Admin routes reuse the CLI's functions** through `AsyncConnection.run_sync`, so the
  HTTP API and the CLI can't behave differently.
- **Every change is logged** with the administrator's name and credential ID.
- **Bootstrap:** `issue-admin-key` exists only in the CLI. The first administrator key
  needs container access, which stays the trust anchor (threat boundary B4). The HTTP API
  cannot create administrator keys.

### Alternatives considered

- **A role column on `api_credentials`:** rejected. One table and one parser would mean a
  single bug could turn an application key into an admin key. Separate types fail safe.
- **OIDC or SSO for administrators:** worth it for multi-operator deployments, but
  out of scope for a single-operator v0.1.

### Limitations

- No TLS (T11). Admin keys travel in cleartext off localhost until P23.
- Admin actions go to logs, not to the evidence table (P13).
- No rate limit on admin authentication attempts (P12).

## ADR-018 — Content-Addressed Policy Bundle With an Expected Revision

**Status:** Implemented (P11)
**Date:** 2026-12-26

### Context

Until P11, OPA loaded whatever files were mounted from `policies/` and `opa/`. The
gateway accepted any decision with a valid shape, and `policy_version` was optional.
Threat T4: a policy or `data.json` change that skipped review, or an OPA serving stale
files, would make decisions the gateway trusted, and evidence could not say which policy
decided.

### Decision

- `app/policy_bundle.py` builds **one bundle** from exactly `policies/data.json`,
  `policies/model_access.rego` and `opa/system_authz.rego`. Its **revision** is
  `sha256:` plus a digest over each file's path and SHA-256, so any byte change in any
  file changes it. The revision goes into the bundle `.manifest`; OPA loads the bundle
  with `--bundle`, and the policy reports it as `policy_revision` in every decision.
- The gateway requires `AICP_EXPECTED_POLICY_REVISION` (startup fails without a valid
  `sha256:<64 hex>`) and checks it three times:
  1. **Startup:** the gateway image's own copy of the three files must have that revision,
     so its route table and OPA's data cannot drift apart.
  2. **Readiness:** OPA must serve that revision, otherwise `/health/ready` returns 503.
  3. **Every decision:** `policy_version` and `policy_revision` are required and the
     revision must match, otherwise 503 and an `error` evidence row that records the
     revision that actually answered.
- Migration 0008 adds `decisions.policy_revision` (nullable only for rows before P11).
- CI builds the bundle, uploads it as the `policy-bundle` artifact and writes the revision
  to the run summary. Compose reads the bundle and `dist/policy.env` from `dist/`.

### Alternatives considered

- **OPA bundle signing (`opa build --signing-key`):** proves who built a bundle, but
  needs key management and a verification key in OPA. The expected revision already
  pins *which* content is trusted; signing is deferred to v0.2 with a bundle server.
- **Checking only at readiness:** a bundle swapped after the check would still be
  trusted. The per-decision check costs one string comparison.
- **The gateway computes the expected revision from its own files only:** simpler, but
  then nothing outside the image says which policy is approved. The expected value is
  configuration, so a deployment states it explicitly.

### Limitations

- The revision identifies content; it does not prove review. On a solo project, the
  required CI checks are the review (T4 stays Partial until a second maintainer).
- `AICP_EXPECTED_POLICY_REVISION` is itself configuration: whoever controls the
  deployment controls which bundle is trusted (same trust anchor as the container).
- OPA reloads the bundle only on restart; there is no bundle server or polling yet.
