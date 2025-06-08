"""CLI for V2G aggregator pools, members, settlements, allocations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    v2gagg_allocations,
    v2gagg_members,
    v2gagg_pools,
    v2gagg_reports,
    v2gagg_settlements,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_POOL_REQ, _POOL_FILTER = _cf.ref_fields("pool")
_VEHICLE_REQ, _VEHICLE_FILTER = _cf.ref_fields("vehicle")
_SETTLEMENT_REQ, _SETTLEMENT_FILTER = _cf.ref_fields("settlement")
_MEMBER_REQ, _MEMBER_FILTER = _cf.ref_fields("member")

_report_lines = _cf.report_lines(
    "{pool_count} aggregator pools ({active_count} active) as of {as_of}: "
    "{active_members} active members, net {net_distributable_cents} cents, "
    "{unallocated_cents} unallocated, {held_allocations} held",
    (
        "pools",
        [
            "pool",
            "site",
            "status",
            "market",
            "active_members",
            "min_members",
            "net_distributable_cents",
            "allocated_cents",
            "unallocated_cents",
            "held_allocations",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "v2gaggpool",
        "aggregator pool",
        "v2gagg_pool",
        ["code", "site", "market", "status", "active_members", "min_members"],
        add=(
            v2gagg_pools.add_pool,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--market", choices=v2gagg_pools.MARKETS, **REQ),
                _F("--operator-name", **REQ),
                _F("--fee-percent", kw="fee_bp", conv=_cf.percent("fee"), **REQ),
                _F(
                    "--degradation-usd-per-kwh",
                    kw="degradation_micro_cents_per_kwh",
                    conv=_cf.price("degradation"),
                    **REQ,
                ),
                _F("--min-members", type=int, **REQ),
                _F("--opened-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=v2gagg_pools.POOL_STATUSES),
            _F("--market", choices=v2gagg_pools.MARKETS),
        ),
        get_one=v2gagg_pools.get_pool,
        list_fn=v2gagg_pools.list_pools,
        status=(v2gagg_pools.set_pool_status, v2gagg_pools.POOL_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "membership, money in flight and held allocations",
                "v2gagg_pool_report",
                v2gagg_reports.pool_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_v2gagg_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "v2gaggmember",
        "pool member",
        "v2gagg_member",
        ["code", "pool", "vehicle", "status", "export_limit_kw", "tradable_wh"],
        add=(
            v2gagg_members.add_member,
            (
                _F("code"),
                _POOL_REQ,
                _VEHICLE_REQ,
                _F("--enrolled-on", **REQ),
                _F(
                    "--export-limit-kw",
                    kw="export_limit_w",
                    conv=_cf.power("export_limit"),
                    **REQ,
                ),
                _F(
                    "--soc-floor-percent",
                    kw="soc_floor_bp",
                    conv=_cf.percent("soc_floor"),
                    **REQ,
                ),
                _F(
                    "--availability-target-percent",
                    kw="availability_target_bp",
                    conv=_cf.percent("availability_target"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _POOL_FILTER,
            _VEHICLE_FILTER,
            _F("--status", choices=v2gagg_members.MEMBER_STATUSES),
        ),
        get_one=v2gagg_members.get_member,
        list_fn=v2gagg_members.list_members,
        status=(
            v2gagg_members.set_member_status,
            v2gagg_members.MEMBER_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "v2gaggsettle",
        "aggregator settlement",
        "v2gagg_settlement",
        [
            "code",
            "pool",
            "starts_on",
            "ends_on",
            "status",
            "net_distributable_cents",
            "unallocated_cents",
        ],
        add=(
            v2gagg_settlements.add_settlement,
            (
                _F("code"),
                _POOL_REQ,
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--exported-kwh", kw="exported_wh", conv=_cf.energy("exported"), **REQ),
                _F("--imported-kwh", kw="imported_wh", conv=_cf.energy("imported"), **REQ),
                _F(
                    "--energy-revenue-usd",
                    kw="energy_revenue_cents",
                    conv=_cf.money("energy_revenue"),
                    **REQ,
                ),
                _F(
                    "--availability-usd",
                    kw="availability_cents",
                    conv=_cf.money("availability"),
                    **REQ,
                ),
                _F(
                    "--imbalance-penalty-usd",
                    kw="imbalance_penalty_cents",
                    conv=_cf.money("imbalance_penalty"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _POOL_FILTER,
            _F("--status", choices=v2gagg_settlements.SETTLEMENT_STATUSES),
        ),
        get_one=v2gagg_settlements.get_settlement,
        list_fn=v2gagg_settlements.list_settlements,
        status=(
            v2gagg_settlements.set_settlement_status,
            v2gagg_settlements.SETTLEMENT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "v2gaggalloc",
        "member allocation",
        "v2gagg_allocation",
        ["code", "settlement", "member", "vehicle", "status", "net_cents"],
        add=(
            v2gagg_allocations.add_allocation,
            (
                _F("code"),
                _SETTLEMENT_REQ,
                _MEMBER_REQ,
                _F("--exported-kwh", kw="exported_wh", conv=_cf.energy("exported"), **REQ),
                _F("--availability-minutes", type=int, **REQ),
                _F(
                    "--gross-share-usd",
                    kw="gross_share_cents",
                    conv=_cf.money("gross_share"),
                    **REQ,
                ),
                _F(
                    "--degradation-usd",
                    kw="degradation_cents",
                    conv=_cf.opt_money("degradation"),
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SETTLEMENT_FILTER,
            _MEMBER_FILTER,
            _F("--status", choices=v2gagg_allocations.ALLOCATION_STATUSES),
        ),
        get_one=v2gagg_allocations.get_allocation,
        list_fn=v2gagg_allocations.list_allocations,
        status=(
            v2gagg_allocations.set_allocation_status,
            v2gagg_allocations.ALLOCATION_STATUSES,
            (_ON,),
        ),
    )
