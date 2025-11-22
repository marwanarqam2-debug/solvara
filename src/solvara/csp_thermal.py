"""CSP receivers: the hot end of the solar field.

Split from the old combined thermal module at the storage seam:
storage units live in ``csp_storage_units``. A receiver is rated
in thermal watts and may never be rated above its plant's
thermal capacity, nor for a temperature below the plant's hot
loop temperature: the register refuses a receiver that could not
physically serve the loop it is bolted to. Receivers move
draft -> active, with maintenance and retirement; retirement is
refused while a dispatch naming the receiver is still open (the
guard itself is shared with storage and lives there).
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import csp, csp_storage_units, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import format_kwh, require_positive

RECEIVER_KINDS = ("external", "tubular", "volumetric")
RECEIVER_STATUSES = ("draft", "active", "maintenance", "retired")

RECEIVER_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}

_RECEIVER_SELECT = (
    "SELECT csp_receivers.*, csp_plants.code AS plant_code,"
    " csp_plants.status AS plant_status, sites.code AS site_code"
    " FROM csp_receivers"
    " JOIN csp_plants ON csp_plants.id = csp_receivers.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_RECEIVER_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "kind",
    "rated_thermal_w",
    entity.kw_field("rated_thermal_kw", "rated_thermal_w"),
    "max_temp_tenths_c",
    entity.tenths_field("max_temp_c", "max_temp_tenths_c"),
    "efficiency_bp",
    entity.bp_field("efficiency_percent", "efficiency_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
receiver_row = entity.row_lookup(_RECEIVER_SELECT, "csp_receivers", "csp receiver")


require_live_receiver = entity.status_guard(
    receiver_row,
    "csp receiver",
    forbidden={"retired": ("receiver_retired", "is retired")},
)


require_active_receiver = entity.status_guard(
    receiver_row,
    "csp receiver",
    forbidden={"retired": ("receiver_retired", "is retired")},
    required=("active", "receiver_not_active", "; charging needs an active receiver"),
)



def present_receiver(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _RECEIVER_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM thermal_dispatches"
            "   WHERE receiver_id = ? AND status IN ('draft','approved'))"
            "   AS open_dispatches,"
            " (SELECT COALESCE(SUM(thermal_wh), 0) FROM thermal_dispatches"
            "   WHERE receiver_id = ? AND status = 'executed'"
            "   AND mode = 'charge') AS charged_wh",
            (row["id"],) * 2,
        )
    )
    presented["open_dispatches"] = int(totals["open_dispatches"])
    presented["charged_thermal_wh"] = int(totals["charged_wh"])
    presented["charged_thermal_kwh"] = format_kwh(int(totals["charged_wh"]))
    return presented


get_receiver = entity.derived_presenter(receiver_row, present_receiver)

list_receivers = entity.presenting_lister(
    "list_receivers",
    _RECEIVER_SELECT,
    _RECEIVER_SPEC,
    "csp_receivers.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        (
            "status",
            "csp_receivers.status",
            validate.choice_filter(RECEIVER_STATUSES, "status"),
        ),
        ("kind", "csp_receivers.kind", validate.choice_filter(RECEIVER_KINDS, "kind")),
    ),
    get_receiver,
)


def add_receiver(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    kind: str,
    rated_thermal_w: int,
    max_temp_tenths_c: int,
    efficiency_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, RECEIVER_KINDS, "kind")
    require_positive(rated_thermal_w, "rated_thermal")
    if not 0 <= max_temp_tenths_c <= 12000:
        raise errors.ValidationError(
            "max temperature must be between 0 and 1200 C", code="temp_out_of_range"
        )
    if not 1 <= efficiency_bp <= 10000:
        raise errors.ValidationError(
            "efficiency must be between 0% and 100%", code="efficiency_out_of_range"
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = csp.require_live_plant(store, plant_code)
        if rated_thermal_w > int(plant["thermal_capacity_w"]):
            raise errors.ConflictError(
                f"receiver rating {rated_thermal_w} W exceeds plant"
                f" {plant_code} thermal capacity"
                f" {plant['thermal_capacity_w']} W",
                code="receiver_above_plant_thermal",
            )
        if max_temp_tenths_c < int(plant["hot_temp_tenths_c"]):
            raise errors.ConflictError(
                f"receiver max temperature is below plant {plant_code}" " hot loop temperature",
                code="receiver_below_hot_loop",
            )
        return entity.create_row(
            store,
            actor,
            table="csp_receivers",
            label="csp receiver",
            values={
                "code": code,
                "plant_id": plant["id"],
                "kind": kind,
                "rated_thermal_w": rated_thermal_w,
                "max_temp_tenths_c": max_temp_tenths_c,
                "efficiency_bp": efficiency_bp,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="cspreceiver.add",
            entity="csp_receiver",
            detail=f"{kind} receiver at {plant_code}",
            present_row=lambda s, c: get_receiver(s, c),
        )


def _set_receiver_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    return csp_storage_units.retire_guard(
        store,
        code,
        target,
        table="receiver_id",
        label="csp receiver",
        error="receiver_dispatch_open",
    )


set_receiver_status = entity.status_setter(
    RECEIVER_STATUSES,
    table="csp_receivers",
    label="csp receiver",
    lookup=receiver_row,
    transitions=RECEIVER_TRANSITIONS,
    audit_action="cspreceiver.status",
    entity="csp_receiver",
    get_one=get_receiver,
    guard_factory=_set_receiver_status_guard,
)

