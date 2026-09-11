"""CLI for cleaning robots/campaigns and tracker fleets/stow events.

Split from ``cli_soiling_ops`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_soiling_ops``, which
import surface.
"""

from __future__ import annotations

from solvara import cleaning
from solvara import cli_fields as _cf
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, money, opt, power, price, tenths = (
    _cf.energy,
    _cf.milli,
    _cf.money,
    _cf.opt,
    _cf.power,
    _cf.price,
    _cf.tenths,
)
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_ROBOT: Columns = [
    "code",
    "site",
    "kind",
    ("coverage_ha_day", "ha/day"),
    ("water_tank_l", "tank L"),
    ("energy_per_ha_kwh", "kWh/ha"),
    "status",
    "open_campaigns",
    ("cleaned_area_ha", "cleaned ha"),
]
_CAMPAIGN: Columns = [
    "code",
    "site",
    "robot",
    "method",
    ("planned_area_ha", "planned ha"),
    "starts_on",
    "ends_on",
    "status",
    ("cleaned_area_ha", "cleaned ha"),
    ("water_used_l", "water L"),
    "cost_cents",
    "recovered_value_cents",
    "net_benefit_cents",
    "worthwhile",
]
_FLEET: Columns = [
    "code",
    "site",
    "asset",
    "axis_kind",
    "tracker_count",
    ("rated_kw", "rated kW"),
    ("stow_wind_ms", "stow m/s"),
    ("stow_angle_deg", "stow deg"),
    "status",
    "active_stow_events",
    ("lost_energy_kwh", "lost kWh"),
]
_STOW: Columns = [
    "code",
    "fleet",
    "site",
    "reason",
    "starts_at",
    "ends_at",
    ("peak_wind_ms", "peak m/s"),
    ("angle_deg", "angle deg"),
    "status",
    "duration_minutes",
    ("lost_energy_kwh", "lost kWh"),
    "loss_share_bp",
]
_FLEET_FILTER = _F("--fleet", kw="fleet_code")


_economics_lines = _cf.report_lines(
    "{campaign_count} completed campaigns cleaned {cleaned_area_ha} ha with {water_used_l} "
    "L; cost {cost_cents} cents, recovered value {recovered_value_cents} cents, net "
    "{net_benefit_cents} cents ({payback_bp} bp payback)",
    (
        "by_method",
        ["method", "campaigns", "cost_cents", "recovered_value_cents", "net_benefit_cents"],
    ),
    ("campaigns", ["campaign", "site", "method", "cost_cents", "net_benefit_cents", "worthwhile"]),
)


_stow_lines = _cf.report_lines(
    "{completed_count} completed stows, {duration_minutes} minutes, lost {lost_energy_kwh} "
    "kWh; {open_count} still open",
    ("by_reason", ["reason", "events", "duration_minutes", "lost_energy_wh"]),
    (
        "by_fleet",
        ["fleet", "site", "events", "duration_minutes", "lost_energy_wh", "mean_loss_share_bp"],
    ),
)


def _robot_group(sub: SubParsers) -> None:
    unit = ("cleaning_robot", _ROBOT)
    command_group(
        sub,
        "cleanrobot",
        "cleaning robot register",
        (
            _E(
                "add",
                "register a cleaning robot at a site",
                *unit,
                cleaning.add_robot,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--kind", choices=cleaning.ROBOT_KINDS, **REQ),
                    _F(
                        "--coverage-ha-day",
                        kw="coverage_milli_ha_day",
                        conv=milli("coverage_ha_day"),
                        **REQ,
                    ),
                    _F(
                        "--water-tank-l",
                        kw="water_tank_milli_l",
                        conv=milli("water_tank_l"),
                        **REQ,
                    ),
                    _F(
                        "--energy-per-ha-kwh",
                        kw="energy_per_ha_wh",
                        conv=energy("energy_per_ha_kwh"),
                        **REQ,
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list cleaning robots with campaign rollups",
                "cleaning_robots",
                _ROBOT,
                cleaning.list_robots,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=cleaning.ROBOT_STATUSES),
                    _F("--kind", choices=cleaning.ROBOT_KINDS),
                ),
            ),
            _R("show", "show one cleaning robot", *unit, cleaning.get_robot, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "cleaning_robot",
                cleaning.set_robot_status,
                cleaning.ROBOT_STATUSES,
            ),
        ),
    )
