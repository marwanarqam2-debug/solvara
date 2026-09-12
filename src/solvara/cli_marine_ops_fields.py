"""CLI for marine port calls, permits, incidents, fuel and ops reporting.

Split from ``cli_marine_ops`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_marine_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import marine_ops
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_marine import _VESSEL_FILTER, _VESSEL_REQ

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, opt, or_empty = _cf.milli, _cf.opt, _cf.or_empty
lines_report_command = _cf.lines_report_command

_PORT: Columns = [
    "code",
    "vessel",
    "port_name",
    "berth",
    "purpose",
    "eta_at",
    "etd_at",
    "cargo_total_kg",
    ("fuel_bunkered_l", "bunkered l"),
    "status",
    "turnaround_minutes",
]
_PERMIT: Columns = [
    "code",
    "site",
    "vessel",
    "permit_kind",
    "authority",
    "reference",
    "valid_from",
    "valid_to",
    "status",
    "approved_by",
]
_INCIDENT: Columns = [
    "code",
    "vessel",
    "incident_kind",
    "severity",
    "occurred_at",
    "persons_involved",
    ("lost_time_hours", "lost h"),
    "status",
]
_FUEL: Columns = [
    "code",
    "vessel",
    "recorded_on",
    "fuel_kind",
    ("quantity_l", "litres"),
    ("distance_nm", "nm"),
    "co2_kg",
    "co2_grams_per_nm",
    "status",
]


_permit_lines = _cf.report_lines(
    "{active_count} active marine permits as of {as_of}; {expiring_count} expiring within "
    "{within_days} days, {lapsed_count} lapsed",
    (
        "permits",
        ["code", "site", "vessel", "permit_kind", "valid_to", "days_remaining", "expiry_state"],
    ),
)


_incident_lines = _cf.report_lines(
    "{incident_count} marine incidents ({near_miss_count} near misses, {near_miss_share_bp} "
    "bp); {open_count} open, {open_critical_count} open critical",
    ("incidents", ["code", "vessel", "incident_kind", "severity", "occurred_at", "status"]),
)


_emissions_lines = _cf.report_lines(
    "{verified_logs} verified fuel logs; {quantity_milli_l} milli-litres, {co2_kg} kg CO2 "
    "({co2_grams_per_nm} g/nm); {unverified_logs} unverified",
    (
        "by_vessel",
        ["vessel", "logs", "quantity_milli_l", "distance_milli_nm", "co2_kg", "co2_grams_per_nm"],
    ),
)


_ops_lines = _cf.report_lines(
    "marine ops as of {as_of}: {vessel_count} vessels, {total_pob} POB, {go_count} go /"
    " {no_go_count} no-go windows, {open_incidents} open incidents"
    " ({open_critical_incidents} critical), {co2_kg} kg CO2 verified",
    extra=lambda report: [f"issues: {', '.join(report['issues'])}"] if report["issues"] else [],
)


def _port_group(sub: SubParsers) -> None:
    unit = ("marine_port_call", _PORT)
    command_group(
        sub,
        "portcall",
        "port logistics: berthing, cargo, bunkering, turnaround",
        (
            _E(
                "add",
                "schedule a port call at a named berth",
                *unit,
                marine_ops.add_port_call,
                (
                    _F("code"),
                    _VESSEL_REQ,
                    _F("--port", kw="port_name", **REQ),
                    _F("--berth", **REQ),
                    _F("--purpose", choices=marine_ops.PORT_PURPOSES, **REQ),
                    _F("--eta-at", **REQ),
                    _F("--etd-at", **REQ),
                    _F("--cargo-on-kg", type=int, default=0),
                    _F("--cargo-off-kg", type=int, default=0),
                    _F(
                        "--fuel-bunkered-l",
                        kw="fuel_bunkered_milli_l",
                        conv=opt(milli("fuel_bunkered_l"), 0),
                    ),
                    _F("--waste-off-kg", type=int, default=0),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list port calls with turnaround",
                "marine_port_calls",
                _PORT,
                marine_ops.list_port_calls,
                (
                    _VESSEL_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=marine_ops.PORT_STATUSES),
                    _F("--purpose", choices=marine_ops.PORT_PURPOSES),
                    _F("--port", kw="port_name"),
                ),
            ),
            _R("show", "show one port call", *unit, marine_ops.get_port_call, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "scheduled/berthed/departed/cancelled",
                "marine_port_call",
                marine_ops.set_port_call_status,
                marine_ops.PORT_STATUSES,
                (_F("--at"),),
            ),
        ),
    )
