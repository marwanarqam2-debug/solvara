# Operations runbook

## Daily checks

- `solvara --db fleet.db status` — schema and row counts.
- `solvara --db fleet.db site list --status operating` — live sites.
- `solvara --db fleet.db audit --limit 20` — most recent mutations.

## Backup

The database is a single SQLite file. Copy it while no writer is active,
or use the built-in backup command when available. Keep backups with
`0600` permissions; they contain the full audit trail.

## Recovery

Restore by pointing `--db` at the backup file and running `init`, which
applies any pending migrations. A database whose schema is newer than
the tool is refused rather than downgraded.
