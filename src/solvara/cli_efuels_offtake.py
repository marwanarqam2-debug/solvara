"""CLI for e-fuel offtake, safety and carbon-intensity groups.

Split from cli_efuels at the offtake seam: plants, loops,
catalysts, tanks and terminals register there; contracts,
shipments, safety cases and intensity records register here,
re-exported through cli_efuels.register.
"""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import ef_intensity, ef_offtake, ef_reports, ef_safety, ef_shipments
from solvara.cli_common import Columns, SubParsers
from solvara.render import Payload

_F = _cf.field
REQ = _cf.REQ
money, percent, tenths = _cf.money, _cf.percent, _cf.tenths
headline_lines = _cf.headline_lines
lines_report_command = _cf.lines_report_command

_CONTRACT: Columns = [
    "code",
    "plant",
    "buyer",
    "starts_on",
    "ends_on",
    "total_tonnes",
    "delivered_tonnes",
    "remaining_tonnes",
    "take_or_pay_shortfall_tonnes",
    "status",
]
_SHIPMENT: Columns = [
    "code",
    "contract",
    "buyer",
    "plant",
    "terminal",
    "tank",
    "quantity_tonnes",
    "loaded_on",
    "delivered_on",
    "carbon_tenths_g_per_mj",
    "status",
]
_SAFETY: Columns = [
    "code",
    "plant",
    "title",
    "kind",
    "issued_on",
    "expires_on",
    "days_to_expiry",
    "status",
]
_INTENSITY: Columns = [
    "code",
    "plant",
    "period",
    "production_tonnes",
    "specific_energy_kwh_per_tonne",
    "renewable_share_bp",
    "carbon_tenths_g_per_mj",
    "above_carbon_limit",
    "status",
]

_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_PLANT_REQ, _PLANT_FILTER = _cf.ref_fields("plant")
_TANK_REQ, _TANK_FILTER = _cf.ref_fields("tank")
_CONTRACT_REQ, _CONTRACT_FILTER = _cf.ref_fields("contract")
_TERMINAL_REQ, _TERMINAL_FILTER = _cf.ref_fields("terminal")


def _contract_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['contract_count']} contracts as of {report['as_of']}:"
        f" {report['delivered_tonnes']} t delivered,"
        f" {report['remaining_tonnes']} t remaining",
        (
            list(report["contracts"]),
            [
                "contract",
                "plant",
                "buyer",
                "status",
                "ends_on",
                "delivered_tonnes",
                "take_or_pay_shortfall_tonnes",
                "concern",
            ],
        ),
    )


def _safety_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['safety_case_count']} live safety cases as of"
        f" {report['as_of']}: {len(report['expired'])} expired,"
        f" {len(report['expiring'])} expiring within"
        f" {report['within_days']} days,"
        f" {len(report['catalysts_due'])} catalysts past due",
        (
            list(report["safety_cases"]),
            ["safety_case", "plant", "kind", "status", "expires_on", "days_to_expiry"],
        ),
        (
            list(report["catalysts_due"]),
            ["catalyst", "loop", "plant", "kind", "replacement_due_on"],
        ),
    )


def _intensity_lines(report: Payload) -> list[str]:
    return headline_lines(
        f"{report['verified_count']} verified intensity records as of"
        f" {report['as_of']}: {report['verified_production_tonnes']} t,"
        f" weighted carbon {report['weighted_carbon_tenths_g_per_mj']}"
        " tenths g/MJ",
        (
            list(report["records"]),
            [
                "record",
                "plant",
                "period",
                "status",
                "production_tonnes",
                "carbon_tenths_g_per_mj",
                "above_carbon_limit",
            ],
        ),
    )



def register_offtake(sub: SubParsers) -> None:
        _cf.register_group(
            sub,
            "efcontract",
            "offtake contracts",
            "ef_contract",
            _CONTRACT,
            label="contract",
            add=(
                ef_offtake.add_contract,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--buyer", **REQ),
                    _F("--starts-on", **REQ),
                    _F("--ends-on", **REQ),
                    _F("--total-tonnes", type=int, **REQ),
                    _F(
                        "--price-usd-per-tonne",
                        kw="price_cents_per_tonne",
                        conv=money("price_per_tonne"),
                        **REQ,
                    ),
                    _F(
                        "--take-or-pay-percent",
                        kw="take_or_pay_bp",
                        conv=percent("take_or_pay"),
                        **REQ,
                    ),
                    _F(
                        "--max-carbon-g-per-mj",
                        kw="max_carbon_tenths_g_per_mj",
                        conv=tenths("max_carbon"),
                        **REQ,
                    ),
                    _NOTE,
                ),
            ),
            list_filters=(
                _PLANT_FILTER,
                _F("--buyer"),
                _F("--status", choices=ef_offtake.CONTRACT_STATUSES),
            ),
            get_one=ef_offtake.get_contract,
            list_fn=ef_offtake.list_contracts,
            status=(ef_offtake.set_contract_status, ef_offtake.CONTRACT_STATUSES, ()),
            extra=(
                lines_report_command(
                    "report",
                    "offtake fulfilment and take-or-pay shortfall",
                    "ef_contract_report",
                    ef_reports.contract_report,
                    (_PLANT_FILTER, _F("--as-of"), _F("--within-days", type=int, default=90)),
                    _contract_lines,
                    negative="has_contract_concern",
                ),
            ),
        )
        _cf.register_group(
            sub,
            "efshipment",
            "product shipments to buyers",
            "ef_shipment",
            _SHIPMENT,
            label="shipment",
            add=(
                ef_shipments.add_shipment,
                (
                    _F("code"),
                    _CONTRACT_REQ,
                    _TERMINAL_REQ,
                    _TANK_REQ,
                    _F("--quantity-tonnes", type=int, **REQ),
                    _F("--carrier", **REQ),
                    _ON,
                    _NOTE,
                ),
            ),
            list_filters=(
                _CONTRACT_FILTER,
                _TERMINAL_FILTER,
                _TANK_FILTER,
                _F("--status", choices=ef_shipments.SHIPMENT_STATUSES),
            ),
            get_one=ef_shipments.get_shipment,
            list_fn=ef_shipments.list_shipments,
            status=(ef_shipments.set_shipment_status, ef_shipments.SHIPMENT_STATUSES, (_ON,)),
        )
        _cf.register_group(
            sub,
            "efsafety",
            "plant safety cases",
            "ef_safety_case",
            _SAFETY,
            label="safety case",
            add=(
                ef_safety.add_safety,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--title", **REQ),
                    _F("--kind", choices=ef_safety.SAFETY_KINDS, **REQ),
                    _F("--issued-on", **REQ),
                    _F("--expires-on", **REQ),
                    _NOTE,
                ),
            ),
            list_filters=(
                _PLANT_FILTER,
                _F("--kind", choices=ef_safety.SAFETY_KINDS),
                _F("--status", choices=ef_safety.SAFETY_STATUSES),
            ),
            get_one=ef_safety.get_safety,
            list_fn=ef_safety.list_safety,
            status=(ef_safety.set_safety_status, ef_safety.SAFETY_STATUSES, (_ON,)),
            extra=(
                lines_report_command(
                    "report",
                    "safety cases expired or expiring; catalysts past due",
                    "ef_safety_report",
                    ef_reports.safety_report,
                    (_F("--as-of"), _F("--within-days", type=int, default=90)),
                    _safety_lines,
                    negative="has_safety_concern",
                ),
            ),
        )
        _cf.register_group(
            sub,
            "efintensity",
            "energy and carbon intensity records",
            "ef_intensity_record",
            _INTENSITY,
            label="intensity record",
            add=(
                ef_intensity.add_intensity,
                (
                    _F("code"),
                    _PLANT_REQ,
                    _F("--period", **REQ),
                    _F("--production-tonnes", type=int, **REQ),
                    _F("--renewable-energy-mwh", type=int, **REQ),
                    _F("--grid-energy-mwh", type=int, **REQ),
                    _F("--hydrogen-tonnes", type=int, **REQ),
                    _F("--co2-captured-tonnes", type=int, **REQ),
                    _F("--co2-emitted-tonnes", type=int, **REQ),
                    _NOTE,
                ),
            ),
            list_filters=(
                _PLANT_FILTER,
                _F("--period"),
                _F("--status", choices=ef_intensity.INTENSITY_STATUSES),
            ),
            get_one=ef_intensity.get_intensity,
            list_fn=ef_intensity.list_intensity,
            status=(ef_intensity.set_intensity_status, ef_intensity.INTENSITY_STATUSES, (_ON,)),
            extra=(
                lines_report_command(
                    "report",
                    "verified intensity against limit and design energy",
                    "ef_intensity_report",
                    ef_reports.intensity_report,
                    (_PLANT_FILTER, _F("--as-of")),
                    _intensity_lines,
                    negative="has_intensity_concern",
                ),
            ),
        )
