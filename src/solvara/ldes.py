"""Long-duration energy storage units and inventory readings.

An LDES unit is thermal, compressed-air, gravity, liquid-air or
pumped-hydro plant whose energy inventory is tracked exactly in
watt-hours against a (degrading) current capacity. State of charge
is always derived from stored energy over current capacity, never
stored separately, so the two can never disagree. The usable band
between ``min_soc_bp`` and ``max_soc_bp`` is a hard bound: no cycle,
reading or augmentation may push stored energy outside it, and
nothing is ever silently clamped to fit.

Inventory readings are the physical check on the book inventory: a
reading records measured stored energy against the book figure, and
a second person verifies it, which reconciles the book inventory to
the measurement in the same transaction. A variance beyond two
percent of capacity must be explained in a note before it is even
recorded.
"""

from __future__ import annotations

from solvara import entity, sites, validate
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import half_up_div, require_bp, require_positive

KINDS = ("thermal", "compressed_air", "gravity", "liquid_air", "pumped_hydro", "other")
MEDIUMS = (
    "molten_salt",
    "steam",
    "rock",
    "compressed_air",
    "liquid_air",
    "water",
    "raised_mass",
    "other",
)
STATUSES = ("planned", "commissioning", "operating", "maintenance", "suspended", "retired")

# Which storage medium each plant kind can physically hold.
KIND_MEDIUMS: dict[str, tuple[str, ...]] = {
    "thermal": ("molten_salt", "steam", "rock"),
    "compressed_air": ("compressed_air",),
    "gravity": ("raised_mass", "water"),
    "liquid_air": ("liquid_air",),
    "pumped_hydro": ("water",),
    "other": MEDIUMS,
}
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("commissioning", "retired"),
    "commissioning": ("operating", "suspended", "retired"),
    "operating": ("maintenance", "suspended", "retired"),
    "maintenance": ("operating", "suspended", "retired"),
    "suspended": ("commissioning", "operating", "maintenance", "retired"),
    "retired": (),
}
# A book-versus-measured variance beyond this share of capacity is
# an inventory event, not gauge noise, and needs an explanation.
VARIANCE_TOLERANCE_BP = 200

_SELECT = (
    "SELECT ldes_units.*, sites.code AS site_code FROM ldes_units"
    " JOIN sites ON sites.id = ldes_units.site_id"
)


def soc_bp(stored_wh: int, capacity_wh: int) -> int:
    """State of charge in basis points, half-up, from exact inventory."""
    return half_up_div(stored_wh * 10_000, capacity_wh)


def round_trip_bp(unit: Row) -> int:
    """Nameplate round-trip efficiency: charge and discharge combined."""
    return half_up_div(
        int(unit["charge_efficiency_bp"]) * int(unit["discharge_efficiency_bp"]), 10_000
    )


def degraded_bp(unit: Row) -> int:
    """Capacity lost against nameplate, in basis points."""
    return 10_000 - half_up_div(
        int(unit["current_capacity_wh"]) * 10_000, int(unit["nameplate_capacity_wh"])
    )


def _derived(row: Row) -> dict[str, object]:
    stored, capacity = int(row["stored_wh"]), int(row["current_capacity_wh"])
    return {
        "soc_bp": soc_bp(stored, capacity),
        "headroom_wh": half_up_div(int(row["max_soc_bp"]) * capacity, 10_000) - stored,
        "available_wh": stored - half_up_div(int(row["min_soc_bp"]) * capacity, 10_000),
        "duration_milli_hours": half_up_div(capacity * 1_000, int(row["discharge_power_w"])),
        "round_trip_bp": round_trip_bp(row),
        "degraded_bp": degraded_bp(row),
    }


_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "kind",
    "medium",
    "status",
    "charge_power_w",
    entity.kw_field("charge_power_kw", "charge_power_w"),
    "discharge_power_w",
    entity.kw_field("discharge_power_kw", "discharge_power_w"),
    "nameplate_capacity_wh",
    entity.kwh_field("nameplate_capacity_kwh", "nameplate_capacity_wh"),
    "current_capacity_wh",
    entity.kwh_field("current_capacity_kwh", "current_capacity_wh"),
    "stored_wh",
    entity.kwh_field("stored_kwh", "stored_wh"),
    "min_soc_bp",
    entity.bp_field("min_soc", "min_soc_bp"),
    "max_soc_bp",
    entity.bp_field("max_soc", "max_soc_bp"),
    "charge_efficiency_bp",
    entity.bp_field("charge_efficiency", "charge_efficiency_bp"),
    "discharge_efficiency_bp",
    entity.bp_field("discharge_efficiency", "discharge_efficiency_bp"),
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
unit_row = entity.row_lookup(_SELECT, "ldes_units", "ldes unit")


def present_unit(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    presented.update(_derived(row))
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM ldes_cycles WHERE unit_id = ?"
            "   AND status IN ('scheduled','active')) AS live_cycles,"
            " (SELECT COUNT(*) FROM ldes_contracts WHERE unit_id = ?"
            "   AND status = 'active') AS active_contracts,"
            " (SELECT COALESCE(SUM(contracted_power_w), 0)"
            "   FROM ldes_contracts WHERE unit_id = ?"
            "   AND status = 'active') AS contracted_power_w,"
            " (SELECT COUNT(*) FROM ldes_augmentations WHERE unit_id = ?"
            "   AND status IN ('planned','approved','in_progress'))"
            "   AS open_augmentations,"
            " (SELECT MAX(read_at) FROM ldes_readings WHERE unit_id = ?"
            "   AND status = 'verified') AS latest_verified_reading_at",
            (row["id"],) * 5,
        )
    )
    for key in ("live_cycles", "active_contracts", "contracted_power_w", "open_augmentations"):
        presented[key] = int(totals[key])
    presented["latest_verified_reading_at"] = totals["latest_verified_reading_at"]
    presented["uncontracted_power_w"] = int(row["discharge_power_w"]) - int(
        totals["contracted_power_w"]
    )
    return presented


get_unit = entity.derived_presenter(unit_row, present_unit)
list_units = entity.presenting_lister(
    "list_units",
    _SELECT,
    _SPEC,
    "ldes_units.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "ldes_units.status", validate.choice_filter(STATUSES, "status")),
        ("kind", "ldes_units.kind", validate.choice_filter(KINDS, "kind")),
        ("medium", "ldes_units.medium", validate.choice_filter(MEDIUMS, "medium")),
    ),
    get_unit,
)


def require_live_unit(store: Store, code: str) -> Row:
    """Unit row for new obligations; retired plant takes none."""
    unit = unit_row(store, code)
    if unit["status"] == "retired":
        raise ConflictError(f"ldes unit {code} is retired", code="unit_retired")
    return unit


def require_operating_unit(store: Store, code: str) -> Row:
    unit = unit_row(store, code)
    if unit["status"] != "operating":
        raise ConflictError(
            f"ldes unit {code} is {unit['status']} and cannot cycle energy",
            code="unit_not_operating",
        )
    return unit


def check_inventory_bounds(unit: Row, stored_wh: int, *, capacity_wh: int | None = None) -> None:
    """Refuse stored energy outside the usable SoC band; never clamp."""
    capacity = int(unit["current_capacity_wh"]) if capacity_wh is None else capacity_wh
    if stored_wh < 0 or stored_wh > capacity:
        raise ConflictError(
            f"stored energy {stored_wh} Wh leaves the physical inventory"
            f" of unit {unit['code']} (capacity {capacity} Wh)",
            code="inventory_out_of_bounds",
        )
    if stored_wh * 10_000 < int(unit["min_soc_bp"]) * capacity:
        raise ConflictError(
            f"stored energy {stored_wh} Wh breaches the minimum state of"
            f" charge of unit {unit['code']}",
            code="soc_below_minimum",
        )
    if stored_wh * 10_000 > int(unit["max_soc_bp"]) * capacity:
        raise ConflictError(
            f"stored energy {stored_wh} Wh breaches the maximum state of"
            f" charge of unit {unit['code']}",
            code="soc_above_maximum",
        )


def add_unit(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    kind: str,
    medium: str,
    charge_power_w: int,
    discharge_power_w: int,
    nameplate_capacity_wh: int,
    current_capacity_wh: int | None = None,
    stored_wh: int = 0,
    min_soc_bp: int = 0,
    max_soc_bp: int = 10_000,
    charge_efficiency_bp: int,
    discharge_efficiency_bp: int,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    kind = validate.require_choice(kind, KINDS, "kind")
    medium = validate.require_choice(medium, MEDIUMS, "medium")
    if medium not in KIND_MEDIUMS[kind]:
        raise ValidationError(
            f"a {kind} unit cannot store energy as {medium}", code="medium_mismatch"
        )
    for value, field in (
        (charge_power_w, "charge_power"),
        (discharge_power_w, "discharge_power"),
        (nameplate_capacity_wh, "nameplate_capacity"),
    ):
        require_positive(value, field)
    current = nameplate_capacity_wh if current_capacity_wh is None else current_capacity_wh
    require_positive(current, "current_capacity")
    if current > nameplate_capacity_wh:
        raise ValidationError(
            "current capacity cannot exceed nameplate capacity", code="capacity_above_nameplate"
        )
    require_bp(min_soc_bp, "min_soc", code="soc_out_of_range")
    require_bp(max_soc_bp, "max_soc", code="soc_out_of_range")
    if min_soc_bp >= max_soc_bp:
        raise ValidationError("min_soc must sit below max_soc", code="soc_out_of_range")
    for value, field in (
        (charge_efficiency_bp, "charge_efficiency"),
        (discharge_efficiency_bp, "discharge_efficiency"),
    ):
        if not 0 < value <= 10_000:
            raise ValidationError(
                f"{field} must be above 0% and at most 100%", code="efficiency_out_of_range"
            )
    if stored_wh < 0:
        raise ValidationError("stored energy must not be negative", code="negative_value")
    commissioned = (
        parse_day(commissioned_on, "commissioned_on").isoformat() if commissioned_on else None
    )
    note = validate.optional_text(note, "note")
    probe = {
        "code": code,
        "current_capacity_wh": current,
        "min_soc_bp": min_soc_bp,
        "max_soc_bp": max_soc_bp,
    }
    check_inventory_bounds(probe, stored_wh)  # type: ignore[arg-type]
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ldes_units",
            label="ldes unit",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "kind": kind,
                "medium": medium,
                "status": "planned",
                "charge_power_w": charge_power_w,
                "discharge_power_w": discharge_power_w,
                "nameplate_capacity_wh": nameplate_capacity_wh,
                "current_capacity_wh": current,
                "stored_wh": stored_wh,
                "min_soc_bp": min_soc_bp,
                "max_soc_bp": max_soc_bp,
                "charge_efficiency_bp": charge_efficiency_bp,
                "discharge_efficiency_bp": discharge_efficiency_bp,
                "commissioned_on": commissioned,
                "created_by": actor,
                "note": note,
            },
            audit_action="ldes.add",
            entity="ldes_unit",
            detail=f"{kind}/{medium} {current} Wh at {site_code}",
            present_row=lambda s, c: get_unit(s, c),
        )


def set_unit_status(
    store: Store, actor: str, code: str, status: str, *, commissioned_on: str | None = None
) -> Payload:
    target = validate.require_choice(status, STATUSES, "status")
    commissioned = (
        parse_day(commissioned_on, "commissioned_on").isoformat() if commissioned_on else None
    )

    def guard(row: Row) -> None:
        if target == "operating" and not (commissioned or row["commissioned_on"]):
            raise ConflictError(
                f"ldes unit {code} has no commissioned-on date and cannot operate",
                code="not_commissioned",
            )
        if target in ("maintenance", "suspended", "retired"):
            live = store.fetch_one(
                "SELECT code FROM ldes_cycles WHERE unit_id = ? AND status = 'active'"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise ConflictError(
                    f"ldes unit {code} has active cycle {live['code']};"
                    " close it before taking the unit out of service",
                    code="unit_cycle_active",
                )
        if target == "retired":
            for table, label in (
                ("ldes_contracts", "active capacity contract"),
                ("ldes_dispatches", "live dispatch"),
            ):
                live = store.fetch_one(
                    f"SELECT code FROM {table} WHERE unit_id = ?"  # noqa: S608
                    " AND status IN ('active','scheduled','dispatched')"
                    " ORDER BY code LIMIT 1",
                    (row["id"],),
                )
                if live is not None:
                    raise ConflictError(
                        f"ldes unit {code} still has {label} {live['code']}",
                        code="unit_obligations_open",
                    )

    with store.transaction():
        row = unit_row(store, code)
        entity.check_transition("ldes unit", code, str(row["status"]), target, TRANSITIONS)
        guard(row)
        extra: dict[str, object] = {}
        if commissioned:
            extra["commissioned_on"] = commissioned
        entity.apply_status_change(
            store,
            actor,
            table="ldes_units",
            label="ldes unit",
            row=row,
            target=target,
            transitions=TRANSITIONS,
            audit_action="ldes.status",
            entity="ldes_unit",
            extra=extra,
        )
        return get_unit(store, code)
