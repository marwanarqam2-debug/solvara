"""CLI for green hydrogen: electrolysers, production, storage, offtake."""

from __future__ import annotations

from collections.abc import Callable

from solvara import hydrogen, hydrogen_quality, hydrogen_reports, hydrogen_storage, offtake
from solvara.cli_common import Columns, CommandSpec, SubParsers, command_group
from solvara.cli_fields import (
    REQ,
    FieldSpec,
    entity_command,
    field,
    lines_report_command,
    list_command,
    milli,
    or_empty,
    percent,
    price,
    read_command,
    report_command,
    status_command,
)
from solvara.render import Payload, table

_E, _L, _R, _F = entity_command, list_command, read_command, field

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
_CONTRACT: Columns = [
    "code",
    "counterparty",
    "site",
    ("contracted_kg_per_month", "kg/month"),
    ("price_usd_per_kg", "USD/kg"),
    "starts_on",
    "ends_on",
    ("take_or_pay_percent", "take-or-pay"),
    "status",
    ("delivered_kg", "delivered kg"),
    ("invoiced_usd", "invoiced USD"),
]
_DELIVERY: Columns = [
    "code",
    "contract",
    "counterparty",
    "storage",
    "delivery_on",
    ("quantity_kg", "kg"),
    ("amount_usd", "amount USD"),
    "status",
]
_QUALITY: Columns = [
    "code",
    "storage",
    "production",
    "site",
    "test_on",
    ("purity_percent", "purity"),
    "grade",
    "fuel_cell_grade",
    "result",
    "tester",
]
_NOTE = _F("--note", conv=or_empty)
_ON = _F("--on")
_CODE_ONLY = (_F("code"),)
_CODE_ON = (_F("code"), _ON)
_SITE_FILTER = _F("--site", kw="site_code")
_STORAGE_FILTER = _F("--storage", kw="storage_code")
_CONTRACT_FILTER = _F("--contract", kw="contract_code")
_ELECTROLYSER_FILTER = _F("--electrolyser", kw="electrolyser_code")
_KG = _F("--quantity-kg", kw="quantity_kg_milli", conv=milli("quantity_kg"), **REQ)


def _status_leaf(
    name: str,
    help_text: str,
    key: str,
    fn: Callable[..., Payload],
    statuses: tuple[str, ...],
    extra: tuple[FieldSpec, ...] = (),
) -> CommandSpec:
    """Lifecycle leaf: code + status choices (+ optional extra fields)."""
    return status_command(
        name,
        help_text,
        key,
        fn,
        (_F("code"), _F("status", choices=statuses), *extra),
    )


def _summary_lines(report: Payload) -> list[str]:
    lines = [
        f"produced {report['hydrogen_kg']} kg from {report['electricity_kwh']} kWh"
        f" in {report['records']} confirmed records"
        f" ({report['draft_records']} draft); inventory"
        f" {report['inventory_kg_milli']} milli-kg of"
        f" {report['capacity_kg_milli']} capacity"
    ]
    lines += table(
        list(report["trend"]),
        ["period", "records", "hydrogen_kg_milli", "electricity_kwh", "specific_milli_kwh_per_kg"],
    )
    lines += table(
        list(report["sites"]),
        ["site", "storage_count", "inventory_kg", "headroom_kg_milli", "fill_bp"],
    )
    return lines


def _inventory_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['storage_count']} vessels holding {report['inventory_kg']} kg"
        f" as of {report['as_of']}; {report['stale_count']} stale,"
        f" {report['nearly_full_count']} nearly full"
    ]
    lines += table(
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
    )
    return lines


def _outlier_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['outlier_count']} of {report['examined']} production records"
        f" deviate over {report['threshold_bp']} bp from nameplate"
    ]
    lines += table(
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
    )
    return lines


def _history_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['month_count']} months, {report['shortfall_months']} short,"
        f" liability {report['shortfall_liability_usd']} USD"
    ]
    lines += table(
        list(report["months"]),
        [
            "period",
            "contracted_kg_milli",
            "delivered_kg_milli",
            "shortfall_kg_milli",
            "shortfall_liability_cents",
            "fulfilment_bp",
        ],
    )
    return lines


def _ledger_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['count']} deliveries; delivered"
        f" {report['delivered_kg_milli']} milli-kg, invoiced"
        f" {report['invoiced_usd']} USD"
    ]
    lines += table(
        list(report["entries"]),
        [
            "date",
            "code",
            "contract",
            "counterparty",
            "storage",
            "quantity_kg",
            "amount_cents",
            "status",
        ],
    )
    return lines


def _quality_lines(report: Payload) -> list[str]:
    lines = [
        f"{report['test_count']} tests, {report['pass_count']} passed,"
        f" {report['fuel_cell_count']} fuel-cell grade"
    ]
    lines += table(
        list(report["latest"]),
        ["source", "source_kind", "site", "test", "test_on", "purity_bp", "grade", "result"],
    )
    return lines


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
            _status_leaf(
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
            _status_leaf(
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
                    _F(
                        "--pressure-bar", kw="pressure_bar_milli", conv=milli("pressure_bar"), **REQ
                    ),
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
            _status_leaf(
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


def _offtake_group(sub: SubParsers) -> None:
    contract = ("offtake_contract", _CONTRACT)
    delivery = ("offtake_delivery", _DELIVERY)
    command_group(
        sub,
        "offtake",
        "hydrogen offtake contracts, deliveries and fulfilment",
        (
            _E(
                "contract-add",
                "draft an offtake contract with take-or-pay terms",
                *contract,
                offtake.add_contract,
                (
                    _F("code"),
                    _F("--counterparty", **REQ),
                    _F("--site", kw="site_code", **REQ),
                    _F(
                        "--contracted-kg",
                        kw="contracted_kg_milli",
                        conv=milli("contracted_kg"),
                        **REQ,
                    ),
                    _F(
                        "--price-usd-per-kg",
                        kw="price_micro_cents_per_kg",
                        conv=price("price_per_kg"),
                        **REQ,
                    ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F(
                        "--take-or-pay-percent",
                        kw="take_or_pay_bp",
                        conv=percent("take_or_pay"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            _L(
                "contract-list",
                "list offtake contracts with delivered/invoiced totals",
                "offtake_contracts",
                _CONTRACT,
                offtake.list_contracts,
                (
                    _SITE_FILTER,
                    _F("--status", choices=offtake.CONTRACT_STATUSES),
                    _F("--counterparty"),
                ),
            ),
            _R(
                "contract-show",
                "show one offtake contract",
                *contract,
                offtake.get_contract,
                _CODE_ONLY,
            ),
            _status_leaf(
                "contract-status",
                "draft/active/suspended/expired/terminated",
                "offtake_contract",
                offtake.set_contract_status,
                offtake.CONTRACT_STATUSES,
            ),
            _E(
                "delivery-add",
                "schedule a delivery against an active contract",
                *delivery,
                offtake.add_delivery,
                (
                    _F("code"),
                    _F("--contract", kw="contract_code", **REQ),
                    _STORAGE_FILTER_REQUIRED,
                    _F("--delivery-on", **REQ),
                    _KG,
                    _NOTE,
                ),
            ),
            _L(
                "delivery-list",
                "list offtake deliveries",
                "offtake_deliveries",
                _DELIVERY,
                offtake.list_deliveries,
                (
                    _CONTRACT_FILTER,
                    _STORAGE_FILTER,
                    _F("--status", choices=offtake.DELIVERY_STATUSES),
                ),
            ),
            _R(
                "delivery-show",
                "show one offtake delivery",
                *delivery,
                offtake.get_delivery,
                _CODE_ONLY,
            ),
            _E(
                "delivery-deliver",
                "deliver a scheduled delivery; draws storage inventory",
                *delivery,
                offtake.deliver_delivery,
                _CODE_ONLY,
            ),
            _E(
                "delivery-invoice",
                "invoice a delivered delivery at the contract price",
                *delivery,
                offtake.invoice_delivery,
                _CODE_ONLY,
            ),
            _E(
                "delivery-cancel",
                "cancel a scheduled/delivered delivery; stock returns",
                *delivery,
                offtake.cancel_delivery,
                _CODE_ONLY,
            ),
            report_command(
                "fulfilment",
                "one month vs take-or-pay floor; exit 1 while short",
                "offtake_fulfilment",
                hydrogen_reports.fulfilment_report,
                (_F("--contract", kw="contract_code", **REQ), _F("--period", **REQ)),
                negative="shortfall",
            ),
            lines_report_command(
                "history",
                "month-by-month take-or-pay history; exit 1 while any month short",
                "offtake_history",
                hydrogen_reports.fulfilment_history,
                (_F("--contract", kw="contract_code", **REQ), _F("--through")),
                _history_lines,
                negative=lambda r: bool(r["shortfall_months"]),
            ),
            lines_report_command(
                "ledger",
                "chronological delivery ledger export with totals",
                "offtake_ledger",
                hydrogen_reports.delivery_ledger,
                (
                    _CONTRACT_FILTER,
                    _F("--from", dest="from_on", kw="from_on"),
                    _F("--to", dest="to_on", kw="to_on"),
                ),
                _ledger_lines,
            ),
        ),
    )


def _quality_group(sub: SubParsers) -> None:
    test = ("quality_test", _QUALITY)
    command_group(
        sub,
        "h2quality",
        "hydrogen purity quality tests",
        (
            _E(
                "add",
                "record a purity test on one storage vessel or production run",
                *test,
                hydrogen_quality.add_quality_test,
                (
                    _F("code"),
                    _STORAGE_FILTER,
                    _F("--production", kw="production_code"),
                    _F("--test-on", **REQ),
                    _F("--purity-percent", kw="purity_bp", conv=percent("purity"), **REQ),
                    _F("--result", choices=hydrogen_quality.RESULTS, **REQ),
                    _F("--tester", **REQ),
                    _F("--contaminants", conv=or_empty),
                    _NOTE,
                ),
            ),
            _L(
                "list",
                "list quality tests with grade and fuel-cell flag",
                "quality_tests",
                _QUALITY,
                hydrogen_quality.list_quality_tests,
                (
                    _STORAGE_FILTER,
                    _F("--production", kw="production_code"),
                    _F("--result", choices=hydrogen_quality.RESULTS),
                ),
            ),
            _R(
                "show",
                "show one quality test",
                *test,
                hydrogen_quality.get_quality_test,
                _CODE_ONLY,
            ),
            lines_report_command(
                "summary",
                "pass and fuel-cell rates; exit 1 while a latest test failed",
                "quality_summary",
                hydrogen_quality.quality_summary,
                (_STORAGE_FILTER, _SITE_FILTER),
                _quality_lines,
                negative="failed",
            ),
        ),
    )


def register(sub: SubParsers) -> None:
    _electrolyser_group(sub)
    _hydrogen_group(sub)
    _storage_group(sub)
    _offtake_group(sub)
    _quality_group(sub)
