# Historical SQLite Evidence — Disposal Record

> **Status: discarded (ADR-012).** The SQLite evidence below was development and
> test data only. It was archived and verified on 2026-12-24, then intentionally
> deleted together with the development PostgreSQL volume. No copy is retained.
> This page is kept as an integrity record of what existed and was removed.

ADR-010 originally required this data to be retained; ADR-012 supersedes that
clause for development data. It was never migrated into PostgreSQL.

| Field | Value |
| --- | --- |
| Archived on | 2026-12-24 (session P2 / Day 32) |
| Source | `local-data/evidence/evidence.sqlite3` |
| Archive file | `evidence-sqlite-2026-12-24.sqlite3` (never committed; deleted) |
| Method | `sqlite3 .backup` (consistent online copy) |
| Integrity check | `ok` |
| Rows in `policy_evidence` | 5 |
| Earliest / latest `occurred_at` | 2026-10-29T09:41:43.106883+00:00  / 2026-11-02T12:11:32.761892+00:00 |
| SHA-256 | a2e517557694ba9739715f86988dc6e8a81c436cb5b0f3bc61fe9714ef4bd514 |
| Copies | None — deleted with `local-data/` on 2026-12-24 |

The gateway no longer mounts the SQLite directory (PR #8). PostgreSQL is the only
evidence store. Retention of production evidence will be defined in P25.
