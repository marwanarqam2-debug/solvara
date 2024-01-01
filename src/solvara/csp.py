"""Concentrated solar thermal plants and heliostat fields.

A CSP plant stores the promises later thermal decisions are judged
against: rated electric power, receiver thermal capacity (always
above the electric rating, since conversion loses heat), aperture
area, design direct-normal irradiance, the cold/hot loop
temperatures and the minimum stable load. Heliostat fields hang off
the plant; their combined mirror aperture may never exceed the
plant aperture they were registered under, so a field added later
cannot quietly promise more collecting area than the plant owns.
Each field carries its reflectivity target and wash interval, the
two figures mirror washing and reflectivity reporting read back.

Plants move planned -> commissioning -> operating, with maintenance
and decommissioning; decommissioning is refused while fields,
receivers, storage or fluid stocks are still live, and while a
thermal dispatch is still open. Fields move draft -> active, with
maintenance and retirement; retirement is refused while a wash is
open or a reflectivity reading is unverified. All quantities are
exact integers: watts, milli-square-metres, tenths of a degree and
basis points, never floats and never clamped.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    format_kwh,
    ratio_bp,
    require_positive,
    require_threshold_bp,
)

PLANT_TECHNOLOGIES = ("tower", "trough", "fresnel", "dish")
PLANT_STATUSES = (
    "planned",
    "commissioning",
    "operating",
    "maintenance",
    "decommissioned",
)

PLANT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("commissioning", "decommissioned"),
    "commissioning": ("operating", "maintenance", "decommissioned"),
    "operating": ("maintenance", "decommissioned"),
    "maintenance": ("operating", "decommissioned"),
    "decommissioned": (),
}
_PLANT_SELECT = (
    "SELECT csp_plants.*, sites.code AS site_code,"
    " sites.status AS site_status FROM csp_plants"
    " JOIN sites ON sites.id = csp_plants.site_id"
)
_PLANT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "technology",
    "rated_power_w",
    entity.kw_field("rated_kw", "rated_power_w"),
    "thermal_capacity_w",
    entity.kw_field("thermal_capacity_kw", "thermal_capacity_w"),
    "aperture_area_milli_m2",
    entity.milli_field("aperture_area_m2", "aperture_area_milli_m2"),
    "design_dni_w_m2",
    "cold_temp_tenths_c",
    entity.tenths_field("cold_temp_c", "cold_temp_tenths_c"),
    "hot_temp_tenths_c",
    entity.tenths_field("hot_temp_c", "hot_temp_tenths_c"),
    "min_load_bp",
    entity.bp_field("min_load_percent", "min_load_bp"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
plant_row = entity.row_lookup(_PLANT_SELECT, "csp_plants", "csp plant")

require_live_plant = entity.status_guard(
    plant_row,
    "csp plant",
    forbidden={"decommissioned": ("plant_retired", "is decommissioned")},
)


require_operating_plant = entity.status_guard(
    plant_row,
    "csp plant",
    forbidden={"decommissioned": ("plant_retired", "is decommissioned")},
    required=(
        "operating",
        "plant_not_operating",
        "; thermal operations need an operating plant",
    ),
)


def present_plant(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _PLANT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM heliostat_fields WHERE plant_id = ?"
            "   AND status != 'retired') AS field_count,"
            " (SELECT COALESCE(SUM(mirror_count * mirror_area_milli_m2), 0)"
            "   FROM heliostat_fields WHERE plant_id = ?"
            "   AND status != 'retired') AS field_aperture_milli_m2,"
            " (SELECT COUNT(*) FROM csp_receivers WHERE plant_id = ?"
            "   AND status = 'active') AS active_receivers,"
            " (SELECT COALESCE(SUM(capacity_thermal_wh), 0)"
            "   FROM thermal_storage_units WHERE plant_id = ?"
            "   AND status != 'retired') AS storage_capacity_wh,"
            " (SELECT COALESCE(SUM(stored_thermal_wh), 0)"
            "   FROM thermal_storage_units WHERE plant_id = ?"
            "   AND status != 'retired') AS stored_thermal_wh,"
            " (SELECT COUNT(*) FROM thermal_dispatches WHERE plant_id = ?"
            "   AND status IN ('draft','approved')) AS open_dispatches",
            (row["id"],) * 6,
        )
    )
    aperture = int(row["aperture_area_milli_m2"])
    field_aperture = int(totals["field_aperture_milli_m2"])
    presented["field_count"] = int(totals["field_count"])
    presented["field_aperture_milli_m2"] = field_aperture
    presented["aperture_used_bp"] = ratio_bp(field_aperture, aperture)
    presented["active_receivers"] = int(totals["active_receivers"])
    presented["storage_capacity_wh"] = int(totals["storage_capacity_wh"])
    presented["storage_capacity_kwh"] = format_kwh(int(totals["storage_capacity_wh"]))
    presented["stored_thermal_wh"] = int(totals["stored_thermal_wh"])
    presented["stored_thermal_kwh"] = format_kwh(int(totals["stored_thermal_wh"]))
    presented["storage_fill_bp"] = ratio_bp(
        int(totals["stored_thermal_wh"]), int(totals["storage_capacity_wh"])
    )
    presented["open_dispatches"] = int(totals["open_dispatches"])
    presented["design_thermal_w"] = aperture * int(row["design_dni_w_m2"]) // 1000
    return presented


get_plant = entity.derived_presenter(plant_row, present_plant)

list_plants = entity.presenting_lister(
    "list_plants",
    _PLANT_SELECT,
    _PLANT_SPEC,
    "csp_plants.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "csp_plants.status", validate.choice_filter(PLANT_STATUSES, "status")),
        (
            "technology",
            "csp_plants.technology",
            validate.choice_filter(PLANT_TECHNOLOGIES, "technology"),
        ),
    ),
    get_plant,
)


def add_plant(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    technology: str,
    rated_power_w: int,
    thermal_capacity_w: int,
    aperture_area_milli_m2: int,
    design_dni_w_m2: int,
    cold_temp_tenths_c: int,
    hot_temp_tenths_c: int,
    min_load_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    technology = validate.require_choice(technology, PLANT_TECHNOLOGIES, "technology")
    require_positive(rated_power_w, "rated_power")
    require_positive(thermal_capacity_w, "thermal_capacity")
    if thermal_capacity_w <= rated_power_w:
        raise errors.ValidationError(
            "thermal capacity must exceed rated electric power;" " conversion cannot be lossless",
            code="thermal_not_above_rated",
        )
    require_positive(aperture_area_milli_m2, "aperture_area")
    if not 1 <= design_dni_w_m2 <= 1500:
        raise errors.ValidationError(
            "design DNI must be between 1 and 1500 W/m2", code="dni_out_of_range"
        )
    for label, temp in (("cold_temp", cold_temp_tenths_c), ("hot_temp", hot_temp_tenths_c)):
        if not -500 <= temp <= 12000:
            raise errors.ValidationError(
                f"{label} must be between -50 and 1200 C", code="temp_out_of_range"
            )
    if hot_temp_tenths_c <= cold_temp_tenths_c:
        raise errors.ValidationError(
            "hot loop temperature must exceed cold loop temperature",
            code="hot_not_above_cold",
        )
    require_threshold_bp(min_load_bp, "min_load")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="csp_plants",
            label="csp plant",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "technology": technology,
                "rated_power_w": rated_power_w,
                "thermal_capacity_w": thermal_capacity_w,
                "aperture_area_milli_m2": aperture_area_milli_m2,
                "design_dni_w_m2": design_dni_w_m2,
                "cold_temp_tenths_c": cold_temp_tenths_c,
                "hot_temp_tenths_c": hot_temp_tenths_c,
                "min_load_bp": min_load_bp,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="cspplant.add",
            entity="csp_plant",
            detail=f"{technology} plant at {site_code}",
            present_row=lambda s, c: get_plant(s, c),
        )


def _set_plant_status_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "operating":
            if row["site_status"] == "decommissioned":
                raise errors.ConflictError(
                    f"site {row['site_code']} is decommissioned", code="site_closed"
                )
            for table, label, error in (
                ("heliostat_fields", "active heliostat field", "no_active_field"),
                ("csp_receivers", "active receiver", "no_active_receiver"),
            ):
                found = store.fetch_one(
                    f"SELECT code FROM {table} WHERE plant_id = ?"  # noqa: S608
                    " AND status = 'active' ORDER BY code LIMIT 1",
                    (row["id"],),
                )
                if found is None:
                    raise errors.ConflictError(f"csp plant {code} has no {label}", code=error)
        if target == "decommissioned":
            for sql, label, error in (
                (
                    "SELECT code FROM heliostat_fields WHERE plant_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live heliostat field",
                    "plant_fields_live",
                ),
                (
                    "SELECT code FROM csp_receivers WHERE plant_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live receiver",
                    "plant_receivers_live",
                ),
                (
                    "SELECT code FROM thermal_storage_units"
                    " WHERE plant_id = ? AND status != 'retired'"
                    " ORDER BY code LIMIT 1",
                    "live thermal storage unit",
                    "plant_storage_live",
                ),
                (
                    "SELECT code FROM csp_fluid_stocks WHERE plant_id = ?"
                    " AND status != 'retired' ORDER BY code LIMIT 1",
                    "live fluid stock",
                    "plant_fluid_live",
                ),
                (
                    "SELECT code FROM thermal_dispatches WHERE plant_id = ?"
                    " AND status IN ('draft','approved')"
                    " ORDER BY code LIMIT 1",
                    "open thermal dispatch",
                    "plant_dispatch_open",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"csp plant {code} still has {label} {found['code']}",
                        code=error,
                    )

    return guard


set_plant_status = entity.status_setter(
    PLANT_STATUSES,
    table="csp_plants",
    label="csp plant",
    lookup=plant_row,
    transitions=PLANT_TRANSITIONS,
    audit_action="cspplant.status",
    entity="csp_plant",
    get_one=get_plant,
    guard_factory=_set_plant_status_guard,
)
