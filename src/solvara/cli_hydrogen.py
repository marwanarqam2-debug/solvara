"""CLI for green hydrogen: electrolysers, production and storage.

Offtake contracts, deliveries and quality tests live in
``cli_hydrogen_offtake`` and register through here.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import hydrogen, hydrogen_reports, hydrogen_storage
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.cli_hydrogen_offtake import register_offtake
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
milli, or_empty, percent, price = _cf.milli, _cf.or_empty, _cf.percent, _cf.price
lines_report_command = _cf.lines_report_command
headline_lines = _cf.headline_lines

_ELECTROLYSER: Columns = [
    "code",
    "site",
    "technology",
    ("rated_capacity_mw", "rated MW"),
    "stack_count",
    ("efficiency_percent", "efficiency"),
    "status",
    "commissioned_on",
    ("confirmed_hydrogen_kg", "confirmed kg"),
    ("draft_records", "drafts"),
]
_PRODUCTION: Columns = [
    "code",
    "electrolyser",
    "site",
    "period_on",
    ("operating_hours", "hours"),
    ("electricity_mwh", "MWh"),
    ("hydrogen_kg", "kg"),
    "water_litres",
    ("specific_kwh_per_kg", "kWh/kg"),
    "deviation_bp",
    "status",
    "created_by",
    "confirmed_by",
]
_STORAGE: Columns = [
    "code",
    "site",
    "storage_type",
    ("capacity_kg", "capacity kg"),
    ("inventory_kg", "inventory kg"),
    ("headroom_kg", "headroom kg"),
    "fill_bp",
    ("pressure_bar", "bar"),
    "status",
]
_MOVEMENT: Columns = [
    "code",
    "storage",
    "site",
    "direction",
    ("quantity_kg", "kg"),
    "reference",
    "movement_on",
    "status",
    "recorded_by",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_CODE_ON = (_F("code"), _ON)
_SITE_FILTER = _F("--site", kw="site_code")
_STORAGE_FILTER = _F("--storage", kw="storage_code")
_ELECTROLYSER_FILTER = _F("--electrolyser", kw="electrolyser_code")
_KG = _F("--quantity-kg", kw="quantity_kg_milli", conv=milli("quantity_kg"), **REQ)
_PRESSURE = _F("--pressure-bar", kw="pressure_bar_milli", conv=milli("pressure_bar"), **REQ)


def _summary_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"produced {report['hydrogen_kg']} kg from {report['electricity_kwh']} kWh"
        f" in {report['records']} confirmed records"
        f" ({report['draft_records']} draft); inventory"
        f" {report['inventory_kg_milli']} milli-kg of"
        f" {report['capacity_kg_milli']} capacity",
        (
            list(report["trend"]),
            [
                "period",
                "records",
                "hydrogen_kg_milli",
                "electricity_kwh",
                "specific_milli_kwh_per_kg",
            ],
        ),
        (
            list(report["sites"]),
            ["site", "storage_count", "inventory_kg", "headroom_kg_milli", "fill_bp"],
        ),
    )


def _inventory_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['storage_count']} vessels holding {report['inventory_kg']} kg"
        f" as of {report['as_of']}; {report['stale_count']} stale,"
        f" {report['nearly_full_count']} nearly full",
        (
            list(report["vessels"]),
            [
                "storage",
                "site",
                "status",
                "inventory_kg",
                "headroom_kg_milli",
                "fill_bp",
                "stock_age_days",
                "stale",
            ],
        ),
    )


def _outlier_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['outlier_count']} of {report['examined']} production records"
        f" deviate over {report['threshold_bp']} bp from nameplate",
        (
            list(report["outliers"]),
            [
                "production",
                "electrolyser",
                "period_on",
                "status",
                "specific_milli_kwh_per_kg",
                "expected_specific_milli_kwh_per_kg",
                "deviation_bp",
                "direction",
            ],
        ),
    )


def _electrolyser_group(sub: SubParsers) -> None:
    unit = ("electrolyser", _ELECTROLYSER)
    command_group(
        sub,
        "electrolyser",
        "electrolyser register and lifecycle",
        (
            _E(
                "add",
                "register an electrolyser at a site",
                *unit,
                hydrogen.add_electrolyser,
                (
                    _F("code"),
                    _F("--site", kw="site_code", **REQ),
                    _F("--technology", choices=hydrogen.TECHNOLOGIES, **REQ),
                    _F("--rated-mw", kw="rated_capacity_kw", conv=milli("rated_mw"), **REQ),
                    _F("--stack-count", type=int, **REQ),
                    _F(
                        "--efficiency-percent",
                        kw="efficiency_bp",
                        conv=percent("efficiency"),
                        **REQ,
                    ),
                    _F("--commissioned-on"),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list electrolysers with confirmed production totals",
                "electrolysers",
                _ELECTROLYSER,
                hydrogen.list_electrolysers,
                (
                    _SITE_FILTER,
                    _F("--status", choices=hydrogen.ELECTROLYSER_STATUSES),
                    _F("--technology", choices=hydrogen.TECHNOLOGIES),
                ),
            ),
            _R("show", "show one electrolyser", *unit, hydrogen.get_electrolyser, _CODE_ONLY),
            _cf.status_leaf(
                "status",
                "commissioning/operational/maintenance/decommissioned",
                "electrolyser",
                hydrogen.set_electrolyser_status,
                hydrogen.ELECTROLYSER_STATUSES,
            ),
        ),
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
                    _NOTE,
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
                    _SITE_FILTER,
                    _F("--status", choices=hydrogen.PRODUCTION_STATUSES),
                    _F("--period-on"),
                ),
            ),
            _R(
                "production-show",
                "show one production record",
                *record,
                hydrogen.get_production,
                _CODE_ONLY,
            ),
            _cf.status_leaf(
                "production-status",
                "draft -> confirmed (second person) -> locked",
                "hydrogen_production",
                hydrogen.set_production_status,
                hydrogen.PRODUCTION_STATUSES,
                (_ON,),
            ),
            lines_report_command(
                "summary",
                "confirmed production, monthly trend, inventory by site",
                "hydrogen_summary",
                hydrogen_reports.hydrogen_summary,
                (_SITE_FILTER, _ELECTROLYSER_FILTER),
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
                    _SITE_FILTER,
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
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list storage vessels with inventory and headroom",
                "hydrogen_storage",
                _STORAGE,
                hydrogen_storage.list_storage,
                (
                    _SITE_FILTER,
                    _F("--status", choices=hydrogen_storage.STORAGE_STATUSES),
                    _F("--storage-type", choices=hydrogen_storage.STORAGE_TYPES),
                ),
            ),
            _R(
                "show", "show one storage vessel", *vessel, hydrogen_storage.get_storage, _CODE_ONLY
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
                    _NOTE,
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
                    _SITE_FILTER,
                    _F("--direction", choices=hydrogen_storage.DIRECTIONS),
                    _F("--status", choices=hydrogen_storage.MOVEMENT_STATUSES),
                ),
            ),
            _R(
                "movement-show",
                "show one storage movement",
                *movement,
                hydrogen_storage.get_movement,
                _CODE_ONLY,
            ),
            _E(
                "movement-cancel",
                "cancel a movement (second person); inventory reverses",
                *movement,
                hydrogen_storage.cancel_movement,
                _CODE_ON,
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
                    _SITE_FILTER,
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
