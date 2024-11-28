"""Solar/wind co-located hybrid plants: shared interconnection.

A hybrid plant pairs solar arrays and wind turbines behind one
point of interconnection (POI) whose export limit is deliberately
smaller than the combined nameplate: solar peaks at midday, wind
often at night, so the shared connection is used more hours than
either technology alone would use it. The plant record owns that
limit and the rule for splitting a curtailed allowance between the
technologies; components enrol existing site assets, snapshotting
nameplate at enrolment so later asset edits cannot rewrite the
plant's history. Combined forecasting, curtailment allocation and
metered output intervals live in ``hybrid_forecast`` and
``hybrid_curtail``; every derived figure (oversizing, clipping,
allocation) is computed from stored inputs, never declared.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import errors, validate
from solvara.assets import get_asset_row
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, require_written, row_lookup
from solvara.entity_decisions import status_guard, status_setter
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


def _plant_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            if row["site_status"] != "operating":
                raise errors.ConflictError(
                    f"hybrid plant {code} site is {row['site_status']};"
                    " activation needs an operating site",
                    code="site_not_operating",
                )
            capacity = active_capacity(store, row["id"])
            for technology in TECHNOLOGIES:
                if int(capacity[f"{technology}_w"]) == 0:
                    raise errors.ConflictError(
                        f"hybrid plant {code} has no active {technology}"
                        " component; co-location needs both technologies",
                        code="plant_missing_technology",
                    )
            nameplate = int(capacity["solar_w"]) + int(capacity["wind_w"])
            if int(row["interconnection_limit_w"]) > nameplate:
                raise errors.ConflictError(
                    f"hybrid plant {code} limit {row['interconnection_limit_w']} W"
                    f" exceeds active nameplate {nameplate} W",
                    code="limit_exceeds_nameplate",
                )
        if target == "retired":
            live = store.fetch_one(
                "SELECT code FROM hyb_components WHERE plant_id = ?"
                " AND status IN ('draft','active','suspended') ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if live is not None:
                raise errors.ConflictError(
                    f"hybrid plant {code} still has live component {live['code']}",
                    code="plant_components_live",
                )

    return guard


set_plant_status = status_setter(
    PLANT_STATUSES,
    table="hyb_plants",
    label="hybrid plant",
    lookup=plant_row,
    transitions=PLANT_TRANSITIONS,
    audit_action="hybplant.status",
    entity="hyb_plant",
    get_one=get_plant,
    guard_factory=_plant_guard,
)

_COMPONENT_SELECT = (
    "SELECT hyb_components.*, hyb_plants.code AS plant_code,"
    " hyb_plants.status AS plant_status, assets.code AS asset_code,"
    " assets.kind AS asset_kind, assets.status AS asset_status"
    " FROM hyb_components JOIN hyb_plants ON hyb_plants.id = hyb_components.plant_id"
    " JOIN assets ON assets.id = hyb_components.asset_id"
)
_COMPONENT_SPEC: Spec = (
    "code",
    ("plant", "plant_code"),
    ("asset", "asset_code"),
    "technology",
    "nameplate_w",
    kw_field("nameplate_kw", "nameplate_w"),
    "status",
    "created_by",
    *SPEC_TAIL,
)
component_row = row_lookup(_COMPONENT_SELECT, "hyb_components", "hybrid component")


def present_component(store: Store, row: Row) -> Payload:
    presented = present(row, _COMPONENT_SPEC)
    capacity = active_capacity(store, row["plant_id"])
    presented["share_of_nameplate_bp"] = ratio_bp(
        int(row["nameplate_w"]), int(capacity["solar_w"]) + int(capacity["wind_w"])
    )
    return presented


def get_component(store: Store, code: str) -> Payload:
    return present_component(store, component_row(store, code))


list_components = presenting_lister(
    "list_components",
    _COMPONENT_SELECT,
    _COMPONENT_SPEC,
    "hyb_components.code",
    (
        ("plant_code", "hyb_plants.code", validate.optional_code),
        ("status", "hyb_components.status", validate.choice_filter(COMPONENT_STATUSES, "status")),
        (
            "technology",
            "hyb_components.technology",
            validate.choice_filter(TECHNOLOGIES, "technology"),
        ),
    ),
    get_component,
)


def add_component(
    store: Store,
    actor: str,
    *,
    code: str,
    plant_code: str,
    asset_code: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    note = validate.optional_text(note, "note")
    with store.transaction():
        plant = require_live_plant(store, plant_code)
        asset = get_asset_row(store, asset_code)
        technology = _ASSET_TECHNOLOGY.get(str(asset["kind"]))
        if technology is None:
            raise errors.ConflictError(
                f"asset {asset_code} is {asset['kind']}; only solar arrays"
                " and wind turbines co-locate",
                code="asset_not_generation",
            )
        if int(asset["site_id"]) != int(plant["site_id"]):
            raise errors.ConflictError(
                f"asset {asset_code} is not at plant {plant_code} site" f" {plant['site_code']}",
                code="asset_wrong_site",
            )
        if asset["status"] == "decommissioned":
            raise errors.ConflictError(
                f"asset {asset_code} is decommissioned", code="asset_decommissioned"
            )
        live = store.fetch_one(
            "SELECT code FROM hyb_components WHERE asset_id = ? AND status != 'retired'"
            " ORDER BY code LIMIT 1",
            (asset["id"],),
        )
        if live is not None:
            raise errors.ConflictError(
                f"asset {asset_code} already enrolled as component {live['code']}",
                code="asset_already_enrolled",
            )
        return create_row(
            store,
            actor,
            table="hyb_components",
            label="hybrid component",
            values={
                "code": code,
                "plant_id": plant["id"],
                "asset_id": asset["id"],
                "technology": technology,
                "nameplate_w": int(asset["rated_power_w"]),
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="hybcomponent.add",
            entity="hyb_component",
            detail=f"{technology} {asset_code} into {plant_code}",
            present_row=lambda s, c: get_component(s, c),
        )


def _component_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["plant_status"] == "retired":
            raise errors.ConflictError(
                f"hybrid component {code} plant is retired", code="plant_retired"
            )
        if target in ("suspended", "retired") and row["status"] == "active":
            if row["plant_status"] != "active":
                return
            peers = store.fetch_one(
                "SELECT COUNT(*) AS n FROM hyb_components WHERE plant_id = ?"
                " AND technology = ? AND status = 'active' AND id != ?",
                (row["plant_id"], row["technology"], row["id"]),
            )
            if peers is not None and int(peers["n"]) == 0:
                raise errors.ConflictError(
                    f"hybrid component {code} is the only active"
                    f" {row['technology']} component of an active plant",
                    code="component_last_of_technology",
                )

    return guard


set_component_status = status_setter(
    COMPONENT_STATUSES,
    table="hyb_components",
    label="hybrid component",
    lookup=component_row,
    transitions=COMPONENT_TRANSITIONS,
    audit_action="hybcomponent.status",
    entity="hyb_component",
    get_one=get_component,
    guard_factory=_component_guard,
)
