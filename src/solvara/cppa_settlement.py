"""REC tracking/retirement and PPA settlement.

A REC block is a serial range in a named registry, one certificate
per megawatt-hour generated. Serials may not overlap another live
block in the same registry, a contract that does not include RECs
cannot mint them here, and retirement is second-person and capped
at verified generation — a buyer cannot retire certificates for
energy the contract never verifiably produced.

Settlement aggregates verified hours over a period inside the
term. A physical PPA settles at the contract price; a virtual PPA
settles the difference against the period market price, signed, so
a market above the strike pays the buyer. Periods may not overlap
a live settlement on the same contract, and confirmation is
second-person.
"""

from __future__ import annotations

from solvara import cppa, entity, errors, validate
from solvara.entity_lifecycle import CONFIRMED_SETTLED_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today, parse_day
from solvara.units import energy_value_cents, ratio_bp, require_non_negative

REGISTRIES = ("wreg", "nrets", "irec", "go", "mrets", "other")
REC_STATUSES = ("issued", "held", "retired", "cancelled", "expired")
REC_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "issued": ("held", "cancelled", "expired"),
    "held": ("retired", "cancelled", "expired"),
    "retired": (),
    "cancelled": (),
    "expired": (),
}
SETTLEMENT_STATUSES = ("draft", "confirmed", "settled", "void")
SETTLEMENT_TRANSITIONS = CONFIRMED_SETTLED_LIFECYCLE

_REC_SELECT = (
    "SELECT cpp_recs.*, cpp_contracts.code AS contract_code,"
    " cpp_buyers.code AS buyer_code FROM cpp_recs"
    " JOIN cpp_contracts ON cpp_contracts.id = cpp_recs.contract_id"
    " JOIN cpp_buyers ON cpp_buyers.id = cpp_contracts.buyer_id"
)
_REC_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    ("buyer", "buyer_code"),
    "registry",
    "serial_start",
    "serial_end",
    "vintage_year",
    "issued_on",
    "status",
    "created_by",
    "retired_by",
    "retired_on",
    *entity.SPEC_TAIL,
)
rec_row = entity.row_lookup(_REC_SELECT, "cpp_recs", "REC block")


def rec_quantity(row: Row) -> int:
    """Certificates in the block; one REC is one megawatt-hour."""
    return int(row["serial_end"]) - int(row["serial_start"]) + 1


def present_rec(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _REC_SPEC)
    presented["quantity"] = rec_quantity(row)
    presented["energy_mwh"] = rec_quantity(row)
    presented["energy_wh"] = rec_quantity(row) * 1_000_000
    return presented


get_rec = entity.derived_presenter(rec_row, present_rec)
list_recs = entity.presenting_lister(
    "list_recs",
    _REC_SELECT,
    _REC_SPEC,
    "cpp_recs.code",
    (
        ("contract_code", "cpp_contracts.code", validate.optional_code),
        ("status", "cpp_recs.status", validate.choice_filter(REC_STATUSES, "status")),
        ("registry", "cpp_recs.registry", validate.choice_filter(REGISTRIES, "registry")),
    ),
    get_rec,
)


def add_rec(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    registry: str,
    serial_start: int,
    serial_end: int,
    vintage_year: int,
    issued_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    registry = validate.require_choice(registry, REGISTRIES, "registry")
    if serial_start <= 0 or serial_end < serial_start:
        raise errors.ValidationError(
            "serial range must be positive and ordered", code="bad_serial_range"
        )
    issued = parse_day(issued_on, "issued_on")
    if vintage_year != issued.year:
        raise errors.ValidationError(
            f"vintage_year {vintage_year} must match issued_on year {issued.year}",
            code="vintage_mismatch",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = cppa.require_live_contract(store, contract_code)
        if not contract["rec_included"]:
            raise errors.ConflictError(
                f"contract {contract_code} does not include RECs", code="rec_not_included"
            )
        if not str(contract["starts_on"]) <= issued.isoformat() < str(contract["ends_on"]):
            raise errors.ValidationError(
                f"issued_on {issued} lies outside contract {contract_code} term",
                code="rec_outside_term",
            )
        overlap = store.fetch_one(
            "SELECT code FROM cpp_recs WHERE registry = ?"
            " AND status IN ('issued','held','retired')"
            " AND serial_start <= ? AND ? <= serial_end ORDER BY code LIMIT 1",
            (registry, serial_end, serial_start),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"serials {serial_start}-{serial_end} overlap REC block"
                f" {overlap['code']} in {registry}",
                code="rec_serial_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="cpp_recs",
            label="REC block",
            values={
                "code": code,
                "contract_id": contract["id"],
                "registry": registry,
                "serial_start": serial_start,
                "serial_end": serial_end,
                "vintage_year": vintage_year,
                "issued_on": issued.isoformat(),
                "status": "issued",
                "created_by": actor,
                "note": note,
            },
            audit_action="cpparec.add",
            entity="cpp_rec",
            detail=f"{registry} serials {serial_start}-{serial_end}",
            present_row=lambda s, c: get_rec(s, c),
        )


def set_rec_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, REC_STATUSES, "status")
    day = day_or_today(on, "retired_on")
    with store.transaction():
        row = rec_row(store, code)
        entity.check_transition("REC block", code, str(row["status"]), target, REC_TRANSITIONS)
        extra: dict[str, object] = {}
        if target == "retired":
            entity.second_person(row, "created_by", actor, "REC block", code, "issued", "retire it")
            if day < str(row["issued_on"]):
                raise errors.ValidationError(
                    f"retired_on {day} precedes issued_on {row['issued_on']}",
                    code="retired_before_issue",
                )
            totals = cppa.verified_totals(store, row["contract_id"])
            retired = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(serial_end - serial_start + 1), 0) AS n"
                    " FROM cpp_recs WHERE contract_id = ? AND status = 'retired'",
                    (row["contract_id"],),
                )
            )
            cap = int(totals["generation_wh"]) // 1_000_000
            if int(retired["n"]) + rec_quantity(row) > cap:
                raise errors.ConflictError(
                    f"retiring {rec_quantity(row)} RECs would exceed verified"
                    f" generation of {cap} MWh on contract {row['contract_code']}",
                    code="rec_retirement_exceeds_generation",
                )
            extra = {"retired_by": actor, "retired_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="cpp_recs",
            label="REC block",
            row=row,
            target=target,
            transitions=REC_TRANSITIONS,
            audit_action="cpparec.status",
            entity="cpp_rec",
            extra=extra,
        )
        return get_rec(store, code)


_SETTLEMENT_SELECT = (
    "SELECT cpp_settlements.*, cpp_contracts.code AS contract_code,"
    " cpp_contracts.kind AS contract_kind,"
    " cpp_contracts.price_micro_cents_per_kwh AS contract_price"
    " FROM cpp_settlements"
    " JOIN cpp_contracts ON cpp_contracts.id = cpp_settlements.contract_id"
)
_SETTLEMENT_SPEC: entity.Spec = (
    "code",
    ("contract", "contract_code"),
    ("kind", "contract_kind"),
    "period_start",
    "period_end",
    "market_price_micro_cents_per_kwh",
    entity.price_field("market_price_usd_per_kwh", "market_price_micro_cents_per_kwh"),
    "generation_wh",
    entity.kwh_field("generation_kwh", "generation_wh"),
    "load_wh",
    "matched_wh",
    "amount_cents",
    entity.cents_field("amount_usd", "amount_cents"),
    "due_on",
    "status",
    "created_by",
    "confirmed_by",
    "confirmed_on",
    *entity.SPEC_TAIL,
)
settlement_row = entity.row_lookup(_SETTLEMENT_SELECT, "cpp_settlements", "corporate settlement")


def present_settlement(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SETTLEMENT_SPEC)
    amount = int(row["amount_cents"])
    presented["direction"] = "buyer_pays" if amount > 0 else "seller_pays" if amount < 0 else "zero"
    presented["cfe_bp"] = ratio_bp(int(row["matched_wh"]), int(row["load_wh"]))
    presented["shortfall_wh"] = int(row["load_wh"]) - int(row["matched_wh"])
    return presented


get_settlement = entity.derived_presenter(settlement_row, present_settlement)
list_settlements = entity.presenting_lister(
    "list_settlements",
    _SETTLEMENT_SELECT,
    _SETTLEMENT_SPEC,
    "cpp_settlements.period_start, cpp_settlements.code",
    (
        ("contract_code", "cpp_contracts.code", validate.optional_code),
        (
            "status",
            "cpp_settlements.status",
            validate.choice_filter(SETTLEMENT_STATUSES, "status"),
        ),
    ),
    get_settlement,
)


def add_settlement(
    store: Store,
    actor: str,
    *,
    code: str,
    contract_code: str,
    period_start: str,
    period_end: str,
    market_price_micro_cents_per_kwh: int,
    due_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    start = parse_day(period_start, "period_start")
    end = parse_day(period_end, "period_end")
    due = parse_day(due_on, "due_on")
    if end <= start:
        raise errors.ValidationError("period_end must follow period_start", code="bad_period")
    if due < end:
        raise errors.ValidationError("due_on must not precede period_end", code="due_before_period")
    require_non_negative(market_price_micro_cents_per_kwh, "market_price")
    note = validate.optional_text(note, "note")
    with store.transaction():
        contract = cppa.contract_row(store, contract_code)
        if contract["status"] in ("draft", "terminated"):
            raise errors.ConflictError(
                f"corporate PPA contract {contract_code} is {contract['status']};"
                " settlement needs an active, suspended or expired contract",
                code="contract_not_settleable",
            )
        if start.isoformat() < str(contract["starts_on"]) or end.isoformat() > str(
            contract["ends_on"]
        ):
            raise errors.ValidationError(
                f"period {start}..{end} lies outside contract {contract_code} term",
                code="period_outside_term",
            )
        overlap = store.fetch_one(
            "SELECT code FROM cpp_settlements WHERE contract_id = ?"
            " AND status != 'void' AND period_start < ? AND ? < period_end"
            " ORDER BY code LIMIT 1",
            (contract["id"], end.isoformat(), start.isoformat()),
        )
        if overlap is not None:
            raise errors.ConflictError(
                f"period overlaps settlement {overlap['code']} on {contract_code}",
                code="settlement_overlap",
            )
        totals = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(load_wh), 0) AS load_wh,"
                " COALESCE(SUM(generation_wh), 0) AS generation_wh,"
                " COALESCE(SUM(MIN(load_wh, generation_wh)), 0) AS matched_wh"
                " FROM cpp_hours WHERE contract_id = ? AND status = 'verified'"
                " AND substr(hour_start, 1, 10) >= ? AND substr(hour_start, 1, 10) < ?",
                (contract["id"], start.isoformat(), end.isoformat()),
            )
        )
        generation = int(totals["generation_wh"])
        if generation <= 0:
            raise errors.ConflictError(
                f"no verified generation on {contract_code} in {start}..{end}",
                code="no_verified_generation",
            )
        strike = int(contract["price_micro_cents_per_kwh"])
        rate = (
            strike if contract["kind"] == "physical" else strike - market_price_micro_cents_per_kwh
        )
        amount = energy_value_cents(generation, rate)
        return entity.create_row(
            store,
            actor,
            table="cpp_settlements",
            label="corporate settlement",
            values={
                "code": code,
                "contract_id": contract["id"],
                "period_start": start.isoformat(),
                "period_end": end.isoformat(),
                "market_price_micro_cents_per_kwh": market_price_micro_cents_per_kwh,
                "generation_wh": generation,
                "load_wh": int(totals["load_wh"]),
                "matched_wh": int(totals["matched_wh"]),
                "amount_cents": amount,
                "due_on": due.isoformat(),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="cppasettle.add",
            entity="cpp_settlement",
            detail=f"{contract['kind']} settlement {start}..{end}",
            present_row=lambda s, c: get_settlement(s, c),
        )


def set_settlement_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, SETTLEMENT_STATUSES, "status")
    return entity.confirmed_lifecycle(
        store,
        actor,
        lookup=settlement_row,
        code=code,
        target=target,
        transitions=SETTLEMENT_TRANSITIONS,
        table="cpp_settlements",
        label="corporate settlement",
        entity="cpp_settlement",
        audit_action="cppasettle.status",
        present_row=get_settlement,
        period_column="period_start",
        period_label="period_start",
        on=on,
    )
