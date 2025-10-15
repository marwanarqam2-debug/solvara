# Development guide

Everything a new contributor needs to get from a fresh checkout to
a green `make check`, in whichever environment they prefer. The
three setups below install the same locked toolchain from
`uv.lock`; pick one, they are interchangeable mid-task because all
state is either the checkout or a named SQLite file.

## Setup

### Local (uv + make)

Needs Python 3.10 or newer, [uv](https://docs.astral.sh/uv/) and
make. From the checkout root:

```console
$ make setup
$ make run ARGS="--db fleet.db --actor ops.lead init"
$ make check
```

`make setup` runs `pip install -e ".[dev]"` and prints the
CLI version. Without make (Windows), run the uv commands directly:
`pip install -e ".[dev]"`, then `pytest`,
`ruff check src tests tools`, `mypy src`.

### Docker Compose (no local Python)

```console
$ docker compose --profile dev run --rm dev make check
$ docker compose --profile dev run --rm dev bash
```

The `dev` service builds the Dockerfile `dev` target (locked dev
extra, git, make), bind-mounts the checkout at `/app`, and keeps
its virtualenv in `/opt/venv` so the mount cannot hide the
toolchain. The fleet database lives in the `solvara-data` volume
at `/data/solvara.db`, shared with the runtime service, so data
created while developing is visible to
`docker compose run --rm solvara status` and vice versa. After a
`uv.lock` change, run `make sync` inside the container (or rebuild
the image) to refresh `/opt/venv`.

### Devcontainer (VS Code)

Open the folder and choose "Reopen in Container". The
devcontainer builds the same `dev` target, mounts the checkout at
`/app` and the `solvara-data` volume at `/data`, runs
`make setup` on creation, and initializes the database on start.
Python, Pylance and Ruff extensions are preconfigured against
`/opt/venv`; pytest discovery points at `tests/`.

## Everyday commands

| Task | Command |
| --- | --- |
| All gates except coverage/audit | `make check` |
| Full local mirror of CI | `make ci` |
| One test file | `make test TEST=tests/test_weather.py` |
| Coverage gate | `make coverage` |
| Dependency audit (pip-audit) | `make audit` |
| SBOM from the lockfile | `make sbom` / `make sbom-check` |
| Format the tree | `make format` |
| Run the CLI | `make run ARGS="--db fleet.db status"` |
| Scratch database | `make init DB=fleet.db ACTOR=ops.lead` |
| Runtime image | `make docker-build` |
| One command in Compose | `make compose-run ARGS="--actor ops.lead init"` |
| Shell in the dev service | `make compose-dev` |
| Remove caches/build output | `make clean` (never deletes databases) |

CI's quality job runs these same Makefile targets; the test matrix
(three operating systems, Python 3.10-3.12) runs plain uv because
make is not in the Windows base image. Dependency auditing is its
own CI job (`make audit-report`, JSON report kept as an artifact)
so it can also run weekly on a schedule -- new advisories land
against pinned versions without a commit here -- and tagged
releases attach a CycloneDX SBOM (`make sbom`), `SHA256SUMS` and
signed provenance/SBOM attestations. If a command here and CI
ever disagree, that is a bug in one of them -- the
dev-experience guard test (`tests/test_devexperience.py`) checks
that every target named in CI and the docs exists.

## Repository layout

- `src/solvara/` -- the package. Domain registers are flat modules
  (`sites.py`, `battery.py`, ...), CLI wiring is `cli_*.py`, and
  the shared seams are `store.py` (SQLite, transactions, audit),
  `entity*.py` (register lifecycle/presentation), `validate.py`,
  `timeutil.py`, `units.py` (exact integer arithmetic) and
  `render.py` (output shapes). Schema migrations are append-only
  in `schema.py` and `migrations_*.py`; never edit a shipped
  migration. No module exceeds 500 lines: split a growing module
  at a seam, keep the first part in place, move the rest verbatim
  and re-export under the existing name. Every module must stay
  reachable from the CLI, the package init or the tests -- a
  parallel split that produces two copies of one seam keeps the
  reachable copy and deletes the other in the same change, never
  leaving an orphan duplicate to diverge. The guards are
  `tests/test_module_layout.py`,
  `tests/test_canonical_surfaces.py` and
  `tests/test_migration_submodules.py`.
- `tests/` -- one file per domain area plus guard tests
  (hygiene, documented examples, dynamic-SQL, dev-experience).
  `tests/conftest.py` provides the `run` fixture, which drives the
  real CLI entry point against a temporary database, and factories
  for seeded registers. Tests assert exact values, error codes and
  exit codes, not code shape. Thin report/lifecycle modules get a
  dedicated file named after the module (for example
  `tests/test_lease_reports.py` for `lease_reports.py`, and the
  `cppa_reports`, `interconnect_reports`, `guarantee_reports`,
  `guarantee_measurement`, `cost_reports` and `document_ops`
  files alongside it): seed through the CLI so the register rules
  are exercised, then call the module directly with a `Store` on
  the same database and pin the boundary arithmetic -- due today
  versus overdue, the horizon day itself, zero horizons, empty
  registers, an elapsed slice versus the full period -- and the
  typed error codes (`bad_period`, `stale_revision`,
  `segregation_of_duties`, `not_measured`) that a CLI
  walk-through would only sample once. An empty-register case
  needs `ok(run, "init")` first: a bare `Store` on a fresh path
  has no tables until something migrates it.
- `docs/` -- the getting-started tour (executed by the test
  suite), command reference, architecture, runbook, observability
  and decision records under `docs/adr/`.
- `tools/duplication.py` -- the duplication gate; its ceilings
  only ratchet down. `tools/sbom.py` -- the deterministic
  CycloneDX SBOM generator over `uv.lock`.
- `Dockerfile`, `compose.yaml`, `.devcontainer/` -- the container
  setups above. `Makefile` -- the task runner.

## Making a change

1. Branch, then make one real, self-contained change per commit
   with a conventional-commit prefix (`feat:`, `fix:`, `refactor:`,
   `test:`, `docs:`, `chore:`). The tree stays green at every
   commit; a refactor deletes the superseded code in the same
   commit that replaces it.
2. New behaviour gets tests through the CLI entry point first.
   Money is integer USD cents, energy watt-hours, power watts;
   timestamps are ISO-8601 with an offset, stored in UTC; exit
   codes are 0 answered, 1 negative/partial, 2 unusable input.
   While iterating, run the targeted files, not the whole suite:

   ```console
   $ make test TEST=tests/test_document_reports.py
   $ make test TEST=tests/test_lease_reports.py
   $ make test TEST=tests/test_cppa_reports.py
   $ make test TEST=tests/test_interconnect_reports.py
   $ make test TEST=tests/test_guarantee_reports.py
   $ make test TEST=tests/test_guarantee_measurement.py
   $ make test TEST=tests/test_cost_reports.py
   $ make test TEST=tests/test_document_ops.py
   $ make test TEST=tests/test_docs_examples.py
   ```

   The last one executes every `solvara` command in the README
   and getting-started tour against a fresh database, so a new
   documented example must run clean (exit `0`) in sequence after
   the examples before it -- a report that exits `1` on its
   negative answer belongs in the command reference or runbook
   with its boundary stated, not in the tour. Documented examples
   in `docs/commands.md` and `docs/runbook.md` are not executed
   by that guard, so verify them against a scratch database
   before committing, including which commands take an `--actor`
   (for example `plan due` and `purchase show` do, most reports
   do not).
3. Run `make check` (and `make coverage` before pushing).
   Documentation must match the parser: if you touch a documented
   command, `tests/test_docs_examples.py` will execute it.
4. No internal working notes, credentials or private data in the
   repository; the hygiene guard test enforces the tracked tree.

## Scenario tests

Unit and register tests pin one module at a time; the
`tests/test_scenario_*.py` files pin the hand-offs between
registers. Each scenario walks a whole operator workflow through
the CLI entry point -- month close, fault repair, a curtailment
day, a community-solar month, storm recovery, greenfield
commissioning -- and asserts conservation across the chain:
settlement net plus fee equals the invoice, allocated watt-hours
sum to the subscribed share of generation, applied plus
outstanding re-adds to net, committed plus remaining equals the
cover limit. Refusals are part of the scenario: a step attempted
out of order, by the wrong actor, or over an open gate must fail
with its typed error and leave every register untouched.

Write new scenarios the same way: seed through the CLI helpers in
`tests/conftest.py`, state the invariant in the module docstring,
keep the arithmetic exact (integer cents, watt-hours, basis
points), and run the file targeted while iterating:

```console
$ make test TEST=tests/test_scenario_month_close.py
$ make test TEST=tests/test_scenario_fault_repair.py
$ make test TEST=tests/test_scenario_battery_curtailment.py
$ make test TEST=tests/test_scenario_community_solar.py
$ make test TEST=tests/test_scenario_storm_recovery.py
$ make test TEST=tests/test_scenario_commissioning.py
```

A scenario that needs a new register behaviour is a sign the
behaviour belongs in that register's own tests first; the scenario
then proves the composition, not the rule.

## Scale and robustness tests

The `tests/test_scale_*.py` suites seed operator-sized data --
bulk hourly readings, a sixty-site fleet, a month of telemetry
and weather -- and assert exact aggregation inside generous
timing bounds. Keep bounds an order of magnitude over local runs:
they are regression guards against pathological blow-ups, not
benchmarks, and a flaky bound teaches everyone to ignore the
suite. Seed through bulk import or the domain layer, never by
writing rows directly, so the data carries the same audit trail
production data would. The `tests/test_robustness_*.py` suites
attack the shared seams -- validation, exact decimal parsing,
timestamps, file exchange, concurrent connections -- and every
refusal asserts that nothing was written, not just that an error
came back. Run them targeted while iterating:

```console
$ make test TEST=tests/test_scale_bulk_readings.py
$ make test TEST=tests/test_scale_fleet_listing.py
$ make test TEST=tests/test_scale_reports.py
$ make test TEST=tests/test_robustness_inputs.py
$ make test TEST=tests/test_robustness_files.py
$ make test TEST=tests/test_robustness_concurrency.py
```

## Troubleshooting

- **`uv.lock` changed under you** -- `make sync` locally, inside
  the dev container, or rebuild the dev image.
- **Permission errors on the bind mount** -- the container user is
  `solvara` (uid 1000); if your host uid differs, files the
  container writes may be owned by 1000. The database volume is
  unaffected.
- **Stale database after a schema change** -- migrations run on
  open; `solvara --db fleet.db init` reports the schema version.
  To start over in Compose, `docker compose down -v` deletes the
  `solvara-data` volume (and the fleet database with it).
- **`actor_required`** -- mutations need `--actor` or
  `SOLVARA_ACTOR`. Compose and the devcontainer default it;
  locally, `make init ACTOR=your.name` shows the pattern.
- **Tests pass locally, fail in CI's matrix** -- check Python
  3.10 compatibility first (`requires-python = ">=3.10"`), then
  path separators; the quality job is 3.12-only, the test matrix
  is not.
