"""PPA settlement: clamped-average pricing of metered export.

Physical terms pay the shared export at the clamped market average;
financial terms settle only the gap between clamped and market.
Either way the hourly series must be complete, the amount exact
cents, and partial metering flagged until explicitly accepted by
a second person finalizing the draft.
"""

from __future__ import annotations

from datetime import datetime, time

from solvara import entity, market, metering, validate
from solvara.errors import ConflictError, ValidationError
from solvara.ppa import terms_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import UTC, format_instant, parse_day
from solvara.units import exact_cents, format_cents, format_kwh

SETTLEMENT_STATUSES = ("draft", "finalized", "void")

_SETTLEMENT_SELECT = (
    "SELECT ppa_settlements.*, ppa_terms.code AS ppa_code,"
    " ppa_terms.share_bp, ppa_terms.settlement_kind,"
    " contracts.code AS contract_code, sites.code AS site_code"
    " FROM ppa_settlements"
    " JOIN ppa_terms ON ppa_terms.id = ppa_settlements.ppa_id"
    " JOIN contracts ON contracts.id = ppa_terms.contract_id"
    " JOIN sites ON sites.id = contracts.site_id"
)
_SETTLEMENT_SPEC: entity.Spec = (
    "code",
    ("ppa", "ppa_code"),
    ("contract", "contract_code"),
    ("site", "site_code"),
    "period_start",
    "period_end",
    "export_wh",
    ("export_kwh", lambda r: format_kwh(int(r["export_wh"]))),
    "slots",
    "price_sum_micro_cents_per_kwh",
    (
        "average_micro_cents_per_kwh",
        lambda r: (
            int(r["price_sum_micro_cents_per_kwh"]) // int(r["slots"])
            if int(r["price_sum_micro_cents_per_kwh"]) % int(r["slots"]) == 0
            else None
        ),
    ),
    ("floor_bound", lambda r: bool(r["floor_bound"])),
    ("cap_bound", lambda r: bool(r["cap_bound"])),
    "share_bp",
    "settlement_kind",
    "amount_cents",
    ("amount_usd", lambda r: format_cents(int(r["amount_cents"]))),
    ("partial", lambda r: bool(r["partial"])),
    "status",
    "created_by",
    "finalized_by",
    "void_reason",
)
settlement_row = entity.row_lookup(_SETTLEMENT_SELECT, "ppa_settlements", "ppa settlement")
get_settlement = entity.presenter(settlement_row, _SETTLEMENT_SPEC)

list_settlements = entity.lister(
    "list_settlements",
    _SETTLEMENT_SELECT,
    _SETTLEMENT_SPEC,
    "ppa_settlements.period_start, ppa_settlements.code",
    (
        ("ppa_code", "ppa_terms.code", validate.optional_code),
        ("status", "ppa_settlements.status", validate.choice_filter(SETTLEMENT_STATUSES, "status")),
    ),
)


def settlement_amount_cents(
    *,
    export_wh: int,
    price_sum: int,
    slots: int,
    floor_micro: int,
    cap_micro: int,
    share_bp: int,
    settlement_kind: str,
) -> tuple[int, bool, bool]:
    """(amount cents, floor bound, cap bound) for one PPA period.

    The clamped average is kept as a sum over slots, so the only
    division is the final exact-cents one.
    """
    floor_bound = price_sum < floor_micro * slots
    cap_bound = price_sum > cap_micro * slots
    clamped_sum = price_sum
    if floor_bound:
        clamped_sum = floor_micro * slots
    elif cap_bound:
        clamped_sum = cap_micro * slots
    priced_sum = clamped_sum if settlement_kind == "physical" else clamped_sum - price_sum
    amount = exact_cents(
        export_wh * priced_sum * share_bp,
        slots * 1_000_000_000 * 10_000,
        "ppa settlement amount",
    )
    return amount, floor_bound, cap_bound


def settle_ppa(
    store: Store,
    actor: str,
    *,
    code: str,
    ppa_code: str,
    period_start: str,
    period_end: str,
) -> Payload:
    """Create a draft PPA settlement for one period.

    Metered export in the period is priced at the clamped average
    of the complete hourly series; partial metering is flagged on
    the draft and blocks finalizing unless explicitly accepted.
    """
    code = validate.require_code(code)
    start, end, slots = market.hourly_period(period_start, period_end, "settlement period")
    with store.transaction():
        terms = terms_row(store, ppa_code)
        if terms["contract_status"] != "active":
            raise ConflictError(
                f"contract {terms['contract_code']} is {terms['contract_status']};"
                " PPA settlement requires an active contract",
                code="contract_not_active",
            )
        contract_end = datetime.combine(parse_day(str(terms["ends_on"])), time.min, tzinfo=UTC)
        if start.date() < parse_day(str(terms["starts_on"])) or end > contract_end:
            raise ValidationError(
                f"settlement period is outside contract {terms['contract_code']}"
                f" ({terms['starts_on']}..{terms['ends_on']})",
                code="period_outside_contract",
            )
        overlap = store.fetch_one(
            "SELECT code FROM ppa_settlements WHERE ppa_id = ? AND status != 'void'"
            " AND period_start < ? AND ? < period_end LIMIT 1",
            (terms["id"], format_instant(end), format_instant(start)),
        )
        if overlap is not None:
            raise ConflictError(
                f"PPA settlement period overlaps {overlap['code']}",
                code="ppa_settlement_overlap",
            )
        slots, price_sum = market.require_complete_series(
            store, str(terms["region"]), str(terms["price_kind"]), start, end, slots
        )
        energy = metering.energy_between(
            store, site_code=str(terms["site_code"]), kind="export", start=start, end=end
        )
        export_wh = int(energy["energy_wh"])
        amount, floor_bound, cap_bound = settlement_amount_cents(
            export_wh=export_wh,
            price_sum=price_sum,
            slots=slots,
            floor_micro=int(terms["floor_micro_cents_per_kwh"]),
            cap_micro=int(terms["cap_micro_cents_per_kwh"]),
            share_bp=int(terms["share_bp"]),
            settlement_kind=str(terms["settlement_kind"]),
        )
        return entity.create_row(
            store,
            actor,
            table="ppa_settlements",
            label="ppa settlement",
            values={
                "code": code,
                "ppa_id": terms["id"],
                "period_start": format_instant(start),
                "period_end": format_instant(end),
                "export_wh": export_wh,
                "slots": slots,
                "price_sum_micro_cents_per_kwh": price_sum,
                "floor_bound": 1 if floor_bound else 0,
                "cap_bound": 1 if cap_bound else 0,
                "amount_cents": amount,
                "partial": 1 if energy["partial"] or not energy["intervals"] else 0,
                "status": "draft",
                "created_by": actor,
            },
            audit_action="ppa.settle",
            entity="ppa_settlement",
            detail=f"{ppa_code} amount_cents={amount}",
            lookup=settlement_row,
            spec=_SETTLEMENT_SPEC,
        )


def finalize_settlement(
    store: Store, actor: str, code: str, *, accept_partial: bool = False
) -> Payload:
    """Finalize a draft; second person, partial only when accepted."""

    def guard(row: Row) -> None:
        entity.require_second_person(
            row["created_by"], actor, "the creator cannot finalize their own PPA settlement"
        )
        if row["partial"] and not accept_partial:
            raise ConflictError(
                "PPA settlement is based on partial metering data;"
                " pass --accept-partial to finalize anyway",
                code="partial_settlement",
            )

    return entity.transitioned(
        store,
        actor,
        lookup=settlement_row,
        code=code,
        spec=_SETTLEMENT_SPEC,
        table="ppa_settlements",
        label="ppa settlement",
        allowed_from=("draft",),
        target="finalized",
        entity="ppa_settlement",
        audit_action="ppa.finalize",
        audit_detail="",
        error_code="bad_transition",
        guard=guard,
        extra={"finalized_by": actor},
    )


def void_settlement(store: Store, actor: str, code: str, *, reason: str) -> Payload:
    """Void a draft or finalized settlement, with a reason."""
    reason = validate.optional_text(reason, "reason")
    if not reason:
        raise ValidationError("voiding a PPA settlement requires a reason", code="note_required")
    return entity.transitioned(
        store,
        actor,
        lookup=settlement_row,
        code=code,
        spec=_SETTLEMENT_SPEC,
        table="ppa_settlements",
        label="ppa settlement",
        allowed_from=("draft", "finalized"),
        target="void",
        entity="ppa_settlement",
        audit_action="ppa.void",
        audit_detail=reason,
        extra={"void_reason": reason},
    )
