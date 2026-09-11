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

from __future__ import annotations  # noqa: I001

from collections.abc import Callable

from solvara import errors, validate
from solvara.assets import get_asset_row
from solvara.entity import SPEC_TAIL, create_row, presenting_lister, row_lookup
from solvara.entity_decisions import status_setter
from solvara.entity_present import Spec, kw_field, present
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import ratio_bp

from solvara.hybrid_records import (
    ALLOCATION_METHODS as ALLOCATION_METHODS,
    TECHNOLOGIES as TECHNOLOGIES,
    PLANT_STATUSES as PLANT_STATUSES,
    PLANT_TRANSITIONS as PLANT_TRANSITIONS,
    COMPONENT_STATUSES as COMPONENT_STATUSES,
    COMPONENT_TRANSITIONS as COMPONENT_TRANSITIONS,
    _ASSET_TECHNOLOGY as _ASSET_TECHNOLOGY,
    _PLANT_SELECT as _PLANT_SELECT,
    _PLANT_SPEC as _PLANT_SPEC,
    plant_row as plant_row,
    require_live_plant as require_live_plant,
    require_active_plant as require_active_plant,
    active_capacity as active_capacity,
    present_plant as present_plant,
    get_plant as get_plant,
    list_plants as list_plants,
    add_plant as add_plant,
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
