"""Cleaning robots and cleaning campaigns with exact economics.

A robot is a machine based at one site: dry-brush units carry no
water tank, wet and hybrid units must, and every robot states its
coverage rate and energy use per hectare so a campaign plan can be
judged against the machine that will execute it. Robots are
planned, activated, maintained and retired; retirement is refused
while campaigns against the robot are still open.

Campaigns and their settlement economics live in
``cleaning_campaigns`` and are re-exported here.
"""

from __future__ import annotations

from solvara import entity, errors, sites, validate
from solvara.cleaning_campaigns import CAMPAIGN_METHODS as CAMPAIGN_METHODS
from solvara.cleaning_campaigns import CAMPAIGN_STATUSES as CAMPAIGN_STATUSES
from solvara.cleaning_campaigns import CAMPAIGN_TRANSITIONS as CAMPAIGN_TRANSITIONS
from solvara.cleaning_campaigns import add_campaign as add_campaign
from solvara.cleaning_campaigns import campaign_economics as campaign_economics
from solvara.cleaning_campaigns import campaign_row as campaign_row
from solvara.cleaning_campaigns import get_campaign as get_campaign
from solvara.cleaning_campaigns import list_campaigns as list_campaigns
from solvara.cleaning_campaigns import present_campaign as present_campaign
from solvara.cleaning_campaigns import recovered_value_cents as recovered_value_cents
from solvara.cleaning_campaigns import set_campaign_status as set_campaign_status
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.units import (
    format_milliunits,
    require_non_negative,
    require_positive,
)

ROBOT_KINDS = ("dry_brush", "wet_wash", "hybrid", "tractor_mounted")
ROBOT_STATUSES = ("planned", "active", "maintenance", "retired")
ROBOT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "retired"),
    "active": ("maintenance", "retired"),
    "maintenance": ("active", "retired"),
    "retired": (),
}
_ROBOT_SELECT = (
    "SELECT cleaning_robots.*, sites.code AS site_code FROM cleaning_robots"
    " JOIN sites ON sites.id = cleaning_robots.site_id"
)
_ROBOT_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "kind",
    "coverage_milli_ha_day",
    entity.milli_field("coverage_ha_day", "coverage_milli_ha_day"),
    "water_tank_milli_l",
    entity.milli_field("water_tank_l", "water_tank_milli_l"),
    "energy_per_ha_wh",
    entity.kwh_field("energy_per_ha_kwh", "energy_per_ha_wh"),
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
robot_row = entity.row_lookup(_ROBOT_SELECT, "cleaning_robots", "cleaning robot")


def present_robot(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _ROBOT_SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM cleaning_campaigns WHERE robot_id = ?"
            "   AND status IN ('draft','approved','in_progress'))"
            "   AS open_campaigns,"
            " (SELECT COUNT(*) FROM cleaning_campaigns WHERE robot_id = ?"
            "   AND status IN ('completed','settled')) AS done_campaigns,"
            " (SELECT COALESCE(SUM(cleaned_area_milli_ha), 0)"
            "   FROM cleaning_campaigns WHERE robot_id = ?"
            "   AND status IN ('completed','settled')) AS cleaned_milli_ha,"
            " (SELECT COALESCE(SUM(water_used_milli_l), 0)"
            "   FROM cleaning_campaigns WHERE robot_id = ?"
            "   AND status IN ('completed','settled')) AS water_milli_l",
            (row["id"],) * 4,
        )
    )
    presented["open_campaigns"] = int(totals["open_campaigns"])
    presented["completed_campaigns"] = int(totals["done_campaigns"])
    presented["cleaned_area_milli_ha"] = int(totals["cleaned_milli_ha"])
    presented["cleaned_area_ha"] = format_milliunits(int(totals["cleaned_milli_ha"]))
    presented["water_used_milli_l"] = int(totals["water_milli_l"])
    presented["water_used_l"] = format_milliunits(int(totals["water_milli_l"]))
    return presented


get_robot = entity.derived_presenter(robot_row, present_robot)

list_robots = entity.presenting_lister(
    "list_robots",
    _ROBOT_SELECT,
    _ROBOT_SPEC,
    "cleaning_robots.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "cleaning_robots.status", validate.choice_filter(ROBOT_STATUSES, "status")),
        ("kind", "cleaning_robots.kind", validate.choice_filter(ROBOT_KINDS, "kind")),
    ),
    get_robot,
)


def add_robot(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    kind: str,
    coverage_milli_ha_day: int,
    water_tank_milli_l: int,
    energy_per_ha_wh: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    kind = validate.require_choice(kind, ROBOT_KINDS, "kind")
    require_positive(coverage_milli_ha_day, "coverage_ha_day")
    require_non_negative(water_tank_milli_l, "water_tank_l")
    require_non_negative(energy_per_ha_wh, "energy_per_ha")
    if kind == "dry_brush" and water_tank_milli_l != 0:
        raise errors.ValidationError(
            "a dry-brush robot carries no water; water_tank must be 0",
            code="dry_robot_tank",
        )
    if kind in ("wet_wash", "hybrid") and water_tank_milli_l == 0:
        raise errors.ValidationError(
            f"a {kind} robot needs a water tank; water_tank must be positive",
            code="wet_robot_tank",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="cleaning_robots",
            label="cleaning robot",
            values={
                "code": code,
                "site_id": site["id"],
                "kind": kind,
                "coverage_milli_ha_day": coverage_milli_ha_day,
                "water_tank_milli_l": water_tank_milli_l,
                "energy_per_ha_wh": energy_per_ha_wh,
                "status": "planned",
                "created_by": actor,
                "note": note,
            },
            audit_action="cleanrobot.add",
            entity="cleaning_robot",
            detail=f"{kind} robot at {site_code}",
            present_row=lambda s, c: get_robot(s, c),
        )


def set_robot_status(store: Store, actor: str, code: str, status: str) -> Payload:
    target = validate.require_choice(status, ROBOT_STATUSES, "status")

    def guard(row: Row) -> None:
        if target == "retired":
            found = store.fetch_one(
                "SELECT code FROM cleaning_campaigns WHERE robot_id = ?"
                " AND status IN ('draft','approved','in_progress')"
                " ORDER BY code LIMIT 1",
                (row["id"],),
            )
            if found is not None:
                raise errors.ConflictError(
                    f"cleaning robot {code} still has open campaign {found['code']}",
                    code="robot_campaigns_open",
                )

    return entity.lifecycle_status(
        store,
        actor,
        table="cleaning_robots",
        label="cleaning robot",
        lookup=robot_row,
        code=code,
        target=target,
        transitions=ROBOT_TRANSITIONS,
        audit_action="cleanrobot.status",
        entity="cleaning_robot",
        present_row=lambda s, c, _row: get_robot(s, c),
        guard=guard,
    )
