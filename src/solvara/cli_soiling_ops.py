"""CLI for cleaning robots/campaigns and tracker fleets/stow events.

Split from ``cli_soiling`` (stations and measurements) at the
operations seam; shared field specs are imported from there so both
halves present identically.
"""

from __future__ import annotations  # noqa: I001

from solvara import cleaning, cli_fields, soiling_reports, trackers
from solvara import cli_fields as _cf
from solvara.cli_common import SubParsers, command_group
from solvara.cli_soiling import _STATION_FILTER

from solvara.cli_soiling_ops_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    energy as energy,
    milli as milli,
    money as money,
    opt as opt,
    power as power,
    price as price,
    tenths as tenths,
    headline_lines as headline_lines,
    lines_report_command as lines_report_command,
    _ROBOT as _ROBOT,
    _CAMPAIGN as _CAMPAIGN,
    _FLEET as _FLEET,
    _STOW as _STOW,
    _FLEET_FILTER as _FLEET_FILTER,
    _economics_lines as _economics_lines,
    _stow_lines as _stow_lines,
    _robot_group as _robot_group,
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
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list cleaning campaigns with derived economics",
                "cleaning_campaigns",
                _CAMPAIGN,
                cleaning.list_campaigns,
                (
                    _cf.SITE_FILTER_FIELD,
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
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "draft/approved (2nd person)/in_progress/completed"
                " (actuals)/settled (2nd-person confirm)/cancelled",
                "cleaning_campaign",
                cleaning.set_campaign_status,
                cleaning.CAMPAIGN_STATUSES,
                (
                    _cf.ON_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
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
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list tracker fleets with stow rollups",
                "tracker_fleets",
                _FLEET,
                trackers.list_fleets,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=trackers.FLEET_STATUSES),
                    _F("--axis-kind", choices=trackers.AXIS_KINDS),
                ),
            ),
            _R("show", "show one tracker fleet", *unit, trackers.get_fleet, _cf.CODE_ONLY_FIELDS),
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=trackers.STOW_STATUSES),
                    _F("--reason", choices=trackers.STOW_REASONS),
                ),
            ),
            _R("show", "show one stow event", *unit, trackers.get_stow, _cf.CODE_ONLY_FIELDS),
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
                    _cf.SITE_FILTER_FIELD,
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
