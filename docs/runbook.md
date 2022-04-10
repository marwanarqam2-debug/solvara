# Operations runbook

## Daily checks

- `solvara --db fleet.db status` — schema and row counts.
- `solvara --db fleet.db site list --status operating` — live sites.
- `solvara --db fleet.db audit --limit 20` — most recent mutations.
- `solvara --db fleet.db health` — integrity, foreign keys, schema;
  exits 1 when degraded, so wrappers can alert on it.
- `solvara --db fleet.db metrics` — open faults/outages/work, active
  permits, overdue billing, scheduled dispatch.
- `solvara --db fleet.db billing overdue` — invoiced periods past due.
- `SOLVARA_LOG=json` on any command emits one structured JSON log
  line to stderr; see [observability](observability.md).

## Backup

The database is a single SQLite file. Copy it while no writer is active,
or use the built-in backup command when available. Keep backups with
`0600` permissions; they contain the full audit trail.

## Recovery

Restore by pointing `--db` at the backup file and running `init`, which
applies any pending migrations. A database whose schema is newer than
the tool is refused rather than downgraded.

## When something looks wrong

- A command exits `1` with a stable error code in `--json` output;
  the code, not the message, is the contract scripts should match.
- Partial answers (estimated readings, unknown battery state of
  charge, partial settlements or billing coverage) exit `1` and say
  so; they are never silently rounded into clean success.
- `health` degraded with foreign-key violations means the file was
  edited outside the tool; restore from backup rather than repairing
  rows by hand, so the audit trail stays truthful.
