"""CLI for EV roaming, drivers and connector reservations.

Split from ``cli_ev_network`` at the roaming seam: partners, usage
and settlements, drivers with assignments and charge cards, and
connector reservations. Hubs, connectors, tariffs and load caps
stay in ``cli_ev_network``.
"""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import ev_drivers, ev_network_reports, ev_reservations
from solvara.cli_common import SubParsers, command_group

from solvara.cli_ev_roaming_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    FROM_TO_FIELDS as FROM_TO_FIELDS,
    energy as energy,
    money as money,
    percent as percent,
    lines_report_command as lines_report_command,
    _lifecycle as _lifecycle,
    _PARTNER as _PARTNER,
    _USAGE as _USAGE,
    _SETTLEMENT as _SETTLEMENT,
    _DRIVER as _DRIVER,
    _ASSIGNMENT as _ASSIGNMENT,
    _CARD as _CARD,
    _RESERVATION as _RESERVATION,
    _CONNECTOR_REQ as _CONNECTOR_REQ,
    _CONNECTOR_FILTER as _CONNECTOR_FILTER,
    _VEHICLE_REQ as _VEHICLE_REQ,
    _VEHICLE_FILTER as _VEHICLE_FILTER,
    _DRIVER_REQ as _DRIVER_REQ,
    _DRIVER_FILTER as _DRIVER_FILTER,
    _PARTNER_REQ as _PARTNER_REQ,
    _PARTNER_FILTER as _PARTNER_FILTER,
    _roaming_lines as _roaming_lines,
    _driver_lines as _driver_lines,
    _roaming_group as _roaming_group,
)


def _driver_group(sub: SubParsers) -> None:
    driver = ("ev_driver", _DRIVER)
    assignment = ("driver_assignment", _ASSIGNMENT)
    card = ("charge_card", _CARD)
    command_group(
        sub,
        "evdriver",
        "fleet drivers, vehicle assignments and charge cards",
        (
            _E(
                "add",
                "register a driver in a named fleet",
                *driver,
                ev_drivers.add_driver,
                (
                    _cf.CODE_FIELD,
                    _F("--name", **REQ),
                    _F("--licence-ref", **REQ),
                    _F("--licence-expires-on", **REQ),
                    _F("--fleet", kw="fleet_name", **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list drivers with assignment and card totals",
                "ev_drivers",
                _DRIVER,
                ev_drivers.list_drivers,
                (
                    _F("--fleet", kw="fleet_name"),
                    _F("--status", choices=ev_drivers.DRIVER_STATUSES),
                ),
            ),
            _R("show", "show one driver", *driver, ev_drivers.get_driver, (_cf.CODE_FIELD,)),
            _lifecycle(
                "status",
                "active/suspended/retired",
                "ev_driver",
                ev_drivers.set_driver_status,
                ev_drivers.DRIVER_STATUSES,
            ),
            _E(
                "assign",
                "assign a driver to a vehicle over a date window",
                *assignment,
                ev_drivers.add_assignment,
                (
                    _cf.CODE_FIELD,
                    _DRIVER_REQ,
                    _VEHICLE_REQ,
                    _F("--starts-on", **REQ),
                    _F("--ends-on"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "assignment-list",
                "list driver assignments",
                "driver_assignments",
                _ASSIGNMENT,
                ev_drivers.list_assignments,
                (
                    _DRIVER_FILTER,
                    _VEHICLE_FILTER,
                    _F("--status", choices=ev_drivers.ASSIGNMENT_STATUSES),
                ),
            ),
            _R(
                "assignment-show",
                "show one assignment",
                *assignment,
                ev_drivers.get_assignment,
                (_cf.CODE_FIELD,),
            ),
            _E(
                "assignment-status",
                "assigned/completed/cancelled",
                *assignment,
                ev_drivers.set_assignment_status,
                (
                    _cf.CODE_FIELD,
                    _F("status", choices=ev_drivers.ASSIGNMENT_STATUSES),
                    _cf.ON_FIELD,
                ),
            ),
            _E(
                "card-add",
                "issue a charge card to a driver",
                *card,
                ev_drivers.add_card,
                (
                    _cf.CODE_FIELD,
                    _DRIVER_REQ,
                    _F("--token-ref", **REQ),
                    _F("--issued-on", **REQ),
                    _F("--expires-on"),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "card-list",
                "list charge cards",
                "charge_cards",
                _CARD,
                ev_drivers.list_cards,
                (_DRIVER_FILTER, _F("--status", choices=ev_drivers.CARD_STATUSES)),
            ),
            _R("card-show", "show one charge card", *card, ev_drivers.get_card, (_cf.CODE_FIELD,)),
            _lifecycle(
                "card-status",
                "active/suspended/revoked/expired",
                "charge_card",
                ev_drivers.set_card_status,
                ev_drivers.CARD_STATUSES,
            ),
            lines_report_command(
                "report",
                "licence expiry and assignments; exit 1 on licence risk",
                "driver_report",
                ev_network_reports.driver_report,
                (
                    _F("--fleet", kw="fleet_name"),
                    _F("--as-of", **REQ),
                    _F("--within-days", type=int, default=30),
                ),
                _driver_lines,
                negative="attention",
            ),
        ),
    )


def _reservation_group(sub: SubParsers) -> None:
    reservation = ("ev_reservation", _RESERVATION)
    command_group(
        sub,
        "evreservation",
        "connector reservations for fleet vehicles",
        (
            _E(
                "add",
                "book a connector for a vehicle window",
                *reservation,
                ev_reservations.add_reservation,
                (
                    _cf.CODE_FIELD,
                    _CONNECTOR_REQ,
                    _VEHICLE_REQ,
                    _F("--starts-at", **REQ),
                    _F("--ends-at", **REQ),
                    _DRIVER_FILTER,
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list reservations",
                "ev_reservations",
                _RESERVATION,
                ev_reservations.list_reservations,
                (
                    _CONNECTOR_FILTER,
                    _VEHICLE_FILTER,
                    _DRIVER_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=ev_reservations.RESERVATION_STATUSES),
                ),
            ),
            _R(
                "show",
                "show one reservation",
                *reservation,
                ev_reservations.get_reservation,
                (_cf.CODE_FIELD,),
            ),
            _E(
                "status",
                "reserved/checked_in/completed/cancelled/no_show",
                *reservation,
                ev_reservations.set_reservation_status,
                (
                    _cf.CODE_FIELD,
                    _F("status", choices=ev_reservations.RESERVATION_STATUSES),
                    _F("--at"),
                ),
            ),
        ),
    )


def register_roaming(sub: SubParsers) -> None:
    _roaming_group(sub)
    _driver_group(sub)
    _reservation_group(sub)
