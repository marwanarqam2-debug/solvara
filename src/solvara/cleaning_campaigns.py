"""Cleaning campaigns and their exact settlement economics.

Split from ``cleaning`` (robots) at the campaign seam: a campaign
cleans a stated area by a stated method over a stated window,
optionally triggered by a soiling station whose loss crossed its
threshold. The energy price is snapshotted at drafting so
settlement economics never move with later tariffs. Approval is a
second-person decision; completion records the actuals — cleaned
area (never beyond the plan), water used (zero for dry methods,
positive for wet), cost and recovered energy, all exact integers.
Settlement is a further second-person confirmation: neither the
creator nor the person who completed the work may settle, so the
money judgement always passes a fresh pair of eyes. Recovered
value, net benefit, cost and water per hectare and payback are
derived from the stored actuals, never stored themselves.
"""

from __future__ import annotations

from solvara import cleaning, entity, errors, sites, soiling, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import (
    energy_value_cents,
    format_cents,
    format_milliunits,
    half_up_div,
    ratio_bp,
    require_non_negative,
    require_positive,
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


def _resolve_station(store: Store, site: Row, station_code: str | None) -> int | None:
    if station_code is None:
        return None
    station = soiling.require_live_station(store, station_code)
    if int(station["site_id"]) != int(site["id"]):
        raise errors.ConflictError(
            f"soiling station {station_code} is at {station['site_code']}," f" not {site['code']}",
            code="station_site_mismatch",
        )
    return int(station["id"])


def add_campaign(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    method: str,
    planned_area_milli_ha: int,
    starts_on: str,
    ends_on: str,
    energy_price_micro_cents_per_kwh: int,
    robot_code: str | None = None,
    asset_code: str | None = None,
    station_code: str | None = None,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    method = validate.require_choice(method, CAMPAIGN_METHODS, "method")
    require_positive(planned_area_milli_ha, "planned_area_ha")
    starts = parse_day(starts_on, "starts_on")
    ends = parse_day(ends_on, "ends_on")
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must be after starts_on {starts}", code="bad_period"
        )
    require_non_negative(energy_price_micro_cents_per_kwh, "energy_price")
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        robot_id = _resolve_robot(store, site, method, robot_code)
        asset_id = soiling.resolve_array_asset(store, site, asset_code)
        station_id = _resolve_station(store, site, station_code)
        return entity.create_row(
            store,
            actor,
            table="cleaning_campaigns",
            label="cleaning campaign",
            values={
                "code": code,
                "site_id": site["id"],
                "robot_id": robot_id,
                "asset_id": asset_id,
                "station_id": station_id,
                "method": method,
                "planned_area_milli_ha": planned_area_milli_ha,
                "starts_on": starts.isoformat(),
                "ends_on": ends.isoformat(),
                "energy_price_micro_cents_per_kwh": energy_price_micro_cents_per_kwh,
                "status": "draft",
                "created_by": actor,
                "note": note,
            },
            audit_action="cleancampaign.add",
            entity="cleaning_campaign",
            detail=(
                f"{method} {format_milliunits(planned_area_milli_ha)} ha"
                f" at {site_code} {starts}..{ends}"
            ),
            present_row=lambda s, c: get_campaign(s, c),
        )


def _require_robot_free(store: Store, row: Row) -> None:
    """No overlapping approved/in-progress campaign for the same robot."""
    if row["robot_id"] is None:
        return
    clash = store.fetch_one(
        "SELECT code FROM cleaning_campaigns WHERE robot_id = ? AND id != ?"
        " AND status IN ('approved','in_progress')"
        " AND starts_on < ? AND ? < ends_on ORDER BY code LIMIT 1",
        (row["robot_id"], row["id"], row["ends_on"], row["starts_on"]),
    )
    if clash is not None:
        raise errors.ConflictError(
            f"robot {row['robot_code']} already has campaign {clash['code']}"
            " overlapping this window",
            code="robot_double_booked",
        )


def set_campaign_status(
    store: Store,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    cleaned_area_milli_ha: int | None = None,
    water_used_milli_l: int | None = None,
    cost_cents: int | None = None,
    recovered_energy_wh: int | None = None,
) -> Payload:
    """draft -> approved (2nd person) -> in_progress -> completed
    (actuals recorded) -> settled (2nd-person confirmation)."""
    target = validate.require_choice(status, CAMPAIGN_STATUSES, "status")
    day = parse_day(on, "on").isoformat() if on else None
    with store.transaction():
        row = campaign_row(store, code)
        entity.check_transition(
            "cleaning campaign", code, str(row["status"]), target, CAMPAIGN_TRANSITIONS
        )
        extra: dict[str, object] = {}
        if target == "approved":
            entity.require_second_person(
                row["created_by"],
                actor,
                f"cleaning campaign {code} was drafted by {actor};"
                " a second person must approve it",
            )
            if row["robot_id"] is not None:
                robot = cleaning.robot_row(store, str(row["robot_code"]))
                if robot["status"] != "active":
                    raise errors.ConflictError(
                        f"cleaning robot {row['robot_code']} is {robot['status']};"
                        " campaigns need an active robot",
                        code="robot_not_active",
                    )
            _require_robot_free(store, row)
            extra = {"approved_by": actor, "approved_on": day or str(row["starts_on"])}
        if target == "in_progress":
            _require_robot_free(store, row)
        if target == "completed":
            extra = _completion_extra(
                row,
                actor,
                day,
                cleaned_area_milli_ha,
                water_used_milli_l,
                cost_cents,
                recovered_energy_wh,
            )
        if target == "settled":
            extra = _settlement_extra(row, actor, day, code)
        entity.apply_status_change(
            store,
            actor,
            table="cleaning_campaigns",
            label="cleaning campaign",
            row=row,
            target=target,
            transitions=CAMPAIGN_TRANSITIONS,
            audit_action="cleancampaign.status",
            entity="cleaning_campaign",
            extra=extra,
        )
        return get_campaign(store, code)


def _completion_extra(
    row: Row,
    actor: str,
    day: str | None,
    cleaned_area_milli_ha: int | None,
    water_used_milli_l: int | None,
    cost_cents: int | None,
    recovered_energy_wh: int | None,
) -> dict[str, object]:
    actuals = {
        "cleaned_area_ha": cleaned_area_milli_ha,
        "water_used_l": water_used_milli_l,
        "cost": cost_cents,
        "recovered_energy_kwh": recovered_energy_wh,
    }
    missing = [name for name, value in actuals.items() if value is None]
    if missing:
        raise errors.ValidationError(
            f"completing a campaign records its actuals; missing {', '.join(missing)}",
            code="actuals_required",
        )
    assert cleaned_area_milli_ha is not None  # noqa: S101 - checked above
    assert water_used_milli_l is not None  # noqa: S101
    assert cost_cents is not None  # noqa: S101
    assert recovered_energy_wh is not None  # noqa: S101
    require_positive(cleaned_area_milli_ha, "cleaned_area_ha")
    require_non_negative(water_used_milli_l, "water_used_l")
    require_non_negative(cost_cents, "cost")
    require_non_negative(recovered_energy_wh, "recovered_energy")
    if cleaned_area_milli_ha > int(row["planned_area_milli_ha"]):
        raise errors.ValidationError(
            f"cleaned area {format_milliunits(cleaned_area_milli_ha)} ha exceeds"
            f" planned {format_milliunits(int(row['planned_area_milli_ha']))} ha",
            code="cleaned_above_planned",
        )
    if row["method"] in DRY_METHODS and water_used_milli_l != 0:
        raise errors.ValidationError(
            f"a {row['method']} campaign uses no water; water_used must be 0",
            code="dry_campaign_water",
        )
    if row["method"] in WET_METHODS and water_used_milli_l == 0:
        raise errors.ValidationError(
            f"a {row['method']} campaign records its water; water_used must be positive",
            code="wet_campaign_no_water",
        )
    completed_on = day or str(row["ends_on"])
    if completed_on < str(row["starts_on"]):
        raise errors.ValidationError(
            f"completed_on {completed_on} precedes starts_on {row['starts_on']}",
            code="completed_before_start",
        )
    return {
        "completed_by": actor,
        "completed_on": completed_on,
        "cleaned_area_milli_ha": cleaned_area_milli_ha,
        "water_used_milli_l": water_used_milli_l,
        "cost_cents": cost_cents,
        "recovered_energy_wh": recovered_energy_wh,
    }


def _settlement_extra(row: Row, actor: str, day: str | None, code: str) -> dict[str, object]:
    """Second-person settlement confirmation, third hand overall."""
    entity.require_second_person(
        row["created_by"],
        actor,
        f"cleaning campaign {code} was drafted by {actor};"
        " a second person must confirm its settlement",
    )
    entity.require_second_person(
        row["completed_by"],
        actor,
        f"cleaning campaign {code} was completed by {actor};"
        " settlement needs a second person to confirm the actuals",
    )
    settled_on = day or str(row["completed_on"])
    if settled_on < str(row["completed_on"]):
        raise errors.ValidationError(
            f"settled_on {settled_on} precedes completed_on {row['completed_on']}",
            code="settled_before_completed",
        )
    return {"settled_by": actor, "settled_on": settled_on}
