# 0002 — Exact integer units, basis-point ratios

Status: accepted

## Context

Solvara prices settlements, invoices contracts, tracks battery
state of charge, and reports capacity factors. Floating-point
arithmetic in any of those paths produces values that are
almost right — a cent short, a watt-hour over — and "almost"
is indistinguishable from a bug when an operator reconciles
against a meter or a bank statement. Decimal input from the
CLI (`--power-kw 92.5`) also needs an exact interpretation, not
a binary approximation that later rounds the wrong way.

## Decision

Every stored quantity is an integer in a fixed unit:

- money: USD cents;
- energy: watt-hours;
- power: watts;
- prices: micro-cents per kWh;
- ratios and percentages: basis points (1 bp = 0.01%).

Decimal CLI input is parsed exactly (`units.py`); input that
would need a fractional stored unit is refused rather than
rounded. Where a derivation genuinely must round — battery
state-of-charge projection, specific yield, capacity factor —
it rounds half-up through the single `half_up_div` helper, and
the projected-versus-measured variance is stored and reported
instead of hidden.

Timestamps are ISO-8601 with a timezone offset, stored in UTC.
Naive timestamps are refused at the boundary.

## Consequences

- Arithmetic is reproducible to the cent and the watt-hour on
  any machine, which is what makes settlement reconciliation
  and the audit trail meaningful.
- Column names carry their unit (`rated_power_w`,
  `claim_limit_cents`, `coverage_bp`), and presentation layers
  derive the human unit (`rated_power_kw`, `coverage_percent`)
  from the stored integer, never the reverse.
- Some inputs operators might expect to type (`--power-kw
  0.0001`) are refused. That refusal is deliberate: accepting
  and rounding would silently change the physical claim being
  recorded.

## Alternatives considered

- **Floats with display rounding**: simplest, and the source of
  exactly the reconciliation drift this tool exists to prevent.
- **`decimal.Decimal` everywhere**: exact, but SQLite has no
  decimal type, so values would round-trip through text and
  every comparison would need care; integers are exact *and*
  native.
