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
No Python handy? `docker compose run --rm solvara --actor ops.lead
init` runs the same CLI from the checkout's Compose file, with the
database in the `solvara-data` volume; every command below then
works as `docker compose run --rm solvara <command>` without the
`--db fleet.db` part. Contributors should start from the
[development guide](development.md) instead.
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

`health` runs named checks and exits `1` when degraded
(`--strict` also fails on warnings), so a cron wrapper can alert
on it; `metrics` is the daily glance, `audit` replays mutations
with their actors. For wrappers, `--json` gives machine-readable
output and failures write a tracked error report beside the
database, named in the payload — see
[observability](observability.md) and the
[runbook](runbook.md) for the full daily/weekly/monthly cadence,
including the guarantee, CPPA and interconnection-queue reports.

## 5. Sell synthetic inertia from a grid-forming unit

A grid-forming inverter sets its own voltage and frequency
reference, so it can promise synthetic inertia -- but only from
headroom it really has, at a tuning it has really proven. Register
the unit, prove the tuning with a second person's verification,
then sell part of the headroom:

```console
$ solvara --db fleet.db --actor ops.lead gfunit add GF-01 --site SITE-01 --name Inverter1 --control-mode virtual_synchronous_machine --rated-kw 500 --operating-kw 300 --inertia-s 5 --droop-percent 4 --nominal-freq-hz 50 --fault-current-pu 2.5
$ solvara --db fleet.db --actor ops.lead gftest add GT-01 --unit GF-01 --kind inertia_step --tested-on 2026-01-10 --measured-inertia-s 5.2 --measured-droop-percent 4.1 --response-ms 120
$ solvara --db fleet.db --actor assurance.lead gftest status GT-01 verified --on 2026-01-12
$ solvara --db fleet.db --actor ops.lead gfunit status GF-01 active
$ solvara --db fleet.db --actor ops.lead gfcontract add GF-C1 --unit GF-01 --buyer GridCo --service synthetic_inertia --starts-on 2026-02-01 --ends-on 2027-02-01 --committed-kw 150 --min-inertia-s 4.5 --rate-usd-per-kw-month 12 --response-deadline-ms 250
$ solvara --db fleet.db --actor ops.lead gfcontract status GF-C1 active
$ solvara --db fleet.db --actor ops.lead gfevent add GE-01 --unit GF-01 --contract GF-C1 --kind frequency_drop --occurred-on 2026-03-01 --rocof-hz-per-s 1 --freq-deviation-hz 0.4 --response-kw 95 --response-ms 180 --duration-s 10 --energy-kwh 0.2
$ solvara --db fleet.db --actor assurance.lead gfevent status GE-01 verified --on 2026-03-02
$ solvara --db fleet.db --actor ops.lead gfsettle add GS-01 --contract GF-C1 --period-start 2026-02-01 --period-end 2026-03-01 --available-minutes 40320 --delivered-kwh 40 --due-on 2026-03-15
$ solvara --db fleet.db --actor finance.lead gfsettle status GS-01 confirmed --on 2026-03-02
$ solvara --db fleet.db gfunit report --as-of 2026-03-15
$ solvara --db fleet.db gfcontract report --as-of 2026-03-15
```

The unit's 200 kW of headroom caps what contracts may commit, the
event's expected response derives from the swing equation, and the
February settlement pays pro-rata to 28 days of full availability.
Both reports exit `1` when the position needs attention.

## 6. Keep manuals and training in date

Operating assets need an approved manual, and crew need training
that has not lapsed. Both are dated registers with a report that
exits `1` on the negative answer, so they belong in the same
morning-check habit as `health`:

```console
$ solvara --db fleet.db --actor ops.lead document add DOC-PV-MANUAL --revision 1 --kind manual --title "PV manual" --review-due-on 2027-01-01 --asset PV-01
$ solvara --db fleet.db --actor doc.controller document approve DOC-PV-MANUAL --revision 1 --effective-on 2026-03-01
$ solvara --db fleet.db document review --as-of 2026-03-15 --within-days 90
$ solvara --db fleet.db document coverage --as-of 2026-03-15
$ solvara --db fleet.db --actor ops.lead crew add CR-01 --name "Tech One" --role electrician --home-site SITE-01
$ solvara --db fleet.db --actor ops.lead training course-add CRS-HV --title HighVoltageSafety --provider AcmeTraining --kind electrical --level 4 --duration-hours 7.5 --validity-months 24
$ solvara --db fleet.db --actor ops.lead training record-add REC-01 --crew CR-01 --course CRS-HV --completed-on 2026-03-10 --assessor assessor.a --result pass --score-percent 87.5
$ solvara --db fleet.db training expiring --as-of 2026-03-15 --within-days 90
$ solvara --db fleet.db training stats --as-of 2026-03-15
```

Approval is a second person's decision (`doc.controller`, not the
author), and only the approved revision counts: a draft manual
covers nothing, and a superseded revision's old review date stops
flagging once its successor is approved. `document review` splits
approved documents into overdue (due before `--as-of`) and due
soon (due on or before the horizon day); due today is due soon,
not overdue. Coverage accepts an asset manual, a site manual or
a fleet-wide manual, in that stacking order.

Training expiry judges the latest pass per crew member and course:
a renewal supersedes the older pass, a later fail does not erase a
pass still in its validity window, and a pass is valid through
its expiry day. `training stats` counts every attempt in the pass
rate and mean score, then splits passes into valid and expired at
the `--as-of` date; it exits `1` while expired passes exist.

## 7. Rent, preventive plans and the O&M budget

Three registers answer "what falls due, and are we inside the
money" without a spreadsheet. The lease generates its rent
schedule once and payments accumulate against it; the plan
materialises quarterly work orders anchored on the 31st; the
budget phases allocations by month and reports variance against
actual cost entries.

```console
$ solvara --db fleet.db --actor ops.lead lease add LSE-01 --site SITE-01 --landlord AcmeFarms --parcel P-9 --area-m2 50000 --starts-on 2026-01-01 --ends-on 2029-01-01 --annual-rent-usd 12000 --escalation-percent 2.5 --notice-days 180 --renewal-option
$ solvara --db fleet.db --actor ops.lead lease status LSE-01 active
$ solvara --db fleet.db --actor ops.lead lease schedule LSE-01
$ solvara --db fleet.db --actor ops.lead lease pay LSE-01-260101 --amount-usd 1000 --on 2026-01-01
$ solvara --db fleet.db --actor ops.lead lease pay LSE-01-260201 --amount-usd 1000 --on 2026-02-01
$ solvara --db fleet.db --actor ops.lead lease pay LSE-01-260301 --amount-usd 1000 --on 2026-03-01
$ solvara --db fleet.db lease rent-report --as-of 2026-03-15
$ solvara --db fleet.db lease expiry-report --as-of 2026-03-15 --within-days 180
$ solvara --db fleet.db --actor ops.lead plan add PM-01 --asset PV-01 --title QuarterlyInspection --starts-on 2026-01-31 --interval-months 3 --lead-days 14 --estimated-hours 4.5 --assigned-to tech.a
$ solvara --db fleet.db --actor ops.lead plan generate PM-01 --horizon-end 2026-12-31
$ solvara --db fleet.db --actor ops.lead plan due --as-of 2026-01-15 --within-days 30
$ solvara --db fleet.db --actor ops.lead plan compliance --as-of 2026-01-15
$ solvara --db fleet.db --actor ops.lead budget add BUD-01 --year 2026 --amount-usd 1200 --site SITE-01
$ solvara --db fleet.db --actor ops.lead budget allocate BUD-01 --category labour --month 1 --amount-usd 600
$ solvara --db fleet.db --actor ops.lead budget allocate BUD-01 --category parts --month 2 --amount-usd 600
$ solvara --db fleet.db --actor finance.lead budget approve BUD-01
$ solvara --db fleet.db budget variance BUD-01 --as-of 2026-01-31
$ solvara --db fleet.db budget overspend --year 2026 --as-of 2026-01-31
```

Rent due today is due but not overdue, a part payment reports
only its outstanding remainder, and paid or waived periods leave
every bucket. The expiry report flags a lease when its notice
deadline (end minus notice days) enters the horizon, and exits
`1` once that deadline has passed or the lease has lapsed while
still active. Plan generation is idempotent -- re-running it with
a later horizon adds only the missing occurrences -- and month
intervals anchor on the start day, so this plan falls due on
Jan 31, Apr 30, Jul 31 and Oct 31, never drifting. Skipping an
occurrence cancels its work order, so compliance still sees it.

Budget approval needs allocations summing to the budget amount
exactly, by a second person. Variance phases allocations through
the as-of month (January here: 600 of labour), counts actual and
approved cost entries incurred up to the as-of day, and forecasts
the year end as actuals plus allocations still to come, so early
overspending pushes the forecast above the budget total.
`budget overspend` judges only approved or locked budgets; a
draft is not a baseline yet.

## Where to go next

- [Command reference](commands.md) — every command and flag.
- [Development guide](development.md) — local, Compose and
  devcontainer setups, and how changes are made.
- [Operations runbook](runbook.md) — daily checks, backup,
  recovery, and what to do when something looks wrong.
- [Architecture](architecture.md) and the
  [decision records](adr/README.md) — why the tool is shaped
  the way it is.
- [Security](../SECURITY.md) — what the actor/role model does
  and does not guarantee over a local file.

## Troubleshooting the first hour

| Symptom | First move |
| --- | --- |
| `actor_required` | Name the human or job with `--actor` or `SOLVARA_ACTOR`; the audit trail is only as good as its actors. A few report commands (`plan due`, `plan compliance`) take an actor too. |
| A status transition is refused | `show` the entity, check its current status, and walk the intermediate steps; the error names both states. |
| A settlement is partial | Fix the estimated or gapped readings if you can; otherwise a second person finalizes with explicit partial acceptance, and the record keeps the flag. |
| `health` reports degraded | Do not hand-repair rows. Foreign-key violations mean the file was edited outside the tool; restore from backup so the audit trail stays truthful. The runbook walks through recovery. |
| A report exits `1` with no error | That is the negative answer, not a failure: overdue rent, an uncovered asset, an expired pass, an overspent category, an uncovered CPPA buyer, an at-risk guarantee. Read the flagged rows, not the exit code alone. |
| `segregation_of_duties` | You created or measured the item; a second person must approve, settle or verify it. The register is unchanged. |
| `bad_period` / `bad_date` (exit `2`) | The dates as given cannot be used — a reversed window, a review date before the effective date, a settlement before its measurement. Fix the arguments; nothing was written. |
| `*_not_found` on a report filter | The filter resolves: `--site`, `--buyer` and `--contractor` must name a real register entry. A free-form label such as `--cluster` instead returns an empty report. |

## Where the workflows are proven

The tour above touches one register at a time. Whole workflows --
closing a month from meter readings to a paid invoice, repairing a
fault under permit, riding out a curtailment day on the battery,
allocating a community-solar month, recovering from storm damage,
and commissioning a greenfield site -- are exercised end to end by
the scenario suites in the test tree, and the command reference's
scenario walkthroughs map each one to its command chain. When a
refusal in the table above surprises you, the matching scenario is
usually the shortest explanation of which step, actor or gate the
register was waiting for.

The same registers are also proven at feed scale and under
hostile input: bulk-imported months of readings, telemetry and
weather aggregate exactly, a sixty-site fleet lists and searches
without widening on wildcard characters, corrupt export and
backup files refuse whole, and concurrent operators serialise
without losing each other's writes. The scale and robustness
suites in the test tree state each invariant; the runbook's
feed-scale section gives the operator checks.
