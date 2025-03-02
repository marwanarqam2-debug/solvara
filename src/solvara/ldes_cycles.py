"""LDES charge/discharge cycles and dispatch schedules.

A cycle is the physical execution: a scheduled charge or discharge
window at fixed power whose grid-side energy must be a whole number
of watt-hours, whose stored-energy change applies the unit's
direction efficiency, and whose completion moves the unit inventory
in the same transaction — refusing, never clamping, any result
outside the usable state-of-charge band. State of charge is
continuous across a unit's cycles: a new cycle starts where the
previous live cycle leaves the unit, or at the current book SoC.

A dispatch is the commercial schedule against that plant: second
person dispatched, completed with realised energy against the
scheduled commitment, settled in exact milli-cents, and optionally
linked to the completed physical cycle that delivered it, whose
realised energy must then agree exactly. A realised variance
beyond five percent of schedule needs a deviation note.
"""

from __future__ import annotations

from solvara import entity, sqlident, validate
from solvara.entity_lifecycle import update_row
from solvara.entity_present import Field
from solvara.errors import ConflictError, ValidationError
from solvara.ldes import check_inventory_bounds, require_operating_unit, soc_bp, unit_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_stamp, parse_instant, period_seconds
from solvara.units import (
    half_up_div,
    ratio_bp,
    require_non_negative,
    require_positive,
)

DIRECTIONS = ("charge", "discharge")
CYCLE_STATUSES = ("scheduled", "active", "completed", "cancelled", "failed")
CYCLE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("active", "cancelled"),
    "active": ("completed", "failed"),
    "completed": (),
    "cancelled": (),
    "failed": (),
}


def stored_delta_wh(direction: str, grid_wh: int, efficiency_bp: int) -> int:
    """Signed stored-energy change for grid energy at an efficiency.

    Charging stores only the efficient share of what was drawn;
    discharging must draw more from store than reaches the grid.
    The half-up rounding of this estimate is documented here, as in
    battery dispatch, and nowhere applied silently elsewhere.
    """
    if direction == "charge":
        return half_up_div(grid_wh * efficiency_bp, 10_000)
    return -half_up_div(grid_wh * 10_000, efficiency_bp)


def window_energy_wh(power_w: int, seconds: int, label: str) -> int:
    if power_w * seconds % 3600 != 0:
        raise ValidationError(
            f"{label} window energy is not a whole number of watt-hours;"
            " adjust power or window length",
            code="fractional_unit",
        )
    return power_w * seconds // 3600


def power_cap(unit: Row, direction: str) -> int:
    return int(unit["charge_power_w"] if direction == "charge" else unit["discharge_power_w"])


def check_power(unit: Row, direction: str, power_w: int) -> None:
    require_positive(power_w, "power")
    cap = power_cap(unit, direction)
    if power_w > cap:
        raise ConflictError(
            f"{direction} power {power_w} W exceeds the {cap} W rating of unit {unit['code']}",
            code="power_above_rated",
        )


def check_overlap(store: Store, table: str, unit_id: object, start: str, end: str) -> None:
    live = ("scheduled", "active") if table == "ldes_cycles" else ("scheduled", "dispatched")
    clash = store.fetch_one(
        sqlident.overlap_code_sql(
            table,
            "unit_id",
            live,
            allowed_tables=("ldes_cycles", "ldes_dispatches"),
            start_column="starts_at",
            end_column="ends_at",
        ),
        (unit_id, *live, end, start),
    )
    if clash is not None:
        raise ConflictError(
            f"window overlaps live {table[5:-1]} {clash['code']} for this unit",
            code="window_overlap",
        )


def check_realised_cap(unit: Row, row: Row, realised_wh: int, label: str) -> None:
    """Realised energy may not exceed the rating over the window."""
    seconds = period_seconds(
        parse_instant(str(row["starts_at"])), parse_instant(str(row["ends_at"]))
    )
    if realised_wh * 3600 > power_cap(unit, str(row["direction"])) * seconds:
        raise ValidationError(
            f"realised {realised_wh} Wh exceeds what unit {row['unit_code']}"
            f" can move in the {label} window",
            code="realised_above_rating",
        )


def variance_field(planned_column: str) -> Field:
    """Spec field: realised-versus-planned variance in bp, or null."""

    def derive(row: Row) -> int | None:
        if row["realised_energy_wh"] is None:
            return None
        planned = int(row[planned_column])
        return ratio_bp(int(row["realised_energy_wh"]) - planned, planned)

    return ("variance_bp", derive)


_CYCLE_SELECT = (
    "SELECT ldes_cycles.*, ldes_units.code AS unit_code, sites.code AS site_code"
    " FROM ldes_cycles JOIN ldes_units ON ldes_units.id = ldes_cycles.unit_id"
    " JOIN sites ON sites.id = ldes_units.site_id"
)
_CYCLE_SPEC: entity.Spec = (
    "code",
    ("unit", "unit_code"),
    ("site", "site_code"),
    "direction",
    "status",
    "starts_at",
    "ends_at",
    "planned_power_w",
    entity.kw_field("planned_power_kw", "planned_power_w"),
    "planned_energy_wh",
    entity.kwh_field("planned_energy_kwh", "planned_energy_wh"),
    "planned_stored_delta_wh",
    "efficiency_bp",
    entity.bp_field("efficiency", "efficiency_bp"),
    "soc_before_bp",
    entity.bp_field("soc_before", "soc_before_bp"),
    "projected_soc_bp",
    entity.bp_field("projected_soc", "projected_soc_bp"),
    "realised_energy_wh",
    entity.kwh_field("realised_energy_kwh", "realised_energy_wh", optional=True),
    "realised_stored_delta_wh",
    variance_field("planned_energy_wh"),
    (
        "loss_wh",
        lambda r: (
            abs(int(r["realised_energy_wh"])) - abs(int(r["realised_stored_delta_wh"]))
            if r["realised_energy_wh"] is not None and r["direction"] == "charge"
            else abs(int(r["realised_stored_delta_wh"])) - abs(int(r["realised_energy_wh"]))
            if r["realised_energy_wh"] is not None
            else None
        ),
    ),
    "final_soc_bp",
    entity.bp_field("final_soc", "final_soc_bp", optional=True),
    "created_by",
    "closed_by",
    "closed_at",
    *entity.SPEC_TAIL,
)
cycle_row = entity.row_lookup(_CYCLE_SELECT, "ldes_cycles", "ldes cycle")
get_cycle = entity.presenter(cycle_row, _CYCLE_SPEC)
list_cycles = entity.lister(
    "list_cycles",
    _CYCLE_SELECT,
    _CYCLE_SPEC,
    "ldes_cycles.starts_at, ldes_cycles.code",
    (
        ("unit_code", "ldes_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "ldes_cycles.status", validate.choice_filter(CYCLE_STATUSES, "status")),
        ("direction", "ldes_cycles.direction", validate.choice_filter(DIRECTIONS, "direction")),
    ),
)


def _expected_soc_before(store: Store, unit: Row, starts_at: str) -> int:
    previous = store.fetch_one(
        "SELECT status, projected_soc_bp, final_soc_bp FROM ldes_cycles"
        " WHERE unit_id = ? AND status NOT IN ('cancelled','failed')"
        " AND ends_at <= ? ORDER BY ends_at DESC, id DESC LIMIT 1",
        (unit["id"], starts_at),
    )
    if previous is None:
        return soc_bp(int(unit["stored_wh"]), int(unit["current_capacity_wh"]))
    if previous["status"] == "completed" and previous["final_soc_bp"] is not None:
        return int(previous["final_soc_bp"])
    return int(previous["projected_soc_bp"])


def add_cycle(
    store: Store,
    actor: str,
    *,
    code: str,
    unit_code: str,
    direction: str,
    starts_at: str,
    ends_at: str,
    planned_power_w: int,
    soc_before_bp: int | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    direction = validate.require_choice(direction, DIRECTIONS, "direction")
    start, end = parse_instant(starts_at, "starts_at"), parse_instant(ends_at, "ends_at")
    if end <= start:
        raise ValidationError("cycle window end must be after its start", code="bad_period")
    note = validate.optional_text(note, "note")
    start_stamp, end_stamp = format_instant(start), format_instant(end)
    with store.transaction():
        unit = require_operating_unit(store, unit_code)
        check_power(unit, direction, planned_power_w)
        energy_wh = window_energy_wh(planned_power_w, period_seconds(start, end), "cycle")
        efficiency = int(
            unit["charge_efficiency_bp" if direction == "charge" else "discharge_efficiency_bp"]
        )
        delta_wh = stored_delta_wh(direction, energy_wh, efficiency)
        expected = _expected_soc_before(store, unit, start_stamp)
        soc_before = expected if soc_before_bp is None else soc_before_bp
        if soc_before != expected:
            raise ConflictError(
                f"initial state of charge {soc_before} bp does not match the"
                f" {expected} bp left by the previous cycle or book inventory;"
                " reconcile with a verified reading first",
                code="soc_discontinuity",
            )
        projected = soc_before + half_up_div(delta_wh * 10_000, int(unit["current_capacity_wh"]))
        if not int(unit["min_soc_bp"]) <= projected <= int(unit["max_soc_bp"]):
            raise ConflictError(
                f"projected state of charge {projected} bp leaves the usable"
                f" band {unit['min_soc_bp']}..{unit['max_soc_bp']} bp of unit {unit_code}",
                code="soc_out_of_range",
            )
        check_overlap(store, "ldes_cycles", unit["id"], start_stamp, end_stamp)
        return entity.create_row(
            store,
            actor,
            table="ldes_cycles",
            label="ldes cycle",
            values={
                "code": code,
                "unit_id": unit["id"],
                "direction": direction,
                "status": "scheduled",
                "starts_at": start_stamp,
                "ends_at": end_stamp,
                "planned_power_w": planned_power_w,
                "planned_energy_wh": energy_wh,
                "planned_stored_delta_wh": delta_wh,
                "efficiency_bp": efficiency,
                "soc_before_bp": soc_before,
                "projected_soc_bp": projected,
                "created_by": actor,
                "note": note,
            },
            audit_action="ldescycle.add",
            entity="ldes_cycle",
            detail=f"{direction} {unit_code} {energy_wh} Wh {start_stamp}..{end_stamp}",
            present_row=lambda s, c: get_cycle(s, c),
        )


def set_cycle_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    realised_energy_wh: int | None = None,
    note: str = "",
) -> Payload:
    target = validate.require_choice(status, CYCLE_STATUSES, "status")
    note = validate.optional_text(note, "note")
    with store.transaction():
        row = cycle_row(store, code)
        entity.check_transition("ldes cycle", code, str(row["status"]), target, CYCLE_TRANSITIONS)
        unit = unit_row(store, str(row["unit_code"]))
        extra: dict[str, object] = {}
        if note:
            extra["note"] = note
        if target == "active":
            require_operating_unit(store, str(row["unit_code"]))
        if target == "failed" and not note:
            raise ValidationError("a failed cycle requires a note", code="note_required")
        if target == "completed":
            if realised_energy_wh is None:
                raise ValidationError(
                    "completing a cycle requires --realised-kwh", code="realised_required"
                )
            require_non_negative(realised_energy_wh, "realised_energy")
            check_realised_cap(unit, row, realised_energy_wh, "cycle")
            delta_wh = stored_delta_wh(
                str(row["direction"]), realised_energy_wh, int(row["efficiency_bp"])
            )
            new_stored = int(unit["stored_wh"]) + delta_wh
            check_inventory_bounds(unit, new_stored)
            update_row(store, "ldes_units", unit["id"], {"stored_wh": new_stored})
            extra.update(
                realised_energy_wh=realised_energy_wh,
                realised_stored_delta_wh=delta_wh,
                final_soc_bp=soc_bp(new_stored, int(unit["current_capacity_wh"])),
            )
        if target in ("completed", "cancelled", "failed"):
            extra.update(closed_by=actor, closed_at=now_stamp())
        entity.apply_status_change(
            store,
            actor,
            table="ldes_cycles",
            label="ldes cycle",
            row=row,
            target=target,
            transitions=CYCLE_TRANSITIONS,
            audit_action="ldescycle.status",
            entity="ldes_cycle",
            extra=extra,
            audit_detail=f"{row['status']}->{target}"
            + (f" realised {realised_energy_wh} Wh" if target == "completed" else ""),
        )
        return get_cycle(store, code)
