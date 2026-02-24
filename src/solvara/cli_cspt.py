"""CLI for CSP tower receiver operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import cspt_calibrations, cspt_checks, cspt_reports, cspt_towers
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_FIELD_REQ, _FIELD_FILTER = _cf.ref_fields("field")
_RECEIVER_REQ, _RECEIVER_FILTER = _cf.ref_fields("receiver")
_TOWER_REQ, _TOWER_FILTER = _cf.ref_fields("tower")

_report_lines = _cf.report_lines(
    "{tower_count} csp towers ({active_count} active) as of {as_of}: "
    "{concern_count} with concerns, "
    "{unverified_record_count} unverified records",
    (
        "towers",
        [
            "tower",
            "plant",
            "receiver",
            "status",
            "calibrated_bp",
            "stress_next_due_on",
            "flux_expires_on",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "csptower",
        "csp tower",
        "cspt_tower",
        ["code", "plant", "receiver", "status", "calibrated_bp", "flux_expires_on"],
        add=(
            cspt_towers.add_tower,
            (
                _F("code"),
                _PLANT_REQ,
                _FIELD_REQ,
                _RECEIVER_REQ,
                _F("--commissioned-on", **REQ),
                _F("--height-m", conv=int, **REQ),
                _F("--receiver-elevation-m", conv=int, **REQ),
                _F("--aim-point-count", conv=int, **REQ),
                _F("--design-flux-kw-m2", conv=int, **REQ),
                _F("--max-flux-kw-m2", conv=int, **REQ),
                _F("--calibration-interval-days", conv=_cf.opt(int, 180)),
                _F("--stress-interval-days", conv=_cf.opt(int, 365)),
                _NOTE,
            ),
        ),
        list_filters=(
            _PLANT_FILTER,
            _FIELD_FILTER,
            _RECEIVER_FILTER,
            _F("--status", choices=cspt_towers.TOWER_STATUSES),
        ),
        get_one=cspt_towers.get_tower,
        list_fn=cspt_towers.list_towers,
        status=(cspt_towers.set_tower_status, cspt_towers.TOWER_STATUSES, (_ON,)),
        extra=(
            _cf.lines_report_command(
                "report",
                "calibration, stress and flux concerns",
                "cspt_tower_report",
                cspt_reports.tower_report,
                (
                    _F("--status", choices=cspt_towers.TOWER_STATUSES),
                    _F("--as-of"),
                ),
                _report_lines,
                negative="has_cspt_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "csptcalib",
        "heliostat calibration",
        "cspt_calibration",
        ["code", "tower", "heliostat_ref", "method", "result", "status", "expires_on"],
        add=(
            cspt_calibrations.add_calibration,
            (
                _F("code"),
                _TOWER_REQ,
                _F("--heliostat-ref", **REQ),
                _F("--method", choices=cspt_calibrations.METHODS, **REQ),
                _F("--calibrated-on", **REQ),
                _F("--azimuth-error-mdeg", conv=int, **REQ),
                _F("--elevation-error-mdeg", conv=int, **REQ),
                _F("--correction-bp", conv=int, **REQ),
                _F("--result", choices=cspt_calibrations.RESULTS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TOWER_FILTER,
            _F("--method", choices=cspt_calibrations.METHODS),
            _F("--result", choices=cspt_calibrations.RESULTS),
            _F("--status", choices=cspt_calibrations.CALIBRATION_STATUSES),
        ),
        get_one=cspt_calibrations.get_calibration,
        list_fn=cspt_calibrations.list_calibrations,
        status=(
            cspt_calibrations.set_calibration_status,
            cspt_calibrations.CALIBRATION_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "csptstress",
        "receiver stress check",
        "cspt_stress_check",
        ["code", "tower", "panel_ref", "method", "result", "status", "next_due_on"],
        add=(
            cspt_checks.add_stress,
            (
                _F("code"),
                _TOWER_REQ,
                _F("--panel-ref", **REQ),
                _F("--method", choices=cspt_checks.STRESS_METHODS, **REQ),
                _F("--checked-on", **REQ),
                _F("--peak-temp-tenths-c", conv=int, **REQ),
                _F("--delta-temp-tenths-c", conv=int, **REQ),
                _F("--strain-micro", conv=int, **REQ),
                _F("--allowable-strain-micro", conv=int, **REQ),
                _F("--cycle-count", conv=_cf.opt(int, 0)),
                _F("--result", choices=cspt_checks.RESULTS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TOWER_FILTER,
            _F("--method", choices=cspt_checks.STRESS_METHODS),
            _F("--result", choices=cspt_checks.RESULTS),
            _F("--status", choices=cspt_checks.CHECK_STATUSES),
        ),
        get_one=cspt_checks.get_stress,
        list_fn=cspt_checks.list_stress,
        status=(cspt_checks.set_stress_status, cspt_checks.CHECK_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "csptflux",
        "flux map",
        "cspt_flux_map",
        ["code", "tower", "status", "result", "peak_flux_kw_m2", "expires_on"],
        add=(
            cspt_checks.add_flux,
            (
                _F("code"),
                _TOWER_REQ,
                _F("--mapped-on", **REQ),
                _F("--dni-w-m2", conv=int, **REQ),
                _F("--peak-flux-kw-m2", conv=int, **REQ),
                _F("--mean-flux-kw-m2", conv=int, **REQ),
                _F("--uniformity-bp", conv=int, **REQ),
                _F("--spillage-bp", conv=int, **REQ),
                _F("--aim-points-used", conv=int, **REQ),
                _F("--result", choices=cspt_checks.RESULTS, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _TOWER_FILTER,
            _F("--result", choices=cspt_checks.RESULTS),
            _F("--status", choices=cspt_checks.CHECK_STATUSES),
        ),
        get_one=cspt_checks.get_flux,
        list_fn=cspt_checks.list_flux,
        status=(cspt_checks.set_flux_status, cspt_checks.CHECK_STATUSES, (_ON,)),
    )
