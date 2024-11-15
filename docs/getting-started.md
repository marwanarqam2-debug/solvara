# Getting started

A fifteen-minute tour: create a database, register a site and an
asset, meter a month of export, settle it, and check the result
the way an operator would each morning. Every `solvara` command
in this page is executed by the test suite against a fresh
database, so the tour cannot drift away from the CLI it
describes.

## Before you start

Solvara needs Python 3.10 or newer and nothing else at runtime:
no database server, no network, no configuration file. State
lives in one SQLite file you name with `--db` (or `SOLVARA_DB`).
Mutations need a named actor, `--actor` (or `SOLVARA_ACTOR`),
because every change is written to the audit trail under that
name. Reads do not need an actor until users are registered;
after that, viewers are read-only.

Three conventions explain most of what you will see:

- **Exact units.** Money is USD cents, energy watt-hours, power
  watts, ratios basis points. Decimal input like `--rated-kw
  500` is parsed exactly; input needing a fractional stored
  unit is refused, never rounded.
- **Exit codes.** `0` answered, `1` negative or partial answer
  (not found, conflict, over a limit, a report with a concern),
  `2` unusable input or environment. Scripts should match the
  stable `error` code in `--json` output, not the message.
- **State machines.** Sites, assets, settlements and most other
  registers move through named statuses in a fixed order. The
  tool refuses transitions that skip a step, and says why.

## 1. Create the database and a site

```console
$ solvara --db fleet.db --actor ops.lead init
$ solvara --db fleet.db --actor ops.lead site add SITE-01 --name "North Field" --kind hybrid --grid-limit-kw 1000
$ solvara --db fleet.db --actor ops.lead asset add PV-01 --site SITE-01 --kind solar_array --name "Array 1" --rated-kw 500
$ solvara --db fleet.db --actor ops.lead asset status PV-01 installed
$ solvara --db fleet.db --actor ops.lead asset status PV-01 operating
$ solvara --db fleet.db --actor ops.lead site status SITE-01 commissioning
$ solvara --db fleet.db --actor ops.lead site status SITE-01 operating
$ solvara --db fleet.db site capacity SITE-01
```

Entity codes (`SITE-01`, `PV-01`) are uppercase and stable:
they are how exports, audit entries and other registers refer
to the entity forever, so choose them like you mean it. A site
only enters `operating` once it has an operating asset, and
`site capacity` exits `1` if operating capacity ever exceeds
the grid export limit.

## 2. Meter a month and settle it

Meters hold cumulative readings; energy for a window is the
difference, with monotonicity, resets and estimated quality
handled explicitly. Tariffs price export and import for the
settlement.

```console
$ solvara --db fleet.db --actor ops.lead meter add M-EXP-01 --site SITE-01 --kind export
$ solvara --db fleet.db --actor ops.lead meter add M-IMP-01 --site SITE-01 --kind import
$ solvara --db fleet.db --actor ops.lead tariff add T-EXP-01 --site SITE-01 --kind export --price-usd-per-kwh 0.10 --valid-from 2026-01-01T00:00:00Z
$ solvara --db fleet.db --actor ops.lead tariff add T-IMP-01 --site SITE-01 --kind import --price-usd-per-kwh 0.20 --valid-from 2026-01-01T00:00:00Z
$ solvara --db fleet.db --actor ops.lead reading add M-EXP-01 --at 2026-01-01T00:00:00Z --cumulative-kwh 1000
$ solvara --db fleet.db --actor ops.lead reading add M-EXP-01 --at 2026-01-31T00:00:00Z --cumulative-kwh 3400
$ solvara --db fleet.db --actor ops.lead reading add M-IMP-01 --at 2026-01-01T00:00:00Z --cumulative-kwh 500
$ solvara --db fleet.db --actor ops.lead reading add M-IMP-01 --at 2026-01-31T00:00:00Z --cumulative-kwh 700
$ solvara --db fleet.db --actor ops.lead settlement create SET-01 --site SITE-01 --from 2026-01-01T00:00:00Z --to 2026-02-01T00:00:00Z
$ solvara --db fleet.db --actor finance.lead settlement finalize SET-01
```

January exported 2400 kWh at 10 cents and imported 200 kWh at
20 cents, so the settlement nets exactly 20000 cents. Note the
finalize actor: settlement finalization is a second-person
decision, so `ops.lead` — who created it — would be refused.
If any reading in the window were estimated, the settlement
would be created flagged partial and finalizing would require
explicitly accepting the partial data.

## 3. Record a fault and clear it

```console
$ solvara --db fleet.db --actor ops.lead fault add FLT-01 --asset PV-01 --detected-at 2026-02-02T09:00:00Z --severity major --description "Inverter trip"
$ solvara --db fleet.db fault list --status open
$ solvara --db fleet.db --actor ops.lead fault status FLT-01 acknowledged
$ solvara --db fleet.db --actor ops.lead fault status FLT-01 resolved --resolution "Replaced fan"
```

Recording a fault on an operating asset moves the asset to
`faulted`; resolving the fault is a deliberate status change,
not a side effect of editing a description.

## 4. The morning checks

```console
$ solvara --db fleet.db health
$ solvara --db fleet.db metrics
$ solvara --db fleet.db audit --limit 5
$ solvara --db fleet.db status
```

`health` runs named checks (integrity, foreign keys, schema,
journal mode, freelist, audit trail) and exits `1` when
degraded, so a cron wrapper can alert on it; `health --strict`
also fails on warnings. `metrics` is the daily glance —
operating capacity, open faults and work, overdue billing,
recent audit volume — in JSON, text, or Prometheus exposition
with `--prometheus`. `audit` replays mutations in order with
the actor responsible for each.

For wrapper scripts, add `--json` anywhere before the command
for machine-readable output, `--request-id` to correlate the
invocation with your scheduler's run id, and
`SOLVARA_LOG=json` for one structured log line per command on
stderr. See [observability](observability.md).

## Where to go next

- [Command reference](commands.md) — every command and flag.
- [Operations runbook](runbook.md) — daily checks, backup,
  recovery, and what to do when something looks wrong.
- [Architecture](architecture.md) and the
  [decision records](adr/README.md) — why the tool is shaped
  the way it is.
- [Security](../SECURITY.md) — what the actor/role model does
  and does not guarantee over a local file.

## Troubleshooting the first hour

- **`actor_required`** — a mutation without `--actor` or
  `SOLVARA_ACTOR`. Name the human or job making the change;
  the audit trail is only as good as its actors.
- **A status transition is refused** — the register is in a
  state that cannot move directly to the target. `show` the
  entity, check its current status, and walk the intermediate
  steps; the error names both states.
- **A settlement is partial** — a reading in the window is
  estimated, a reset straddles the boundary, or coverage has a
  gap. Fix the readings if you can; otherwise a second person
  finalizes with explicit partial acceptance, and the record
  keeps the flag.
- **`health` reports degraded** — do not hand-repair rows.
  Foreign-key violations mean the file was edited outside the
  tool; restore from backup so the audit trail stays truthful.
  The runbook walks through recovery.
