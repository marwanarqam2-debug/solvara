# Operations runbook

## Daily checks

- `solvara --db fleet.db status` — schema and row counts.
- `solvara --db fleet.db site list --status operating` — live sites.
- `solvara --db fleet.db audit --limit 20` — most recent mutations.
- `solvara --db fleet.db health` — integrity, foreign keys, schema,
  disk headroom, WAL, pragma state; exits 1 when degraded, so
  wrappers can alert on it (`--strict` also fails on warnings).
- `solvara --db fleet.db metrics` — open faults/outages/work, active
  permits, overdue billing, scheduled dispatch.
- `solvara --db fleet.db billing overdue` — invoiced periods past due.
- `SOLVARA_LOG=json` on any command emits structured JSON lifecycle
  records (`command_started` + finished `command`, one
  `command_id`) to stderr; `SOLVARA_LOG_FILE` mirrors them to a
  rotating file. See [observability](observability.md).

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
  The payload's `error_report` path (default `<db>.errors/`) holds
  the structured report to attach to the ticket; an unexpected
  crash answers `internal_error` and its report carries the frames.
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

## Virtual power plant operations

- `solvara --db fleet.db vppportfolio report` — exits `1` while an
  active portfolio is below target capacity or has a failed
  dispatch signal; check enrollment windows before dispatching.
- `solvara --db fleet.db vppdispatch report` — performance against
  each portfolio's availability target, failed signals, and open
  signals past their dispatch day. Acknowledge or cancel stale
  signals; never complete one with estimated delivery figures.
- `solvara --db fleet.db vppavailability report` — verified
  availability below target and declarations left unverified past
  their day. Declare derating before the dispatch window, not
  after a shortfall.
- `solvara --db fleet.db vppbid report` — accepted bids past
  delivery with no settled settlement, and settlements still open
  past period end. Confirm settlements second-person after period
  end; delivered energy is bounded by completed dispatch energy,
  so a refusal there means the dispatch register is incomplete,
  not that the settlement figure should be edited down silently.

## Grid-forming and synthetic-inertia operations

- `solvara --db fleet.db gfunit report` — exits `1` while an active
  unit's tuning is unproven, an active unit has sold no headroom, or
  a unit is suspended. Check the tuning test register before
  promising inertia to the grid operator; a verified test more than
  10% from the declared constant does not prove the setting.
- `solvara --db fleet.db gfcontract report` — silent active
  contracts (no verified response event), non-compliant verified
  events, draft settlements and contracts expiring within thirty
  days. Record the event as it happened, weak response included;
  compliance derives from the swing equation, so editing the
  response figure to pass is falsifying the register.
- Confirm `gfsettle` settlements second-person after period end.
  Available minutes above the period, or a period overlapping an
  earlier settlement, are refused rather than clamped.
