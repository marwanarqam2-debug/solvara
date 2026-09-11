"""CLI for black-start units, cranking paths, zones and sequences.

Split from ``cli_blackstart`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_blackstart``, which
import surface.
"""

from __future__ import annotations

from solvara import (
    blackstart,
    resilience_reports,
)
from solvara import (
    cli_fields as _cf,
)
from solvara.cli_common import Columns, SubParsers, command_group

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ = _cf.REQ
energy, milli, opt, or_empty = _cf.energy, _cf.milli, _cf.opt, _cf.or_empty
percent, power = _cf.percent, _cf.power
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_UNIT: Columns = [
    "code",
    "site",
    "asset",
    "source_kind",
    ("cranking_kw", "cranking kw"),
    ("cranking_kwh", "cranking kwh"),
    "start_time_seconds",
    "fuel_kind",
    "status",
    "approved_path_count",
    "latest_verified_check_on",
]
_PATH: Columns = [
    "code",
    "unit",
    "site",
    "target_asset",
    "path_kind",
    ("voltage_kv", "kv"),
    ("max_load_kw", "max kw"),
    ("delivered_kw", "delivered kw"),
    "carries_cranking_power",
    "status",
    "approved_by",
]
_ZONE: Columns = [
    "code",
    "site",
    "name",
    "zone_kind",
    ("nominal_voltage_kv", "kv"),
    ("frequency_hz", "hz"),
    ("max_island_load_kw", "max kw"),
    "tier1_demand_w",
    "active_demand_w",
    "headroom_w",
    "status",
]
_LOAD: Columns = [
    "code",
    "zone",
    "site",
    "tier",
    "load_name",
    ("demand_kw", "kw"),
    "shed_priority",
    "sheddable",
    "status",
]
_AT = _F("--at")
_ZONE_REQ, _ZONE_FILTER = _cf.ref_fields("zone")
_UNIT_REQ, _UNIT_FILTER = _cf.ref_fields("unit")


_readiness_lines = _cf.report_lines(
    "{ready_count} of {available_count} available units ready as of {as_of}; {stale_count} "
    "stale, {unchecked_count} unchecked",
    ("units", ["unit", "site", "status", "checked_on", "age_days", "level_bp", "ready"]),
)


_balance_lines = _cf.report_lines(
    "{zone_count} zones, {uncovered_count} islandable zones cannot cover tier-1 load; "
    "tier-1 total {total_tier1_kw} kW",
    (
        "zones",
        [
            "zone",
            "site",
            "status",
            "tier1_demand_w",
            "active_demand_w",
            "headroom_w",
            "available_cranking_w",
            "can_island",
        ],
    ),
)


def _unit_group(sub: SubParsers) -> None:
    unit = ("blackstart_unit", _UNIT)
    command_group(
        sub,
        "blackstart",
        "black-start units and readiness reporting",
        (
            _E(
                "add",
                "register a black-start unit on an asset",
                *unit,
                blackstart.add_unit,
                (
                    _F("code"),
                    _cf.SITE_FIELD,
                    _F("--asset", kw="asset_code", **REQ),
                    _F("--source-kind", choices=blackstart.SOURCE_KINDS, **REQ),
                    _F(
                        "--cranking-kw",
                        kw="cranking_power_w",
                        conv=power("cranking_kw"),
                        **REQ,
                    ),
                    _F(
                        "--cranking-kwh",
                        kw="cranking_energy_wh",
                        conv=energy("cranking_kwh"),
                        **REQ,
                    ),
                    _F("--start-seconds", kw="start_time_seconds", type=int, **REQ),
                    _F("--fuel-kind", choices=blackstart.FUEL_KINDS, **REQ),
                    _F(
                        "--min-reserve-percent",
                        kw="min_reserve_bp",
                        conv=percent("min_reserve"),
                        default="20",
                    ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list black-start units with path and check rollups",
                "blackstart_units",
                _UNIT,
                blackstart.list_units,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--asset", kw="asset_code"),
                    _F("--status", choices=blackstart.UNIT_STATUSES),
                    _F("--source-kind", choices=blackstart.SOURCE_KINDS),
                    _F("--fuel-kind", choices=blackstart.FUEL_KINDS),
                ),
            ),
            _R(
                "show",
                "show one black-start unit",
                *unit,
                blackstart.get_unit,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "registered/available/unavailable/maintenance/retired",
                "blackstart_unit",
                blackstart.set_unit_status,
                blackstart.UNIT_STATUSES,
            ),
            lines_report_command(
                "report",
                "readiness of available units; exit 1 while any is not ready",
                "readiness_report",
                resilience_reports.readiness_report,
                (
                    _F("--as-of", **REQ),
                    _cf.SITE_FILTER_FIELD,
                    _F("--within-days", type=int, default=30),
                ),
                _readiness_lines,
                negative="not_ready",
            ),
        ),
    )
