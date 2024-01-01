"""Heliostat fields: mirror counts, aperture, reflectivity promise.

Split from ``csp`` (plants) at the field seam: a field's combined
mirror aperture may never exceed its plant aperture, and the field
carries the reflectivity target and wash interval that washing and
reflectivity reporting judge it against. Fields move draft ->
active, with maintenance and retirement refused while a wash is
open or a reading unverified.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import csp, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import require_positive, require_threshold_bp

FIELD_STATUSES = ("draft", "active", "maintenance", "retired")

FIELD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}

_FIELD_SELECT = (
    "SELECT heliostat_fields.*, csp_plants.code AS plant_code,"
    " csp_plants.status AS plant_status, sites.code AS site_code"
    " FROM heliostat_fields"
    " JOIN csp_plants ON csp_plants.id = heliostat_fields.plant_id"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_FIELD_SPEC: entity.Spec = (
    "code",
    ("plant", "plant_code"),
    ("site", "site_code"),
    "mirror_count",
    "mirror_area_milli_m2",
    entity.milli_field("mirror_area_m2", "mirror_area_milli_m2"),
    "reflectivity_target_bp",
    entity.bp_field("reflectivity_target_percent", "reflectivity_target_bp"),
    "wash_interval_days",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
field_row = entity.row_lookup(_FIELD_SELECT, "heliostat_fields", "heliostat field")


def field_aperture_milli_m2(row: Row) -> int:
    """Collecting area of one field: mirrors times mirror area, exact."""
    return int(row["mirror_count"]) * int(row["mirror_area_milli_m2"])


require_live_field = entity.status_guard(
    field_row,
    "heliostat field",
    forbidden={"retired": ("field_retired", "is retired")},
)


require_active_field = entity.status_guard(
    field_row,
    "heliostat field",
    forbidden={"retired": ("field_retired", "is retired")},
    required=("active", "field_not_active", "; mirror work needs an active field"),
)


def present_field(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _FIELD_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM mirror_washes WHERE field_id = ?"
            "   AND status IN ('draft','approved','in_progress'))"
            "   AS open_washes,"
            " (SELECT COUNT(*) FROM reflectivity_readings"
            "   WHERE field_id = ? AND status = 'recorded')"
            "   AS recorded_readings,"
            " (SELECT COUNT(*) FROM reflectivity_readings"
            "   WHERE field_id = ? AND status = 'verified')"
            "   AS verified_readings",
            (row["id"],) * 3,
        )
    )
    latest = store.fetch_one(
        "SELECT code, recorded_on, measured_bp FROM reflectivity_readings"
        " WHERE field_id = ? AND status = 'verified'"
        " ORDER BY recorded_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    last_wash = store.fetch_one(
        "SELECT code, completed_on FROM mirror_washes WHERE field_id = ?"
        " AND status = 'completed'"
        " ORDER BY completed_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    presented["aperture_milli_m2"] = field_aperture_milli_m2(row)
    presented["open_washes"] = int(totals["open_washes"])
    presented["recorded_readings"] = int(totals["recorded_readings"])
    presented["verified_readings"] = int(totals["verified_readings"])
    presented["latest_reading"] = latest["code"] if latest else None
    presented["latest_reflectivity_bp"] = int(latest["measured_bp"]) if latest else None
    presented["reflectivity_shortfall_bp"] = (
        int(row["reflectivity_target_bp"]) - int(latest["measured_bp"]) if latest else None
    )
    presented["below_target"] = bool(
        latest and int(latest["measured_bp"]) < int(row["reflectivity_target_bp"])
    )
    presented["last_wash"] = last_wash["code"] if last_wash else None
    presented["last_washed_on"] = last_wash["completed_on"] if last_wash else None
    return presented


get_field = entity.derived_presenter(field_row, present_field)

list_fields = entity.presenting_lister(
    "list_fields",
    _FIELD_SELECT,
    _FIELD_SPEC,
    "heliostat_fields.code",
    (
        ("plant_code", "csp_plants.code", validate.optional_code),
        ("site_code", "sites.code", validate.optional_code),
        ("status", "heliostat_fields.status", validate.choice_filter(FIELD_STATUSES, "status")),
    ),
    get_field,
)


def add_field(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    mirror_count: int,
    mirror_area_milli_m2: int,
    reflectivity_target_bp: int,
    wash_interval_days: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(mirror_count, "mirror_count")
    require_positive(mirror_area_milli_m2, "mirror_area")
    require_threshold_bp(reflectivity_target_bp, "reflectivity_target")
    require_positive(wash_interval_days, "wash_interval_days")
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = csp.require_live_plant(store, plant_code)
        used = entity.require_written(
            store.fetch_one(
                "SELECT COALESCE(SUM(mirror_count * mirror_area_milli_m2), 0)"
                " AS used FROM heliostat_fields WHERE plant_id = ?"
                " AND status != 'retired'",
                (plant["id"],),
            )
        )
        aperture = mirror_count * mirror_area_milli_m2
        if int(used["used"]) + aperture > int(plant["aperture_area_milli_m2"]):
            raise errors.ConflictError(
                f"field aperture would exceed plant {plant_code} aperture:"
                f" {int(used['used']) + aperture} >"
                f" {plant['aperture_area_milli_m2']} milli-m2",
                code="aperture_exceeded",
            )
        return entity.create_row(
            store,
            actor,
            table="heliostat_fields",
            label="heliostat field",
            values={
                "code": code,
                "plant_id": plant["id"],
                "mirror_count": mirror_count,
                "mirror_area_milli_m2": mirror_area_milli_m2,
                "reflectivity_target_bp": reflectivity_target_bp,
                "wash_interval_days": wash_interval_days,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="heliofield.add",
            entity="heliostat_field",
            detail=f"{mirror_count} mirrors at {plant_code}",
            present_row=lambda s, c: get_field(s, c),
        )


def _set_field_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] == "decommissioned":
            raise errors.ConflictError(
                f"csp plant {row['plant_code']} is decommissioned",
                code="plant_retired",
            )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM mirror_washes WHERE field_id = ?"
                    " AND status IN ('draft','approved','in_progress')"
                    " ORDER BY code LIMIT 1",
                    "open mirror wash",
                    "field_washes_open",
                ),
                (
                    "SELECT code FROM reflectivity_readings"
                    " WHERE field_id = ? AND status = 'recorded'"
                    " ORDER BY code LIMIT 1",
                    "unverified reflectivity reading",
                    "field_readings_open",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"heliostat field {code} still has {label} {found['code']}",
                        code=error,
                    )

    return guard


set_field_status = entity.status_setter(
    FIELD_STATUSES,
    table="heliostat_fields",
    label="heliostat field",
    lookup=field_row,
    transitions=FIELD_TRANSITIONS,
    audit_action="heliofield.status",
    entity="heliostat_field",
    get_one=get_field,
    guard_factory=_set_field_status_guard,
)
