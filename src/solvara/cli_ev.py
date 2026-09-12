"""CLI for EV fleet charging, vehicle-to-grid and depot energy."""

from __future__ import annotations  # noqa: I001

from solvara import (
    cli_ev_charge,
    cli_ev_v2g,
    ev_fleet,
    ev_hubs,
    ev_network_reports,
    ev_vehicles,
)
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers, command_group

from solvara.cli_ev_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    FROM_TO_FIELDS as FROM_TO_FIELDS,
    energy as energy,
    milli as milli,
    or_empty as or_empty,
    percent as percent,
    power as power,
    price as price,
    lines_report_command as lines_report_command,
    _CHARGER as _CHARGER,
    _VEHICLE as _VEHICLE,
    _FAULT as _FAULT,
    _CHARGER_REQ as _CHARGER_REQ,
    _CHARGER_FILTER as _CHARGER_FILTER,
    _VEHICLE_REQ as _VEHICLE_REQ,
    _VEHICLE_FILTER as _VEHICLE_FILTER,
    _lifecycle as _lifecycle,
    _HEALTH as _HEALTH,
    _health_lines as _health_lines,
    _aging_lines as _aging_lines,
    _utilisation_lines as _utilisation_lines,
    _charger_group as _charger_group,
)


def _vehicle_group(sub: SubParsers) -> None:
    vehicle = ("ev_vehicle", _VEHICLE)
    command_group(
        sub,
        "evvehicle",
        "EV fleet vehicles and odometer readings",
        (
            _E(
                "add",
                "register a vehicle in a named fleet/depot",
                *vehicle,
                ev_fleet.add_vehicle,
                (
                    _cf.CODE_FIELD,
                    _F("--fleet", kw="fleet_name", **REQ),
                    _F(
                        "--battery-kwh",
                        kw="battery_capacity_wh",
                        conv=energy("battery_capacity"),
                        **REQ,
                    ),
                    _F("--max-charge-kw", kw="max_charge_w", conv=power("max_charge"), **REQ),
                    _F(
                        "--max-discharge-kw",
                        kw="max_discharge_w",
                        conv=_cf.opt(power("max_discharge"), 0),
                    ),
                    _F("--v2g", kw="v2g_capable", action="store_true"),
                    _F(
                        "--connector",
                        kw="connector_type",
                        choices=ev_hubs.CONNECTOR_TYPES,
                    ),
                    _F(
                        "--odometer-km",
                        kw="odometer_milli_km",
                        conv=_cf.opt(milli("odometer"), 0),
                    ),
                    _F("--note", conv=or_empty),
                ),
            ),
            _L(
                "list",
                "list vehicles with charging and v2g totals",
                "ev_vehicles",
                _VEHICLE,
                ev_fleet.list_vehicles,
                (
                    _F("--fleet", kw="fleet_name"),
                    _F("--status", choices=ev_fleet.VEHICLE_STATUSES),
                    _F("--connector", kw="connector_type", choices=ev_hubs.CONNECTOR_TYPES),
                ),
            ),
            _R("show", "show one vehicle", *vehicle, ev_fleet.get_vehicle, (_cf.CODE_FIELD,)),
            _lifecycle(
                "status",
                "active/maintenance/retired",
                "ev_vehicle",
                ev_fleet.set_vehicle_status,
                ev_fleet.VEHICLE_STATUSES,
            ),
            _E(
                "health-add",
                "record a battery-health capacity reading",
                "battery_health",
                _HEALTH,
                ev_vehicles.add_health,
                (
                    _cf.CODE_FIELD,
                    _VEHICLE_REQ,
                    _F("--measured-on", **REQ),
                    _F("--capacity-kwh", kw="capacity_wh", conv=energy("capacity"), **REQ),
                    _F("--cycles", kw="cycle_count", type=int, default=0),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "health-list",
                "list battery-health readings with state of health",
                "battery_health",
                _HEALTH,
                ev_vehicles.list_health,
                (
                    _VEHICLE_FILTER,
                    _F("--status", choices=ev_vehicles.HEALTH_STATUSES),
                ),
            ),
            _R(
                "health-show",
                "show one battery-health reading",
                "battery_health",
                _HEALTH,
                ev_vehicles.get_health,
                (_cf.CODE_FIELD,),
            ),
            _E(
                "health-status",
                "recorded/verified/void (verification second-person)",
                "battery_health",
                _HEALTH,
                ev_vehicles.set_health_status,
                (
                    _cf.CODE_FIELD,
                    _F("status", choices=ev_vehicles.HEALTH_STATUSES),
                    _cf.ON_FIELD,
                ),
            ),
            lines_report_command(
                "health-report",
                "latest verified SoH per vehicle; exit 1 below the floor",
                "battery_health_report",
                ev_network_reports.battery_health_report,
                (
                    _F("--fleet", kw="fleet_name"),
                    _VEHICLE_FILTER,
                    _F(
                        "--min-soh-percent",
                        kw="min_soh_bp",
                        conv=_cf.opt(percent("min_soh"), 8_000),
                    ),
                ),
                _health_lines,
                negative="attention",
            ),
            _E(
                "odometer",
                "record an odometer reading (never backwards)",
                *vehicle,
                ev_fleet.record_odometer,
                (
                    _cf.CODE_FIELD,
                    _F(
                        "--odometer-km",
                        kw="odometer_milli_km",
                        conv=milli("odometer"),
                        **REQ,
                    ),
                ),
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _charger_group(sub)
    _vehicle_group(sub)
    cli_ev_charge.register_charge(sub)
    cli_ev_v2g.register_v2g(sub)
