# Historical SQLite Evidence Archive

Per ADR-010, SQLite evidence recorded before the Day 30 PostgreSQL cutover is
retained unchanged and is not migrated into PostgreSQL.

| Field | Value |
| --- | --- |
| Archived on | 2026-12-24 (session P2 / Day 32) |
| Source | `local-data/evidence/evidence.sqlite3` |
| Archive file | `evidence-sqlite-2026-12-24.sqlite3` (not committed) |
| Method | `sqlite3 .backup` (consistent online copy) |
| Integrity check | `ok` |
| Rows in `policy_evidence` | 5 |
| Earliest / latest `occurred_at` | 2026-10-29T09:41:43.106883+00:00  / 2026-11-02T12:11:32.761892+00:00 |
| SHA-256 | a2e517557694ba9739715f86988dc6e8a81c436cb5b0f3bc61fe9714ef4bd514 |
| Copies | Developer machine (`local-data/archive/`)|

After this archive, the gateway no longer mounts the SQLite directory.
To verify a copy later, recompute its SHA-256 and compare it with the value above.