"""CLI for floating wind mooring integrity operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import fwm_checks, fwm_lines, fwm_reports, fwm_surveys, fwm_units
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_UNIT_REQ, _UNIT_FILTER = _cf.ref_fields("unit")
_LINE_FILTER = _cf.ref_fields("line")[1]

_report_lines = _cf.report_lines(
    "{unit_count} floating wind units ({operating_count} operating) "
    "as of {as_of}: {concern_count} with concerns, line length "
    "{line_length_milli_m} milli-m, verified surveys "
    "{verified_surveys}",
    (
        "units",
        [
            "unit",
            "site",
            "status",
            "operating_lines",
            "peak_tension_bp_of_design",
            "peak_offset_bp_of_watch",
            "unverified_surveys",
            "overdue_checks",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "fwmunit",
        "floating wind unit",
        "fwm_unit",
        ["code", "site", "status", "platform_kind", "operating_lines", "planned_lines"],
        add=(
            fwm_units.add_unit,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--platform-kind", choices=fwm_units.PLATFORM_KINDS, **REQ),
                _F("--anchor-kind", choices=fwm_units.ANCHOR_KINDS, **REQ),
                _F(
                    "--water-depth-m",
                    kw="water_depth_milli_m",
                    conv=_cf.milli("water_depth"),
                    **REQ,
                ),
                _F("--rated-kw", kw="rated_w", conv=_cf.power("rated"), **REQ),
                _F(
                    "--rotor-diameter-m",
                    kw="rotor_diameter_milli_m",
                    conv=_cf.milli("rotor_diameter"),
                    **REQ,
                ),
                _F(
                    "--hub-height-m",
                    kw="hub_height_milli_m",
                    conv=_cf.milli("hub_height"),
                    **REQ,
                ),
                _F(
                    "--design-tension-kn",
                    kw="design_tension_milli_kn",
                    conv=_cf.milli("design_tension"),
                    **REQ,
                ),
                _F(
                    "--watch-circle-m",
                    kw="watch_circle_milli_m",
                    conv=_cf.milli("watch_circle"),
                    **REQ,
                ),
                _F("--planned-lines", conv=int, **REQ),
                _F("--starts-on", **REQ),
                _F("--array-ref", conv=_cf.or_empty),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=fwm_units.UNIT_STATUSES),
            _F("--platform-kind", choices=fwm_units.PLATFORM_KINDS),
            _F("--anchor-kind", choices=fwm_units.ANCHOR_KINDS),
        ),
        get_one=fwm_units.get_unit,
        list_fn=fwm_units.list_units,
        status=(fwm_units.set_unit_status, fwm_units.UNIT_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "spread, tension and check concerns",
                "fwm_unit_report",
                fwm_reports.unit_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_fwm_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "fwmline",
        "mooring line",
        "fwm_line",
        ["code", "unit", "kind", "status", "scope_bp", "safety_factor_bp"],
        add=(
            fwm_lines.add_line,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--kind", choices=fwm_lines.LINE_KINDS, **REQ),
                _F("--length-m", kw="length_milli_m", conv=_cf.milli("length"), **REQ),
                _F(
                    "--diameter-mm",
                    kw="diameter_milli_mm",
                    conv=_cf.milli("diameter"),
                    **REQ,
                ),
                _F(
                    "--min-breaking-kn",
                    kw="min_breaking_milli_kn",
                    conv=_cf.milli("min_breaking"),
                    **REQ,
                ),
                _F(
                    "--pretension-kn",
                    kw="pretension_milli_kn",
                    conv=_cf.milli("pretension"),
                    **REQ,
                ),
                _F(
                    "--azimuth-deg",
                    kw="azimuth_milli_deg",
                    conv=_cf.milli("azimuth"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _F("--kind", choices=fwm_lines.LINE_KINDS),
            _F("--status", choices=fwm_lines.LINE_STATUSES),
        ),
        get_one=fwm_lines.get_line,
        list_fn=fwm_lines.list_lines,
        status=(fwm_lines.set_line_status, fwm_lines.LINE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "fwmsurvey",
        "mooring survey",
        "fwm_survey",
        ["code", "unit", "recorded_on", "status", "tension_bp_of_design", "offset_m"],
        add=(
            fwm_surveys.add_survey,
            (
                _F("code"),
                _UNIT_REQ,
                _F("--recorded-on", **REQ),
                _F(
                    "--mean-tension-kn",
                    kw="mean_tension_milli_kn",
                    conv=_cf.milli("mean_tension"),
                    **REQ,
                ),
                _F(
                    "--max-tension-kn",
                    kw="max_tension_milli_kn",
                    conv=_cf.milli("max_tension"),
                    **REQ,
                ),
                _F("--offset-m", kw="offset_milli_m", conv=_cf.milli("offset"), **REQ),
                _F(
                    "--heading-deg",
                    kw="heading_milli_deg",
                    conv=_cf.milli("heading"),
                    **REQ,
                ),
                _F(
                    "--wave-height-m",
                    kw="wave_height_milli_m",
                    conv=_cf.milli("wave_height"),
                    **REQ,
                ),
                _F("--wind-ms", kw="wind_tenths_ms", conv=_cf.tenths("wind"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _F("--status", choices=fwm_surveys.SURVEY_STATUSES),
        ),
        get_one=fwm_surveys.get_survey,
        list_fn=fwm_surveys.list_surveys,
        status=(fwm_surveys.set_survey_status, fwm_surveys.SURVEY_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "fwmcheck",
        "mooring check",
        "fwm_check",
        ["code", "unit", "kind", "result", "status", "next_due_on"],
        add=(
            fwm_checks.add_check,
            (
                _F("code"),
                _UNIT_REQ,
                _LINE_FILTER,
                _F("--kind", choices=fwm_checks.CHECK_KINDS, **REQ),
                _F("--limit", kw="limit_milli", conv=_cf.milli("limit"), **REQ),
                _F("--measured", kw="measured_milli", conv=_cf.milli("measured"), **REQ),
                _F("--result", choices=fwm_checks.CHECK_RESULTS, **REQ),
                _F("--checked-on", **REQ),
                _F("--next-due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _UNIT_FILTER,
            _LINE_FILTER,
            _F("--kind", choices=fwm_checks.CHECK_KINDS),
            _F("--result", choices=fwm_checks.CHECK_RESULTS),
            _F("--status", choices=fwm_checks.CHECK_STATUSES),
        ),
        get_one=fwm_checks.get_check,
        list_fn=fwm_checks.list_checks,
        status=(fwm_checks.set_check_status, fwm_checks.CHECK_STATUSES, (_ON,)),
    )
