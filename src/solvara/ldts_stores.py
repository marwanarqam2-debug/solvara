"""Long-duration thermal stores: heat held for days to months.

A store is a physical medium -- molten salt, crushed rock, sand,
ceramic, concrete, a phase-change material or a hot-water pit --
sized in thermal watt-hours with separate charge and discharge
power limits, a temperature envelope it may move inside, a standing
loss per day and a reserve floor dispatch may not drain past. The
long-duration gate is definitional: capacity must cover at least
twenty-four hours at full discharge power, or it is a buffer tank,
not long-duration storage. Activation needs a commissioned date;
retiring is refused while a dispatch is confirmed or a seasonal
campaign is active, so committed heat never outlives its store.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import optional_day
from solvara.units import half_up_div, require_positive

MEDIA = (
    "molten_salt",
    "crushed_rock",
    "sand",
    "ceramic",
    "concrete",
    "phase_change",
    "hot_water_pit",
)
STORE_STATUSES = ("draft", "active", "maintenance", "retired")
STORE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}

_SELECT = (
    "SELECT ldts_stores.*, sites.code AS site_code FROM ldts_stores"
    " JOIN sites ON sites.id = ldts_stores.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "medium",
    "capacity_wh",
    entity.kwh_field("capacity_kwh", "capacity_wh"),
    "charge_power_w",
    entity.kw_field("charge_power_kw", "charge_power_w"),
    "discharge_power_w",
    entity.kw_field("discharge_power_kw", "discharge_power_w"),
    "min_temp_tenths",
    entity.tenths_field("min_temp_c", "min_temp_tenths"),
    "max_temp_tenths",
    entity.tenths_field("max_temp_c", "max_temp_tenths"),
    "standing_loss_bp_per_day",
    entity.bp_field("standing_loss_percent_per_day", "standing_loss_bp_per_day"),
    "reserve_floor_bp",
    entity.bp_field("reserve_floor_percent", "reserve_floor_bp"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
store_row = entity.row_lookup(_SELECT, "ldts_stores", "thermal store", "ldts_store_not_found")


def reserve_floor_wh(row: Row) -> int:
    """Thermal watt-hours the reserve floor keeps in the store."""
    return half_up_div(int(row["capacity_wh"]) * int(row["reserve_floor_bp"]), 10_000)


def present_store(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    capacity = int(row["capacity_wh"])
    presented["reserve_floor_wh"] = reserve_floor_wh(row)
    presented["usable_wh"] = capacity - reserve_floor_wh(row)
    presented["discharge_duration_hours_milli"] = half_up_div(
        capacity * 1000, int(row["discharge_power_w"])
    )
    presented["charge_duration_hours_milli"] = half_up_div(
        capacity * 1000, int(row["charge_power_w"])
    )
    presented["temp_span_tenths"] = int(row["max_temp_tenths"]) - int(row["min_temp_tenths"])
    return presented


get_store = entity.derived_presenter(store_row, present_store)
list_stores = entity.presenting_lister(
    "list_stores",
    _SELECT,
    _SPEC,
    "ldts_stores.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "ldts_stores.status", validate.choice_filter(STORE_STATUSES, "status")),
        ("medium", "ldts_stores.medium", validate.choice_filter(MEDIA, "medium")),
    ),
    get_store,
)


def require_store(store: Store, code: str, *, active: bool = False) -> Row:
    """Store row for a child record; optionally only an active store."""
    row = store_row(store, code)
    if active and row["status"] != "active":
        raise errors.ConflictError(
            f"thermal store {code} is {row['status']}, not active",
            code="ldts_store_not_active",
        )
    if row["status"] == "retired":
        raise errors.ConflictError(f"thermal store {code} is retired", code="ldts_store_retired")
    return row


def check_temp(row: Row, temp_tenths: int, field: str) -> None:
    """Refuse a temperature outside the store envelope."""
    if not int(row["min_temp_tenths"]) <= temp_tenths <= int(row["max_temp_tenths"]):
        raise errors.ValidationError(
            f"{field} is outside the store temperature envelope",
            code="ldts_temp_out_of_envelope",
        )


def add_store(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    medium: str,
    capacity_wh: int,
    charge_power_w: int,
    discharge_power_w: int,
    min_temp_tenths: int,
    max_temp_tenths: int,
    standing_loss_bp_per_day: int,
    reserve_floor_bp: int,
    commissioned_on: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    medium = validate.require_choice(medium, MEDIA, "medium")
    require_positive(capacity_wh, "capacity")
    require_positive(charge_power_w, "charge_power")
    require_positive(discharge_power_w, "discharge_power")
    if capacity_wh < discharge_power_w * 24:
        raise errors.ValidationError(
            "capacity must cover at least 24 hours at discharge power"
            " to count as long-duration storage",
            code="ldts_duration_too_short",
        )
    if not -500 <= min_temp_tenths <= 12000 or not -500 <= max_temp_tenths <= 12000:
        raise errors.ValidationError(
            "temperatures must be between -50.0C and 1200.0C",
            code="ldts_temp_out_of_range",
        )
    if max_temp_tenths <= min_temp_tenths:
        raise errors.ValidationError(
            "max_temp must exceed min_temp", code="ldts_temp_envelope_invalid"
        )
    if not 0 <= standing_loss_bp_per_day <= 1000:
        raise errors.ValidationError(
            "standing loss must be between 0% and 10% per day",
            code="ldts_standing_loss_out_of_range",
        )
    if not 0 <= reserve_floor_bp <= 9000:
        raise errors.ValidationError(
            "reserve floor must be between 0% and 90%",
            code="ldts_reserve_floor_out_of_range",
        )
    commissioned = optional_day(commissioned_on, "commissioned_on")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="ldts_stores",
            label="thermal store",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "medium": medium,
                "capacity_wh": capacity_wh,
                "charge_power_w": charge_power_w,
                "discharge_power_w": discharge_power_w,
                "min_temp_tenths": min_temp_tenths,
                "max_temp_tenths": max_temp_tenths,
                "standing_loss_bp_per_day": standing_loss_bp_per_day,
                "reserve_floor_bp": reserve_floor_bp,
                "status": "draft",
                "commissioned_on": commissioned,
                "created_by": actor,
                "note": note,
            },
            audit_action="ldtsstore.add",
            entity="ldts_store",
            detail=f"{medium} {capacity_wh}Wh discharge {discharge_power_w}W",
            present_row=lambda s, c: get_store(s, c),
        )


def set_store_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, STORE_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "active" and row["commissioned_on"] is None:
            raise errors.ConflictError(
                f"thermal store {code} has no commissioned_on date",
                code="ldts_store_not_commissioned",
            )
        if target == "retired":
            open_rows = store.fetch_one(
                "SELECT (SELECT COUNT(*) FROM ldts_dispatches"
                " WHERE store_id = ? AND status = 'confirmed')"
                " + (SELECT COUNT(*) FROM ldts_campaigns"
                " WHERE store_id = ? AND status = 'active') AS n",
                (row["id"], row["id"]),
            )
            if open_rows is not None and int(open_rows["n"]):
                raise errors.ConflictError(
                    f"thermal store {code} still has confirmed dispatches"
                    " or an active campaign",
                    code="ldts_store_commitments_open",
                )

    # lifecycle_status presents through the plain spec; re-present so
    # callers always see the derived duration/reserve fields.
    entity.lifecycle_status(
        store,
        actor,
        table="ldts_stores",
        label="thermal store",
        lookup=store_row,
        code=code,
        target=target,
        transitions=STORE_TRANSITIONS,
        audit_action="ldtsstore.status",
        entity="ldts_store",
        spec=_SPEC,
        guard=guard,
    )
    return get_store(store, code)
