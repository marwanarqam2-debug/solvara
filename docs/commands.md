# Command reference

Global options come before the command: `--db PATH` (or `SOLVARA_DB`),
`--actor NAME` (or `SOLVARA_ACTOR`, required for mutations), `--json`,
`--version`.

Exit codes: `0` answered, `1` negative or partial answer, `2` unusable
input or environment. Errors carry a stable `error` code in JSON mode.

## Core

- `init` — create or migrate the database.
- `status` — version, schema version, and row counts per table.
- `audit [--entity E] [--code C] [--limit N]` — audit trail, oldest first.

## Sites

- `site add CODE --name NAME --kind solar|wind|hybrid|storage --grid-limit-kw KW [--timezone TZ] [--commissioned-on DATE]`
- `site list [--status S] [--kind K] [--search TEXT]`
- `site show CODE`
- `site status CODE planned|commissioning|operating|suspended|decommissioned`
  — lifecycle transitions are enforced; entering `operating` requires
  at least one operating asset.
- `site capacity CODE` — rated capacity by asset kind/status against the
  grid export limit; exits `1` when operating capacity exceeds the limit.

## Assets

- `asset add CODE --site SITE --kind solar_array|wind_turbine|battery|inverter --name NAME --rated-kw KW [--capacity-kwh KWH] [--installed-on DATE]`
  — capacity is required for batteries and refused for other kinds;
  asset kinds are checked against the site kind.
- `asset list [--site SITE] [--kind K] [--status S]`
- `asset show CODE`
- `asset status CODE planned|installed|operating|maintenance|faulted|curtailed|decommissioned`
