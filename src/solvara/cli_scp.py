"""CLI for solar canopy parking operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import scp_bays, scp_canopies, scp_inspections, scp_reports, scp_sessions
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_CANOPY_REQ, _CANOPY_FILTER = _cf.ref_fields("canopy")
_BAY_REQ, _BAY_FILTER = _cf.ref_fields("bay")

_report_lines = _cf.report_lines(
    "{canopy_count} solar canopies ({active_count} active) as of "
    "{as_of}: {concern_count} with concerns, {available_bays} bays "
    "available, solar {solar_wh} Wh of {energy_wh} Wh charged",
    (
        "canopies",
        [
            "canopy",
            "site",
            "status",
            "available_bays",
            "occupancy_bp",
            "solar_share_bp",
            "concern",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "scpcanopy",
        "solar canopy",
        "scp_canopy",
        ["code", "site", "structure", "status", "bay_capacity", "capacity_kw"],
        add=(
            scp_canopies.add_canopy,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--name", **REQ),
                _F("--structure", choices=scp_canopies.STRUCTURES, **REQ),
                _F("--bay-capacity", type=int, **REQ),
                _F("--canopy-area-m2", type=int, **REQ),
                _F(
                    "--capacity-kw",
                    kw="capacity_w",
                    conv=_cf.power("capacity"),
                    **REQ,
                ),
                _F(
                    "--clearance-m",
                    kw="clearance_milli_m",
                    conv=_cf.milli("clearance"),
                    **REQ,
                ),
                _F("--tilt-deg", kw="tilt_milli_deg", conv=_cf.milli("tilt"), **REQ),
                _F(
                    "--azimuth-deg",
                    kw="azimuth_milli_deg",
                    conv=_cf.milli("azimuth"),
                    **REQ,
                ),
                _F("--snow-load-pa", type=int, **REQ),
                _F("--wind-load-pa", type=int, **REQ),
                _F("--drainage", choices=scp_canopies.DRAINAGES, **REQ),
                _F("--commissioned-on"),
                _NOTE,
            ),
        ),
        list_filters=(
            _cf.SITE_FILTER_FIELD,
            _F("--status", choices=scp_canopies.CANOPY_STATUSES),
            _F("--structure", choices=scp_canopies.STRUCTURES),
            _F("--drainage", choices=scp_canopies.DRAINAGES),
        ),
        get_one=scp_canopies.get_canopy,
        list_fn=scp_canopies.list_canopies,
        status=(scp_canopies.set_canopy_status, scp_canopies.CANOPY_STATUSES, ()),
        list_key="scp_canopies",
        extra=(
            _cf.lines_report_command(
                "report",
                "bays, occupancy, solar share and inspection concerns",
                "scp_canopy_report",
                scp_reports.canopy_report,
                (_cf.SITE_FILTER_FIELD, _F("--as-of")),
                _report_lines,
                negative="has_scp_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "scpbay",
        "parking bay",
        "scp_bay",
        ["code", "canopy", "bay_number", "kind", "status", "charger_power_kw"],
        add=(
            scp_bays.add_bay,
            (
                _F("code"),
                _CANOPY_REQ,
                _F("--bay-number", type=int, **REQ),
                _F("--kind", choices=scp_bays.BAY_KINDS, **REQ),
                _F("--width-m", kw="width_milli_m", conv=_cf.milli("width"), **REQ),
                _F("--length-m", kw="length_milli_m", conv=_cf.milli("length"), **REQ),
                _F(
                    "--charger-power-kw",
                    kw="charger_power_w",
                    conv=_cf.opt(_cf.power("charger_power"), 0),
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CANOPY_FILTER,
            _F("--status", choices=scp_bays.BAY_STATUSES),
            _F("--kind", choices=scp_bays.BAY_KINDS),
        ),
        get_one=scp_bays.get_bay,
        list_fn=scp_bays.list_bays,
        status=(scp_bays.set_bay_status, scp_bays.BAY_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "scpsession",
        "parking session",
        "scp_session",
        ["code", "bay", "canopy", "vehicle_kind", "status", "energy_kwh", "fee"],
        add=(
            scp_sessions.add_session,
            (
                _F("code"),
                _BAY_REQ,
                _F("--vehicle-kind", choices=scp_sessions.VEHICLE_KINDS, **REQ),
                _F("--occurred-on", **REQ),
                _F(
                    "--duration-hours",
                    kw="duration_milli_hours",
                    conv=_cf.milli("duration"),
                    **REQ,
                ),
                _F(
                    "--energy-kwh",
                    kw="energy_wh",
                    conv=_cf.opt(_cf.energy("energy"), 0),
                ),
                _F(
                    "--solar-kwh",
                    kw="solar_wh",
                    conv=_cf.opt(_cf.energy("solar"), 0),
                ),
                _F("--fee-usd", kw="fee_cents", conv=_cf.opt(_cf.money("fee"), 0)),
                _NOTE,
            ),
        ),
        list_filters=(
            _BAY_FILTER,
            _CANOPY_FILTER,
            _F("--status", choices=scp_sessions.SESSION_STATUSES),
            _F("--vehicle-kind", choices=scp_sessions.VEHICLE_KINDS),
        ),
        get_one=scp_sessions.get_session,
        list_fn=scp_sessions.list_sessions,
        status=(
            scp_sessions.set_session_status,
            scp_sessions.SESSION_STATUSES,
            (_ON,),
        ),
    )
    _cf.register_group(
        sub,
        "scpinsp",
        "canopy inspection",
        "scp_inspection",
        ["code", "canopy", "kind", "result", "status", "next_due_on"],
        add=(
            scp_inspections.add_inspection,
            (
                _F("code"),
                _CANOPY_REQ,
                _F("--kind", choices=scp_inspections.INSPECTION_KINDS, **REQ),
                _F("--method", choices=scp_inspections.INSPECTION_METHODS, **REQ),
                _F("--result", choices=scp_inspections.INSPECTION_RESULTS, **REQ),
                _F("--inspected-on", **REQ),
                _F("--next-due-on", **REQ),
                _F(
                    "--deflection-mm",
                    kw="deflection_milli_mm",
                    conv=_cf.milli("deflection"),
                    **REQ,
                ),
                _F(
                    "--ponding-m",
                    kw="ponding_milli_m",
                    conv=_cf.milli("ponding"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CANOPY_FILTER,
            _F("--status", choices=scp_inspections.INSPECTION_STATUSES),
            _F("--kind", choices=scp_inspections.INSPECTION_KINDS),
            _F("--result", choices=scp_inspections.INSPECTION_RESULTS),
        ),
        get_one=scp_inspections.get_inspection,
        list_fn=scp_inspections.list_inspections,
        status=(
            scp_inspections.set_inspection_status,
            scp_inspections.INSPECTION_STATUSES,
            (_ON,),
        ),
    )
