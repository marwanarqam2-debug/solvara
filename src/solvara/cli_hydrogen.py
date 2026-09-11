"""CLI for green hydrogen: electrolysers, production and storage.

Offtake contracts, deliveries and quality tests live in
``cli_hydrogen_offtake`` and register through here.
"""

from __future__ import annotations  # noqa: I001

from solvara import cli_fields as _cf
from solvara import hydrogen, hydrogen_reports, hydrogen_storage
from solvara.cli_common import SubParsers, command_group
from solvara.cli_hydrogen_offtake import register_offtake

from solvara.cli_hydrogen_fields import (
    _E as _E,
    _L as _L,
    _R as _R,
    _F as _F,
    REQ as REQ,
    FROM_TO_FIELDS as FROM_TO_FIELDS,
    milli as milli,
    or_empty as or_empty,
    percent as percent,
    price as price,
    lines_report_command as lines_report_command,
    headline_lines as headline_lines,
    _ELECTROLYSER as _ELECTROLYSER,
    _PRODUCTION as _PRODUCTION,
    _STORAGE as _STORAGE,
    _MOVEMENT as _MOVEMENT,
    _STORAGE_FILTER as _STORAGE_FILTER,
    _ELECTROLYSER_FILTER as _ELECTROLYSER_FILTER,
    _KG as _KG,
    _PRESSURE as _PRESSURE,
    _summary_lines as _summary_lines,
    _inventory_lines as _inventory_lines,
    _outlier_lines as _outlier_lines,
    _electrolyser_group as _electrolyser_group,
)


def _hydrogen_group(sub: SubParsers) -> None:
    record = ("hydrogen_production", _PRODUCTION)
    command_group(
        sub,
        "hydrogen",
        "daily hydrogen production and fleet reports",
        (
            _E(
                "production-add",
                "record one day's production for an operational electrolyser",
                *record,
                hydrogen.add_production,
                (
                    _F("code"),
                    _F("--electrolyser", kw="electrolyser_code", **REQ),
                    _F("--period-on", **REQ),
                    _F(
                        "--operating-hours",
                        kw="operating_hours_milli",
                        conv=milli("operating_hours"),
                        **REQ,
                    ),
                    _F(
                        "--electricity-mwh",
                        kw="electricity_kwh",
                        conv=milli("electricity_mwh"),
                        **REQ,
                    ),
                    _F("--hydrogen-kg", kw="hydrogen_kg_milli", conv=milli("hydrogen_kg"), **REQ),
                    _F("--water-litres", type=int, **REQ),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "production-list",
                "list production records with specific consumption",
                "hydrogen_production",
                _PRODUCTION,
                hydrogen.list_production,
                (
                    _ELECTROLYSER_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=hydrogen.PRODUCTION_STATUSES),
                    _F("--period-on"),
                ),
            ),
            _R(
                "production-show",
                "show one production record",
                *record,
                hydrogen.get_production,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "production-status",
                "draft -> confirmed (second person) -> locked",
                "hydrogen_production",
                hydrogen.set_production_status,
                hydrogen.PRODUCTION_STATUSES,
                (_cf.ON_FIELD,),
            ),
            lines_report_command(
                "summary",
                "confirmed production, monthly trend, inventory by site",
                "hydrogen_summary",
                hydrogen_reports.hydrogen_summary,
                (_cf.SITE_FILTER_FIELD, _ELECTROLYSER_FILTER),
                _summary_lines,
            ),
            lines_report_command(
                "outliers",
                "production outside the efficiency band; exit 1 when found",
                "hydrogen_outliers",
                hydrogen_reports.outlier_report,
                (
                    _F(
                        "--threshold-percent",
                        kw="threshold_bp",
                        conv=percent("threshold"),
                        default="10",
                    ),
                    _cf.SITE_FILTER_FIELD,
                    _ELECTROLYSER_FILTER,
                ),
                _outlier_lines,
                negative="outliers_found",
            ),
        ),
    )


def _storage_group(sub: SubParsers) -> None:
    vessel = ("hydrogen_storage", _STORAGE)
    movement = ("storage_movement", _MOVEMENT)
    command_group(
        sub,
        "h2storage",
        "hydrogen storage vessels and inventory movements",
        (
            _E(
                "add",
                "register a storage vessel at a site",
                *vessel,
                hydrogen_storage.add_storage,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--storage-type", choices=hydrogen_storage.STORAGE_TYPES, **REQ),
                    _F("--capacity-kg", kw="capacity_kg_milli", conv=milli("capacity_kg"), **REQ),
                    _PRESSURE,
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list storage vessels with inventory and headroom",
                "hydrogen_storage",
                _STORAGE,
                hydrogen_storage.list_storage,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=hydrogen_storage.STORAGE_STATUSES),
                    _F("--storage-type", choices=hydrogen_storage.STORAGE_TYPES),
                ),
            ),
            _R(
                "show",
                "show one storage vessel",
                *vessel,
                hydrogen_storage.get_storage,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "in_service/inspection/out_of_service (drain first)",
                "hydrogen_storage",
                hydrogen_storage.set_storage_status,
                hydrogen_storage.STORAGE_STATUSES,
            ),
            _E(
                "movement-add",
                "record an in/out movement; inventory updates atomically",
                *movement,
                hydrogen_storage.add_movement,
                (
                    _F("code"),
                    _STORAGE_FILTER_REQUIRED,
                    _F("--direction", choices=hydrogen_storage.DIRECTIONS, **REQ),
                    _KG,
                    _F("--movement-on", **REQ),
                    _F("--reference", conv=or_empty),
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "movement-list",
                "list storage movements",
                "storage_movements",
                _MOVEMENT,
                hydrogen_storage.list_movements,
                (
                    _STORAGE_FILTER,
                    _cf.SITE_FILTER_FIELD,
                    _F("--direction", choices=hydrogen_storage.DIRECTIONS),
                    _F("--status", choices=hydrogen_storage.MOVEMENT_STATUSES),
                ),
            ),
            _R(
                "movement-show",
                "show one storage movement",
                *movement,
                hydrogen_storage.get_movement,
                _cf.CODE_ONLY_FIELDS,
            ),
            _E(
                "movement-cancel",
                "cancel a movement (second person); inventory reverses",
                *movement,
                hydrogen_storage.cancel_movement,
                _cf.CODE_ON_FIELDS,
            ),
            _E(
                "transfer",
                "transfer hydrogen between vessels (paired out/in movements)",
                "storage_transfer",
                [
                    "code",
                    "from_storage",
                    "to_storage",
                    ("quantity_kg", "kg"),
                    "movement_on",
                    "out_movement",
                    "in_movement",
                ],
                hydrogen_storage.transfer_storage,
                (
                    _F("code"),
                    _F("--from", dest="from_on", kw="from_code", **REQ),
                    _F("--to", dest="to_on", kw="to_code", **REQ),
                    _KG,
                    _F("--movement-on", **REQ),
                    _F("--reference", conv=or_empty),
                ),
            ),
            lines_report_command(
                "inventory",
                "headroom, fill and stock age; exit 1 while stale/nearly full",
                "hydrogen_inventory",
                hydrogen_reports.inventory_report,
                (
                    _F("--as-of", **REQ),
                    _cf.SITE_FILTER_FIELD,
                    _F("--stale-days", type=int, default=90),
                ),
                _inventory_lines,
                negative="attention",
            ),
        ),
    )


_STORAGE_FILTER_REQUIRED = _F("--storage", kw="storage_code", **REQ)


def register(sub: SubParsers) -> None:
    _electrolyser_group(sub)
    _hydrogen_group(sub)
    _storage_group(sub)
    register_offtake(sub)
