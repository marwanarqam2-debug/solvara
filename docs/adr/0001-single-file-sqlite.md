# 0001 — One SQLite file, no runtime dependencies

Status: accepted

## Context

Solvara is operated by a small team running a renewable-energy
fleet: sites, assets, metering, settlements, maintenance,
contracts, and a growing set of specialist registers. The tool
must work on a laptop, a site-office machine, or a cron host
without provisioning a database server, and the data must be
trivial to back up, copy to an auditor, and restore after a disk
failure. At the same time the domain rules are strict — state
machines, segregation of duties, exact money — so the storage
layer must support real transactions, not best-effort writes.

## Decision

All state lives in one SQLite database file, opened through the
standard library `sqlite3` module. The package has **no runtime
dependencies** beyond Python 3.10+. The database file is created
with `0600` permissions, as are exports and backups. Every
multi-row write runs inside `BEGIN IMMEDIATE` (see
`store.py`); nested transaction blocks join the outer
transaction, so a domain function can compose helpers without
splitting its atomicity.

Check-then-write rules re-read inside the write transaction.
That is what makes rules like "live intake flow may not exceed
plant design" or "a warranty claim may not exceed the remaining
limit" hold under the single-writer model instead of depending
on the caller having checked first.

## Consequences

- Backup is a file copy (or the built-in `backup` command, which
  uses the SQLite backup API). Restore is pointing `--db` at the
  copy and running `init` to apply pending migrations.
- There is exactly one writer at a time. `busy_timeout` smooths
  brief contention, but Solvara is not a multi-user server and
  does not pretend to be; see [SECURITY.md](../../SECURITY.md)
  for what the actor/role model does and does not guarantee.
- Schema evolution is entirely our problem, which is why
  [ADR 0005](0005-append-only-migrations.md) exists.
- Queries must stay honest about scale: the whole fleet register
  fits comfortably in one file, and reports batch their queries
  instead of issuing one per row.

## Alternatives considered

- **PostgreSQL/MySQL**: real concurrency, but provisioning,
  credentials, and backup discipline are exactly the operational
  weight the target team does not have.
- **JSON files per register**: no transactions, so audit and
  state could diverge on a crash; rejected by
  [ADR 0004](0004-audit-and-second-person.md).
- **An ORM**: a runtime dependency and a second model of the
  data to keep in sync with the schema; the domain layer already
  declares entities as data for presentation and lifecycle
  checks.
