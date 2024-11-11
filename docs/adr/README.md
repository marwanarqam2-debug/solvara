# Architecture decision records

Short records of decisions that shape Solvara, written so a new
contributor can tell which parts of the design are deliberate
constraints and which are merely how the code happens to look
today. Each record states the context that forced a choice, the
decision, and the consequences we accepted — including the
downsides, so nobody "fixes" a trade-off without knowing it was
one.

| # | Decision | Status |
|---|----------|--------|
| [0001](0001-single-file-sqlite.md) | One SQLite file, no runtime dependencies | Accepted |
| [0002](0002-exact-integer-units.md) | Exact integer units, basis-point ratios | Accepted |
| [0003](0003-exit-code-contract.md) | Exit codes 0/1/2 and partial answers | Accepted |
| [0004](0004-audit-and-second-person.md) | Audit in the same transaction; second-person decisions | Accepted |
| [0005](0005-append-only-migrations.md) | Append-only migrations, never edited after shipping | Accepted |
| [0006](0006-opt-in-structured-logging.md) | Opt-in structured logging with request ids | Accepted |
| [0007](0007-derived-not-stored.md) | Derive totals, never store counters | Accepted |

## Writing a new record

Copy the shape of an existing record: title, status, context,
decision, consequences, alternatives considered. Number it with
the next free integer and add it to the table above. Records are
immutable once accepted; if a decision changes, write a new
record that supersedes the old one and update the old record's
status line to point at it. That keeps the history of *why*
readable even when the answer changes.

A decision belongs here when reversing it would be expensive or
when a reasonable contributor might otherwise undo it by accident:
storage shape, unit conventions, the exit-code contract, audit
rules, migration discipline, logging contracts. Routine
implementation choices belong in code comments and
[architecture.md](../architecture.md), not here.
