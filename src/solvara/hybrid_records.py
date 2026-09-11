"""Solar/wind co-located hybrid plants: shared interconnection.

Split from ``hybrid`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``hybrid``, which
import surface.
"""

from __future__ import annotations

from solvara import errors, validate
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, require_written, row_lookup
from solvara.entity_decisions import status_guard
from solvara.entity_lifecycle import DRAFT_ACTIVE_LIFECYCLE, DRAFT_ACTIVE_STATUSES
from solvara.entity_present import Spec, int_totals, kw_field, present
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.units import ratio_bp, require_positive

ALLOCATION_METHODS = ("pro_rata", "priority_solar", "priority_wind", "equal")
TECHNOLOGIES = ("solar", "wind")
PLANT_STATUSES = DRAFT_ACTIVE_STATUSES
PLANT_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
COMPONENT_STATUSES = DRAFT_ACTIVE_STATUSES
COMPONENT_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE
_ASSET_TECHNOLOGY = {"solar_array": "solar", "wind_turbine": "wind"}

_PLANT_SELECT = (
    "SELECT hyb_plants.*, sites.code AS site_code, sites.kind AS site_kind,"
    " sites.status AS site_status, sites.grid_limit_w AS site_grid_limit_w"
    " FROM hyb_plants JOIN sites ON sites.id = hyb_plants.site_id"
)
_PLANT_SPEC: Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "poi_name",
    "interconnection_limit_w",
    kw_field("interconnection_limit_kw", "interconnection_limit_w"),
    "allocation_method",
    "status",
    "created_by",
    *SPEC_TAIL,
)
plant_row = row_lookup(_PLANT_SELECT, "hyb_plants", "hybrid plant")
require_live_plant = status_guard(
    plant_row, "hybrid plant", forbidden={"retired": ("plant_retired", "is retired")}
)
require_active_plant = status_guard(
    plant_row,
    "hybrid plant",
    forbidden={"retired": ("plant_retired", "is retired")},
    required=("active", "plant_not_active", "; this needs an active plant"),
)


def active_capacity(store: Store, plant_id: object) -> Row:
    """Active component nameplate split by technology for one plant."""
    return require_written(
        store.fetch_one(
            "SELECT"
            " COALESCE(SUM(CASE WHEN technology = 'solar' THEN nameplate_w END), 0)"
            "   AS solar_w,"
            " COALESCE(SUM(CASE WHEN technology = 'wind' THEN nameplate_w END), 0)"
            "   AS wind_w,"
            " COUNT(*) AS components"
            " FROM hyb_components WHERE plant_id = ? AND status = 'active'",
            (plant_id,),
        )
    )


def present_plant(store: Store, row: Row) -> Payload:
    presented = present(row, _PLANT_SPEC)
    capacity = active_capacity(store, row["id"])
    solar_w, wind_w = int(capacity["solar_w"]), int(capacity["wind_w"])
    totals = require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM hyb_components WHERE plant_id = ?"
            "   AND status IN ('draft','active','suspended')) AS live_components,"
            " (SELECT COUNT(*) FROM hyb_forecasts WHERE plant_id = ?"
            "   AND status = 'verified') AS verified_forecasts,"
            " (SELECT COUNT(*) FROM hyb_curtailments WHERE plant_id = ?"
            "   AND status = 'recorded') AS open_curtailments,"
            " (SELECT COALESCE(SUM(solar_output_wh + wind_output_wh - exported_wh), 0)"
            "   FROM hyb_intervals WHERE plant_id = ? AND status = 'verified')"
            "   AS clipped_wh,"
            " (SELECT COALESCE(SUM(exported_wh), 0) FROM hyb_intervals"
            "   WHERE plant_id = ? AND status = 'verified') AS exported_wh,"
            " (SELECT COALESCE(SUM(solar_output_wh + wind_output_wh), 0)"
            "   FROM hyb_intervals WHERE plant_id = ? AND status = 'verified')"
            "   AS generated_wh",
            (row["id"],) * 6,
        )
    )
    limit_w = int(row["interconnection_limit_w"])
    presented.update(int_totals(totals, "live_components", "verified_forecasts"))
    presented.update(int_totals(totals, "open_curtailments"))
    presented["active_components"] = int(capacity["components"])
    presented["solar_capacity_w"] = solar_w
    presented["wind_capacity_w"] = wind_w
    presented["nameplate_w"] = solar_w + wind_w
    presented["solar_share_bp"] = ratio_bp(solar_w, solar_w + wind_w)
    # Oversizing above 10000 bp is the point of co-location: more
    # nameplate than the shared connection can export at once.
    presented["oversize_bp"] = ratio_bp(solar_w + wind_w, limit_w)
    presented["headroom_w"] = limit_w - (solar_w + wind_w)
    presented["verified_exported_wh"] = int(totals["exported_wh"])
    presented["verified_generated_wh"] = int(totals["generated_wh"])
    presented["verified_clipped_wh"] = int(totals["clipped_wh"])
    presented["clipping_bp"] = ratio_bp(int(totals["clipped_wh"]), int(totals["generated_wh"]))
    return presented


def get_plant(store: Store, code: str) -> Payload:
    return present_plant(store, plant_row(store, code))


list_plants = presenting_lister(
    "list_plants",
    _PLANT_SELECT,
    _PLANT_SPEC,
    "hyb_plants.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "hyb_plants.status", validate.choice_filter(PLANT_STATUSES, "status")),
        (
            "allocation_method",
            "hyb_plants.allocation_method",
            validate.choice_filter(ALLOCATION_METHODS, "allocation_method"),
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
    poi_name: str,
    interconnection_limit_w: int,
    allocation_method: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    poi_name = validate.require_name(poi_name, "poi_name")
    allocation_method = validate.require_choice(
        allocation_method, ALLOCATION_METHODS, "allocation_method"
    )
    require_positive(interconnection_limit_w, "interconnection_limit")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = get_site_row(store, site_code)
        if site["kind"] != "hybrid":
            raise errors.ConflictError(
                f"site {site_code} is {site['kind']}; a co-located plant" " needs a hybrid site",
                code="site_not_hybrid",
            )
        if site["status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {site_code} is decommissioned", code="site_decommissioned"
            )
        if interconnection_limit_w > int(site["grid_limit_w"]):
            raise errors.ValidationError(
                f"interconnection limit {interconnection_limit_w} W exceeds"
                f" site {site_code} grid limit {site['grid_limit_w']} W",
                code="limit_exceeds_grid_limit",
            )
        live = store.fetch_one(
            "SELECT code FROM hyb_plants WHERE site_id = ? AND status != 'retired'"
            " ORDER BY code LIMIT 1",
            (site["id"],),
        )
        if live is not None:
            raise errors.ConflictError(
                f"site {site_code} already has live hybrid plant {live['code']}",
                code="plant_exists_for_site",
            )
        return create_row(
            store,
            actor,
            table="hyb_plants",
            label="hybrid plant",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "poi_name": poi_name,
                "interconnection_limit_w": interconnection_limit_w,
                "allocation_method": allocation_method,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="hybplant.add",
            entity="hyb_plant",
            detail=f"{allocation_method} at {poi_name} on {site_code}",
            present_row=lambda s, c: get_plant(s, c),
        )
