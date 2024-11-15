# 0006 — Opt-in structured logging with request ids

Status: accepted

## Context

A local CLI has no server logs, but wrappers still need to
answer "which invocation failed, how long did it take, and was
it the same run the scheduler reported?" Free-text log lines
force every wrapper to scrape prose. Always-on logging, on the
other hand, pollutes stdout for piping and surprises operators
who never asked for it.

## Decision

Structured logging is opt-in with `SOLVARA_LOG=json`. When
enabled, each command emits exactly one JSON object per line
to **stderr** — stdout stays reserved for command output —
with timestamp, command path, actor, exit status, duration,
request id, and for errors the stable error code. Severity
follows the exit-code contract: `0` info, `1` warning, `2`
error ([ADR 0003](0003-exit-code-contract.md)).
`SOLVARA_LOG_LEVEL` can raise the floor; an unrecognised value
falls back to info rather than failing the observed command.

Every invocation carries a request id. A wrapper passes its own
correlation id with `--request-id` or `SOLVARA_REQUEST_ID`;
otherwise the CLI mints one. The id is validated (1–64 boring
characters) and an invalid supplied id is refused with exit
`2` before the database opens, because silently rewriting it
would break the correlation it exists for. The same id appears
in the log record and in error payloads, and is bound in a
context variable so in-command events (`log_event`) correlate
without threading a parameter through the domain layer.

Health and metrics complete the picture: `health` reports
named pass/warn/fail checks (only failures degrade; `--strict`
promotes warnings), and `metrics` reports operational counters
in JSON or Prometheus text exposition (`--prometheus`).

## Consequences

- Wrappers alert on `level` or exit code and find the failing
  invocation by request id in a merged stream.
- The one-line-per-command shape is a contract: new fields may
  be added, existing fields keep their meaning.
- Logging configuration errors never take down the operation
  being observed.

## Alternatives considered

- **Always-on logging to a file**: file lifecycle, rotation and
  permissions become the tool's problem on every machine.
- **Syslog/journald integration**: platform-specific; stderr
  JSON composes with all of them through the wrapper.
