# Architecture

Solvara is layered so derivations live in one place:

- **Declarations** (`schema.py`): append-only, contiguity-checked SQLite
  migrations. A shipped migration is never edited.
- **Store** (`store.py`): connection, `BEGIN IMMEDIATE` transaction
  boundary (nested blocks join the outer transaction), bound-parameter
  queries, and the audit write that must happen inside the same
  transaction as the mutation it records.
- **Domain** (`sites.py`, `assets.py`, …): validation, state machines,
  cross-entity rules, and aggregation. Domain functions return
  JSON-ready payloads and raise typed errors with stable codes.
- **CLI** (`cli.py`, `cli_*.py`): parse, call one domain function,
  format. Handlers return `(payload, text lines, exit status)`; the
  0/1/2 exit-code contract is applied centrally.
- **Render** (`render.py`): text tables and JSON emission only; no
  derivation lives in a renderer.

Units are exact integers everywhere: USD cents, watt-hours, watts, and
micro-cents per kWh for prices. Decimal input is parsed exactly and
fractional units are refused. Ratios are basis points.

SQL discipline: values are always bound parameters, optional filters are
nullable bound parameters or fixed clause fragments chosen by validated
input, and identifiers come only from closed allowlists (the table-name
list in `status` comes from `sqlite_master`, never from user input).
