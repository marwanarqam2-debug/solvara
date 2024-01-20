"""CLI for hydrogen offtake contracts, deliveries and quality tests.

Split from ``cli_hydrogen`` at the offtake seam: electrolysers,
production and storage stay there; the commercial offtake surface
and purity quality tests register from here.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import hydrogen_quality, hydrogen_reports, offtake, offtake_deliveries
from solvara.cli_common import Columns, SubParsers, command_group
from solvara.render import Payload

_E, _L, _R, _F = _cf.entity_command, _cf.list_command, _cf.read_command, _cf.field
REQ, FROM_TO_FIELDS = _cf.REQ, _cf.FROM_TO_FIELDS
milli, or_empty, percent, price = _cf.milli, _cf.or_empty, _cf.percent, _cf.price
lines_report_command, report_command = _cf.lines_report_command, _cf.report_command
headline_lines = _cf.headline_lines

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
_SITE_FILTER = _F("--site", kw="site_code")
_STORAGE_FILTER = _F("--storage", kw="storage_code")
_STORAGE_FILTER_REQUIRED = _F("--storage", kw="storage_code", **REQ)
_CONTRACT_FILTER = _F("--contract", kw="contract_code")
_CONTAMINANTS = _F("--contaminants", conv=or_empty)
_TAKE_OR_PAY = _F("--take-or-pay-percent", kw="take_or_pay_bp", conv=percent("take_or_pay"), **REQ)
_KG = _F("--quantity-kg", kw="quantity_kg_milli", conv=milli("quantity_kg"), **REQ)


def _history_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['month_count']} months, {report['shortfall_months']} short,"
        f" liability {report['shortfall_liability_usd']} USD",
        (
            list(report["months"]),
            [
                "period",
                "contracted_kg_milli",
                "delivered_kg_milli",
                "shortfall_kg_milli",
                "shortfall_liability_cents",
                "fulfilment_bp",
            ],
        ),
    )


def _delivery_ledger_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['count']} deliveries; delivered"
        f" {report['delivered_kg_milli']} milli-kg, invoiced"
        f" {report['invoiced_usd']} USD",
        (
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
        ),
    )


def _quality_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['test_count']} tests, {report['pass_count']} passed,"
        f" {report['fuel_cell_count']} fuel-cell grade",
        (
            list(report["latest"]),
            ["source", "source_kind", "site", "test", "test_on", "purity_bp", "grade", "result"],
        ),
    )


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
                offtake.add_offtake_contract,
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
                    _TAKE_OR_PAY,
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
            _cf.status_leaf(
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
                offtake_deliveries.add_delivery,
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
                offtake_deliveries.list_deliveries,
                (
                    _CONTRACT_FILTER,
                    _STORAGE_FILTER,
                    _F("--status", choices=offtake_deliveries.DELIVERY_STATUSES),
                ),
            ),
            _R(
                "delivery-show",
                "show one offtake delivery",
                *delivery,
                offtake_deliveries.get_delivery,
                _CODE_ONLY,
            ),
            _E(
                "delivery-deliver",
                "deliver a scheduled delivery; draws storage inventory",
                *delivery,
                offtake_deliveries.deliver_delivery,
                _CODE_ONLY,
            ),
            _E(
                "delivery-invoice",
                "invoice a delivered delivery at the contract price",
                *delivery,
                offtake_deliveries.invoice_delivery,
                _CODE_ONLY,
            ),
            _E(
                "delivery-cancel",
                "cancel a scheduled/delivered delivery; stock returns",
                *delivery,
                offtake_deliveries.cancel_delivery,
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
                    *FROM_TO_FIELDS,
                ),
                _delivery_ledger_lines,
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
                    _CONTAMINANTS,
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


def register_offtake(sub: SubParsers) -> None:
    _offtake_group(sub)
    _quality_group(sub)
