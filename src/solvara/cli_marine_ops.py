"""CLI for marine port calls, permits, incidents, fuel and ops reporting.

Split from ``cli_marine`` (vessels, charters, weather windows,
transfers) at the operations seam; shared field specs are imported
from there so the two halves present identically.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import marine_ops, marine_reports, marine_safety
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_marine import _CODE_ONLY, _NOTE, _ON, _SITE_FILTER, _VESSEL_FILTER, _VESSEL_REQ
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
milli, opt, or_empty = _cf.milli, _cf.opt, _cf.or_empty
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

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
_FROM_TO = (
    _F("--from", dest="from_on", kw="from_on"),
    _F("--to", dest="to_on", kw="to_on"),
)


def _permit_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['active_count']} active marine permits as of {report['as_of']};"
        f" {report['expiring_count']} expiring within {report['within_days']} days,"
        f" {report['lapsed_count']} lapsed",
        (
            list(report["permits"]),
            ["code", "site", "vessel", "permit_kind", "valid_to", "days_remaining", "expiry_state"],
        ),
    )


def _incident_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['incident_count']} marine incidents"
        f" ({report['near_miss_count']} near misses,"
        f" {report['near_miss_share_bp']} bp); {report['open_count']} open,"
        f" {report['open_critical_count']} open critical",
        (
            list(report["incidents"]),
            ["code", "vessel", "incident_kind", "severity", "occurred_at", "status"],
        ),
    )


def _emissions_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['verified_logs']} verified fuel logs;"
        f" {report['quantity_milli_l']} milli-litres,"
        f" {report['co2_kg']} kg CO2 ({report['co2_grams_per_nm']} g/nm);"
        f" {report['unverified_logs']} unverified",
        (
            list(report["by_vessel"]),
            [
                "vessel",
                "logs",
                "quantity_milli_l",
                "distance_milli_nm",
                "co2_kg",
                "co2_grams_per_nm",
            ],
        ),
    )


def _ops_lines(report: Payload) -> list[str]:
    lines = [
        f"marine ops as of {report['as_of']}: {report['vessel_count']} vessels,"
        f" {report['total_pob']} POB, {report['go_count']} go /"
        f" {report['no_go_count']} no-go windows,"
        f" {report['open_incidents']} open incidents"
        f" ({report['open_critical_incidents']} critical),"
        f" {report['co2_kg']} kg CO2 verified"
    ]
    if report["issues"]:
        lines.append(f"issues: {', '.join(report['issues'])}")
    return lines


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
                    _NOTE,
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
                    _SITE_FILTER,
                    _F("--status", choices=marine_ops.PORT_STATUSES),
                    _F("--purpose", choices=marine_ops.PORT_PURPOSES),
                    _F("--port", kw="port_name"),
                ),
            ),
            _R("show", "show one port call", *unit, marine_ops.get_port_call, _CODE_ONLY),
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


def _permit_group(sub: SubParsers) -> None:
    unit = ("marine_permit", _PERMIT)
    command_group(
        sub,
        "marinepermit",
        "marine activity permits by site and vessel scope",
        (
            _E(
                "add",
                "draft a marine permit under an authority reference",
                *unit,
                marine_ops.add_permit,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _VESSEL_FILTER,
                    _F("--kind", kw="permit_kind", choices=marine_ops.PERMIT_KINDS, **REQ),
                    _F("--authority", **REQ),
                    _F("--reference", **REQ),
                    _F("--valid-from", **REQ),
                    _F("--valid-to", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list marine permits with validity",
                "marine_permits",
                _PERMIT,
                marine_ops.list_permits,
                (
                    _SITE_FILTER,
                    _VESSEL_FILTER,
                    _F("--status", choices=marine_ops.PERMIT_STATUSES),
                    _F("--kind", kw="permit_kind", choices=marine_ops.PERMIT_KINDS),
                ),
            ),
            _R("show", "show one marine permit", *unit, marine_ops.get_permit, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "draft/active (second person)/suspended/expired/revoked",
                "marine_permit",
                marine_ops.set_permit_status,
                marine_ops.PERMIT_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "report",
                "active permits expiring soon or lapsed",
                "marine_permit_report",
                marine_reports.permit_report,
                (_F("--as-of", **REQ), _F("--within-days", type=int, default=30), _SITE_FILTER),
                _permit_lines,
                negative="has_expiry_risk",
            ),
        ),
    )


def _incident_group(sub: SubParsers) -> None:
    unit = ("marine_incident", _INCIDENT)
    command_group(
        sub,
        "marineincident",
        "incidents and near misses at sea",
        (
            _E(
                "add",
                "report an incident or near miss against a vessel",
                *unit,
                marine_safety.add_incident,
                (
                    _F("code"),
                    _VESSEL_REQ,
                    _F("--kind", kw="incident_kind", choices=marine_safety.INCIDENT_KINDS, **REQ),
                    _F("--severity", choices=marine_safety.SEVERITIES, **REQ),
                    _F("--occurred-at", **REQ),
                    _F("--description", **REQ),
                    _F("--persons-involved", type=int, default=0),
                    _F(
                        "--lost-time-hours",
                        kw="lost_time_milli_hours",
                        conv=opt(milli("lost_time_hours"), 0),
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list marine incidents and near misses",
                "marine_incidents",
                _INCIDENT,
                marine_safety.list_incidents,
                (
                    _VESSEL_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=marine_safety.INCIDENT_STATUSES),
                    _F("--kind", kw="incident_kind", choices=marine_safety.INCIDENT_KINDS),
                    _F("--severity", choices=marine_safety.SEVERITIES),
                ),
            ),
            _R("show", "show one marine incident", *unit, marine_safety.get_incident, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "reported/investigating/root_cause/closed (second person)",
                "marine_incident",
                marine_safety.set_incident_status,
                marine_safety.INCIDENT_STATUSES,
                (
                    _ON,
                    _F("--root-cause", conv=or_empty),
                    _F("--corrective-action", conv=or_empty),
                ),
            ),
            lines_report_command(
                "report",
                "incident and near-miss summary by kind",
                "marine_incident_report",
                marine_reports.incident_report,
                (_SITE_FILTER, _VESSEL_FILTER, *_FROM_TO),
                _incident_lines,
                negative="has_open_critical",
            ),
        ),
    )


def _fuel_group(sub: SubParsers) -> None:
    unit = ("marine_fuel_log", _FUEL)
    command_group(
        sub,
        "fuellog",
        "vessel fuel consumption and CO2 emissions",
        (
            _E(
                "add",
                "record one day's fuel burn, distance and hours",
                *unit,
                marine_safety.add_fuel,
                (
                    _F("code"),
                    _VESSEL_REQ,
                    _F("--recorded-on", **REQ),
                    _F("--fuel-kind", choices=marine_safety.FUEL_KINDS, **REQ),
                    _F("--quantity-l", kw="quantity_milli_l", conv=milli("quantity_l"), **REQ),
                    _F("--distance-nm", kw="distance_milli_nm", conv=milli("distance_nm"), **REQ),
                    _F(
                        "--operating-hours",
                        kw="operating_milli_hours",
                        conv=milli("operating_hours"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list fuel logs with derived CO2",
                "marine_fuel_logs",
                _FUEL,
                marine_safety.list_fuel,
                (
                    _VESSEL_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=marine_safety.FUEL_STATUSES),
                    _F("--fuel-kind", choices=marine_safety.FUEL_KINDS),
                ),
            ),
            _R("show", "show one fuel log", *unit, marine_safety.get_fuel, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "marine_fuel_log",
                marine_safety.set_fuel_status,
                marine_safety.FUEL_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "emissions",
                "verified fuel burn and CO2 by vessel and fuel",
                "marine_emissions_report",
                marine_reports.emissions_report,
                (_SITE_FILTER, _VESSEL_FILTER, *_FROM_TO),
                _emissions_lines,
                negative="has_unverified",
            ),
        ),
    )


def _ops_group(sub: SubParsers) -> None:
    command_group(
        sub,
        "marineops",
        "offshore marine operations overview",
        (
            lines_report_command(
                "report",
                "fleet, POB, charters, windows, incidents, permits, emissions",
                "marine_ops_report",
                marine_reports.ops_report,
                (_F("--as-of", **REQ), _SITE_FILTER),
                _ops_lines,
                negative="has_issues",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _port_group(sub)
    _permit_group(sub)
    _incident_group(sub)
    _fuel_group(sub)
    _ops_group(sub)
