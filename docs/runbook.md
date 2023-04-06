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

## OT cyber security

- `solvara --db fleet.db vuln vulnerable --as-of YYYY-MM-DD` — exits
  `1` while a critical vulnerability affects a live device; treat it
  as a paging check alongside `health`.
- `solvara --db fleet.db vuln overdue --as-of YYYY-MM-DD` — exposures
  past the severity SLA (critical 7 days, high 30, medium 90, low
  180). Work the list worst-first; it is already sorted that way.
- `solvara --db fleet.db otdevice behind` and `firmware rollout` —
  devices behind the latest catalogued firmware, and the fleet
  spread per device kind.
- `solvara --db fleet.db otdevice zones` — segmentation violations:
  controllers or RTUs outside field/control, SCADA servers outside
  control/operations. A violation is recorded reality, not a
  registration error; fix the network or the register, then re-run.
- Patching runs as a campaign: draft it against a catalogued
  firmware release, enrol devices, have a second person approve,
  start it, and record each device as patched, failed or skipped
  with a reason. Patching a device advances its registered firmware
  immediately, so `vuln vulnerable` reflects progress without a
  separate inventory update.
- Risk acceptance (`vuln accept`) is a second person's decision and
  stays in the audit trail; accepted vulnerabilities leave the
  vulnerable report but remain in `vuln summary` counts.
- A vulnerability can only be marked patched once no live device
  runs an affected version. If `vuln patched` refuses, the message
  names the devices still exposed.
