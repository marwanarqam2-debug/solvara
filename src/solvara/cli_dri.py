"""CLI for green-steel hydrogen DRI plant operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    dri_lots,
    dri_reports,
    dri_safety,
    dri_shafts,
    dri_supplies,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SHAFT_REQ, _SHAFT_FILTER = _cf.ref_fields("shaft")
_SUPPLY_REQ, _SUPPLY_FILTER = _cf.ref_fields("supply")

_report_lines = _cf.report_lines(
    "{shaft_count} reduction shafts ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{lot_count} lots, {verified_output_kg} kg verified output, "
    "{prime_output_kg} kg prime, {reject_output_kg} kg reject, "
    "{failed_check_count} failed safety checks, "
    "{unverified_count} unverified records",
    (
        "shafts",
        [
            "shaft",
            "site",
            "feed_kind",
            "status",
            "lots",
            "verified_output_kg",
            "prime_share_bp",
            "reject_bp",
            "specific_h2_milli_nm3_per_kg",
            "failed_checks",
            "check_age_days",
            "active_supplies",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "drishaft",
        "reduction shaft",
        "dri_shaft",
        ["code", "site", "feed_kind", "status", "lots"],
        add=(
            dri_shafts.add_shaft,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--line-ref", **REQ),
                _F("--shaft-ref", **REQ),
                _F("--feed-kind", choices=dri_shafts.FEED_KINDS, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--capacity-kg-day", conv=int, **REQ),
                _F("--max-temp-milli-c", conv=int, **REQ),
                _F("--max-pressure-milli-bar", conv=int, **REQ),
                _F("--min-h2-fraction-bp", conv=int, **REQ),
                _F("--max-h2-fraction-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--feed-kind", choices=dri_shafts.FEED_KINDS),
            _F("--status", choices=dri_shafts.SHAFT_STATUSES),
            _F("--line-ref"),
        ),
        get_one=dri_shafts.get_shaft,
        list_fn=dri_shafts.list_shafts,
        status=(
            dri_shafts.set_shaft_status,
            dri_shafts.SHAFT_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "shaft output and safety concerns",
                "dri_shaft_report",
                dri_reports.shaft_report,
                (
                    _F("--feed-kind", choices=dri_shafts.FEED_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_dri_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "drisupply",
        "hydrogen supply",
        "dri_supply",
        ["code", "site", "source_kind", "status", "lots"],
        add=(
            dri_supplies.add_supply,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--supply-ref", **REQ),
                _F("--source-kind", choices=dri_supplies.SOURCE_KINDS, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--capacity-nm3-day", conv=int, **REQ),
                _F("--purity-bp", conv=int, **REQ),
                _F("--min-delivery-pressure-milli-bar", conv=int, **REQ),
                _F("--min-reserve-hours", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--source-kind", choices=dri_supplies.SOURCE_KINDS),
            _F("--status", choices=dri_supplies.SUPPLY_STATUSES),
        ),
        get_one=dri_supplies.get_supply,
        list_fn=dri_supplies.list_supplies,
        status=(
            dri_supplies.set_supply_status,
            dri_supplies.SUPPLY_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "drilot",
        "quality lot",
        "dri_lot",
        ["code", "shaft", "supply", "grade", "status"],
        add=(
            dri_lots.add_lot,
            (
                _F("code"),
                _SHAFT_REQ,
                _SUPPLY_REQ,
                _F("--lot-ref", **REQ),
                _F("--produced-on", **REQ),
                _F("--assayed-on", **REQ),
                _F("--output-kg", conv=int, **REQ),
                _F("--h2-consumed-nm3", conv=int, **REQ),
                _F("--metallization-bp", conv=int, **REQ),
                _F("--carbon-bp", conv=int, **REQ),
                _F("--gangue-bp", conv=int, **REQ),
                _F("--fines-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SHAFT_FILTER,
            _SUPPLY_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=dri_lots.GRADES),
            _F("--status", choices=dri_lots.LOT_STATUSES),
        ),
        get_one=dri_lots.get_lot,
        list_fn=dri_lots.list_lots,
        status=(
            dri_lots.set_lot_status,
            dri_lots.LOT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "drisafe",
        "DRI safety check",
        "dri_safety_check",
        ["code", "shaft", "kind", "result", "status"],
        add=(
            dri_safety.add_check,
            (
                _F("code"),
                _SHAFT_REQ,
                _SUPPLY_FILTER,
                _F("--kind", choices=dri_safety.CHECK_KINDS, **REQ),
                _F("--checked-on", **REQ),
                _F("--measured-milli", conv=int, **REQ),
                _F("--limit-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SHAFT_FILTER,
            _SUPPLY_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--kind", choices=dri_safety.CHECK_KINDS),
            _F("--result", choices=dri_safety.RESULTS),
            _F("--status", choices=dri_safety.CHECK_STATUSES),
        ),
        get_one=dri_safety.get_check,
        list_fn=dri_safety.list_checks,
        status=(
            dri_safety.set_check_status,
            dri_safety.CHECK_STATUSES,
            (_ON,),
        ),
    )
