# 0003 — Exit codes 0/1/2 and partial answers

Status: accepted

## Context

Solvara is driven both by humans at a terminal and by wrapper
scripts: cron health checks, daily metrics collection, report
alerts. A wrapper needs to distinguish three situations that a
single success/failure bit cannot: the command answered, the
command answered *negatively or partially*, and the command
could not run at all. Collapsing the last two makes wrappers
page on typos and stay silent on real operational concerns, or
vice versa.

Partial answers are a first-class case in this domain: a
settlement over estimated readings, a battery whose state of
charge is unknown, billing coverage with a gap. Reporting those
as clean success would let automation act on numbers the tool
knows are incomplete.

## Decision

Every command exits with exactly one of:

- `0` — answered;
- `1` — negative or partial answer: not found, conflict, over a
  limit, a report with a concern, health degraded, a partial
  settlement or import;
- `2` — unusable input or environment: validation failure,
  database error, a schema newer than the tool, an invalid
  `--request-id`.

Errors carry a stable machine-readable `error` code in JSON
mode; the code, not the message, is the contract scripts match
on. Report commands exit `1` when their payload contains a
concern (below-target capacity, overdue items, failed signals)
so a wrapper can alert without parsing the payload. Partial
results say so in JSON (`partial: true` and friends) and exit
`1`; they are never silently rounded into clean success.

The contract is applied centrally in `cli.py`: handlers return
`(payload, text lines, status)` and typed errors carry their
exit status, so a new command cannot invent its own convention.

## Consequences

- `solvara health || alert` and friends work without output
  parsing; `health --strict` additionally promotes warnings to
  exit `1` for wrappers that want them.
- Structured logs map the same contract onto severity
  (`0` info, `1` warning, `2` error); see
  [ADR 0006](0006-opt-in-structured-logging.md).
- Test suites assert exit status alongside payload, which keeps
  the contract from drifting command by command.

## Alternatives considered

- **0/1 only, detail in output**: forces every wrapper to parse
  JSON to tell a typo from a degraded fleet.
- **Distinct codes per error kind**: brittle; the stable
  `error` code already carries the detail, and shells only
  reliably propagate small integers.
