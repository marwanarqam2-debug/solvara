"""CLI for green hydrogen export terminal operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import hxt_checks, hxt_loadings, hxt_reports, hxt_tanks, hxt_terminals
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_TERMINAL_REQ, _TERMINAL_FILTER = _cf.ref_fields("terminal")
_TANK_FILTER = _cf.ref_fields("tank")[1]

_report_lines = _cf.report_lines(
    "{terminal_count} hydrogen export terminals ({operating_count} operating) "
    "as of {as_of}: {concern_count} with concerns, usable storage "
    "{usable_g} g, verified loaded {verified_loaded_g} g boil-off "
    "{verified_boiloff_g} g",
    (
        "terminals",
        [
            "terminal",
            "site",
            "status",
            "product",
            "operating_tanks",
            "cap_utilisation_bp",
            "boiloff_share_bp",
            "unverified_loadings",
            "overdue_checks",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "hxtterm",
        "hydrogen export terminal",
        "hxt_terminal",
        ["code", "site", "status", "product", "design_throughput_tonnes_day"],
        add=(
            hxt_terminals.add_terminal,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--product", choices=hxt_terminals.PRODUCTS, **REQ),
                _F(
                    "--design-throughput-tonnes-day",
                    kw="design_throughput_g_day",
                    conv=_cf.tonnes("design_throughput"),
                    **REQ,
                ),
                _F(
                    "--annual-export-cap-tonnes",
                    kw="annual_export_cap_g",
                    conv=_cf.tonnes("annual_export_cap"),
                    **REQ,
                ),
                _F(
                    "--conversion-capacity-tonnes-day",
                    kw="conversion_capacity_g_day",
                    conv=_cf.tonnes("conversion_capacity"),
                    **REQ,
                ),
                _F(
                    "--storage-capacity-tonnes",
                    kw="storage_capacity_g",
                    conv=_cf.tonnes("storage_capacity"),
                    **REQ,
                ),
                _F(
                    "--boiloff-limit-percent",
                    kw="boiloff_limit_bp",
                    conv=_cf.percent("boiloff_limit"),
                    **REQ,
                ),
                _F("--starts-on", **REQ),
                _F("--berth-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=hxt_terminals.TERMINAL_STATUSES),
            _F("--product", choices=hxt_terminals.PRODUCTS),
        ),
        get_one=hxt_terminals.get_terminal,
        list_fn=hxt_terminals.list_terminals,
        status=(hxt_terminals.set_terminal_status, hxt_terminals.TERMINAL_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "cargo, boil-off and check concerns",
                "hxt_terminal_report",
                hxt_reports.terminal_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_hxt_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "hxttank",
        "hydrogen export tank",
        "hxt_tank",
        ["code", "terminal", "kind", "status", "capacity_tonnes", "usable_g"],
        add=(
            hxt_tanks.add_tank,
            (
                _F("code"),
                _TERMINAL_REQ,
                _F("--kind", choices=hxt_tanks.TANK_KINDS, **REQ),
                _F("--capacity-tonnes", kw="capacity_g", conv=_cf.tonnes("capacity"), **REQ),
                _F("--heel-tonnes", kw="heel_g", conv=_cf.tonnes("heel"), **REQ),
                _F(
                    "--design-temp-c",
                    kw="design_temp_tenths_c",
                    conv=_cf.tenths("design_temp"),
                    **REQ,
                ),
                _F(
                    "--design-pressure-bar",
                    kw="design_pressure_milli_bar",
                    conv=_cf.milli("design_pressure"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TERMINAL_FILTER,
            _F("--kind", choices=hxt_tanks.TANK_KINDS),
            _F("--status", choices=hxt_tanks.TANK_STATUSES),
        ),
        get_one=hxt_tanks.get_tank,
        list_fn=hxt_tanks.list_tanks,
        status=(hxt_tanks.set_tank_status, hxt_tanks.TANK_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "hxtload",
        "hydrogen export loading",
        "hxt_loading",
        ["code", "terminal", "vessel_ref", "loaded_on", "status", "fill_bp"],
        add=(
            hxt_loadings.add_loading,
            (
                _F("code"),
                _TERMINAL_REQ,
                _F("--vessel-ref", **REQ),
                _F("--loaded-on", **REQ),
                _F(
                    "--nominated-tonnes",
                    kw="nominated_g",
                    conv=_cf.tonnes("nominated"),
                    **REQ,
                ),
                _F("--loaded-tonnes", kw="loaded_g", conv=_cf.tonnes("loaded"), **REQ),
                _F("--received-tonnes", kw="received_g", conv=_cf.tonnes("received"), **REQ),
                _F("--boiloff-tonnes", kw="boiloff_g", conv=_cf.tonnes("boiloff"), **REQ),
                _F(
                    "--storage-start-tonnes",
                    kw="storage_start_g",
                    conv=_cf.tonnes("storage_start"),
                    **REQ,
                ),
                _F(
                    "--storage-end-tonnes",
                    kw="storage_end_g",
                    conv=_cf.tonnes("storage_end"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TERMINAL_FILTER,
            _F("--status", choices=hxt_loadings.LOADING_STATUSES),
        ),
        get_one=hxt_loadings.get_loading,
        list_fn=hxt_loadings.list_loadings,
        status=(hxt_loadings.set_loading_status, hxt_loadings.LOADING_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "hxtcheck",
        "hydrogen export check",
        "hxt_check",
        ["code", "terminal", "kind", "result", "status", "next_due_on"],
        add=(
            hxt_checks.add_check,
            (
                _F("code"),
                _TERMINAL_REQ,
                _TANK_FILTER,
                _F("--kind", choices=hxt_checks.CHECK_KINDS, **REQ),
                _F("--limit", kw="limit_milli", conv=_cf.milli("limit"), **REQ),
                _F("--measured", kw="measured_milli", conv=_cf.milli("measured"), **REQ),
                _F("--result", choices=hxt_checks.CHECK_RESULTS, **REQ),
                _F("--checked-on", **REQ),
                _F("--next-due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TERMINAL_FILTER,
            _TANK_FILTER,
            _F("--kind", choices=hxt_checks.CHECK_KINDS),
            _F("--result", choices=hxt_checks.CHECK_RESULTS),
            _F("--status", choices=hxt_checks.CHECK_STATUSES),
        ),
        get_one=hxt_checks.get_check,
        list_fn=hxt_checks.list_checks,
        status=(hxt_checks.set_check_status, hxt_checks.CHECK_STATUSES, (_ON,)),
    )
