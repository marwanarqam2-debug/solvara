# Operations runbook

## Daily checks

Run these every morning; each exits `1` on the negative answer,
so a wrapper can alert on the exit code and attach the output:

- `solvara --db fleet.db health` — integrity, foreign keys, schema,
  disk headroom, WAL, pragma state; `--strict` also fails on
  warnings. A degraded database is restored, never hand-repaired.
- `solvara --db fleet.db metrics` and `solvara --db fleet.db status`
  — open faults/outages/work, active permits, overdue billing,
  scheduled dispatch, schema and row counts.
- `solvara --db fleet.db billing overdue` — invoiced periods past due.
- `solvara --db fleet.db lease rent-report --as-of YYYY-MM-DD` —
  rent due, overdue and upcoming by site. Rent due today is not
  overdue yet; a part payment shows only its remainder. Chase the
  `overdue` rows, oldest due date first.
- `solvara --db fleet.db --actor ops.lead plan due --as-of YYYY-MM-DD
  --within-days 30` — preventive occurrences due in the window,
  most overdue first. Generate the next horizon before it empties:
  `plan generate CODE --horizon-end DATE` is idempotent.

## Weekly checks

- `solvara --db fleet.db document review --as-of YYYY-MM-DD
  --within-days 90` — approved documents overdue for review (exit
  `1`) and falling due inside the horizon. A draft revision does
  not clear an overdue approved one; approve the successor.
- `solvara --db fleet.db document coverage --as-of YYYY-MM-DD` —
  operating assets with no approved manual at asset, site or fleet
  scope. A manual for another site covers nothing here.
- `solvara --db fleet.db training expiring --as-of YYYY-MM-DD
  --within-days 90` — latest pass per crew/course already expired
  or expiring in the horizon. A renewal supersedes the old pass; a
  later fail does not erase a pass still in date.
- `solvara --db fleet.db lease expiry-report --as-of YYYY-MM-DD
  --within-days 180` — live leases whose notice deadline or end
  enters the horizon. Act before the deadline, not the end date:
  the report exits `1` once notice is due or a lease has lapsed
  while still active.
- `solvara --db fleet.db audit --limit 20` — most recent mutations,
  and who made them. Unexpected actors are a finding, not noise.
- `solvara --db fleet.db guarantee report --as-of YYYY-MM-DD` —
  active availability guarantees measured over the elapsed slice
  of their period; exits `1` while any is below its guaranteed
  availability to date. `ld_exposure_cents` is what would be owed
  if the period ended today, capped as agreed — an early warning
  in settlement units, not a forecast. A `capacity_missing` entry
  means the site has no installed base to measure against; fix
  the asset register, not the guarantee.
- `solvara --db fleet.db cppabuyer report --as-of YYYY-MM-DD` and
  `cppacontract report` — an active buyer with no contract is
  uncovered (null CFE), a covered buyer under target is
  below-target, and an active contract with no verified hours is
  silent. Chase them in that order: sign, verify hours, then
  close the CFE gap.
- `solvara --db fleet.db ixrequest report --as-of YYYY-MM-DD` —
  queue positions per cluster with overdue deposits/milestones,
  stale studies and withdrawn requests still holding paid
  deposits. Items due today are not overdue yet; a withdrawn
  request holding deposits clears only when the deposit is
  refunded or forfeited, second-person.

## Monthly checks

- `solvara --db fleet.db budget overspend --year YYYY --as-of
  YYYY-MM-DD` — approved/locked budgets with a category over its
  allocated-to-date phase. Follow with `budget variance CODE
  --as-of DATE` for the category and month table; the forecast is
  actuals plus allocations still to come, so it can exceed the
  budget total long before the year does. Draft budgets are not
  judged -- approve or delete them.
- `solvara --db fleet.db training stats --as-of YYYY-MM-DD` —
  attempts, pass rate, mean score and valid/expired passes per
  course. Expired passes exit `1` even when nobody is rostered on
  them; clear them by renewal, not by retiring the course.
- `solvara --db fleet.db --actor ops.lead plan compliance --as-of
  YYYY-MM-DD` — due occurrences completed on time, late, still
  open-overdue, and cancelled. A skipped occurrence stays visible
  as a cancellation; a falling compliance rate with rising
  cancellations is a planning problem, not a reporting one.

`SOLVARA_LOG=json` on any command emits structured JSON lifecycle
records (`command_started` + finished `command`, one
`command_id`) to stderr; `SOLVARA_LOG_FILE` mirrors them to a
rotating file. See [observability](observability.md).

## Backup

The database is a single SQLite file. Copy it while no writer is active,
or use the built-in backup command when available. Keep backups with
`0600` permissions; they contain the full audit trail.

A backup that has never been restored is a hope, not a backup. Drill
every backup you intend to rely on:

- `solvara --db fleet.db backup backups/fleet-YYYYMMDD.db`, then record
  its SHA-256 (`sha256sum backups/fleet-YYYYMMDD.db`) with the backup
  log; the digest is what later proves the file on disk is the file
  that was written.
- `solvara --db fleet.db backup-drill backups/fleet-YYYYMMDD.db
  --checksum <recorded-sha256>` immediately after taking it. Against a
  just-taken backup the drill must pass clean (exit `0`): it restores
  the file into a scratch database in a temporary directory, checks
  integrity, foreign keys, schema version and the registered table
  set, migrates an older backup to the current schema in scratch, and
  compares per-table row counts, the contents checksum and the schema
  objects with the live database. The live database and the backup
  file are never written, and the scratch copy is always removed.
- On a schedule (daily is a good default), drill the newest backup
  with `--allow-drift --strict`: differences from the live database
  are expected by then and are reported as `drift` without failing,
  while a corrupt file, foreign-key violations, an unsupported
  schema, a checksum mismatch, loose permissions or a stray
  `-wal` sidecar still fail the run. Alert on any non-zero exit and
  attach the `--json` payload; `failed_checks` names what broke and
  `mismatched_tables` shows exactly which tables moved.
- A failing drill means that backup is not restorable as claimed: do
  not hand-repair it, do not delete the evidence, take a fresh backup
  and drill that, and treat the gap since the last passing drill as
  the exposure window. If every backup fails, the live database is
  the only copy -- say so loudly before doing anything else.

## Recovery

Restore by pointing `--db` at the backup file and running `init`, which
applies any pending migrations. A database whose schema is newer than
the tool is refused rather than downgraded. Drill the backup first
(`backup-drill`, above): a passing drill has already proved the file
restores, migrates and answers with the expected counts, so recovery
is a copy and an `init`, not an experiment. After restoring, run
`health` and `status` and compare the row counts with the drill
payload's `counts` before letting writers back in.

## When something looks wrong

- A command exits `1` with a stable error code in `--json` output;
  the code, not the message, is the contract scripts should match.
  The payload's `error_report` path (default `<db>.errors/`) holds
  the structured report to attach to the ticket; an unexpected
  crash answers `internal_error` and its report carries the frames.
  Exit `2` is unusable input (`bad_date`, `bad_period`,
  `note_required`): fix the arguments, nothing was written. Exit
  `1` is a refusal against current state (`not_measured`,
  `period_not_ended`, `stale_revision`, `document_in_use`,
  `segregation_of_duties`, `*_not_found`): the register is
  unchanged, so read the named entity before retrying — most of
  these clear by doing the missing step (measure before settling,
  approve the newer revision, let a second person decide), never
  by repeating the same command.
- A report exiting `1` is not an error: it is the negative
  answer, with the full payload on stdout. Wrappers should alert
  on it and attach the payload; only a payload with an `error`
  key is a failed command.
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

## Offshore O&M logistics checks

- `solvara --db fleet.db oflbase report` — exits `1` while an
  active base holds no staged critical component, a staged lot
  sits below its minimum available stock, an approved heavy lift
  passes ninety percent of crane capacity, or an active
  mobilisation has overrun its end date. Check the staging lots
  before promising a campaign start; a planned lot is not stock
  until it is marked staged at an active base.
- Approve `ofllift` lifts second-person on or before the lift
  date. A forecast above the stated wind limit is refused rather
  than clamped, so re-plan the lift day instead of editing the
  forecast down.
- Activate `oflmob` mobilisations second-person; an overlapping
  active mobilisation of the same kind from the same base is
  refused, so complete or cancel the earlier campaign before
  promising the same quay twice.
## Scenario checks: month close, storm, commissioning

These are the operator sequences the scenario tests pin; run them
in order and treat a refusal as information, not an obstacle to
route around.

- **Month close.** Create the settlement, have a second person
  finalize it, generate billing, invoice, and watch `billing
  overdue --as-of` until the balance lands. A partial settlement
  (estimated or gapped readings) exits `1` on creation and needs
  explicit `--accept-partial` at finalization; the flag stays on
  the record, so an auditor can see the month closed on an
  estimate. Never void-and-recreate to make a partial month look
  clean: voiding frees the window, but the voided original stays
  in the register and the audit trail.
- **Fault repair.** The fault faults the asset immediately; do not
  return it to `operating` by hand. Work under an active permit,
  release the permit before completing the work order, resolve the
  fault with a resolution note, and let `report asset` price the
  downtime. If `permit_active` or `permit_unreleased` refuses, the
  lockout is still on -- find the lock holder, do not cancel the
  permit to force the transition.
- **Curtailment day.** Check `limit --at` inside and outside the
  window before planning battery dispatch. Charge plans must start
  from the last measured state of charge; `soc_discontinuity`
  means the register and the BMS disagree, and the honest fix is
  `--soc-reset` with a note naming the recalibration, never editing
  the plan to a convenient number.
- **Storm recovery.** Report the incident against the fault, let a
  second person investigate, and file the claim against the policy
  with the incident reference. Approved claim money commits against
  the cover limit and stays committed after settlement, so check
  `policy show` remaining cover before approving a second storm
  claim. The incident closes only when its corrective actions are
  verified; `action overdue --as-of` lists what is holding it open,
  worst first.
- **Commissioning.** An operating site with only an applied-for
  permit fails `sitepermit compliance` -- that is the report doing
  its job. After granting, prove the register with `health`,
  `metrics` and `status`, take an `export` and a `backup`, and
  restore the backup to a scratch target to prove it answers
  before handing the site to named users. The first named user
  must be an admin; after that, unknown actors cannot mutate.

## Feed scale and hostile input

- **Bulk feeds.** `bulk-import` is the way in for meter readings,
  telemetry samples and weather observations at volume. A file
  over 10,000 rows refuses whole (`too_many_rows`); split it by
  month. Re-importing a file already loaded is safe: every row
  refuses as a duplicate, nothing is written, and the partial
  answer itemises each line. Rows may arrive out of chronological
  order; the counter guards still chain them into one history.
- **Corrupt exchange files.** `verify` before `import`, always.
  Truncated, binary or wrong-schema exports refuse with a typed
  error and write nothing, and `restore` refuses a junk backup
  and an existing target without `--force`. For backups,
  `backup-drill` is the scratch restore: it proves the file
  restores and matches the live manifest (or reports the drift)
  without touching either, so there is no reason to discover a
  truncated backup during recovery.
- **Concurrent operators.** Several processes may open the same
  database; writers serialise through the five-second busy
  timeout. A writer that cannot get the lock fails cleanly with
  nothing written -- retry it rather than forcing anything. A
  race to create the same code has exactly one winner; the rest
  get `duplicate_code`.
- **Absurd values.** Magnitudes beyond the storable integer
  range, non-finite numbers and fractional watt-hours fail as
  validation (exit 2) with nothing written. Treat a stream of
  them as an upstream feed fault, not an operator typo.
