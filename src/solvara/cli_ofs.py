"""CLI for offshore foundation scour protection operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    ofs_cables,
    ofs_foundations,
    ofs_reports,
    ofs_rock,
    ofs_surveys,
)
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_FOUNDATION_REQ, _FOUNDATION_FILTER = _cf.ref_fields("foundation")

_report_lines = _cf.report_lines(
    "{foundation_count} offshore foundations ({active_count} active) "
    "as of {as_of}: {concern_count} with concerns, "
    "{verified_survey_count} verified surveys, "
    "{unverified_survey_count} unverified, "
    "{rock_kg_total} kg of rock placed, "
    "{placing_count} placements under way",
    (
        "foundations",
        [
            "foundation",
            "site",
            "kind",
            "status",
            "latest_scour_milli_m",
            "severity",
            "latest_coverage_bp",
            "survey_age_days",
            "rock_kg_total",
            "verified_cables",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "ofsfdn",
        "offshore foundation",
        "ofs_foundation",
        ["code", "site", "turbine_ref", "kind", "status", "surveys"],
        add=(
            ofs_foundations.add_foundation,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--turbine-ref", **REQ),
                _F("--kind", choices=ofs_foundations.FOUNDATION_KINDS, **REQ),
                _F("--installed-on", **REQ),
                _F("--water-depth-milli-m", conv=int, **REQ),
                _F("--pile-diameter-milli-m", conv=int, **REQ),
                _F("--embedment-milli-m", conv=int, **REQ),
                _F("--design-scour-milli-m", conv=int, **REQ),
                _F("--protection-radius-milli-m", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--kind", choices=ofs_foundations.FOUNDATION_KINDS),
            _F("--status", choices=ofs_foundations.FOUNDATION_STATUSES),
            _F("--turbine-ref"),
        ),
        get_one=ofs_foundations.get_foundation,
        list_fn=ofs_foundations.list_foundations,
        status=(
            ofs_foundations.set_foundation_status,
            ofs_foundations.FOUNDATION_STATUSES,
            (_ON,),
        ),
        extra=(
            _cf.lines_report_command(
                "report",
                "scour severity, coverage and survey concerns",
                "ofs_foundation_report",
                ofs_reports.foundation_report,
                (
                    _F("--kind", choices=ofs_foundations.FOUNDATION_KINDS),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_ofs_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ofssurvey",
        "scour survey",
        "ofs_survey",
        ["code", "foundation", "kind", "status", "severity"],
        add=(
            ofs_surveys.add_survey,
            (
                _F("code"),
                _FOUNDATION_REQ,
                _F("--kind", choices=ofs_surveys.SURVEY_KINDS, **REQ),
                _F("--surveyed-on", **REQ),
                _F("--max-scour-milli-m", conv=int, **REQ),
                _F("--scour-extent-milli-m", conv=int, **REQ),
                _F("--exposed-milli-m", conv=int, **REQ),
                _F("--coverage-bp", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _FOUNDATION_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--kind", choices=ofs_surveys.SURVEY_KINDS),
            _F("--status", choices=ofs_surveys.SURVEY_STATUSES),
        ),
        get_one=ofs_surveys.get_survey,
        list_fn=ofs_surveys.list_surveys,
        status=(
            ofs_surveys.set_survey_status,
            ofs_surveys.SURVEY_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ofsrock",
        "rock placement",
        "ofs_rock_placement",
        ["code", "foundation", "status", "scheduled_on", "mass_kg"],
        add=(
            ofs_rock.add_placement,
            (
                _F("code"),
                _FOUNDATION_REQ,
                _F("--scheduled-on", **REQ),
                _F("--vessel-ref", **REQ),
                _F("--d50-milli-m", conv=int, **REQ),
                _F("--mass-kg", conv=int, **REQ),
                _F("--area-milli-m2", conv=int, **REQ),
                _F("--layer-milli-m", conv=int, **REQ),
                _F("--current-milli-m-s", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _FOUNDATION_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=ofs_rock.PLACEMENT_STATUSES),
            _F("--vessel-ref"),
        ),
        get_one=ofs_rock.get_placement,
        list_fn=ofs_rock.list_placements,
        status=(
            ofs_rock.set_placement_status,
            ofs_rock.PLACEMENT_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "ofscable",
        "cable protection",
        "ofs_cable_protection",
        ["code", "foundation", "cable_ref", "kind", "status"],
        add=(
            ofs_cables.add_cable,
            (
                _F("code"),
                _FOUNDATION_REQ,
                _F("--cable-ref", **REQ),
                _F("--kind", choices=ofs_cables.CABLE_KINDS, **REQ),
                _F("--length-milli-m", conv=int, **REQ),
                _F("--burial-milli-m", conv=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _FOUNDATION_FILTER,
            _cf.SITE_FILTER_FIELD,
            _F("--kind", choices=ofs_cables.CABLE_KINDS),
            _F("--status", choices=ofs_cables.CABLE_STATUSES),
            _F("--cable-ref"),
        ),
        get_one=ofs_cables.get_cable,
        list_fn=ofs_cables.list_cables,
        status=(
            ofs_cables.set_cable_status,
            ofs_cables.CABLE_STATUSES,
            (_ON,),
        ),
    )
