# 0007 — Derive totals, never store counters

Status: accepted

## Context

Registers accumulate derived quantities: live intake flow
against a plant, paid claims against a warranty limit, active
capacity against a portfolio target, remaining claim budget,
next inspection due date. Storing those as counter columns is
tempting for query speed, but every stored counter is a second
source of truth that each mutation path — including imports,
status changes, and corrections — must remember to maintain.
When one path forgets, the counter drifts from the rows it
summarises and the drift is silent.

## Decision

Derived totals are computed from the underlying rows at read
or decision time, inside the same transaction that checks
them. Presentation derives fields like `remaining_claim_cents`,
`next_due_on`, and `below_insurable_floor` from the stored
record and its related rows; guards re-read live totals inside
`BEGIN IMMEDIATE` before allowing a write that would exceed a
bound. Nothing derived is stored as a counter.

The exceptions prove the rule: values that are *measured* or
*decided* at a moment in time — a completion's final state of
charge and its variance, a settlement's priced totals at
creation, a claim decision — are stored, because they are
facts about that moment, not summaries of other rows.

## Consequences

- Imports and corrections cannot desynchronise a counter,
  because there is none; the next read derives from whatever
  rows exist.
- Reports batch their aggregation queries (one scan grouped by
  the parent key) instead of querying per row, which keeps
  derivation cheap at fleet scale.
- A bound check and the write it guards share a transaction,
  so the derived total cannot change between check and write
  under the single-writer model.

## Alternatives considered

- **Stored counters maintained by triggers**: moves the
  maintenance obligation into the schema, where import and
  repair paths still have to know about it, and makes the
  derivation logic invisible to code review.
- **Materialised report tables**: stale by construction; the
  daily-glance commands (`health`, `metrics`) are fast enough
  derived live.
