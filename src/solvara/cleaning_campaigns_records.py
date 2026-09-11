"""Cleaning campaigns and their exact settlement economics.

Split from ``cleaning_campaigns`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``cleaning_campaigns``, which
import surface.
"""

from __future__ import annotations

from solvara import cleaning, entity, errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import (
    energy_value_cents,
    format_cents,
    half_up_div,
    ratio_bp,
)

CAMPAIGN_METHODS = ("robot_dry", "robot_wet", "manual_wet", "manual_dry", "tractor")
CAMPAIGN_STATUSES = (
    "draft",
    "approved",
    "in_progress",
    "completed",
    "settled",
    "cancelled",
)
OPEN_CAMPAIGN_STATUSES = ("draft", "approved", "in_progress")
DRY_METHODS = ("robot_dry", "manual_dry")
WET_METHODS = ("robot_wet", "manual_wet")
# Which robot kinds may execute each robot method; manual methods
# take no robot, and a tractor campaign needs the tractor unit.
METHOD_ROBOT_KINDS: dict[str, tuple[str, ...]] = {
    "robot_dry": ("dry_brush", "hybrid"),
    "robot_wet": ("wet_wash", "hybrid"),
    "tractor": ("tractor_mounted",),
}
CAMPAIGN_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("approved", "cancelled"),
    "approved": ("in_progress", "cancelled"),
    "in_progress": ("completed", "cancelled"),
    "completed": ("settled",),
    "settled": (),
    "cancelled": (),
}


_CAMPAIGN_SELECT = (
    "SELECT cleaning_campaigns.*, sites.code AS site_code,"
    " cleaning_robots.code AS robot_code, assets.code AS asset_code,"
    " soiling_stations.code AS station_code FROM cleaning_campaigns"
    " JOIN sites ON sites.id = cleaning_campaigns.site_id"
    " LEFT JOIN cleaning_robots"
    " ON cleaning_robots.id = cleaning_campaigns.robot_id"
    " LEFT JOIN assets ON assets.id = cleaning_campaigns.asset_id"
    " LEFT JOIN soiling_stations"
    " ON soiling_stations.id = cleaning_campaigns.station_id"
)
_CAMPAIGN_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("robot", "robot_code"),
    ("asset", "asset_code"),
    ("station", "station_code"),
    "method",
    "planned_area_milli_ha",
    entity.milli_field("planned_area_ha", "planned_area_milli_ha"),
    "starts_on",
    "ends_on",
    "energy_price_micro_cents_per_kwh",
    entity.price_field("energy_price_usd_per_kwh", "energy_price_micro_cents_per_kwh"),
    "status",
    "created_by",
    "approved_by",
    "approved_on",
    "completed_by",
    "completed_on",
    "cleaned_area_milli_ha",
    entity.milli_field("cleaned_area_ha", "cleaned_area_milli_ha", optional=True),
    "water_used_milli_l",
    entity.milli_field("water_used_l", "water_used_milli_l", optional=True),
    "cost_cents",
    entity.cents_field("cost_usd", "cost_cents", optional=True),
    "recovered_energy_wh",
    entity.kwh_field("recovered_energy_kwh", "recovered_energy_wh", optional=True),
    "settled_by",
    "settled_on",
    *entity.SPEC_TAIL,
)
campaign_row = entity.row_lookup(_CAMPAIGN_SELECT, "cleaning_campaigns", "cleaning campaign")


def recovered_value_cents(recovered_wh: int, price_micro_cents_per_kwh: int) -> int:
    """Value of recovered energy at the snapshotted price, half-up."""
    return energy_value_cents(recovered_wh, price_micro_cents_per_kwh)


def campaign_economics(row: Row) -> dict[str, object]:
    """Derived economics for a completed campaign; empty before that."""
    if row["cleaned_area_milli_ha"] is None:
        return {
            "recovered_value_cents": None,
            "net_benefit_cents": None,
            "cost_per_ha_cents": None,
            "water_per_ha_milli_l": None,
            "payback_bp": None,
            "worthwhile": None,
        }
    cleaned = int(row["cleaned_area_milli_ha"])
    cost = int(row["cost_cents"])
    value = recovered_value_cents(
        int(row["recovered_energy_wh"]), int(row["energy_price_micro_cents_per_kwh"])
    )
    return {
        "recovered_value_cents": value,
        "recovered_value_usd": format_cents(value),
        "net_benefit_cents": value - cost,
        "net_benefit_usd": format_cents(value - cost),
        "cost_per_ha_cents": half_up_div(cost * 1000, cleaned),
        "water_per_ha_milli_l": half_up_div(int(row["water_used_milli_l"]) * 1000, cleaned),
        "payback_bp": ratio_bp(value, cost),
        "worthwhile": value > cost,
    }


def present_campaign(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _CAMPAIGN_SPEC)
    presented["planned_days"] = (
        parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))
    ).days
    presented.update(campaign_economics(row))
    return presented


get_campaign = entity.derived_presenter(campaign_row, present_campaign)

list_campaigns = entity.presenting_lister(
    "list_campaigns",
    _CAMPAIGN_SELECT,
    _CAMPAIGN_SPEC,
    "cleaning_campaigns.starts_on, cleaning_campaigns.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("robot_code", "cleaning_robots.code", validate.optional_code),
        ("station_code", "soiling_stations.code", validate.optional_code),
        (
            "status",
            "cleaning_campaigns.status",
            validate.choice_filter(CAMPAIGN_STATUSES, "status"),
        ),
        ("method", "cleaning_campaigns.method", validate.choice_filter(CAMPAIGN_METHODS, "method")),
    ),
    get_campaign,
)


def _resolve_robot(store: Store, site: Row, method: str, robot_code: str | None) -> int | None:
    kinds = METHOD_ROBOT_KINDS.get(method)
    if kinds is None:
        if robot_code is not None:
            raise errors.ValidationError(
                f"a {method} campaign takes no robot", code="robot_not_allowed"
            )
        return None
    if robot_code is None:
        raise errors.ValidationError(f"a {method} campaign needs a robot", code="robot_required")
    robot = cleaning.robot_row(store, robot_code)
    if int(robot["site_id"]) != int(site["id"]):
        raise errors.ConflictError(
            f"cleaning robot {robot_code} is at {robot['site_code']}," f" not {site['code']}",
            code="robot_site_mismatch",
        )
    if robot["kind"] not in kinds:
        raise errors.ConflictError(
            f"cleaning robot {robot_code} is a {robot['kind']};"
            f" {method} needs {' or '.join(kinds)}",
            code="robot_kind_mismatch",
        )
    if robot["status"] == "retired":
        raise errors.ConflictError(f"cleaning robot {robot_code} is retired", code="robot_retired")
    return int(robot["id"])
