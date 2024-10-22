"""CLI for corporate renewable PPA procurement operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import cppa
from solvara import cppa_matching as matching
from solvara import cppa_reports as reports
from solvara import cppa_settlement as settlement
from solvara.cli_common import SubParsers
from solvara.cli_fields import FieldSpec

_F = _cf.field
REQ = _cf.REQ
_NOTE, _ON = _cf.NOTE_FIELD, _cf.ON_FIELD
_BUYER_REQ, _BUYER_FILTER = _cf.ref_fields("buyer")
_CONTRACT_REQ, _CONTRACT_FILTER = _cf.ref_fields("contract")

_portfolio_lines = _cf.report_lines(
    "{buyer_count} buyers as of {as_of}: {active_count} active, "
    "{below_target_count} below CFE target, {uncovered_count} uncovered, "
    "{recs_retired} RECs retired",
    ("buyers", ["buyer", "region", "status", "target_cfe_bp", "cfe_bp", "active_contracts"]),
)
_contract_lines = _cf.report_lines(
    "{contract_count} contracts as of {as_of}: {active_count} active "
    "({physical_count} physical, {virtual_count} virtual), "
    "{verified_matched_wh} Wh matched, {draft_settlement_count} draft settlements",
    ("contracts", ["contract", "buyer", "kind", "technology", "status", "cfe_bp"]),
)


def _energy(flag: str, kw: str) -> FieldSpec:
    return _F(flag, kw=kw, conv=_cf.energy(kw), **REQ)


def _price(flag: str, kw: str) -> FieldSpec:
    return _F(flag, kw=kw, conv=_cf.price(kw), **REQ)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "cppabuyer",
        "corporate buyer",
        "cpp_buyer",
        ["code", "name", "sector", "region", "target_cfe_percent", "cfe_bp", "status"],
        add=(
            cppa.add_buyer,
            (
                _F("code"),
                _F("--name", **REQ),
                _F("--sector", choices=cppa.SECTORS, **REQ),
                _F("--region", **REQ),
                _energy("--annual-load-kwh", "annual_load_wh"),
                _F(
                    "--target-cfe-percent",
                    kw="target_cfe_bp",
                    conv=_cf.percent("target_cfe"),
                    **REQ,
                ),
                _F("--target-year", type=int, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _F("--status", choices=cppa.BUYER_STATUSES),
            _F("--sector", choices=cppa.SECTORS),
        ),
        get_one=cppa.get_buyer,
        list_fn=cppa.list_buyers,
        status=(cppa.set_buyer_status, cppa.BUYER_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "portfolio CFE position against buyer targets",
                "cpp_portfolio_report",
                reports.portfolio_report,
                (_F("--as-of"),),
                _portfolio_lines,
                negative="has_portfolio_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "cppacontract",
        "corporate PPA contract",
        "cpp_contract",
        ["code", "buyer", "seller", "kind", "technology", "region", "cfe_bp", "status"],
        add=(
            cppa.add_contract,
            (
                _F("code"),
                _BUYER_REQ,
                _F("--seller", **REQ),
                _F("--kind", choices=cppa.CONTRACT_KINDS, **REQ),
                _F("--technology", choices=cppa.TECHNOLOGIES, **REQ),
                _F("--region", **REQ),
                _F("--signed-on", **REQ),
                _F("--starts-on", **REQ),
                _F("--ends-on", **REQ),
                _F("--capacity-kw", kw="capacity_w", conv=_cf.power("capacity"), **REQ),
                _energy("--annual-volume-kwh", "annual_volume_wh"),
                _price("--price-usd-per-kwh", "price_micro_cents_per_kwh"),
                _F(
                    "--escalation-percent",
                    kw="escalation_bp",
                    conv=_cf.percent("escalation"),
                    **REQ,
                ),
                _F("--rec-included", action="store_true"),
                _F("--additionality-required", action="store_true"),
                _NOTE,
            ),
        ),
        list_filters=(
            _BUYER_FILTER,
            _F("--status", choices=cppa.CONTRACT_STATUSES),
            _F("--kind", choices=cppa.CONTRACT_KINDS),
            _F("--technology", choices=cppa.TECHNOLOGIES),
        ),
        get_one=cppa.get_contract,
        list_fn=cppa.list_contracts,
        status=(cppa.set_contract_status, cppa.CONTRACT_STATUSES, ()),
        extra=(
            _cf.lines_report_command(
                "report",
                "contract CFE, REC and settlement position",
                "cpp_contract_report",
                reports.contract_report,
                (_BUYER_FILTER, _F("--as-of")),
                _contract_lines,
                negative="has_contract_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "cppahour",
        "hourly matching record",
        "cpp_hour",
        ["code", "contract", "hour_start", "load_kwh", "generation_kwh", "matched_wh", "status"],
        add=(
            matching.add_hour,
            (
                _F("code"),
                _CONTRACT_REQ,
                _F("--hour-start", **REQ),
                _energy("--load-kwh", "load_wh"),
                _energy("--generation-kwh", "generation_wh"),
                _NOTE,
            ),
        ),
        list_filters=(_CONTRACT_FILTER, _F("--status", choices=matching.HOUR_STATUSES)),
        get_one=matching.get_hour,
        list_fn=matching.list_hours,
        status=(matching.set_hour_status, matching.HOUR_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "cppaevidence",
        "additionality evidence",
        "cpp_evidence",
        ["code", "contract", "kind", "project_cod_on", "status"],
        add=(
            matching.add_evidence,
            (
                _F("code"),
                _CONTRACT_REQ,
                _F("--kind", choices=matching.EVIDENCE_KINDS, **REQ),
                _F("--project-cod-on", **REQ),
                _F("--reference", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CONTRACT_FILTER,
            _F("--status", choices=matching.EVIDENCE_STATUSES),
            _F("--kind", choices=matching.EVIDENCE_KINDS),
        ),
        get_one=matching.get_evidence,
        list_fn=matching.list_evidence,
        status=(matching.set_evidence_status, matching.EVIDENCE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "cpparec",
        "REC block",
        "cpp_rec",
        ["code", "contract", "registry", "serial_start", "serial_end", "quantity", "status"],
        add=(
            settlement.add_rec,
            (
                _F("code"),
                _CONTRACT_REQ,
                _F("--registry", choices=settlement.REGISTRIES, **REQ),
                _F("--serial-start", type=int, **REQ),
                _F("--serial-end", type=int, **REQ),
                _F("--vintage-year", type=int, **REQ),
                _F("--issued-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _CONTRACT_FILTER,
            _F("--status", choices=settlement.REC_STATUSES),
            _F("--registry", choices=settlement.REGISTRIES),
        ),
        get_one=settlement.get_rec,
        list_fn=settlement.list_recs,
        status=(settlement.set_rec_status, settlement.REC_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "cppasettle",
        "PPA settlement",
        "cpp_settlement",
        ["code", "contract", "kind", "period_start", "period_end", "amount_usd", "status"],
        add=(
            settlement.add_settlement,
            (
                _F("code"),
                _CONTRACT_REQ,
                _F("--period-start", **REQ),
                _F("--period-end", **REQ),
                _price("--market-price-usd-per-kwh", "market_price_micro_cents_per_kwh"),
                _F("--due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(_CONTRACT_FILTER, _F("--status", choices=settlement.SETTLEMENT_STATUSES)),
        get_one=settlement.get_settlement,
        list_fn=settlement.list_settlements,
        status=(settlement.set_settlement_status, settlement.SETTLEMENT_STATUSES, (_ON,)),
    )
