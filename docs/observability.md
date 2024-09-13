# Observability

Solvara is a local CLI, so observability means three things an
operator or a wrapper script can rely on: structured command logs,
a health check that actually checks, and operational counters.

## Structured command logs

Set `SOLVARA_LOG=json` to emit one JSON object per command to stderr:

```console
$ SOLVARA_LOG=json solvara --db fleet.db site list
{"actor": "", "command": "site list", "duration_ms": 3.1, "event": "command", "level": "info", "logger": "solvara", "status": 0}
```

Every command is recorded, including failures: an error record
carries the stable error `code` (for example `site_not_found`) and
the exit status. Fields:

- `command` — command path, e.g. `battery plan`
- `actor` — the `--actor` value, empty for anonymous reads
- `status` — the process exit code (`0` answered, `1` negative or
  partial, `2` unusable input or environment)
- `duration_ms` — wall time inside the command
- `error` — present only on error records

Logs go to stderr so stdout stays pipeable. With `--json`, the
payload is on stdout for success and the error object is on stderr;
log lines are single-line JSON, distinguishable from the pretty
printed error object by parsing line by line.

## Health

`solvara --db fleet.db health` reports:

- SQLite `integrity_check` result
- foreign-key violation count
- schema version versus the version this build expects
- journal mode and database size in bytes
- timestamp of the most recent audit entry
- row counts per table

Status is `ok` only when integrity passes, there are no foreign-key
violations, and the schema matches; otherwise the command reports
`degraded` and exits `1`, so a cron wrapper can alert on it.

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
