"""Thermal dispatch and daily CSP output records.

A thermal dispatch is a planned charge or discharge of one storage
unit over an exact instant window. Drafting checks the physics the
registers already promise: the thermal energy fits the unit's
charge/discharge rate over the window (compared in watt-seconds,
so no rounding hides an over-rate plan), a discharge's electric
output cannot exceed its thermal input or the plant rating over
the window, and a charge names an active receiver at the same
plant. Approval is a second-person decision and re-checks that no
approved or executed dispatch overlaps the same storage unit.
Execution is a third hand — neither drafter nor approver — and
applies the stored-energy move in the same transaction: a charge
that would overfill the unit, or a discharge beyond what is
stored, is refused whole and the dispatch stays approved.

Daily output records carry solar thermal input, electric output,
auxiliary consumption and operating minutes for one plant-day.
Electric output is capped by the plant rating over the day and by
the thermal input; thermal input is capped by aperture times
design DNI over the day, so a record cannot claim more sun than
the field could collect. Confirmation is second-person, locking
is final, and only confirmed/locked records feed output reporting.
"""

from __future__ import annotations

from solvara import csp, csp_thermal, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import format_instant, parse_day, parse_instant, period_seconds
from solvara.units import format_kwh, ratio_bp, require_non_negative, require_positive

DISPATCH_MODES = ("charge", "discharge")
DISPATCH_STATUSES = ("draft", "approved", "executed", "cancelled")

DISPATCH_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("executed", "cancelled"),
    "executed": (),
    "cancelled": (),
}
_DISPATCH_SELECT = (
    "SELECT thermal_dispatches.*, csp_plants.code AS plant_code,"
    " thermal_storage_units.code AS storage_code,"
    " csp_receivers.code AS receiver_code, sites.code AS site_code"
    " FROM thermal_dispatches"
    " JOIN csp_plants ON csp_plants.id = thermal_dispatches.plant_id"
    " JOIN thermal_storage_units"
    " ON thermal_storage_units.id = thermal_dispatches.storage_id"
    " LEFT JOIN csp_receivers"
    " ON csp_receivers.id = thermal_dispatches.receiver_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_DISPATCH_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("storage", "storage_code"),
    ("receiver", "receiver_code"),
    ("site", "site_code"),
    "mode",
    "starts_at",
    "ends_at",
    "thermal_wh",
    entity.kwh_field("thermal_kwh", "thermal_wh"),
    "electric_wh",
    entity.kwh_field("electric_kwh", "electric_wh"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "executed_by",
    "executed_on",
    *entity.SPEC_TAIL,
)
dispatch_row = entity.row_lookup(_DISPATCH_SELECT, "thermal_dispatches", "thermal dispatch")


def present_dispatch(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _DISPATCH_SPEC)
    seconds = period_seconds(
        parse_instant(str(row["starts_at"])), parse_instant(str(row["ends_at"]))
    )
    presented["duration_seconds"] = seconds
    presented["mean_thermal_w"] = int(row["thermal_wh"]) * 3600 // seconds
    presented["conversion_bp"] = (
        ratio_bp(int(row["electric_wh"]), int(row["thermal_wh"]))
        if row["mode"] == "discharge"
        else None
    )
    return presented


get_dispatch = entity.derived_presenter(dispatch_row, present_dispatch)

list_dispatches = entity.presenting_lister(
    "list_dispatches",
    _DISPATCH_SELECT,
    _DISPATCH_SPEC,
    "thermal_dispatches.starts_at, thermal_dispatches.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("storage_code", "thermal_storage_units.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "thermal_dispatches.status",
            validate.choice_filter(DISPATCH_STATUSES, "status"),
        ),
        ("mode", "thermal_dispatches.mode", validate.choice_filter(DISPATCH_MODES, "mode")),
    ),
    get_dispatch,
)


def _require_no_overlap(store: Store, row: Row) -> None:
    clash = store.fetch_one(
        "SELECT code FROM thermal_dispatches WHERE storage_id = ?"
        " AND id != ? AND status IN ('approved','executed')"
        " AND starts_at < ? AND ? < ends_at ORDER BY code LIMIT 1",
        (row["storage_id"], row["id"], row["ends_at"], row["starts_at"]),
    )
    if clash is not None:
        raise errors.ConflictError(
            f"storage {row['storage_code']} already has dispatch"
            f" {clash['code']} overlapping this window",
            code="dispatch_overlap",
        )


def add_dispatch(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    storage_code: str,
    mode: str,
    starts_at: str,
    ends_at: str,
    thermal_wh: int,
    electric_wh: int = 0,
    receiver_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    mode = validate.require_choice(mode, DISPATCH_MODES, "mode")
    start = parse_instant(starts_at, "starts_at")
    end = parse_instant(ends_at, "ends_at")
    if end <= start:
        raise errors.ValidationError("dispatch ends_at must be after starts_at", code="bad_period")
    require_positive(thermal_wh, "thermal_energy")
    require_non_negative(electric_wh, "electric_energy")
    if mode == "charge" and electric_wh != 0:
        raise errors.ValidationError(
            "a charge dispatch produces no electric output; electric" " energy must be 0",
            code="charge_electric_output",
        )
    if mode == "discharge":
        require_positive(electric_wh, "electric_energy")
        if electric_wh > thermal_wh:
            raise errors.ValidationError(
                "electric output cannot exceed thermal input",
                code="electric_above_thermal",
            )
    note = validate.optional_text(note, "note")
    seconds = period_seconds(start, end)
    with store.transaction():
        plant = csp.require_operating_plant(store, plant_code)
        storage = csp_thermal.require_active_storage(store, storage_code)
        if int(storage["plant_id"]) != int(plant["id"]):
            raise errors.ConflictError(
                f"storage {storage_code} is not at plant {plant_code}",
                code="storage_plant_mismatch",
            )
        receiver_id: int | None = None
        if receiver_code is not None:
            receiver = csp_thermal.require_active_receiver(store, receiver_code)
            if int(receiver["plant_id"]) != int(plant["id"]):
                raise errors.ConflictError(
                    f"receiver {receiver_code} is not at plant {plant_code}",
                    code="receiver_plant_mismatch",
                )
            receiver_id = int(receiver["id"])
        elif mode == "charge":
            raise errors.ValidationError(
                "a charge dispatch names the receiver collecting the heat",
                code="receiver_required",
            )
        rate_w = int(storage["charge_rate_w"] if mode == "charge" else storage["discharge_rate_w"])
        if thermal_wh * 3600 > rate_w * seconds:
            raise errors.ConflictError(
                f"{mode} of {format_kwh(thermal_wh)} kWh over {seconds}s"
                f" exceeds storage {storage_code} {mode} rate {rate_w} W",
                code="dispatch_above_rate",
            )
        if electric_wh * 3600 > int(plant["rated_power_w"]) * seconds:
            raise errors.ConflictError(
                f"electric output {format_kwh(electric_wh)} kWh over"
                f" {seconds}s exceeds plant {plant_code} rating"
                f" {plant['rated_power_w']} W",
                code="dispatch_above_plant_rating",
            )
        if mode == "charge" and receiver_id is not None:
            receiver = csp_thermal.receiver_row(store, str(receiver_code))
            if thermal_wh * 3600 > int(receiver["rated_thermal_w"]) * seconds:
                raise errors.ConflictError(
                    f"charge of {format_kwh(thermal_wh)} kWh over"
                    f" {seconds}s exceeds receiver {receiver_code}"
                    f" rating {receiver['rated_thermal_w']} W",
                    code="dispatch_above_receiver_rating",
                )
        return entity.create_row(
            store,
            actor,
            table="thermal_dispatches",
            label="thermal dispatch",
            values={
                "code": code,
                "plant_id": plant["id"],
                "storage_id": storage["id"],
                "receiver_id": receiver_id,
                "mode": mode,
                "starts_at": format_instant(start),
                "ends_at": format_instant(end),
                "thermal_wh": thermal_wh,
                "electric_wh": electric_wh,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="thermaldispatch.add",
            entity="thermal_dispatch",
            detail=f"{mode} {format_kwh(thermal_wh)} kWh on {storage_code}",
            present_row=lambda s, c: get_dispatch(s, c),
        )


def set_dispatch_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    """draft -> approved (2nd person) -> executed (3rd hand; applies
    the stored-energy move) or cancelled."""
    target = validate.require_choice(status, DISPATCH_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else None
    with store.transaction():
        row = dispatch_row(store, code)
        entity.check_transition(
            "thermal dispatch", code, str(row["status"]), target, DISPATCH_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"thermal dispatch {code} was drafted by {actor};"
                " a second person must approve it",
            )
            _require_no_overlap(store, row)
            extra = {
                "approved_by": actor,
                "approved_on": day or str(row["starts_at"])[:10],
            }
        if target == "executed":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"thermal dispatch {code} was drafted by {actor};" " execution needs another hand",
            )
            entity.require_second_person(
                row["approved_by"],
                actor,
                f"thermal dispatch {code} was approved by {actor};" " execution needs a third hand",
            )
            executed_on = day or str(row["ends_at"])[:10]
            if executed_on < str(row["approved_on"]):
                raise errors.ValidationError(
                    f"executed_on {executed_on} precedes approved_on" f" {row['approved_on']}",
                    code="executed_before_approved",
                )
            _require_no_overlap(store, row)
            storage = csp_thermal.require_active_storage(store, str(row["storage_code"]))
            stored = int(storage["stored_thermal_wh"])
            thermal = int(row["thermal_wh"])
            new_stored = stored + thermal if row["mode"] == "charge" else stored - thermal
            if new_stored < 0:
                raise errors.ConflictError(
                    f"discharge of {format_kwh(thermal)} kWh exceeds"
                    f" stored {format_kwh(stored)} kWh in"
                    f" {row['storage_code']}",
                    code="storage_insufficient",
                )
            if new_stored > int(storage["capacity_thermal_wh"]):
                raise errors.ConflictError(
                    f"charge of {format_kwh(thermal)} kWh would overfill"
                    f" {row['storage_code']}: {format_kwh(new_stored)} >"
                    f" {format_kwh(int(storage['capacity_thermal_wh']))} kWh",
                    code="storage_over_capacity",
                )
            entity.update_row(
                store,
                "thermal_storage_units",
                int(storage["id"]),
                {"stored_thermal_wh": new_stored},
            )
            extra = {"executed_by": actor, "executed_on": executed_on}
        entity.apply_status_change(
            store,
            actor,
            table="thermal_dispatches",
            label="thermal dispatch",
            row=row,
            target=target,
            transitions=DISPATCH_TRANSITIONS,
            audit_action="thermaldispatch.status",
            entity="thermal_dispatch",
            extra=extra,
        )
        return get_dispatch(store, code)
