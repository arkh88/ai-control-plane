# Threat Model v1

**Version:** 1 (P7 / Day 37, 2026-12-25) · **Next review:** P14, then before the v0.1.0 release (P30)
**Scope:** the Docker Compose deployment on `main`: gateway, migrate, OPA, PostgreSQL, mock provider.
**Deployment assumption:** one trusted operator on one host; the gateway is reachable only on
`127.0.0.1:8000`. Anything that breaks this assumption is marked **(release blocker)**.

## 1. What we protect

| Asset | Why it matters |
| --- | --- |
| **A1 Access decisions** | Wrong `allow` = unauthorized model use; the core promise of the product |
| **A2 Policy and policy data** (`policies/model_access.rego`, `policies/data.json`) | Whoever changes them controls every decision |
| **A3 Evidence records** (`decisions` table) | Audit value depends on completeness and integrity |
| **A4 Application API keys** | Possession = acting as that application |
| **A5 Infrastructure secrets** (database password, `.env`) | Database access = reading or rewriting evidence |
| **A6 Prompts and model responses** | May contain personal or confidential data; must never be stored or logged |
| **A7 Availability** of the gateway | Fail-closed design means an outage blocks all AI use |

## 2. Who might attack

| Actor | Capability assumed |
| --- | --- |
| **External client** with network access to the gateway | Sends arbitrary HTTP; may hold a stolen or guessed key |
| **Legitimate application** | Holds a valid key; may try to reach models it is not granted, or overload the gateway |
| **Compromised container** on the Compose network (e.g. a future real provider adapter) | Can reach OPA, PostgreSQL and the provider over the internal network |
| **Malicious or careless contributor** | Opens pull requests; can change policy, code, CI |
| **Host-level attacker** (Docker or root on the host) | Out of scope for v1: can read all secrets and data |

## 3. Trust boundaries

```text
            B1 (HTTP, API key)                 B2 (Compose network, no auth today)
 client ───────────────▶  gateway  ──────────▶  OPA          (policy + data.json)
                           │   │   ──────────▶  PostgreSQL   (evidence)
                           │   └─────────────▶  provider     (mock; real one in P20)
                           │
            B3 (supply chain: GitHub PR + CI)   B4 (host: .env, volumes, Docker)
 contributor ──▶ repo ──▶ image + policies       operator ──▶ secrets, data
```

- **B1** is the only boundary exposed to untrusted callers.
- **B2** is trusted *only* because the network is private. Containers do not authenticate to each other (except PostgreSQL's password).
- **B3:** every change reaches `main` through a pull request with 3 required CI checks.
- **B4:** whoever controls the host controls everything.

## 4. Threats

Status: **Mitigated** (control in place and tested) · **Partial** · **Open** (planned session).

| ID | Threat (boundary) | Current control and evidence | Status | Next |
| --- | --- | --- | --- | --- |
| T1 | Stolen or guessed API key (B1) | Per-application keys in the database (P8): 256-bit secret, SHA-256 digest only, lookup by credential ID, `hmac.compare_digest`; revocation and expiry checked on every request; one 401 for every failure | Partial: no rate limit on guessing (P12). Lifecycle via CLI (P9) and admin API (P10) | P12 |
| T2 | App claims another identity via headers or body (B1) | Identity derived from the key only; `test_spoofed_identity_header_is_ignored`, `test_spoofed_identity_cannot_access_restricted_model` | Mitigated | — |
| T3 | Rewrite OPA policy or data at runtime via its REST API (B2) | **Fixed in P7:** `opa/system_authz.rego` (`--authorization=basic`) allows only the decision, policy-version, data-read and health endpoints; writes get 401; Rego tests plus smoke check `OPA refuses runtime data writes` | Mitigated | Bundles P11 |
| T4 | Malicious policy or `data.json` change (B3) | PR plus required CI; strict data schema; contract tests; ADR-013; content-addressed bundle with the expected revision checked at startup, readiness and per decision; revision recorded in evidence (ADR-018, P11) | Partial: no review requirement (solo); bundles not signed (v0.2) | v0.2 |
| T5 | Evidence altered or deleted after commit (B2, B4) | `CHECK` and `UNIQUE` constraints only. **The gateway connects as the PostgreSQL superuser** and could `UPDATE`/`DELETE` | **Open (release blocker)** | P15–P17, P19 |
| T6 | Inference without evidence (A3) | Commit before provider call; 503 if the write fails; outage and recovery tests; smoke checks | Mitigated | Outcome records P13 |
| T7 | Bypass the gateway to call the provider directly (B2) | Provider not published to the host; route table from trusted data only | Partial: any container on the network can call it | P20 (egress, provider auth) |
| T8 | Prompts or keys leak into logs or evidence (A6) | Evidence and logs hold IDs and reasons only; `test_persistence_ids_and_data_minimization`; readiness returns no error detail | Mitigated | Retention P25 |
| T9 | Overload: huge bodies, request floods (B1, A7) | Schema limits (50 messages × 16,000 chars, model ID ≤ 64); timeouts on OPA and provider | **Open (release blocker):** no body-size cap, no rate limit | P12, P26 |
| T10 | Secrets exposed (B4, A5) | `.env` git-ignored; config errors never echo values | Partial: plaintext `.env`, visible in `docker inspect` | P23 |
| T11 | Traffic intercepted or gateway exposed publicly (B1) | Bound to `127.0.0.1`; `/docs` visible | **Open (release blocker):** no TLS | P23 |
| T12 | Vulnerable or tampered dependency or image (B3) | Pinned Python deps, `pip-audit --strict`, Dependabot, OPA binary SHA-256-checked | Partial: images and Actions pinned by tag, not digest | P24 |
| T13 | Misconfiguration silently weakens controls | Startup validation (P4); invalid `data.json` stops startup (P6); readiness checks | Mitigated | — |
| T14 | Database or OPA outage used to force "allow" | Every failure path returns 503 and skips the provider; tested | Mitigated | — |
| T15 | Application key used for administration, or an admin key for inference (B1) | Separate credential type (`aicpadm_` prefix, own table, own parser); roles `auditor` and `admin`; 401 and 403 tested both ways, including a relabelled key (P10) | Partial: no TLS (T11); admin actions are logged, not yet stored as evidence; the CLI trusts container access (B4) | P13, P23 |

## 5. Out of scope for v1

Host or Docker compromise; multi-tenant isolation; prompt-injection attacks against the model
itself; data-classification routing (deferred to v0.2, ADR-011); high availability.

## 6. How this document is used

- Every pull request that adds an endpoint, service, secret or network path updates this table.
- A threat marked **release blocker** must be Mitigated, or accepted in writing in `docs/decisions.md`, before `v0.1.0`.
- Reviewed at P14 and P30.
