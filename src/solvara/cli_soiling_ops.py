"""CLI for cleaning robots/campaigns and tracker fleets/stow events.

Split from ``cli_soiling`` (stations and measurements) at the
operations seam; shared field specs are imported from there so both
halves present identically.
"""

from __future__ import annotations

from solvara import cleaning, cli_fields, soiling_reports, trackers
from solvara import cli_fields as _cf
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_soiling import _CODE_ONLY, _NOTE, _ON, _SITE_FILTER, _STATION_FILTER
from solvara.render import Payload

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


def _economics_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['campaign_count']} completed campaigns cleaned"
        f" {report['cleaned_area_ha']} ha with {report['water_used_l']} L;"
        f" cost {report['cost_cents']} cents, recovered value"
        f" {report['recovered_value_cents']} cents, net"
        f" {report['net_benefit_cents']} cents"
        f" ({report['payback_bp']} bp payback)",
        (
            list(report["by_method"]),
            ["method", "campaigns", "cost_cents", "recovered_value_cents", "net_benefit_cents"],
        ),
        (
            list(report["campaigns"]),
            ["campaign", "site", "method", "cost_cents", "net_benefit_cents", "worthwhile"],
        ),
    )


def _stow_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['completed_count']} completed stows, {report['duration_minutes']}"
        f" minutes, lost {report['lost_energy_kwh']} kWh;"
        f" {report['open_count']} still open",
        (
            list(report["by_reason"]),
            ["reason", "events", "duration_minutes", "lost_energy_wh"],
        ),
        (
            list(report["by_fleet"]),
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
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list cleaning robots with campaign rollups",
                "cleaning_robots",
                _ROBOT,
                cleaning.list_robots,
                (
                    _SITE_FILTER,
                    _F("--status", choices=cleaning.ROBOT_STATUSES),
                    _F("--kind", choices=cleaning.ROBOT_KINDS),
                ),
            ),
            _R("show", "show one cleaning robot", *unit, cleaning.get_robot, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "cleaning_robot",
                cleaning.set_robot_status,
                cleaning.ROBOT_STATUSES,
            ),
        ),
    )


def _campaign_group(sub: SubParsers) -> None:
    unit = ("cleaning_campaign", _CAMPAIGN)
    command_group(
        sub,
        "cleancampaign",
        "cleaning campaigns and settlement economics",
        (
            _E(
                "add",
                "draft a cleaning campaign",
                *unit,
                cleaning.add_campaign,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--method", choices=cleaning.CAMPAIGN_METHODS, **REQ),
                    _F(
                        "--planned-area-ha",
                        kw="planned_area_milli_ha",
                        conv=milli("planned_area_ha"),
                        **REQ,
                    ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F(
                        "--energy-price-usd-per-kwh",
                        kw="energy_price_micro_cents_per_kwh",
                        conv=price("energy_price"),
                        **REQ,
                    ),
                    _F("--robot", kw="robot_code"),
                    _F("--asset", kw="asset_code"),
                    _STATION_FILTER,
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list cleaning campaigns with derived economics",
                "cleaning_campaigns",
                _CAMPAIGN,
                cleaning.list_campaigns,
                (
                    _SITE_FILTER,
                    _F("--robot", kw="robot_code"),
                    _STATION_FILTER,
                    _F("--status", choices=cleaning.CAMPAIGN_STATUSES),
                    _F("--method", choices=cleaning.CAMPAIGN_METHODS),
                ),
            ),
            _R(
                "show",
                "show one cleaning campaign",
                *unit,
                cleaning.get_campaign,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "status",
                "draft/approved (2nd person)/in_progress/completed"
                " (actuals)/settled (2nd-person confirm)/cancelled",
                "cleaning_campaign",
                cleaning.set_campaign_status,
                cleaning.CAMPAIGN_STATUSES,
                (
                    _ON,
                    _F(
                        "--cleaned-area-ha",
                        kw="cleaned_area_milli_ha",
                        conv=opt(milli("cleaned_area_ha"), None),
                    ),
                    _F(
                        "--water-used-l",
                        kw="water_used_milli_l",
                        conv=opt(milli("water_used_l"), None),
                    ),
                    _F("--cost-usd", kw="cost_cents", conv=opt(money("cost"), None)),
                    _F(
                        "--recovered-energy-kwh",
                        kw="recovered_energy_wh",
                        conv=opt(energy("recovered_energy_kwh"), None),
                    ),
                ),
            ),
            lines_report_command(
                "economics",
                "cost versus recovered value by method",
                "cleaning_economics",
                soiling_reports.cleaning_economics_report,
                (
                    _SITE_FILTER,
                    _F("--method", choices=cleaning.CAMPAIGN_METHODS),
                    _F("--from", dest="from_on", kw="from_on"),
                    _F("--to", dest="to_on", kw="to_on"),
                ),
                _economics_lines,
                negative="has_uneconomic",
            ),
        ),
    )


def _fleet_group(sub: SubParsers) -> None:
    unit = ("tracker_fleet", _FLEET)
    command_group(
        sub,
        "trackerfleet",
        "tracker fleet register",
        (
            _E(
                "add",
                "register a tracker fleet at a site",
                *unit,
                trackers.add_fleet,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--axis-kind", choices=trackers.AXIS_KINDS, **REQ),
                    _F("--tracker-count", type=int, **REQ),
                    _F("--rated-kw", kw="rated_power_w", conv=power("rated_power"), **REQ),
                    _F(
                        "--stow-wind-ms",
                        kw="stow_wind_tenths_ms",
                        conv=tenths("stow_wind_ms"),
                        **REQ,
                    ),
                    _F(
                        "--stow-angle-deg",
                        kw="stow_angle_tenths_deg",
                        conv=tenths("stow_angle_deg"),
                        **REQ,
                    ),
                    _F(
                        "--min-angle-deg",
                        kw="min_angle_tenths_deg",
                        conv=tenths("min_angle_deg"),
                        **REQ,
                    ),
                    _F(
                        "--max-angle-deg",
                        kw="max_angle_tenths_deg",
                        conv=tenths("max_angle_deg"),
                        **REQ,
                    ),
                    _F("--asset", kw="asset_code"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list tracker fleets with stow rollups",
                "tracker_fleets",
                _FLEET,
                trackers.list_fleets,
                (
                    _SITE_FILTER,
                    _F("--status", choices=trackers.FLEET_STATUSES),
                    _F("--axis-kind", choices=trackers.AXIS_KINDS),
                ),
            ),
            _R("show", "show one tracker fleet", *unit, trackers.get_fleet, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "planned/active/maintenance/retired",
                "tracker_fleet",
                trackers.set_fleet_status,
                trackers.FLEET_STATUSES,
            ),
        ),
    )


def _stow_group(sub: SubParsers) -> None:
    unit = ("tracker_stow_event", _STOW)
    command_group(
        sub,
        "stowevent",
        "tracker stow events and lost-energy reporting",
        (
            _E(
                "add",
                "record a fleet leaving tracking",
                *unit,
                trackers.add_stow,
                (
                    _F("code"),
                    _F("--fleet", kw="fleet_code", **REQ),
                    _F("--reason", choices=trackers.STOW_REASONS, **REQ),
                    _F("--starts-at", **REQ),
                    _F(
                        "--peak-wind-ms",
                        kw="peak_wind_tenths_ms",
                        conv=tenths("peak_wind_ms"),
                        **REQ,
                    ),
                    _F("--angle-deg", kw="angle_tenths_deg", conv=tenths("angle_deg"), **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list stow events with duration and loss share",
                "tracker_stow_events",
                _STOW,
                trackers.list_stows,
                (
                    _FLEET_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=trackers.STOW_STATUSES),
                    _F("--reason", choices=trackers.STOW_REASONS),
                ),
            ),
            _R("show", "show one stow event", *unit, trackers.get_stow, _CODE_ONLY),
            cli_fields.status_command(
                "status",
                "active/completed (second person, end + lost energy)/cancelled",
                "tracker_stow_event",
                trackers.set_stow_status,
                (
                    _F("code"),
                    _F("status", choices=trackers.STOW_STATUSES),
                    _F("--ends-at", kw="ends_at"),
                    _F(
                        "--lost-energy-kwh",
                        kw="lost_energy_wh",
                        conv=opt(energy("lost_energy_kwh"), None),
                    ),
                ),
            ),
            lines_report_command(
                "report",
                "stow duration and lost energy by fleet and reason",
                "tracker_stow",
                soiling_reports.tracker_stow_report,
                (
                    _SITE_FILTER,
                    _FLEET_FILTER,
                    _F("--reason", choices=trackers.STOW_REASONS),
                ),
                _stow_lines,
                negative="has_open",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _robot_group(sub)
    _campaign_group(sub)
    _fleet_group(sub)
    _stow_group(sub)
