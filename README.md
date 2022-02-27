# Solvara

Solvara is a production-quality command-line tool for operating a
renewable-energy generation fleet: generation sites, solar arrays, wind
turbines, battery storage and inverters, metering and generation
readings, grid export and curtailment, energy settlements in USD cents,
maintenance work orders with safety permits, inspections, faults and
outages, crew certification and scheduling, performance reporting,
import/export, backup/restore, and a full audit trail.

It is a single-file-database tool (SQLite) with no runtime dependencies,
built for a small operations team that needs exact arithmetic and honest
state machines rather than a spreadsheet.

## Quick start

```console
$ solvara --db fleet.db --actor ops.lead init
$ solvara --db fleet.db --actor ops.lead site add SITE-01 --name "North Field" --kind hybrid --grid-limit-kw 1000
$ solvara --db fleet.db --actor ops.lead asset add PV-01 --site SITE-01 --kind solar_array --name "Array 1" --rated-kw 500
$ solvara --db fleet.db --actor ops.lead asset status PV-01 installed
$ solvara --db fleet.db --actor ops.lead asset status PV-01 operating
$ solvara --db fleet.db site capacity SITE-01
```

Every command accepts `--json` for machine-readable output. Mutations
require `--actor` (or `SOLVARA_ACTOR`) and are written to the audit
trail in the same transaction as the change.

## Conventions

- Money is USD cents (integers); energy is watt-hours; power is watts.
  Decimal input is parsed exactly and fractional units are refused.
- All timestamps are ISO-8601 with a timezone offset, stored in UTC.
- Exit codes: `0` answered, `1` negative or partial answer (not found,
  conflict, over a limit), `2` unusable input or environment.
- Entity codes are uppercase (`SITE-01`, `PV-01`) and stable in exports.

## What it covers

- Sites and assets (solar arrays, wind turbines, batteries, inverters)
  with lifecycle state machines and grid-limit capacity checks.
- Meters and cumulative readings with monotonicity, resets, estimated
  quality, multipliers, and partial-answer energy windows.
- Tariffs, curtailment windows with effective-limit lookup, and
  interval-priced settlements in USD cents with segregation-of-duties
  finalization.
- Work orders gated by lockout/tagout safety permits, inspections,
  faults, and outages.
- Crew certifications and shift scheduling with overlap, rest, length,
  and duty-certification rules; spare-part consumption per work order.
- Performance reporting (capacity factor, availability, specific
  yield), JSON export/import, backup/restore, health, metrics, user
  roles, and a full audit trail.

## Documentation

- [Command reference](docs/commands.md)
- [Architecture](docs/architecture.md)
- [Operations runbook](docs/runbook.md)
- [Security](SECURITY.md)
- [Contributing](CONTRIBUTING.md)
- [Changelog](CHANGELOG.md)

## Licence

MIT. See [LICENSE](LICENSE).
