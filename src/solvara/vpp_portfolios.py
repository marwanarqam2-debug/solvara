"""Virtual power plant portfolios: the aggregation envelope.

A portfolio aggregates enrolled assets under one market zone with a
target and a hard maximum capacity, a response-time promise and an
availability target. Enrolled, dispatched, bid and settled totals
are derived from the child registers at presentation, never stored
as counters, so a shown portfolio cannot disagree with its
enrollments, signals, bids, baselines or settlements. Retirement
is refused while enrollments, signals, bids or settlements are
still open.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara import entity, errors, sites, validate
from solvara.entity_lifecycle import DRAFT_ACTIVE_LIFECYCLE
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import day_or_today
from solvara.units import format_kw, ratio_bp, require_bp, require_positive

PORTFOLIO_KINDS = ("residential", "commercial", "industrial", "mixed")
PORTFOLIO_STATUSES = entity.DRAFT_ACTIVE_STATUSES
PORTFOLIO_TRANSITIONS = DRAFT_ACTIVE_LIFECYCLE

_SELECT = (
    "SELECT vpp_portfolios.*, sites.code AS site_code,"
    " sites.status AS site_status FROM vpp_portfolios"
    " JOIN sites ON sites.id = vpp_portfolios.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    "name",
    "market_zone",
    "kind",
    "target_capacity_w",
    entity.kw_field("target_capacity_kw", "target_capacity_w"),
    "max_capacity_w",
    entity.kw_field("max_capacity_kw", "max_capacity_w"),
    "response_time_seconds",
    "availability_target_bp",
    entity.bp_field("availability_target_percent", "availability_target_bp"),
    "status",
    "commissioned_on",
    "created_by",
    *entity.SPEC_TAIL,
)
portfolio_row = entity.row_lookup(
    _SELECT, "vpp_portfolios", "VPP portfolio", "vpp_portfolio_not_found"
)
require_live_portfolio = entity.status_guard(
    portfolio_row,
    "VPP portfolio",
    forbidden={"retired": ("portfolio_retired", "is retired")},
)
require_active_portfolio = entity.status_guard(
    portfolio_row,
    "VPP portfolio",
    forbidden={"retired": ("portfolio_retired", "is retired")},
    required=("active", "portfolio_not_active", "; this needs an active portfolio"),
)


def present_portfolio(store: Store, row: Row) -> Payload:
    presented = entity.present(row, _SPEC)
    totals = entity.require_written(
        store.fetch_one(
            "SELECT"
            " (SELECT COUNT(*) FROM vpp_enrollments"
            "   WHERE portfolio_id = ?"
            "   AND status IN ('pending','active','suspended'))"
            "   AS enrollments,"
            " (SELECT COUNT(*) FROM vpp_enrollments"
            "   WHERE portfolio_id = ? AND status = 'active')"
            "   AS active_enrollments,"
            " (SELECT COALESCE(SUM(contracted_power_w), 0)"
            "   FROM vpp_enrollments WHERE portfolio_id = ?"
            "   AND status = 'active') AS active_power,"
            " (SELECT COALESCE(SUM(contracted_energy_wh), 0)"
            "   FROM vpp_enrollments WHERE portfolio_id = ?"
            "   AND status = 'active') AS active_energy,"
            " (SELECT COUNT(*) FROM vpp_dispatch_signals"
            "   WHERE portfolio_id = ?"
            "   AND status IN ('issued','acknowledged')) AS open_signals,"
            " (SELECT COUNT(*) FROM vpp_dispatch_signals"
            "   WHERE portfolio_id = ? AND status = 'completed')"
            "   AS completed_signals,"
            " (SELECT COUNT(*) FROM vpp_dispatch_signals"
            "   WHERE portfolio_id = ? AND status = 'failed')"
            "   AS failed_signals,"
            " (SELECT COALESCE(SUM(delivered_energy_wh), 0)"
            "   FROM vpp_dispatch_signals WHERE portfolio_id = ?"
            "   AND status = 'completed') AS delivered_energy,"
            " (SELECT COUNT(*) FROM vpp_market_bids"
            "   WHERE portfolio_id = ?"
            "   AND status IN ('draft','submitted')) AS open_bids,"
            " (SELECT COUNT(*) FROM vpp_market_bids"
            "   WHERE portfolio_id = ? AND status = 'accepted')"
            "   AS accepted_bids,"
            " (SELECT COUNT(*) FROM vpp_baselines"
            "   WHERE portfolio_id = ? AND status = 'verified')"
            "   AS verified_baselines,"
            " (SELECT COALESCE(SUM(capacity_payment_cents), 0)"
            "   FROM vpp_settlements WHERE portfolio_id = ?"
            "   AND status = 'settled') AS settled_capacity_cents",
            (row["id"],) * 12,
        )
    )
    presented.update(
        entity.int_totals(
            totals,
            "enrollments",
            "active_enrollments",
            "open_signals",
            "completed_signals",
            "failed_signals",
            "open_bids",
            "accepted_bids",
            "verified_baselines",
            "settled_capacity_cents",
        )
    )
    active_power = int(totals["active_power"])
    presented["active_capacity_w"] = active_power
    presented["active_capacity_kw"] = format_kw(active_power)
    presented["active_energy_wh"] = int(totals["active_energy"])
    presented["delivered_energy_wh"] = int(totals["delivered_energy"])
    presented["target_cover_bp"] = ratio_bp(active_power, int(row["target_capacity_w"]))
    presented["max_cover_bp"] = ratio_bp(active_power, int(row["max_capacity_w"]))
    presented["meets_target"] = active_power >= int(row["target_capacity_w"])
    decided = int(totals["completed_signals"]) + int(totals["failed_signals"])
    presented["dispatch_success_bp"] = ratio_bp(int(totals["completed_signals"]), decided)
    latest = store.fetch_one(
        "SELECT baseline_power_w, baseline_on, confidence_bp"
        " FROM vpp_baselines WHERE portfolio_id = ?"
        " AND status = 'verified'"
        " ORDER BY baseline_on DESC, code DESC LIMIT 1",
        (row["id"],),
    )
    if latest is None:
        presented["latest_baseline_power_w"] = None
        presented["latest_baseline_on"] = None
        presented["latest_baseline_confidence_bp"] = None
    else:
        presented["latest_baseline_power_w"] = int(latest["baseline_power_w"])
        presented["latest_baseline_on"] = latest["baseline_on"]
        presented["latest_baseline_confidence_bp"] = int(latest["confidence_bp"])
    return presented


get_portfolio = entity.derived_presenter(portfolio_row, present_portfolio)
list_portfolios = entity.presenting_lister(
    "list_portfolios",
    _SELECT,
    _SPEC,
    "vpp_portfolios.code",
    (
        ("site_code", "sites.code", validate.optional_code),
        ("status", "vpp_portfolios.status", validate.choice_filter(PORTFOLIO_STATUSES, "status")),
        ("kind", "vpp_portfolios.kind", validate.choice_filter(PORTFOLIO_KINDS, "kind")),
        ("market_zone", "vpp_portfolios.market_zone", validate.name_filter("market_zone")),
    ),
    get_portfolio,
)


def add_portfolio(
    store: Store,
    actor: str,
    *,
    code: str,
    site_code: str,
    name: str,
    market_zone: str,
    kind: str,
    target_capacity_w: int,
    max_capacity_w: int,
    response_time_seconds: int,
    availability_target_bp: int,
    note: str = "",
) -> Payload:
    code = validate.require_code(code)
    name = validate.require_name(name)
    market_zone = validate.require_name(market_zone, "market_zone")
    kind = validate.require_choice(kind, PORTFOLIO_KINDS, "kind")
    require_positive(target_capacity_w, "target_capacity")
    require_positive(max_capacity_w, "max_capacity")
    if max_capacity_w < target_capacity_w:
        raise errors.ValidationError(
            f"max_capacity {max_capacity_w} W is below target_capacity" f" {target_capacity_w} W",
            code="portfolio_capacity_inverted",
        )
    if not 1 <= response_time_seconds <= 3600:
        raise errors.ValidationError(
            "response_time must be between 1 and 3600 seconds",
            code="response_time_out_of_range",
        )
    require_bp(
        availability_target_bp,
        "availability_target",
        code="availability_target_out_of_range",
        positive=True,
    )
    note = validate.optional_text(note, "note")
    with store.transaction():
        site = sites.require_open_site(store, site_code)
        return entity.create_row(
            store,
            actor,
            table="vpp_portfolios",
            label="VPP portfolio",
            values={
                "code": code,
                "site_id": site["id"],
                "name": name,
                "market_zone": market_zone,
                "kind": kind,
                "target_capacity_w": target_capacity_w,
                "max_capacity_w": max_capacity_w,
                "response_time_seconds": response_time_seconds,
                "availability_target_bp": availability_target_bp,
                "status": "draft",
                "commissioned_on": None,
                "created_by": actor,
                "note": note,
            },
            audit_action="vppportfolio.add",
            entity="vpp_portfolio",
            detail=f"{kind} portfolio in {market_zone} at {site_code}",
            present_row=lambda s, c: get_portfolio(s, c),
        )


def _portfolio_guard(store: Store, code: str, target: str) -> Callable[[Row], None]:
    def guard(row: Row) -> None:
        if target == "active" and row["site_status"] == "decommissioned":
            raise errors.ConflictError(
                f"site {row['site_code']} is decommissioned", code="site_closed"
            )
        if target == "retired":
            for sql, label, error in (
                (
                    "SELECT code FROM vpp_enrollments WHERE portfolio_id = ?"
                    " AND status IN ('pending','active','suspended')"
                    " ORDER BY code LIMIT 1",
                    "live enrollment",
                    "portfolio_enrollments_live",
                ),
                (
                    "SELECT code FROM vpp_dispatch_signals"
                    " WHERE portfolio_id = ?"
                    " AND status IN ('issued','acknowledged')"
                    " ORDER BY code LIMIT 1",
                    "open dispatch signal",
                    "portfolio_signals_open",
                ),
                (
                    "SELECT code FROM vpp_market_bids WHERE portfolio_id = ?"
                    " AND status IN ('draft','submitted')"
                    " ORDER BY code LIMIT 1",
                    "open market bid",
                    "portfolio_bids_open",
                ),
                (
                    "SELECT code FROM vpp_settlements WHERE portfolio_id = ?"
                    " AND status IN ('draft','confirmed')"
                    " ORDER BY code LIMIT 1",
                    "open settlement",
                    "portfolio_settlements_open",
                ),
            ):
                found = store.fetch_one(sql, (row["id"],))
                if found is not None:
                    raise errors.ConflictError(
                        f"VPP portfolio {code} still has {label} {found['code']}",
                        code=error,
                    )

    return guard


def set_portfolio_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    target = validate.require_choice(status, PORTFOLIO_STATUSES, "status")
    day = day_or_today(on, "on")
    with store.transaction():
        row = portfolio_row(store, code)
        entity.check_transition(
            "VPP portfolio", code, str(row["status"]), target, PORTFOLIO_TRANSITIONS
        )
        _portfolio_guard(store, code, target)(row)
        extra: dict[str, object] = {}
        if target == "active" and row["commissioned_on"] is None:
            extra = {"commissioned_on": day}
        entity.apply_status_change(
            store,
            actor,
            table="vpp_portfolios",
            label="VPP portfolio",
            row=row,
            target=target,
            transitions=PORTFOLIO_TRANSITIONS,
            audit_action="vppportfolio.status",
            entity="vpp_portfolio",
            extra=extra,
        )
        return get_portfolio(store, code)
