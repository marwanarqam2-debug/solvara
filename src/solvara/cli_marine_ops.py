"""CLI for marine port calls, permits, incidents, fuel and ops reporting.

Split from ``cli_marine`` (vessels, charters, weather windows,
transfers) at the operations seam; shared field specs are imported
from there so the two halves present identically.
"""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import marine_ops, marine_reports, marine_safety
from solvara.cli_common import SubParsers, command_group
from solvara.cli_marine import _VESSEL_FILTER, _VESSEL_REQ

from solvara.cli_marine_ops_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    milli as milli,
    opt as opt,
    or_empty as or_empty,
    lines_report_command as lines_report_command,
    _PORT as _PORT,
    _PERMIT as _PERMIT,
    _INCIDENT as _INCIDENT,
    _FUEL as _FUEL,
    _permit_lines as _permit_lines,
    _incident_lines as _incident_lines,
    _emissions_lines as _emissions_lines,
    _ops_lines as _ops_lines,
    _port_group as _port_group,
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
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list marine permits with validity",
                "marine_permits",
                _PERMIT,
                marine_ops.list_permits,
                (
                    _cf.SITE_FILTER_FIELD,
                    _VESSEL_FILTER,
                    _F("--status", choices=marine_ops.PERMIT_STATUSES),
                    _F("--kind", kw="permit_kind", choices=marine_ops.PERMIT_KINDS),
                ),
            ),
            _R(
                "show", "show one marine permit", *unit, marine_ops.get_permit, _cf.CODE_ONLY_FIELDS
            ),
            _cf.status_leaf(
                "status",
                "draft/active (second person)/suspended/expired/revoked",
                "marine_permit",
                marine_ops.set_permit_status,
                marine_ops.PERMIT_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "report",
                "active permits expiring soon or lapsed",
                "marine_permit_report",
                marine_reports.permit_report,
                (
                    _F("--as-of", **REQ),
                    _F("--within-days", type=int, default=30),
                    _cf.SITE_FILTER_FIELD,
                ),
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=marine_safety.INCIDENT_STATUSES),
                    _F("--kind", kw="incident_kind", choices=marine_safety.INCIDENT_KINDS),
                    _F("--severity", choices=marine_safety.SEVERITIES),
                ),
            ),
            _R(
                "show",
                "show one marine incident",
                *unit,
                marine_safety.get_incident,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "reported/investigating/root_cause/closed (second person)",
                "marine_incident",
                marine_safety.set_incident_status,
                marine_safety.INCIDENT_STATUSES,
                (
                    _cf.ON_FIELD,
                    _F("--root-cause", conv=or_empty),
                    _F("--corrective-action", conv=or_empty),
                ),
            ),
            lines_report_command(
                "report",
                "incident and near-miss summary by kind",
                "marine_incident_report",
                marine_reports.incident_report,
                (_cf.SITE_FILTER_FIELD, _VESSEL_FILTER, *_cf.FROM_TO_FIELDS),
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
                    _cf.NOTE_FIELD,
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
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=marine_safety.FUEL_STATUSES),
                    _F("--fuel-kind", choices=marine_safety.FUEL_KINDS),
                ),
            ),
            _R("show", "show one fuel log", *unit, marine_safety.get_fuel, _cf.CODE_ONLY_FIELDS),
            _cf.status_leaf(
                "status",
                "recorded/verified (second person)/void",
                "marine_fuel_log",
                marine_safety.set_fuel_status,
                marine_safety.FUEL_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "emissions",
                "verified fuel burn and CO2 by vessel and fuel",
                "marine_emissions_report",
                marine_reports.emissions_report,
                (_cf.SITE_FILTER_FIELD, _VESSEL_FILTER, *_cf.FROM_TO_FIELDS),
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
                (_F("--as-of", **REQ), _cf.SITE_FILTER_FIELD),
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
