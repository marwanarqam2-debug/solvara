"""CLI for shadow-flicker calendars, events and curtailment.

Split from cli_noise.py at the flicker seam, mirroring the domain
split between noise.py and flicker.py.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import flicker, flicker_curtail, flicker_events, noise_reports
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
or_empty = _cf.or_empty
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_CALENDAR: Columns = [
    "code",
    "receptor",
    "year",
    "annual_budget_minutes",
    "daily_cap_minutes",
    "effective_minutes",
    "remaining_minutes",
    "utilisation_bp",
    "status",
]
_EVENT: Columns = [
    "code",
    "calendar",
    "receptor",
    "turbine",
    "starts_at",
    "ends_at",
    "predicted_minutes",
    "curtailed_minutes",
    "effective_minutes",
    "status",
]
_CURTAIL: Columns = [
    "code",
    "event",
    "receptor",
    "turbine",
    "starts_at",
    "ends_at",
    "saved_minutes",
    "status",
    "approved_by",
]

_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_SITE_FILTER = _F("--site", kw="site_code")
_RECEPTOR_REQ = _F("--receptor", kw="receptor_code", **REQ)
_RECEPTOR_FILTER = _F("--receptor", kw="receptor_code")


def _budget_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['calendar_count']} calendars using"
        f" {report['effective_minutes']} of {report['budget_minutes']} minutes,"
        f" {report['curtailed_minutes']} curtailed,"
        f" {report['over_budget_count']} over budget or daily cap",
        (
            list(report["calendars"]),
            [
                "calendar",
                "receptor",
                "year",
                "effective_minutes",
                "annual_budget_minutes",
                "remaining_minutes",
                "utilisation_bp",
                "daily_breach_count",
                "status",
            ],
        ),
    )


def register(sub: SubParsers) -> None:
    calendar = ("flicker_calendar", _CALENDAR)
    event = ("flicker_event", _EVENT)
    curtail = ("flicker_curtailment", _CURTAIL)
    command_group(
        sub,
        "flicker",
        "shadow-flicker calendars, events and curtailment",
        (
            _E(
                "calendar-add",
                "draft an annual flicker calendar for a receptor",
                *calendar,
                flicker.add_calendar,
                (
                    _F("code"),
                    _RECEPTOR_REQ,
                    _F("--year", type=int, **REQ),
                    _F("--annual-budget-minutes", type=int, **REQ),
                    _F("--daily-cap-minutes", type=int, **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "calendar-list",
                "list flicker calendars with budget consumption",
                "flicker_calendars",
                _CALENDAR,
                flicker.list_calendars,
                (
                    _RECEPTOR_FILTER,
                    _SITE_FILTER,
                    _F("--status", choices=flicker.CALENDAR_STATUSES),
                ),
            ),
            _R(
                "calendar-show",
                "show one flicker calendar",
                *calendar,
                flicker.get_calendar,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "calendar-status",
                "draft/active (second person, within budget)/superseded/closed",
                "flicker_calendar",
                flicker.set_calendar_status,
                flicker.CALENDAR_STATUSES,
                (_ON,),
            ),
            _E(
                "event-add",
                "add a predicted flicker event to a calendar",
                *event,
                flicker_events.add_event,
                (
                    _F("code"),
                    _F("--calendar", kw="calendar_code", **REQ),
                    _F("--turbine", kw="asset_code", **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _NOTE,
                ),
            ),
            _L(
                "event-list",
                "list flicker events with effective minutes",
                "flicker_events",
                _EVENT,
                flicker_events.list_events,
                (
                    _F("--calendar", kw="calendar_code"),
                    _RECEPTOR_FILTER,
                    _SITE_FILTER,
                    _F("--turbine", kw="asset_code"),
                    _F("--status", choices=flicker_events.EVENT_STATUSES),
                ),
            ),
            _R(
                "event-show", "show one flicker event", *event, flicker_events.get_event, _CODE_ONLY
            ),
            _cf.status_leaf(
                "event-status",
                "predicted/confirmed/occurred (second person)/cancelled",
                "flicker_event",
                flicker_events.set_event_status,
                flicker_events.EVENT_STATUSES,
                (_F("--actual-minutes", type=int),),
            ),
            _E(
                "curtail-add",
                "schedule a turbine stop over a flicker event",
                *curtail,
                flicker_curtail.add_curtailment,
                (
                    _F("code"),
                    _F("--event", kw="event_code", **REQ),
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _F("--turbine", kw="asset_code"),
                    _NOTE,
                ),
            ),
            _L(
                "curtail-list",
                "list flicker curtailments",
                "flicker_curtailments",
                _CURTAIL,
                flicker_curtail.list_curtailments,
                (
                    _F("--event", kw="event_code"),
                    _F("--calendar", kw="calendar_code"),
                    _RECEPTOR_FILTER,
                    _SITE_FILTER,
                    _F("--turbine", kw="asset_code"),
                    _F("--status", choices=flicker_curtail.CURTAILMENT_STATUSES),
                ),
            ),
            _R(
                "curtail-show",
                "show one flicker curtailment",
                *curtail,
                flicker_curtail.get_curtailment,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "curtail-status",
                "scheduled/approved (second person)/executed/cancelled",
                "flicker_curtailment",
                flicker_curtail.set_curtailment_status,
                flicker_curtail.CURTAILMENT_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "budget",
                "flicker budget consumption; exit 1 over budget or daily cap",
                "flicker_budget",
                noise_reports.flicker_budget,
                (
                    _SITE_FILTER,
                    _RECEPTOR_FILTER,
                    _F("--year", type=int),
                    _F("--status", choices=flicker.CALENDAR_STATUSES),
                ),
                _budget_lines,
                negative="over_budget_found",
            ),
        ),
    )
