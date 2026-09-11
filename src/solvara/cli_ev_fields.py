"""CLI for EV fleet charging, vehicle-to-grid and depot energy.

Split from ``cli_ev`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_ev``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import (
    ev_fleet,
    ev_hubs,
    ev_reports,
)
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
energy, milli, or_empty = _cf.energy, _cf.milli, _cf.or_empty
percent, power, price = _cf.percent, _cf.power, _cf.price
lines_report_command = _cf.lines_report_command

_CHARGER: Columns = [
    "code",
    "site",
    "hub",
    "connector_type",
    ("max_power_kw", "max kW"),
    "bidirectional",
    "status",
    "installed_on",
    ("session_count", "sessions"),
    ("energy_delivered_kwh", "delivered kWh"),
    ("open_faults", "open faults"),
]
_VEHICLE: Columns = [
    "code",
    "fleet_name",
    ("battery_capacity_kwh", "battery kWh"),
    ("max_charge_kw", "charge kW"),
    ("max_discharge_kw", "discharge kW"),
    "v2g_capable",
    "connector_type",
    "status",
    ("odometer_km", "odometer km"),
    ("session_count", "sessions"),
    ("v2g_revenue_milli_cents", "v2g milli-cents"),
]
_FAULT: Columns = [
    "code",
    "charger",
    "site",
    "reported_on",
    "severity",
    "status",
    "resolved_on",
    ("downtime_hours", "downtime h"),
    "description",
]
_CHARGER_REQ, _CHARGER_FILTER = _cf.ref_fields("charger")
_VEHICLE_REQ, _VEHICLE_FILTER = _cf.ref_fields("vehicle")


_lifecycle = _cf.status_leaf
_HEALTH: Columns = [
    "code",
    "vehicle",
    "measured_on",
    ("capacity_kwh", "capacity kWh"),
    "soh_bp",
    "cycle_count",
    "status",
    "verified_by",
]
_health_lines = _cf.report_lines(
    "{measured_count}/{vehicle_count} vehicles measured, {below_floor_count} below"
    " {min_soh_bp} bp SoH, {unmeasured_count} unmeasured",
    ("vehicles", ["vehicle", "fleet", "measured_on", "capacity_wh", "soh_bp", "below_floor"]),
)


_aging_lines = _cf.report_lines(
    "{open_count} open faults as of {as_of}; {critical_old_count} critical beyond "
    "{max_age_days} days",
    ("faults", ["fault", "charger", "site", "severity", "status", "reported_on", "age_days"]),
)


_utilisation_lines = _cf.report_lines(
    "{charger_count} chargers, {sessions} sessions, {busy_seconds} busy seconds " "{from}..{to}",
    (
        "chargers",
        [
            "charger",
            "site",
            "status",
            "sessions",
            "busy_seconds",
            "utilisation_bp",
            "downtime_seconds",
            "availability_bp",
            "open_faults",
        ],
    ),
)


def _charger_group(sub: SubParsers) -> None:
    charger = ("ev_charger", _CHARGER)
    fault = ("charger_fault", _FAULT)
    command_group(
        sub,
        "evcharger",
        "EV chargers, faults, utilisation and fault aging",
        (
            _E(
                "add",
                "register a charger at a site (starts commissioning)",
                *charger,
                ev_fleet.add_charger,
                (
                    _cf.CODE_FIELD,
                    _cf.SITE_FIELD,
                    _F("--connector", kw="connector_type", choices=ev_fleet.CONNECTOR_TYPES, **REQ),
                    _F("--max-power-kw", kw="max_power_w", conv=power("max_power"), **REQ),
                    _F("--bidirectional", action="store_true"),
                    _F("--installed-on"),
                    _F("--hub", kw="hub_code"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list chargers with session and fault totals",
                "ev_chargers",
                _CHARGER,
                ev_fleet.list_chargers,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--hub", kw="hub_code"),
                    _F("--status", choices=ev_fleet.CHARGER_STATUSES),
                    _F("--connector", kw="connector_type", choices=ev_fleet.CONNECTOR_TYPES),
                ),
            ),
            _R("show", "show one charger", *charger, ev_fleet.get_charger, (_cf.CODE_FIELD,)),
            _lifecycle(
                "status",
                "commissioning/available/faulted/maintenance/decommissioned",
                "ev_charger",
                ev_fleet.set_charger_status,
                ev_fleet.CHARGER_STATUSES,
            ),
            _E(
                "assign-hub",
                "assign charger to a hub (omit --hub to unassign)",
                *charger,
                ev_hubs.assign_charger,
                (_cf.CODE_FIELD, _F("--hub", kw="hub_code")),
            ),
            _E(
                "fault-add",
                "report a charger fault; charger leaves service",
                *fault,
                ev_fleet.report_fault,
                (
                    _cf.CODE_FIELD,
                    _CHARGER_REQ,
                    _F("--reported-on", **REQ),
                    _F("--severity", choices=ev_fleet.FAULT_SEVERITIES, **REQ),
                    _F("--description", **REQ),
                    _F("--note", conv=or_empty),
                ),
            ),
            _L(
                "fault-list",
                "list charger faults with downtime",
                "charger_faults",
                _FAULT,
                ev_fleet.list_faults,
                (
                    _CHARGER_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=ev_fleet.FAULT_STATUSES),
                    _F("--severity", choices=ev_fleet.FAULT_SEVERITIES),
                ),
            ),
            _R(
                "fault-show",
                "show one charger fault",
                *fault,
                ev_fleet.get_fault,
                (_cf.CODE_FIELD,),
            ),
            _lifecycle(
                "fault-status",
                "open/in_repair/resolved (resolution restores the charger)",
                "charger_fault",
                ev_fleet.set_fault_status,
                ev_fleet.FAULT_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "fault-aging",
                "open fault age; exit 1 on old critical faults",
                "fault_aging",
                ev_reports.fault_aging,
                (
                    _F("--as-of", **REQ),
                    _cf.SITE_FILTER_FIELD,
                    _F("--max-age-days", type=int, default=30),
                ),
                _aging_lines,
                negative="attention",
            ),
            lines_report_command(
                "utilisation",
                "busy time, downtime and availability per charger",
                "charger_utilisation",
                ev_reports.charger_utilisation,
                (
                    _F("--from", dest="from_on", kw="from_on", **REQ),
                    _F("--to", dest="to_on", kw="to_on", **REQ),
                    _cf.SITE_FILTER_FIELD,
                ),
                _utilisation_lines,
            ),
        ),
    )
