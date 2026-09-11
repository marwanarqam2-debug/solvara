"""CLI for green hydrogen: electrolysers, production and storage.

Split from ``cli_hydrogen`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_hydrogen``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import hydrogen
from solvara.cli_common import Columns, SubParsers, command_group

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
_STORAGE_FILTER = _F("--storage", kw="storage_code")
_ELECTROLYSER_FILTER = _F("--electrolyser", kw="electrolyser_code")
_KG = _F("--quantity-kg", kw="quantity_kg_milli", conv=milli("quantity_kg"), **REQ)
_PRESSURE = _F("--pressure-bar", kw="pressure_bar_milli", conv=milli("pressure_bar"), **REQ)


_summary_lines = _cf.report_lines(
    "produced {hydrogen_kg} kg from {electricity_kwh} kWh in {records} confirmed records "
    "({draft_records} draft); inventory {inventory_kg_milli} milli-kg of "
    "{capacity_kg_milli} capacity",
    (
        "trend",
        ["period", "records", "hydrogen_kg_milli", "electricity_kwh", "specific_milli_kwh_per_kg"],
    ),
    ("sites", ["site", "storage_count", "inventory_kg", "headroom_kg_milli", "fill_bp"]),
)


_inventory_lines = _cf.report_lines(
    "{storage_count} vessels holding {inventory_kg} kg as of {as_of}; {stale_count} stale, "
    "{nearly_full_count} nearly full",
    (
        "vessels",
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


_outlier_lines = _cf.report_lines(
    "{outlier_count} of {examined} production records deviate over {threshold_bp} bp from "
    "nameplate",
    (
        "outliers",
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
                    _cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list electrolysers with confirmed production totals",
                "electrolysers",
                _ELECTROLYSER,
                hydrogen.list_electrolysers,
                (
                    _cf.SITE_FILTER_FIELD,
                    _F("--status", choices=hydrogen.ELECTROLYSER_STATUSES),
                    _F("--technology", choices=hydrogen.TECHNOLOGIES),
                ),
            ),
            _R(
                "show",
                "show one electrolyser",
                *unit,
                hydrogen.get_electrolyser,
                _cf.CODE_ONLY_FIELDS,
            ),
            _cf.status_leaf(
                "status",
                "commissioning/operational/maintenance/decommissioned",
                "electrolyser",
                hydrogen.set_electrolyser_status,
                hydrogen.ELECTROLYSER_STATUSES,
            ),
        ),
    )
