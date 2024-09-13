"""Enrolled assets: contracted flexibility inside a VPP portfolio.

An enrollment contracts part of one existing asset's rated power
(and, for batteries, part of its stored energy) to one portfolio
over an exact date window. The contracted power may never exceed
the asset rating, the contracted energy may never exceed battery
capacity (and is refused for non-batteries, which store nothing),
and the active contracted total for one asset across every
portfolio may never exceed its rating either, so the same watt
cannot be sold twice. Activation needs an active portfolio, an
operating asset and room under the portfolio maximum; every bound
is refused whole, never clamped.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, validate
from solvara.assets import get_asset_row
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp, require_non_negative, require_positive
from solvara.vpp_portfolios import require_active_portfolio, require_live_portfolio

ENROLLMENT_STATUSES = ("pending", "active", "suspended", "withdrawn", "expired")
ENROLLMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pending": ("active", "withdrawn"),
    "active": ("suspended", "withdrawn", "expired"),
    "suspended": ("active", "withdrawn", "expired"),
    "withdrawn": (),
    "expired": (),
}
_LIVE = ("pending", "active", "suspended")

_SELECT = (
    "SELECT vpp_enrollments.*, vpp_portfolios.code AS portfolio_code,"
    " vpp_portfolios.status AS portfolio_status,"
    " vpp_portfolios.max_capacity_w AS portfolio_max_w,"
    " assets.code AS asset_code, assets.kind AS asset_kind,"
    " assets.status AS asset_status,"
    " assets.rated_power_w AS asset_rated_w,"
    " assets.capacity_wh AS asset_capacity_wh,"
    " sites.code AS site_code FROM vpp_enrollments"
    " JOIN vpp_portfolios"
    " ON vpp_portfolios.id = vpp_enrollments.portfolio_id"
    " JOIN assets ON assets.id = vpp_enrollments.asset_id"
    " JOIN sites ON sites.id = assets.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("portfolio", "portfolio_code"),
    ("asset", "asset_code"),
    ("site", "site_code"),
    "asset_kind",
    "contracted_power_w",
    entity.kw_field("contracted_power_kw", "contracted_power_w"),
    "contracted_energy_wh",
    entity.kwh_field("contracted_energy_kwh", "contracted_energy_wh"),
    "starts_on",
    "ends_on",
    "status",
    "created_by",
    *entity.SPEC_TAIL,
)
enrollment_row = entity.row_lookup(
    _SELECT, "vpp_enrollments", "VPP enrollment", "vpp_enrollment_not_found"
)


def active_capacity_w(store: Store, portfolio_id: object, on: str | None = None) -> int:
    """Active contracted watts in a portfolio, optionally on one day.

    The one capacity figure dispatch signals and market bids are
    bounded by: active enrollments whose window covers ``on`` when
    a day is named, every active enrollment otherwise.
    """
    row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(contracted_power_w), 0) AS total"
            " FROM vpp_enrollments WHERE portfolio_id = ?"
            " AND status = 'active'"
            " AND (? IS NULL OR (starts_on <= ? AND ? < ends_on))",
            (portfolio_id, on, on, on),
        )
    )
    return int(row["total"])


def present_enrollment(_store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    days = (parse_day(str(row["ends_on"])) - parse_day(str(row["starts_on"]))).days
    presented["days"] = days
    presented["asset_share_bp"] = ratio_bp(
        int(row["contracted_power_w"]), int(row["asset_rated_w"])
    )
    presented["portfolio_share_bp"] = ratio_bp(
        int(row["contracted_power_w"]), int(row["portfolio_max_w"])
    )
    presented["duration_minutes"] = (
        int(row["contracted_energy_wh"]) * 60 // int(row["contracted_power_w"])
        if int(row["contracted_energy_wh"])
        else None
    )
    presented["live"] = row["status"] in _LIVE
    return presented


get_enrollment = entity.derived_presenter(enrollment_row, present_enrollment)
list_enrollments = entity.presenting_lister(
    "list_enrollments",
    _SELECT,
    _SPEC,
    "vpp_enrollments.starts_on, vpp_enrollments.code",
    (
        ("portfolio_code", "vpp_portfolios.code", validate.optional_code),
        ("asset_code", "assets.code", validate.optional_code),
        (
            "status",
            "vpp_enrollments.status",
            validate.choice_filter(ENROLLMENT_STATUSES, "status"),
        ),
    ),
    get_enrollment,
)


def _check_asset_bounds(asset: Row, asset_code: str, power_w: int, energy_wh: int) -> None:
    if power_w > int(asset["rated_power_w"]):
        raise errors.ValidationError(
            f"contracted_power {power_w} W exceeds asset {asset_code}"
            f" rating {asset['rated_power_w']} W",
            code="enrollment_exceeds_asset_rating",
        )
    if asset["kind"] != "battery" and energy_wh:
        raise errors.ValidationError(
            f"contracted_energy applies to batteries only, not {asset['kind']}",
            code="enrollment_energy_not_applicable",
        )
    if energy_wh > int(asset["capacity_wh"]):
        raise errors.ValidationError(
            f"contracted_energy {energy_wh} Wh exceeds asset {asset_code}"
            f" capacity {asset['capacity_wh']} Wh",
            code="enrollment_exceeds_asset_capacity",
        )


def _check_asset_total(
    store: Store, row_id: object, asset: Row, asset_code: str, power_w: int
) -> None:
    """Active contracted watts for one asset stay inside its rating."""
    total_row = entity.require_written(
        store.fetch_one(
            "SELECT COALESCE(SUM(contracted_power_w), 0) AS total"
            " FROM vpp_enrollments WHERE asset_id = ?"
            " AND status = 'active' AND id != ?",
            (asset["id"], row_id),
        )
    )
    total = int(total_row["total"]) + power_w
    if total > int(asset["rated_power_w"]):
        raise errors.ConflictError(
            f"active enrollments for asset {asset_code} would total"
            f" {total} W, above its {asset['rated_power_w']} W rating",
            code="asset_capacity_oversold",
        )


def add_enrollment(
    store: Store,
    actor: str,
    *,
    code: str,
    portfolio_code: str,
    asset_code: str,
    contracted_power_w: int,
    contracted_energy_wh: int = 0,
    starts_on: str,
    ends_on: str,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    require_positive(contracted_power_w, "contracted_power")
    require_non_negative(contracted_energy_wh, "contracted_energy")
    starts = parse_day(starts_on, "starts_on").isoformat()
    ends = parse_day(ends_on, "ends_on").isoformat()
    if ends <= starts:
        raise errors.ValidationError(
            f"ends_on {ends} must be after starts_on {starts}",
            code="enrollment_period_inverted",
        )
    note = validate.optional_text(note, "note")
    with store.transaction():
        portfolio = require_live_portfolio(store, portfolio_code)
        asset = get_asset_row(store, asset_code)
        if asset["status"] == "decommissioned":
            raise errors.ConflictError(
                f"asset {asset_code} is decommissioned", code="asset_decommissioned"
            )
        _check_asset_bounds(asset, asset_code, contracted_power_w, contracted_energy_wh)
        if contracted_power_w > int(portfolio["max_capacity_w"]):
            raise errors.ValidationError(
                f"contracted_power {contracted_power_w} W exceeds portfolio"
                f" {portfolio_code} maximum {portfolio['max_capacity_w']} W",
                code="enrollment_exceeds_portfolio_max",
            )
        duplicate = store.fetch_one(
            "SELECT code FROM vpp_enrollments WHERE portfolio_id = ?"
            " AND asset_id = ? AND status IN ('pending','active','suspended')"
            " AND starts_on < ? AND ? < ends_on ORDER BY code LIMIT 1",
            (portfolio["id"], asset["id"], ends, starts),
        )
        if duplicate is not None:
            raise errors.ConflictError(
                f"asset {asset_code} already has live enrollment"
                f" {duplicate['code']} in portfolio {portfolio_code}"
                " over that window",
                code="enrollment_overlap",
            )
        return entity.create_row(
            store,
            actor,
            table="vpp_enrollments",
            label="VPP enrollment",
            values={
                "code": code,
                "portfolio_id": portfolio["id"],
                "asset_id": asset["id"],
                "contracted_power_w": contracted_power_w,
                "contracted_energy_wh": contracted_energy_wh,
                "starts_on": starts,
                "ends_on": ends,
                "status": "pending",
                "created_by": actor,
                "note": note,
            },
            audit_action="vppenrollment.add",
            entity="vpp_enrollment",
            detail=f"{asset_code} contracted to {portfolio_code}",
            present_row=lambda s, c: get_enrollment(s, c),
        )


def _enrollment_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active":
            portfolio = require_active_portfolio(store, str(row["portfolio_code"]))
            asset = get_asset_row(store, str(row["asset_code"]))
            if asset["status"] != "operating":
                raise errors.ConflictError(
                    f"asset {row['asset_code']} is {asset['status']};"
                    " enrollments activate only on an operating asset",
                    code="asset_not_operating",
                )
            _check_asset_bounds(
                asset,
                str(row["asset_code"]),
                int(row["contracted_power_w"]),
                int(row["contracted_energy_wh"]),
            )
            _check_asset_total(
                store,
                row["id"],
                asset,
                str(row["asset_code"]),
                int(row["contracted_power_w"]),
            )
            others = entity.require_written(
                store.fetch_one(
                    "SELECT COALESCE(SUM(contracted_power_w), 0) AS total"
                    " FROM vpp_enrollments WHERE portfolio_id = ?"
                    " AND status = 'active' AND id != ?",
                    (row["portfolio_id"], row["id"]),
                )
            )
            total = int(others["total"]) + int(row["contracted_power_w"])
            if total > int(portfolio["max_capacity_w"]):
                raise errors.ConflictError(
                    f"active enrollments in portfolio {row['portfolio_code']}"
                    f" would total {total} W, above its"
                    f" {portfolio['max_capacity_w']} W maximum",
                    code="portfolio_capacity_oversold",
                )

    return guard


set_enrollment_status = entity.status_setter(
    ENROLLMENT_STATUSES,
    table="vpp_enrollments",
    label="VPP enrollment",
    lookup=enrollment_row,
    transitions=ENROLLMENT_TRANSITIONS,
    audit_action="vppenrollment.status",
    entity="vpp_enrollment",
    get_one=get_enrollment,
    guard_factory=_enrollment_guard,
    expires_on="ends_on",
)
