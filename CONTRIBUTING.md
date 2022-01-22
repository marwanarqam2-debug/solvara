# Contributing

## Development setup

```console
$ pip install -e ".[dev]"
$ pytest --cov
$ ruff check src tests tools
$ ruff format --check src tests tools
$ mypy src
$ python tools/duplication.py src tests
```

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
