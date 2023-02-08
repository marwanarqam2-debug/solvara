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

from solvara import entity, validate
from solvara.assets import get_asset_row
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day, whole_months_between
from solvara.units import half_up_div, require_non_negative, require_positive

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


_SELECT = (
    "SELECT asset_valuations.*, assets.code AS asset_code, assets.kind AS asset_kind,"
    " sites.code AS site_code FROM asset_valuations"
    " JOIN assets ON assets.id = asset_valuations.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("asset", "asset_code"),
    ("site", "site_code"),
    ("kind", "asset_kind"),
    "as_of",
    "method",
    "cost_cents",
    entity.cents_field("cost_usd", "cost_cents"),
    "residual_cents",
    entity.cents_field("residual_usd", "residual_cents"),
    "useful_life_months",
    "age_months",
    "accumulated_depreciation_cents",
    entity.cents_field("accumulated_depreciation_usd", "accumulated_depreciation_cents"),
    "impairment_cents",
    entity.cents_field("impairment_usd", "impairment_cents"),
    "longest_open_fault_days",
    "book_value_cents",
    entity.cents_field("book_value_usd", "book_value_cents"),
    "created_by",
    "note",
    "created_at",
)
valuation_row = entity.row_lookup(_SELECT, "asset_valuations", "valuation")
get_valuation = entity.presenter(valuation_row, _SPEC)
list_valuations = entity.lister(
    "list_valuations",
    _SELECT,
    _SPEC,
    "asset_valuations.as_of, asset_valuations.code",
    (
        ("asset_code", "assets.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("method", "asset_valuations.method", validate.choice_filter(METHODS, "method")),
    ),
)


def _longest_open_fault_days(store: Store, asset_id: int, as_of: object) -> int:
    """Age in days of the oldest unresolved fault at ``as_of`` (0 if none)."""
    row = store.fetch_one(
        "SELECT MIN(date(detected_at)) AS first_day FROM faults"
        " WHERE asset_id = ? AND status IN ('open', 'acknowledged')"
        " AND date(detected_at) <= ?",
        (asset_id, as_of),
    )
    if row is None or row["first_day"] is None:
        return 0
    return (parse_day(str(as_of)) - parse_day(str(row["first_day"]))).days


def add_valuation(
    store: Store,
    actor: str,
    *,
    code: str,
    asset_code: str,
    as_of: str,
    method: str,
    cost_cents: int,
    residual_cents: int = 0,
    useful_life_months: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, METHODS, "method")
    day = parse_day(as_of, "as_of")
    require_positive(cost_cents, "cost")
    require_non_negative(residual_cents, "residual")
    if residual_cents > cost_cents:
        raise ValidationError("residual must not exceed cost", code="residual_above_cost")
    require_positive(useful_life_months, "useful_life_months")
    if useful_life_months > MAX_USEFUL_LIFE_MONTHS:
        raise ValidationError(
            f"useful_life_months must be at most {MAX_USEFUL_LIFE_MONTHS}",
            code="out_of_range",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        asset = get_asset_row(store, asset_code)
        if asset["installed_on"] is None:
            raise ConflictError(
                f"asset {asset_code} has no installed_on date to age from",
                code="not_installed",
            )
        installed = parse_day(str(asset["installed_on"]), "installed_on")
        if day < installed:
            raise ValidationError(
                f"as_of {day} is before asset {asset_code} was installed ({installed})",
                code="bad_period",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM asset_valuations WHERE asset_id = ? AND as_of = ?"
            " AND method = ? LIMIT 1",
            (asset["id"], day.isoformat(), method),
        )
        if duplicate is not None:
            raise ConflictError(
                f"asset {asset_code} already has a {method} valuation"
                f" at {day}: {duplicate['code']}",
                code="duplicate_valuation",
            )
        age = whole_months_between(installed, day)
        accumulated = accumulated_depreciation(
            method, cost_cents, residual_cents, useful_life_months, age
        )
        fault_days = _longest_open_fault_days(store, int(asset["id"]), day.isoformat())
        impairment = impairment_cents(cost_cents - accumulated, residual_cents, fault_days)
        book = cost_cents - accumulated - impairment
        return entity.create_row(
            store,
            actor,
            table="asset_valuations",
            label="valuation",
            values={
                "code": code,
                "asset_id": asset["id"],
                "as_of": day.isoformat(),
                "method": method,
                "cost_cents": cost_cents,
                "residual_cents": residual_cents,
                "useful_life_months": useful_life_months,
                "age_months": age,
                "accumulated_depreciation_cents": accumulated,
                "impairment_cents": impairment,
                "longest_open_fault_days": fault_days,
                "book_value_cents": book,
                "created_by": actor,
                "note": note,
            },
            audit_action="valuation.add",
            entity="valuation",
            detail=f"{asset_code} {method} book {book} cents at {day}",
            lookup=valuation_row,
            spec=_SPEC,
        )


def valuation_schedule(store: Store, code: str) -> Payload:
    """Full monthly schedule behind one valuation, exact to the cent."""
    row = valuation_row(store, code)
    charges = schedule_charges(
        str(row["method"]),
        int(row["cost_cents"]),
        int(row["residual_cents"]),
        int(row["useful_life_months"]),
    )
    months: list[Payload] = []
    accumulated = 0
    for month, charge in enumerate(charges, start=1):
        accumulated += charge
        months.append(
            {
                "month": month,
                "charge_cents": charge,
                "accumulated_cents": accumulated,
                "book_value_cents": int(row["cost_cents"]) - accumulated,
            }
        )
    return {
        "code": row["code"],
        "asset": row["asset_code"],
        "method": row["method"],
        "age_months": row["age_months"],
        "months": months,
        "total_charge_cents": accumulated,
        "residual_cents": row["residual_cents"],
        "impairment_cents": row["impairment_cents"],
        "book_value_cents": row["book_value_cents"],
    }
