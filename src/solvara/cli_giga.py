"""CLI for battery gigafactory formation and ageing operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    giga_channels,
    giga_grades,
    giga_racks,
    giga_reports,
    giga_safety,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_CHANNEL_REQ, _CHANNEL_FILTER = _cf.ref_fields("channel")
_RACK_REQ, _RACK_FILTER = _cf.ref_fields("rack")

_report_lines = _cf.report_lines(
    "{channel_count} formation channels ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{batch_count} batches, {verified_cell_count} verified cells, "
    "{prime_cell_count} prime, {reject_cell_count} reject, "
    "{failed_check_count} failed safety checks, "
    "{unverified_count} unverified records",
    (
        "channels",
        [
            "channel",
            "site",
            "chemistry",
            "status",
            "batches",
            "verified_cells",
            "prime_yield_bp",
            "reject_bp",
            "failed_checks",
            "check_age_days",
            "active_racks",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "gigachan",
        "formation channel",
        "giga_channel",
        ["code", "site", "chemistry", "status", "batches"],
        add=(
            giga_channels.add_channel,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--line-ref", **REQ),
                _F("--channel-ref", **REQ),
                _F("--chemistry", choices=giga_channels.CHEMISTRIES, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--slot-count", conv=int, **REQ),
                _F("--nominal-capacity-milli-ah", conv=int, **REQ),
                _F("--max-current-milli-a", conv=int, **REQ),
                _F("--max-voltage-milli-v", conv=int, **REQ),
                _F("--min-temp-milli-c", conv=int, **REQ),
                _F("--max-temp-milli-c", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--chemistry", choices=giga_channels.CHEMISTRIES),
            _F("--status", choices=giga_channels.CHANNEL_STATUSES),
            _F("--line-ref"),
        ),
        get_one=giga_channels.get_channel,
        list_fn=giga_channels.list_channels,
        status=(
            giga_channels.set_channel_status,
            giga_channels.CHANNEL_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "formation yield and safety concerns",
                "giga_channel_report",
                giga_reports.channel_report,
                (
                    _F("--chemistry", choices=giga_channels.CHEMISTRIES),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_giga_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "gigarack",
        "ageing rack",
        "giga_rack",
        ["code", "site", "kind", "status", "batches"],
        add=(
            giga_racks.add_rack,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--rack-ref", **REQ),
                _F("--kind", choices=giga_racks.RACK_KINDS, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--capacity-cells", conv=int, **REQ),
                _F("--setpoint-temp-milli-c", conv=int, **REQ),
                _F("--tolerance-milli-c", conv=int, **REQ),
                _F("--min-ageing-hours", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--kind", choices=giga_racks.RACK_KINDS),
            _F("--status", choices=giga_racks.RACK_STATUSES),
        ),
        get_one=giga_racks.get_rack,
        list_fn=giga_racks.list_racks,
        status=(
            giga_racks.set_rack_status,
            giga_racks.RACK_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "gigagrade",
        "batch grade",
        "giga_grade",
        ["code", "channel", "rack", "grade", "status"],
        add=(
            giga_grades.add_grade,
            (
                _F("code"),
                _CHANNEL_REQ,
                _RACK_REQ,
                _F("--batch-ref", **REQ),
                _F("--formed-on", **REQ),
                _F("--graded-on", **REQ),
                _F("--cells-count", conv=int, **REQ),
                _F("--aged-hours", conv=int, **REQ),
                _F("--mean-capacity-milli-ah", conv=int, **REQ),
                _F("--capacity-spread-bp", conv=int, **REQ),
                _F("--self-discharge-bp", conv=int, **REQ),
                _F("--ir-micro-ohm", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CHANNEL_FILTER,
            _RACK_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--grade", choices=giga_grades.GRADES),
            _F("--status", choices=giga_grades.GRADE_STATUSES),
        ),
        get_one=giga_grades.get_grade,
        list_fn=giga_grades.list_grades,
        status=(
            giga_grades.set_grade_status,
            giga_grades.GRADE_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "gigasafe",
        "formation safety check",
        "giga_safety_check",
        ["code", "channel", "kind", "result", "status"],
        add=(
            giga_safety.add_check,
            (
                _F("code"),
                _CHANNEL_REQ,
                _RACK_FILTER,
                _F("--kind", choices=giga_safety.CHECK_KINDS, **REQ),
                _F("--checked-on", **REQ),
                _F("--measured-milli", conv=int, **REQ),
                _F("--limit-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CHANNEL_FILTER,
            _RACK_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--kind", choices=giga_safety.CHECK_KINDS),
            _F("--result", choices=giga_safety.RESULTS),
            _F("--status", choices=giga_safety.CHECK_STATUSES),
        ),
        get_one=giga_safety.get_check,
        list_fn=giga_safety.list_checks,
        status=(
            giga_safety.set_check_status,
            giga_safety.CHECK_STATUSES,
            (_ON,),
        ),
    )
