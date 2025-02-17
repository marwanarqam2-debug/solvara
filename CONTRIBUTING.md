# Contributing

## Development setup

Three interchangeable setups install the same locked toolchain;
the [development guide](docs/development.md) walks through each:

```console
$ make setup        # local: pip install -e ".[dev]"
$ make check        # lint, format check, strict mypy, duplication, tests
$ make coverage     # full suite with the coverage gate
$ docker compose --profile dev run --rm dev make check
```

Or open the folder in VS Code and "Reopen in Container" for the
devcontainer. Without make, the underlying commands are
`pip install -e ".[dev]"`, `pytest --cov`,
`ruff check src tests tools`, `mypy src` and
`uv run python tools/duplication.py src tests`.

## Rules

- One real, self-contained change per commit; conventional-commit
  prefixes (`feat:`, `fix:`, `refactor:`, `test:`, `docs:`, `chore:`).
- The tree stays green at every commit. Refactors delete the superseded
  code in the same commit that replaces it.
- Tests assert outcomes (exact values, error codes, exit codes) through
  the real CLI entry point, not code shape.
- No internal working notes, credentials, or private data in the
  repository; the hygiene guard test enforces the tracked tree.
- Documentation must match the parser and behaviour; the docs guard
  test executes documented commands against a fresh database.
- Schema migrations are append-only: add a new migration, never
  edit a shipped one, and pin the new schema version in tests.
- Exact units only: integer USD cents, watt-hours and watts,
  ISO-8601 timestamps with an offset stored in UTC. Input needing
  a fractional stored unit is refused, never rounded.
- Before pushing, `make ci` (check + coverage + dependency audit)
  is green; CI's quality job runs the same Makefile targets.
