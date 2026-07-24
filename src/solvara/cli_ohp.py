"""CLI for offshore hydrogen production platform operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ohp_marine_checks, ohp_platforms, ohp_reports, ohp_runs, ohp_stacks
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_PLATFORM_REQ, _PLATFORM_FILTER = _cf.ref_fields("platform")
_STACK_REQ, _STACK_FILTER = _cf.ref_fields("stack")

_report_lines = _cf.report_lines(
    "{platform_count} offshore hydrogen platforms ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{run_count} production runs, "
    "{verified_h2_kg_milli} verified milli-kg hydrogen produced, "
    "{verified_exported_kg_milli} verified milli-kg exported, "
    "{failed_run_count} failed runs, "
    "{failed_check_count} failed marine checks, "
    "{unverified_count} unverified records",
    (
        "platforms",
        [
            "platform",
            "site",
            "platform_kind",
            "power_source",
            "status",
            "runs",
            "latest_efficiency_grade",
            "latest_health",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "ohpplatform",
        "offshore hydrogen platform",
        "ohp_platform",
        ["code", "site", "platform_kind", "power_source", "status", "runs"],
        add=(
            ohp_platforms.add_platform,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--field-ref", **REQ),
                _F("--platform-ref", **REQ),
                _F("--platform-kind", choices=ohp_platforms.PLATFORM_KINDS, **REQ),
                _F("--power-source", choices=ohp_platforms.POWER_SOURCES, **REQ),
                _F("--commissioned-on", **REQ),
                _F("--water-depth-m-milli", conv=int, **REQ),
                _F("--deck-power-mw-milli", conv=int, **REQ),
                _F("--max-h2-rate-kg-day-milli", conv=int, **REQ),
                _F("--max-export-pressure-bar-milli", conv=int, **REQ),
                _F("--min-efficiency-bp", conv=int, **REQ),
                _F("--min-purity-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--platform-kind", choices=ohp_platforms.PLATFORM_KINDS),
            _F("--power-source", choices=ohp_platforms.POWER_SOURCES),
            _F("--status", choices=ohp_platforms.PLATFORM_STATUSES),
            _F("--field-ref"),
        ),
        get_one=ohp_platforms.get_platform,
        list_fn=ohp_platforms.list_platforms,
        status=(
            ohp_platforms.set_platform_status,
            ohp_platforms.PLATFORM_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "stack run efficiency and marine safety concerns",
                "ohp_platform_report",
                ohp_reports.platform_report,
                (
                    _F("--platform-kind", choices=ohp_platforms.PLATFORM_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_ohp_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ohpstack",
        "electrolyser stack",
        "ohp_stack",
        ["code", "platform", "technology", "grade", "result", "status"],
        add=(
            ohp_stacks.add_stack,
            (
                _F("code"),
                _PLATFORM_REQ,
                _F("--stack-ref", **REQ),
                _F("--technology", choices=ohp_stacks.TECHNOLOGIES, **REQ),
                _F("--installed-on", **REQ),
                _F("--rated-power-mw-milli", conv=int, **REQ),
                _F("--cell-count", conv=int, **REQ),
                _F("--nominal-efficiency-bp", conv=int, **REQ),
                _F("--degradation-bp-1000h", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLATFORM_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--technology", choices=ohp_stacks.TECHNOLOGIES),
            _F("--grade", choices=ohp_stacks.GRADES),
            _F("--result", choices=ohp_stacks.RESULTS),
            _F("--status", choices=ohp_stacks.STACK_STATUSES),
        ),
        get_one=ohp_stacks.get_stack,
        list_fn=ohp_stacks.list_stacks,
        status=(
            ohp_stacks.set_stack_status,
            ohp_stacks.STACK_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ohprun",
        "production run",
        "ohp_run",
        ["code", "platform", "run_ref", "efficiency_grade", "result", "status"],
        add=(
            ohp_runs.add_run,
            (
                _F("code"),
                _PLATFORM_REQ,
                _STACK_REQ,
                _F("--run-ref", **REQ),
                _F("--produced-on", **REQ),
                _F("--duration-hours", conv=int, **REQ),
                _F("--energy-input-mwh-milli", conv=int, **REQ),
                _F("--seawater-intake-m3-milli", conv=int, **REQ),
                _F("--h2-produced-kg-milli", conv=int, **REQ),
                _F("--h2-exported-kg-milli", conv=int, **REQ),
                _F("--purity-bp", conv=int, **REQ),
                _F("--export-pressure-bar-milli", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLATFORM_FILTER,
            _STACK_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--efficiency-grade", choices=ohp_runs.EFFICIENCY_GRADES),
            _F("--result", choices=ohp_runs.RESULTS),
            _F("--status", choices=ohp_runs.RUN_STATUSES),
        ),
        get_one=ohp_runs.get_run,
        list_fn=ohp_runs.list_runs,
        list_key="ohp_runs",
        status=(
            ohp_runs.set_run_status,
            ohp_runs.RUN_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ohpmarine",
        "marine safety check",
        "ohp_marine_check",
        ["code", "platform", "health", "result", "status"],
        add=(
            ohp_marine_checks.add_check,
            (
                _F("code"),
                _PLATFORM_REQ,
                _F("--checked-on", **REQ),
                _F("--wave-height-m-milli", conv=int, **REQ),
                _F("--wind-speed-m-s-milli", conv=int, **REQ),
                _F("--visibility-m", conv=int, **REQ),
                _F("--gas-detector-coverage-bp", conv=int, **REQ),
                _F("--lifeboat-capacity-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLATFORM_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--health", choices=ohp_marine_checks.HEALTHS),
            _F("--result", choices=ohp_marine_checks.RESULTS),
            _F("--status", choices=ohp_marine_checks.CHECK_STATUSES),
        ),
        get_one=ohp_marine_checks.get_check,
        list_fn=ohp_marine_checks.list_checks,
        status=(
            ohp_marine_checks.set_check_status,
            ohp_marine_checks.CHECK_STATUSES,
            (_ON,),
        ),
    )
