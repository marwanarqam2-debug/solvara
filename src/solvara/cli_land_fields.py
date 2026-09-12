"""CLI for land parcels, habitats, surveys, works and grazing.

Split from ``cli_land`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_land``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import land, land_reports
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
milli, money, opt, or_empty, percent = _cf.milli, _cf.money, _cf.opt, _cf.or_empty, _cf.percent
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_PARCEL: Columns = [
    "code",
    "site",
    ("area_ha", "area ha"),
    "current_use",
    "land_grade",
    "acquired_on",
    "status",
    "habitat_count",
    "net_gain_bp",
    "latest_survey_on",
]
_HABITAT: Columns = [
    "code",
    "parcel",
    "site",
    "habitat_type",
    ("baseline_units", "baseline"),
    ("current_units", "current"),
    ("target_units", "target"),
    "net_gain_bp",
    "progress_bp",
    "condition",
    "status",
]
_SURVEY: Columns = [
    "code",
    "parcel",
    "site",
    "survey_on",
    "surveyor",
    "species_count",
    "method",
    "status",
    "verified_by",
]
_WORK: Columns = [
    "code",
    "parcel",
    "site",
    "work_type",
    "planned_on",
    "completed_on",
    "contractor",
    "cost",
    "status",
]
_PARCEL_REQ, _PARCEL_FILTER = _cf.ref_fields("parcel")
_CURRENT_UNITS = _F(
    "--current-units", kw="current_units_milli", conv=opt(milli("current_units"), None)
)
_CONDITION = _F("--condition", choices=land.HABITAT_CONDITIONS)


_register_lines = _cf.report_lines(
    "{parcel_count} parcels totalling {total_area_ha} ha ({habitat_area_milli_ha} milli-ha "
    "habitat/grazing)",
    ("by_use", ["current_use", "parcel_count", "area_ha", "share_bp"]),
    (
        "parcels",
        ["parcel", "site", "area_ha", "current_use", "land_grade", "status", "net_gain_bp"],
    ),
)


_net_gain_lines = _cf.report_lines(
    "net gain {net_gain_bp} bp against {required_gain_bp} bp required; "
    "{below_required_count} of {site_count} sites below",
    (
        "sites",
        [
            "site",
            "baseline_units",
            "current_units",
            "target_units",
            "net_gain_bp",
            "target_gain_bp",
            "meets_required",
            "failed_count",
        ],
    ),
)


_recency_lines = _cf.report_lines(
    "{stale_count} of {parcel_count} parcels stale at {months} months as of {as_of}; "
    "{never_surveyed_count} never surveyed",
    ("parcels", ["parcel", "site", "latest_survey_on", "due_on", "months_since_evidence", "stale"]),
)


def _parcel_group(sub: SubParsers) -> None:
    unit = ("parcel", _PARCEL)
    command_group(
        sub,
        "parcel",
        "land parcel register and lifecycle",
        (
            _E(
                "add",
                "register a land parcel at a site",
                *unit,
                land.add_parcel,
                (
                    _F("code"),
                    _cf.SITE_FIELD,
                    _F("--area-ha", kw="area_milli_ha", conv=milli("area_ha"), **REQ),
                    _F("--use", kw="current_use", choices=land.PARCEL_USES, **REQ),
                    _F("--land-grade", choices=land.LAND_GRADES, **REQ),
                    _F("--acquired-on", **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list land parcels with habitat and survey rollups",
                "parcels",
                _PARCEL,
                land.list_parcels,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=land.PARCEL_STATUSES),
                    _F("--use", kw="current_use", choices=land.PARCEL_USES),
                    _F("--land-grade", choices=land.LAND_GRADES),
                ),
            ),
            _R("show", "show one land parcel", *unit, land.get_parcel, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "acquired/managed/restoration/returned",
                "parcel",
                land.set_parcel_status,
                land.PARCEL_STATUSES,
            ),
            lines_report_command(
                "register",
                "parcel register with use/status/grade area breakdown",
                "parcel_register",
                land_reports.parcel_register,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=land.PARCEL_STATUSES),
                    _F("--use", kw="current_use", choices=land.PARCEL_USES),
                ),
                _register_lines,
            ),
        ),
    )
