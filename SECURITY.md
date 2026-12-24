# Security Policy

## Project status

AI Control Plane is **pre-release software (v0.x)** under active development.
It has not been independently audited and must not be relied on as a
production security control. See `docs/production-30-day-plan.md` for the
hardening roadmap.

## Supported versions

| Version | Supported |
| --- | --- |
| `main` branch | ✅ Security fixes |
| Any tag before v0.1.0 | ❌ |

## Reporting a vulnerability

**Please do not open a public GitHub issue for security problems.**

Report privately through GitHub:
**Security → Report a vulnerability** on this repository
(GitHub private vulnerability reporting).

Please include:

- A description of the issue and its impact
- Steps to reproduce, or a proof of concept
- The affected commit or version
- Whether the issue is already public

## What to expect

- Acknowledgement within **7 days**
- An initial assessment within **14 days**
- Credit in the release notes if you wish, once a fix is published

## Scope

In scope: the gateway (`app/`), Rego policies (`policies/`), database
migrations (`alembic/`), and the Docker / Compose configuration.

Out of scope: the deterministic mock provider used only for tests, and
deployments that ignore the documented development-only warnings
(for example, exposing the gateway publicly without TLS).