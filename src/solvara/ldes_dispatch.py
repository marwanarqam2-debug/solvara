"""LDES dispatch schedules versus realised delivery.

Split from ``ldes_cycles`` at the dispatch seam: cycles are the
physical execution, dispatches the commercial schedule. A dispatch
is dispatched by a second person, completed with realised energy
against the scheduled commitment, settled in exact milli-cents,
and optionally linked to the completed physical cycle that
delivered it, whose realised energy must then agree exactly. A
realised variance beyond five percent of schedule needs a
deviation note.
"""

from __future__ import annotations

from solvara import entity, validate
from solvara.errors import ConflictError, ValidationError
from solvara.ldes import require_operating_unit, unit_row
from solvara.ldes_cycles import (
    DIRECTIONS,
    check_overlap,
    check_power,
    cycle_row,
    power_cap,
    window_energy_wh,
)
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_stamp, parse_instant, period_seconds
from solvara.units import format_cents, half_up_div, ratio_bp, require_non_negative

DISPATCH_STATUSES = ("scheduled", "dispatched", "completed", "cancelled", "failed")
DISPATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("dispatched", "cancelled"),
    "dispatched": ("completed", "failed", "cancelled"),
    "completed": (),
    "cancelled": (),
    "failed": (),
}
DEVIATION_TOLERANCE_BP = 500


_DISPATCH_SELECT = (
    "SELECT ldes_dispatches.*, ldes_units.code AS unit_code,"
    " sites.code AS site_code, ldes_contracts.code AS contract_code,"
    " ldes_cycles.code AS cycle_code FROM ldes_dispatches"
    " JOIN ldes_units ON ldes_units.id = ldes_dispatches.unit_id"
    " JOIN sites ON sites.id = ldes_units.site_id"
    " LEFT JOIN ldes_contracts ON ldes_contracts.id = ldes_dispatches.contract_id"
    " LEFT JOIN ldes_cycles ON ldes_cycles.id = ldes_dispatches.cycle_id"
)
_DISPATCH_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    ("contract", "contract_code"),
    ("cycle", "cycle_code"),
    "direction",
    "status",
    "starts_at",
    "ends_at",
    "scheduled_power_w",
    entity.kw_field("scheduled_power_kw", "scheduled_power_w"),
    "scheduled_energy_wh",
    entity.kwh_field("scheduled_energy_kwh", "scheduled_energy_wh"),
    "price_micro_cents_per_kwh",
    entity.price_field("price_usd_per_kwh", "price_micro_cents_per_kwh"),
    "realised_energy_wh",
    entity.kwh_field("realised_energy_kwh", "realised_energy_wh", optional=True),
    (
        "fulfilment_bp",
        lambda r: ratio_bp(int(r["realised_energy_wh"]), int(r["scheduled_energy_wh"]))
        if r["realised_energy_wh"] is not None
        else None,
    ),
    (
        "variance_bp",
        lambda r: ratio_bp(
            int(r["realised_energy_wh"]) - int(r["scheduled_energy_wh"]),
            int(r["scheduled_energy_wh"]),
        )
        if r["realised_energy_wh"] is not None
        else None,
    ),
    "settled_milli_cents",
    (
        "settled_usd",
        lambda r: format_cents(half_up_div(int(r["settled_milli_cents"]), 1_000))
        if r["settled_milli_cents"] is not None
        else None,
    ),
    "deviation_note",
    "created_by",
    "dispatched_by",
    "dispatched_at",
    "closed_by",
    *entity.SPEC_TAIL,
)
dispatch_row = entity.row_lookup(_DISPATCH_SELECT, "ldes_dispatches", "ldes dispatch")
get_dispatch = entity.presenter(dispatch_row, _DISPATCH_SPEC)
list_dispatches = entity.lister(
    "list_dispatches",
    _DISPATCH_SELECT,
    _DISPATCH_SPEC,
    "ldes_dispatches.starts_at, ldes_dispatches.code",
    (
        ("unit_code", "ldes_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("contract_code", "ldes_contracts.code", validate.optional_code),
        ("status", "ldes_dispatches.status", validate.choice_filter(DISPATCH_STATUSES, "status")),
        (
            "direction",
            "ldes_dispatches.direction",
            validate.choice_filter(DIRECTIONS, "direction"),
        ),
    ),
)


def _contract_for_dispatch(
    store: Store, contract_code: str, unit: Row, start: str, end: str, power_w: int, energy_wh: int
) -> Row:
    contract = store.fetch_one(
        "SELECT * FROM ldes_contracts WHERE code = ?", (validate.require_code(contract_code),)
    )
    if contract is None:
        raise ValidationError(f"ldes contract {contract_code} not found", code="contract_not_found")
    if int(contract["unit_id"]) != int(unit["id"]):
        raise ConflictError(
            f"contract {contract_code} covers a different unit", code="contract_unit_mismatch"
        )
    if contract["status"] != "active":
        raise ConflictError(
            f"contract {contract_code} is {contract['status']}", code="contract_not_active"
        )
    if start[:10] < str(contract["starts_on"]) or end[:10] > str(contract["ends_on"]):
        raise ConflictError(
            f"dispatch window leaves contract {contract_code} term"
            f" {contract['starts_on']}..{contract['ends_on']}",
            code="dispatch_outside_contract",
        )
    if power_w > int(contract["contracted_power_w"]):
        raise ConflictError(
            f"scheduled power {power_w} W exceeds contracted"
            f" {contract['contracted_power_w']} W",
            code="power_above_contracted",
        )
    if energy_wh > int(contract["contracted_capacity_wh"]):
        raise ConflictError(
            f"scheduled energy {energy_wh} Wh exceeds contracted capacity"
            f" {contract['contracted_capacity_wh']} Wh",
            code="energy_above_contracted",
        )
    return contract


def add_dispatch(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    direction: str,
    starts_at: str,
    ends_at: str,
    scheduled_power_w: int,
    price_micro_cents_per_kwh: int = 0,
    contract_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    direction = validate.require_choice(direction, DIRECTIONS, "direction")
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    if end <= start:
        raise ValidationError("dispatch window end must be after its start", code="bad_period")
    require_non_negative(price_micro_cents_per_kwh, "price")
    note = validate.optional_text(note, "note")
    start_stamp, end_stamp = format_instant(start), format_instant(end)
    with store.transaction():
        unit = require_operating_unit(store, unit_code)
        check_power(unit, direction, scheduled_power_w)
        energy_wh = window_energy_wh(scheduled_power_w, period_seconds(start, end), "dispatch")
        contract = (
            _contract_for_dispatch(
                store, contract_code, unit, start_stamp, end_stamp, scheduled_power_w, energy_wh
            )
            if contract_code
            else None
        )
        check_overlap(store, "ldes_dispatches", unit["id"], start_stamp, end_stamp)
        return entity.create_row(
            store,
            actor,
            table="ldes_dispatches",
            label="ldes dispatch",
            values={
                "code": code,
                "unit_id": unit["id"],
                "contract_id": contract["id"] if contract else None,
                "direction": direction,
                "status": "scheduled",
                "starts_at": start_stamp,
                "ends_at": end_stamp,
                "scheduled_power_w": scheduled_power_w,
                "scheduled_energy_wh": energy_wh,
                "price_micro_cents_per_kwh": price_micro_cents_per_kwh,
                "created_by": actor,
                "note": note,
            },
            audit_action="ldesdispatch.add",
            entity="ldes_dispatch",
            detail=f"{direction} {unit_code} {energy_wh} Wh {start_stamp}..{end_stamp}",
            present_row=lambda s, c: get_dispatch(s, c),
        )


def set_dispatch_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    realised_energy_wh: int | None = None,
    cycle_code: str | None = None,
    deviation_note: str = "",
) -> Payload:
    target = validate.require_choice(status, DISPATCH_STATUSES, "status")
    deviation_note = validate.optional_text(deviation_note, "deviation_note")
    with store.transaction():
        row = dispatch_row(store, code)
        entity.check_transition(
            "ldes dispatch", code, str(row["status"]), target, DISPATCH_TRANSITIONS
        )
        unit = unit_row(store, str(row["unit_code"]))
        extra: dict[str, object] = {}
        if target == "dispatched":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"ldes dispatch {code} was scheduled by {actor};"
                " a second person must dispatch it",
            )
            require_operating_unit(store, str(row["unit_code"]))
            extra.update(dispatched_by=actor, dispatched_at=now_stamp())
        if target == "completed":
            if realised_energy_wh is None:
                raise ValidationError(
                    "completing a dispatch requires --realised-kwh", code="realised_required"
                )
            require_non_negative(realised_energy_wh, "realised_energy")
            seconds = period_seconds(
                parse_instant(str(row["starts_at"])), parse_instant(str(row["ends_at"]))
            )
            if realised_energy_wh * 3600 > power_cap(unit, str(row["direction"])) * seconds:
                raise ValidationError(
                    f"realised {realised_energy_wh} Wh exceeds what unit"
                    f" {row['unit_code']} can move in the dispatch window",
                    code="realised_above_rating",
                )
            variance = ratio_bp(
                realised_energy_wh - int(row["scheduled_energy_wh"]),
                int(row["scheduled_energy_wh"]),
            )
            if (
                variance is not None
                and abs(variance) > DEVIATION_TOLERANCE_BP
                and not deviation_note
            ):
                raise ValidationError(
                    f"realised variance {variance} bp exceeds the"
                    f" {DEVIATION_TOLERANCE_BP} bp tolerance;"
                    " --deviation-note must explain it",
                    code="note_required",
                )
            if cycle_code:
                cycle = cycle_row(store, cycle_code)
                if cycle["unit_code"] != row["unit_code"] or cycle["direction"] != row["direction"]:
                    raise ConflictError(
                        f"cycle {cycle_code} does not match dispatch {code}",
                        code="cycle_mismatch",
                    )
                if cycle["status"] != "completed":
                    raise ConflictError(
                        f"cycle {cycle_code} is {cycle['status']}, not completed",
                        code="cycle_not_completed",
                    )
                if int(cycle["realised_energy_wh"]) != realised_energy_wh:
                    raise ConflictError(
                        f"cycle {cycle_code} realised {cycle['realised_energy_wh']} Wh,"
                        f" not the dispatch's {realised_energy_wh} Wh",
                        code="cycle_energy_mismatch",
                    )
                extra["cycle_id"] = cycle["id"]
            settled = half_up_div(
                realised_energy_wh * int(row["price_micro_cents_per_kwh"]), 1_000_000
            )
            extra.update(
                realised_energy_wh=realised_energy_wh,
                settled_milli_cents=settled if row["direction"] == "discharge" else -settled,
                deviation_note=deviation_note,
            )
        if target in ("completed", "cancelled", "failed"):
            extra.update(closed_by=actor, closed_at=now_stamp())
        entity.apply_status_change(
            store,
            actor,
            table="ldes_dispatches",
            label="ldes dispatch",
            row=row,
            target=target,
            transitions=DISPATCH_TRANSITIONS,
            audit_action="ldesdispatch.status",
            entity="ldes_dispatch",
            extra=extra,
            audit_detail=f"{row['status']}->{target}"
            + (f" realised {realised_energy_wh} Wh" if target == "completed" else ""),
        )
        return get_dispatch(store, code)
