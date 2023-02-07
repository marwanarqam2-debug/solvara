"""Asset valuations: depreciation, residual value and impairment.

A valuation is a dated, method-stated snapshot of one asset's book
value. Money is USD cents throughout. The depreciable amount is
``cost - residual`` and is spread over the useful life in exact
monthly cents: charges are allocated by weight with the
largest-remainder rule, so the schedule always sums to the
depreciable amount to the cent and the final book value is exactly
the residual.

Methods:

- ``straight_line``: equal monthly weight; remainder cents land in
  the earliest months.
- ``declining_balance``: monthly weight falls linearly with the
  remaining life (life, life-1, ..., 1), so charges decline while
  still reaching the residual exactly at end of life.
- ``replacement_cost``: ``cost_cents`` is today's replacement cost
  and the straight-line schedule depreciates that basis by age
  (depreciated replacement cost).

Age is whole calendar months from ``installed_on`` to ``as_of``
(``whole_months_between``); depreciation is capped at the useful
life. Impairment: an asset with an open fault at least 90 days old
at ``as_of`` is written down by 10% of its pre-impairment book
value, never below the residual. The longest open-fault age behind
the decision is stored with the valuation.
"""

from __future__ import annotations

from solvara.units import half_up_div

METHODS = ("straight_line", "declining_balance", "replacement_cost")
IMPAIRMENT_FAULT_DAYS = 90
IMPAIRMENT_BP = 1000  # 10% of pre-impairment book value
MAX_USEFUL_LIFE_MONTHS = 600


def schedule_charges(
    method: str, cost_cents: int, residual_cents: int, useful_life_months: int
) -> list[int]:
    """Exact monthly depreciation charges summing to cost - residual."""
    depreciable = cost_cents - residual_cents
    if method == "declining_balance":
        weights = list(range(useful_life_months, 0, -1))
    else:
        weights = [1] * useful_life_months
    total_weight = sum(weights)
    charges = [depreciable * weight // total_weight for weight in weights]
    remainders = [depreciable * weight % total_weight for weight in weights]
    leftover = depreciable - sum(charges)
    order = sorted(range(useful_life_months), key=lambda i: (-remainders[i], i))
    for index in order[:leftover]:
        charges[index] += 1
    return charges


def accumulated_depreciation(
    method: str, cost_cents: int, residual_cents: int, useful_life_months: int, age_months: int
) -> int:
    """Depreciation accumulated over the first ``age_months`` months."""
    charges = schedule_charges(method, cost_cents, residual_cents, useful_life_months)
    return sum(charges[: min(age_months, useful_life_months)])


def impairment_cents(book_cents: int, residual_cents: int, longest_open_fault_days: int) -> int:
    """Long-fault write-down: 10% of book, floored at the residual."""
    if longest_open_fault_days < IMPAIRMENT_FAULT_DAYS:
        return 0
    write_down = half_up_div(book_cents * IMPAIRMENT_BP, 10_000)
    return min(book_cents - residual_cents, write_down)
