"""CLI for offshore wind O&M logistics operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ofl_bases, ofl_lifts, ofl_mobilisations, ofl_reports, ofl_staging
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_BASE_REQ, _BASE_FILTER = _cf.ref_fields("base")
_ASSET_REQ, _ASSET_FILTER = _cf.ref_fields("asset")

_report_lines = _cf.report_lines(
    "{base_count} O&M bases ({active_count} active) as of "
    "{as_of}: {concern_count} with concerns, staged available "
    "{staged_available_mass_kg}kg, completed lifts {completed_lifts}",
    (
        "bases",
        [
            "base",
            "site",
            "status",
            "port_name",
            "critical_available",
            "below_min_lots",
            "approved_lifts",
            "crane_utilisation_bp",
            "mobilisation",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "oflbase",
        "O&M base",
        "ofl_base",
        ["code", "site", "port_name", "status", "distance_nm", "crane_capacity_kg"],
        add=(
            ofl_bases.add_base,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--port-name", **REQ),
                _F(
                    "--distance-nm",
                    kw="distance_milli_nm",
                    conv=_cf.milli("distance"),
                    **REQ,
                ),
                _F("--berth-count", type=int, **REQ),
                _F("--warehouse-area-m2", type=int, **REQ),
                _F("--laydown-area-m2", type=int, **REQ),
                _F("--crane-capacity-kg", type=int, **REQ),
                _F(
                    "--max-draft-m",
                    kw="max_draft_mm",
                    conv=_cf.milli("max_draft"),
                    **REQ,
                ),
                _F("--commissioned-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=ofl_bases.BASE_STATUSES),
        ),
        get_one=ofl_bases.get_base,
        list_fn=ofl_bases.list_bases,
        status=(ofl_bases.set_base_status, ofl_bases.BASE_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "critical stock, crane and mobilisation concerns",
                "ofl_logistics_report",
                ofl_reports.logistics_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_ofl_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "oflstage",
        "staging lot",
        "ofl_staging",
        ["code", "base", "component_kind", "status", "available_quantity", "below_min_stock"],
        add=(
            ofl_staging.add_staging,
            (
                _F("code"),
                _BASE_REQ,
                _F("--component-kind", choices=ofl_staging.COMPONENT_KINDS, **REQ),
                _F("--quantity", type=int, **REQ),
                _F("--reserved-quantity", type=int, **REQ),
                _F("--unit-mass-kg", type=int, **REQ),
                _F("--criticality", choices=ofl_staging.CRITICALITIES, **REQ),
                _F("--min-stock", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BASE_FILTER,
            _F("--status", choices=ofl_staging.STAGING_STATUSES),
            _F("--component-kind", choices=ofl_staging.COMPONENT_KINDS),
            _F("--criticality", choices=ofl_staging.CRITICALITIES),
        ),
        get_one=ofl_staging.get_staging,
        list_fn=ofl_staging.list_staging,
        status=(ofl_staging.set_staging_status, ofl_staging.STAGING_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ofllift",
        "heavy lift",
        "ofl_lift",
        ["code", "base", "asset", "lift_on", "status", "gross_mass_kg", "crane_utilisation_bp"],
        add=(
            ofl_lifts.add_lift,
            (
                _F("code"),
                _BASE_REQ,
                _ASSET_REQ,
                _F("--component-kind", choices=ofl_staging.COMPONENT_KINDS, **REQ),
                _F("--lift-on", **REQ),
                _F("--mass-kg", type=int, **REQ),
                _F("--rigging-kg", type=int, **REQ),
                _F(
                    "--wind-limit-ms",
                    kw="wind_limit_milli_ms",
                    conv=_cf.milli("wind_limit"),
                    **REQ,
                ),
                _F(
                    "--forecast-wind-ms",
                    kw="forecast_wind_milli_ms",
                    conv=_cf.milli("forecast_wind"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BASE_FILTER,
            _ASSET_FILTER,
            _F("--status", choices=ofl_lifts.LIFT_STATUSES),
            _F("--component-kind", choices=ofl_staging.COMPONENT_KINDS),
        ),
        get_one=ofl_lifts.get_lift,
        list_fn=ofl_lifts.list_lifts,
        status=(ofl_lifts.set_lift_status, ofl_lifts.LIFT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "oflmob",
        "mobilisation",
        "ofl_mobilisation",
        ["code", "base", "kind", "status", "starts_on", "ends_on", "budget_cents"],
        add=(
            ofl_mobilisations.add_mobilisation,
            (
                _F("code"),
                _BASE_REQ,
                _F("--kind", choices=ofl_mobilisations.MOBILISATION_KINDS, **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--planned-turbines", type=int, **REQ),
                _F("--technician-count", type=int, **REQ),
                _F("--vessel-days", type=int, **REQ),
                _F(
                    "--helicopter-hours",
                    kw="helicopter_milli_hours",
                    conv=_cf.milli("helicopter_hours"),
                    **REQ,
                ),
                _F("--budget", kw="budget_cents", conv=_cf.money("budget"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _BASE_FILTER,
            _F("--status", choices=ofl_mobilisations.MOBILISATION_STATUSES),
            _F("--kind", choices=ofl_mobilisations.MOBILISATION_KINDS),
        ),
        get_one=ofl_mobilisations.get_mobilisation,
        list_fn=ofl_mobilisations.list_mobilisations,
        status=(
            ofl_mobilisations.set_mobilisation_status,
            ofl_mobilisations.MOBILISATION_STATUSES,
            (_ON,),
        ),
    )
