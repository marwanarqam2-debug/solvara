# Observability

Solvara is a local CLI, so observability means five things an
operator or a wrapper script can rely on: structured command logs
across the whole command lifecycle, a health check that actually
checks, tracked error reports, operational counters, and optional
hosted error tracking for crashes.

## Structured command logs

Set `SOLVARA_LOG=json` to emit JSON log records to stderr. Every
command emits a lifecycle pair sharing one `command_id` (the same
correlation value as `--request-id` / `SOLVARA_REQUEST_ID`, minted
per invocation when nobody supplies one):

```console
$ SOLVARA_LOG=json solvara --db fleet.db site list
{"actor": "", "command": "site list", "command_id": "c99ec94aadb80d99", "event": "command_started", "level": "info", "logger": "solvara", "phase": "started", "request_id": "c99ec94aadb80d99", "ts": "2026-12-24T21:54:51.863Z"}
{"actor": "", "command": "site list", "command_id": "c99ec94aadb80d99", "duration_ms": 3.1, "event": "command", "level": "info", "logger": "solvara", "outcome": "success", "phase": "finished", "request_id": "c99ec94aadb80d99", "status": 0, "ts": "2026-12-24T21:54:51.866Z"}
```

A `command_started` with no matching finish is a process that died
mid-command (kill, OOM, power) — indistinguishable from "never ran"
in a finish-only log. Every finish is recorded, including failures:
an error record carries the stable error `code` (for example
`site_not_found`) and the exit status. Fields:

- `command` — command path, e.g. `battery plan`
- `command_id` / `request_id` — the invocation's correlation id
- `actor` — the `--actor` value, empty for anonymous reads
- `phase` — `started` on the opening record, `finished` on the close
- `outcome` — `success` (0), `negative` (1) or `error` (2)
- `status` — the process exit code (`0` answered, `1` negative or
  partial, `2` unusable input or environment)
- `duration_ms` — wall time inside the command
- `error` — present only on error records

Events inside a command ride the same stream under the same
`command_id`, each under its component logger (`solvara.store`,
`solvara.health`, `solvara.transfer`, `solvara.access`,
`solvara.errors`) so a wrapper can filter by subsystem on the
`logger` field: `schema_migrated` (from/to versions, after the
commit), `health_checked` (status, failed checks, warnings, disk
headroom, tracked-report and error-log counts),
`error_report_written` (error code and report file name),
`export_written` / `backup_written` / `restore_applied` /
`import_applied` / `import_dry_run` (file basename, row/byte
counts — never a directory layout) and `authorization_denied`
(command, actor, error code) for refused mutations. `SOLVARA_LOG_LEVEL` raises/lowers severity
filtering; an unrecognised value falls back to `info` rather than
failing the command being observed.

With the `observability` extra installed
(`pip install 'solvara[observability]'`) records are built and
rendered through structlog's processor pipeline — bound fields,
level/logger/timestamp processors, JSON renderer — over the same
stderr/file transport. Without the extra the built-in formatter
renders the identical record shape; `health` reports which
pipeline is active as `structured_logging` (`structlog` or
`stdlib`). The extra changes the pipeline, never the contract.

Logs go to stderr so stdout stays pipeable. `SOLVARA_LOG_FILE=path`
additionally mirrors records to a size-rotated JSON log file
(`SOLVARA_LOG_MAX_BYTES`, default 5 MiB; `SOLVARA_LOG_BACKUPS`,
default 3) for wrappers that would rather tail a file; an
unopenable log file is ignored, never fatal. With `--json`, the
payload is on stdout for success and the error object is on stderr;
log lines are single-line JSON, distinguishable from the pretty
printed error object by parsing line by line.

## Error reports

Every command that ends in a typed error — and every unexpected
crash — writes one structured JSON report and names it in the error
payload as `error_report` (text mode appends `[report PATH]`):

```console
$ solvara --db fleet.db --json site show NOPE-01
{
  "error": "site_not_found",
  "error_report": "fleet.db.errors/solvara-error-20261224T215452.404Z-131fcdde269269ba.json",
  "message": "site not found: NOPE-01",
  "request_id": "c99ec94aadb80d99"
}
```

A report carries the timestamp, command, actor, `command_id`, stable
error code, message, exit status, duration, Solvara/schema versions,
the database basename (never the operator's directory layout), and
Python/platform. Unexpected exceptions are answered with the stable
`internal_error` code and exit `2` instead of a raw traceback, and
their report (`"kind": "crash"`) includes the traceback frames;
typed refusals carry no frames — their code and message are the
whole story.

Reports live in `<db>.errors/` beside the database; override with
`--error-report-dir` or `SOLVARA_ERROR_REPORT_DIR`, disable with
`SOLVARA_ERROR_REPORTS=off`. Only the newest reports are kept
(`SOLVARA_ERROR_REPORT_KEEP`, default 50), writes are atomic at
0600, and a report that cannot be written never masks the original
error.

## Hosted error tracking (Sentry)

Local reports answer "what failed on this machine"; an operator
running many installs also wants crashes grouped across machines.
Install the `observability` extra and set `SOLVARA_SENTRY_DSN`
(or `SENTRY_DSN`) and unexpected exceptions (`internal_error`)
and database errors (`database_error`) are reported to Sentry,
tagged with the stable error code, command path, request id and
Solvara version; the error payload then carries
`error_tracking_id`. Typed domain refusals are answers, not
defects, and are never sent.

Tracking is off unless both the extra and a DSN are present, and
a bad DSN or unreachable Sentry never fails the command.
`send_default_pii` and tracing are off, the actor is never
attached, and a scrub step strips environment variables, frame
locals and credential-shaped fields before an event leaves the
machine. `SOLVARA_ENV` names the environment (default
`production`). `health` and `metrics` report
`error_tracking_configured` / `error_tracking_installed` /
`error_tracking_active` — the three ways "I set the DSN but
nothing arrives" can happen — without echoing the DSN.

## Persistent error log

Every written report also appends one compact line to
`errors.jsonl` in the same directory (0600, newest
`SOLVARA_ERROR_LOG_KEEP` entries kept, default 1000). The log is
the long memory the pruned report files are not: it records
failures — including database errors against a database that will
not open, which is why it is a file and not a table — long after
their report files rotate away. Inspect it with:

```console
$ solvara --db fleet.db errors list --kind crash --limit 5
$ solvara --db fleet.db errors show <report-id-prefix|request-id>
$ solvara --db fleet.db errors summary   # exit 1 while crashes exist
$ solvara --db fleet.db errors trend --days 30  # exit 1 if crashes in window
```

`errors trend [--days N] [--as-of DATE]` buckets the log by UTC
day, code and kind over the `N` calendar days ending on `DATE`
(default 30 ending today), quiet days included, and totals the
previous equal-length window alongside, so a wrapper can poll
"are crashes still happening" — exit `1` only while a crash falls
inside the window, where `errors summary` keeps alerting on any
crash still on record. Entries whose `ts` cannot be parsed are
counted as `undated`, never guessed into a bucket.

`errors show` joins the log entry with its full report (traceback
for crashes) while that file still exists and reports
`report_available: false` after pruning. A torn or hand-edited log
line is counted as `corrupt_lines` and skipped, never fatal.
`health` and `metrics` carry the log totals (`error_log_total`,
`error_log_crashes`, last error/time); crashes warn in the health
`error_reports` check so `--strict` wrappers notice them.

## Health

`solvara --db fleet.db health` reports named checks (`pass`, `warn`
or `fail`, each with a detail) plus the facts behind them:

- SQLite `integrity_check` result and foreign-key violation count
- schema version versus the version this build expects
- journal mode, page/freelist accounting, database size in bytes
- database file size versus page accounting, WAL and journal sizes
- free disk headroom on the database volume (`disk_free_bp`; warns
  under 10% free, fails under 2%)
- foreign-key enforcement, `synchronous`, busy timeout, encoding,
  SQLite version, index/trigger/view counts
- timestamp of the most recent audit entry, row counts per table
- tracked error-report count, the newest report's name, and the
  persistent error-log totals (entries, crashes, last error)

Status is `ok` only when no check fails; otherwise the command
reports `degraded` and exits `1`, so a cron wrapper can alert on it.
Warnings (freelist bloat, empty audit trail, non-durable journal,
disk pressure, an oversized WAL, `synchronous=OFF`) do not change
the exit status unless `--strict` promotes them to `1`.

## Metrics

`solvara --db fleet.db metrics` reports operational counters:
operating sites/assets and their rated watts, open faults and
outages, open work orders, active permits, scheduled dispatch plans,
decommissioning in progress, overdue invoiced billing periods,
reading and finalized-settlement counts, and audit entries. Money and
energy detail belong to `settlement`, `billing overdue`, and
`report` commands; metrics are the daily glance, not the ledger.

## Audit trail

Every mutation writes an audit entry in the same transaction as the
change, so the trail cannot claim a change that rolled back.
`solvara --db fleet.db audit [--entity TYPE] [--limit N]` reads it
back in order.

Virtual power plant mutations audit under the entity types
`vpp_portfolio`, `vpp_enrollment`, `vpp_dispatch_signal`,
`vpp_market_bid`, `vpp_baseline`, `vpp_availability` and
`vpp_settlement`, with actions such as `vppdispatch.add` and
`vppsettlement.status`, so `audit --entity vpp_dispatch_signal`
replays one register's history. Second-person decisions
(dispatch completion, bid acceptance, baseline and availability
verification, settlement confirmation and settling) are attributed
to the deciding actor, distinct from the creator in the same
trail. The four VPP reports (`vppportfolio report`,
`vppdispatch report`, `vppbid report`, `vppavailability report`)
exit `1` on concern, so a wrapper can alert on below-target
capacity, failed or overdue signals, unsettled accepted bids and
below-target availability without parsing the payload.
