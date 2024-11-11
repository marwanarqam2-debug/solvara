# 0004 — Audit in the same transaction; second-person decisions

Status: accepted

## Context

The registers Solvara keeps — settlements, billing, warranty
claims, risk acceptances, dispatch completions — are records
other people rely on: finance, insurers, grid operators,
auditors. Two failure modes matter. First, an audit trail that
claims a change which rolled back (or misses one which
committed) is worse than none, because it looks authoritative.
Second, a single operator both creating and approving a
financial or safety record removes the check that makes the
record trustworthy.

## Decision

Every mutation requires a named actor (`--actor` or
`SOLVARA_ACTOR`) and writes its audit entry **inside the same
transaction** as the change (`store.audit` refuses to run
outside a transaction). The trail therefore cannot claim a
change that rolled back, and a committed change always has its
entry. Audit rows record actor, action, entity, code and a
human detail; `solvara audit` reads them back in order.

Decisions that move money, accept risk, or close a safety
record are **second-person**: the actor who created the record
cannot finalize, approve, verify, or accept it. The deciding
actor is recorded on the record itself (`finalized_by`,
`verified_by`, `decided_by`, …) as well as in the audit trail,
so the two names can be compared without replaying history.

Once users are registered, roles apply on top: viewers are
read-only and only admins manage users, import, or restore.
This is attribution-grade control over a local file, not
authentication — anyone with the file can edit it, which is
why `health` checks foreign keys and integrity and the runbook
says to restore rather than hand-repair.

## Consequences

- Test fixtures use distinct actors for create and decide steps;
  a test that finalizes its own settlement fails, by design.
- Operators need at least two named actors for financial
  workflows. That friction is the point, and the error message
  says so.
- Bulk/import paths audit per applied change, so an import
  cannot launder unattributed mutations into the register.

## Alternatives considered

- **Audit as a separate log file**: can diverge from the
  database on crash or partial copy; rejected.
- **Optional audit**: a trail with gaps cannot support the
  reconciliation and insurance workflows built on it.
