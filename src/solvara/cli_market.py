"""CLI for market prices, trade positions and PPA settlement."""

from __future__ import annotations  # noqa: I001

from solvara import cli_common as cc
from solvara import cli_fields as cf
from solvara import market, ppa, ppa_settlements, trading, trading_reports

from solvara.cli_market_fields import (
    _PRICE as _PRICE,
    _POSITION as _POSITION,
    _TERMS as _TERMS,
    _SETTLEMENT as _SETTLEMENT,
    _F as _F,
    _E as _E,
    _L as _L,
    _R as _R,
    _FROM as _FROM,
    _TO as _TO,
    _REGION as _REGION,
    _PRICE_FIELD as _PRICE_FIELD,
    _KIND as _KIND,
    _SERIES as _SERIES,
    _market_group as _market_group,
)


def _trade_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "trade",
        "trade positions, P&L, hedging and imbalance",
        (
            _E(
                "add",
                "open a signed trade position",
                "trade_position",
                _POSITION,
                trading.add_position,
                (
                    cf.CODE_FIELD,
                    cf.SITE_FIELD,
                    _REGION,
                    _KIND,
                    _FROM,
                    _TO,
                    _F("--volume-kwh", kw="volume_wh", conv=cf.energy("volume_kwh"), **cf.REQ),
                    _PRICE_FIELD,
                    _F("--counterparty", **cf.REQ),
                    cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list trade positions",
                "trade_positions",
                _POSITION,
                trading.list_positions,
                (
                    cf.SITE_FILTER_FIELD,
                    _F("--status", choices=trading.POSITION_STATUSES),
                    _F("--region"),
                    _F("--kind", choices=market.PRICE_KINDS),
                ),
            ),
            _R(
                "show",
                "show one trade position",
                "trade_position",
                _POSITION,
                trading.get_position,
                (cf.CODE_FIELD,),
            ),
            _E(
                "close",
                "close an open position at a price",
                "trade_position",
                _POSITION,
                trading.close_position,
                (
                    cf.CODE_FIELD,
                    _F(
                        "--close-price-usd-per-kwh",
                        kw="close_price_micro_cents_per_kwh",
                        conv=cf.price("close_price"),
                        **cf.REQ,
                    ),
                ),
            ),
            _E(
                "settle",
                "settle a closed position (second person)",
                "trade_position",
                _POSITION,
                trading.settle_position,
                (cf.CODE_FIELD,),
            ),
            _R(
                "pnl",
                "realized or mark-to-market P&L of one position",
                "pnl",
                [
                    "code",
                    "site",
                    "status",
                    "direction",
                    "volume_wh",
                    "pnl_kind",
                    "pnl_cents",
                    "pnl_usd",
                    "complete",
                ],
                trading.position_pnl,
                (cf.CODE_FIELD,),
            ),
            cf.report_command(
                "hedge",
                "net open position against forecast generation",
                "hedge",
                trading_reports.hedge_report,
                (cf.SITE_FIELD, _FROM, _TO, _F("--source")),
                negative=lambda r: bool(r["over_hedged"] or r["partial"]),
            ),
            cf.report_command(
                "imbalance",
                "imbalance charge for forecast deviation",
                "imbalance",
                trading_reports.imbalance_report,
                (
                    cf.SITE_FIELD,
                    _REGION,
                    _FROM,
                    _TO,
                    _F(
                        "--forecast-kwh",
                        kw="forecast_volume_wh",
                        conv=cf.opt(cf.energy("forecast_kwh"), None),
                    ),
                    _F(
                        "--actual-kwh",
                        kw="actual_volume_wh",
                        conv=cf.opt(cf.energy("actual_kwh"), None),
                    ),
                    _F("--source"),
                ),
                negative="partial",
            ),
            cf.report_command(
                "report",
                "position and PPA totals by site over a period",
                "trading_report",
                trading_reports.trading_report,
                (_FROM, _TO, cf.SITE_FILTER_FIELD),
                negative="partial",
            ),
            cf.report_command(
                "limits",
                "open volume against the capacity-hour limit",
                "limits",
                trading_reports.position_limits,
                (cf.SITE_FIELD, _FROM, _TO),
                negative="over_limit",
            ),
        ),
    )


def _ppa_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "ppa",
        "PPA terms and clamped settlement",
        (
            _E(
                "add",
                "attach floor/cap/share terms to a ppa contract",
                "ppa",
                _TERMS,
                ppa.add_terms,
                (
                    cf.CODE_FIELD,
                    _F("--contract", kw="contract_code", **cf.REQ),
                    _REGION,
                    _F("--price-kind", choices=market.PRICE_KINDS, default="day_ahead"),
                    _F(
                        "--floor-usd-per-kwh",
                        kw="floor_micro_cents_per_kwh",
                        conv=cf.price("floor_price"),
                        **cf.REQ,
                    ),
                    _F(
                        "--cap-usd-per-kwh",
                        kw="cap_micro_cents_per_kwh",
                        conv=cf.price("cap_price"),
                        **cf.REQ,
                    ),
                    _F("--share-percent", kw="share_bp", conv=cf.percent("share"), default="100"),
                    _F("--settlement-kind", choices=ppa.SETTLEMENT_KINDS, default="physical"),
                    cf.NOTE_FIELD,
                ),
            ),
            _L(
                "list",
                "list PPA terms",
                "ppa_terms",
                _TERMS,
                ppa.list_terms,
                (
                    cf.SITE_FILTER_FIELD,
                    _F("--contract", kw="contract_code"),
                    _F("--region"),
                    _F("--settlement-kind", choices=ppa.SETTLEMENT_KINDS),
                ),
            ),
            _R("show", "show one PPA terms record", "ppa", _TERMS, ppa.get_terms, (cf.CODE_FIELD,)),
            _E(
                "settle",
                "create a draft PPA settlement for a period",
                "ppa_settlement",
                _SETTLEMENT,
                ppa_settlements.settle_ppa,
                (
                    cf.CODE_FIELD,
                    _F("--ppa", kw="ppa_code", **cf.REQ),
                    _FROM,
                    _TO,
                ),
            ),
            _L(
                "settlements",
                "list PPA settlements",
                "ppa_settlements",
                _SETTLEMENT,
                ppa_settlements.list_settlements,
                (
                    _F("--ppa", kw="ppa_code"),
                    _F("--status", choices=ppa_settlements.SETTLEMENT_STATUSES),
                ),
            ),
            _R(
                "settlement-show",
                "show one PPA settlement",
                "ppa_settlement",
                _SETTLEMENT,
                ppa_settlements.get_settlement,
                (cf.CODE_FIELD,),
            ),
            _E(
                "finalize",
                "finalize a draft PPA settlement (second person)",
                "ppa_settlement",
                _SETTLEMENT,
                ppa_settlements.finalize_settlement,
                (cf.CODE_FIELD, _F("--accept-partial", action="store_true")),
            ),
            _E(
                "void",
                "void a PPA settlement with a reason",
                "ppa_settlement",
                _SETTLEMENT,
                ppa_settlements.void_settlement,
                (cf.CODE_FIELD, _F("--reason", **cf.REQ)),
            ),
        ),
    )


def register(sub: cc.SubParsers) -> None:
    _market_group(sub)
    _trade_group(sub)
    _ppa_group(sub)
