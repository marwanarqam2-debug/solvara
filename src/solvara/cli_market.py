"""CLI for market prices, trade positions and PPA settlement."""

from __future__ import annotations

from solvara import cli_common as cc
from solvara import cli_fields as cf
from solvara import market, ppa, ppa_settlements, trading, trading_reports

_PRICE: cc.Columns = [
    "code",
    "region",
    "kind",
    "period_start",
    "period_end",
    "price_usd_per_kwh",
    "source",
]
_POSITION: cc.Columns = [
    "code",
    "site",
    "region",
    "kind",
    "period_start",
    "period_end",
    "direction",
    "volume_kwh",
    "price_usd_per_kwh",
    "counterparty",
    "status",
    "realized_pnl_usd",
]
_TERMS: cc.Columns = [
    "code",
    "contract",
    "site",
    "counterparty",
    "contract_status",
    "region",
    "price_kind",
    "floor_usd_per_kwh",
    "cap_usd_per_kwh",
    "share",
    "settlement_kind",
]
_SETTLEMENT: cc.Columns = [
    "code",
    "ppa",
    "contract",
    "site",
    "period_start",
    "period_end",
    "export_kwh",
    "floor_bound",
    "cap_bound",
    "amount_usd",
    "partial",
    "status",
]
_F, _E, _L, _R = cf.field, cf.entity_command, cf.list_command, cf.read_command
_FROM = _F("--from", kw="period_start", dest="from_at", **cf.REQ)
_TO = _F("--to", kw="period_end", dest="to_at", **cf.REQ)
_REGION = _F("--region", **cf.REQ)
_KIND = _F("--kind", choices=market.PRICE_KINDS, **cf.REQ)
_SITE = _F("--site", kw="site_code", **cf.REQ)
_SERIES = (_REGION, _KIND, _FROM, _TO)


def _market_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "market",
        "hourly energy market prices",
        (
            _E(
                "price-add",
                "record one hourly price slot",
                "market_price",
                _PRICE,
                market.add_price,
                (
                    _F("code"),
                    _REGION,
                    _KIND,
                    _F("--period-start", **cf.REQ),
                    _F("--period-end", **cf.REQ),
                    _F(
                        "--price-usd-per-kwh",
                        kw="price_micro_cents_per_kwh",
                        conv=cf.price("price"),
                        **cf.REQ,
                    ),
                    _F("--source", **cf.REQ),
                    _F("--note", conv=cf.or_empty),
                ),
            ),
            _L(
                "price-list",
                "list market prices",
                "market_prices",
                _PRICE,
                market.list_prices,
                (
                    _F("--region"),
                    _F("--kind", choices=market.PRICE_KINDS),
                    _F("--from", kw="period_from", dest="from_at"),
                    _F("--to", kw="period_to", dest="to_at"),
                ),
            ),
            _R(
                "price-show",
                "show one market price",
                "market_price",
                _PRICE,
                market.get_price,
                (_F("code"),),
            ),
            cf.report_command(
                "completeness",
                "hourly completeness of one price series",
                "completeness",
                market.completeness,
                _SERIES,
                negative="missing_slots",
            ),
            cf.report_command(
                "average",
                "exact average price over a period, gaps stated",
                "average",
                market.average_price,
                _SERIES,
                negative="missing_slots",
            ),
        ),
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
                    _F("code"),
                    _SITE,
                    _REGION,
                    _KIND,
                    _FROM,
                    _TO,
                    _F("--volume-kwh", kw="volume_wh", conv=cf.energy("volume_kwh"), **cf.REQ),
                    _F(
                        "--price-usd-per-kwh",
                        kw="price_micro_cents_per_kwh",
                        conv=cf.price("price"),
                        **cf.REQ,
                    ),
                    _F("--counterparty", **cf.REQ),
                    _F("--note", conv=cf.or_empty),
                ),
            ),
            _L(
                "list",
                "list trade positions",
                "trade_positions",
                _POSITION,
                trading.list_positions,
                (
                    _F("--site", kw="site_code"),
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
                (_F("code"),),
            ),
            _E(
                "close",
                "close an open position at a price",
                "trade_position",
                _POSITION,
                trading.close_position,
                (
                    _F("code"),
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
                (_F("code"),),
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
                (_F("code"),),
            ),
            cf.report_command(
                "hedge",
                "net open position against forecast generation",
                "hedge",
                trading_reports.hedge_report,
                (_SITE, _FROM, _TO, _F("--source")),
                negative=lambda r: bool(r["over_hedged"] or r["partial"]),
            ),
            cf.report_command(
                "imbalance",
                "imbalance charge for forecast deviation",
                "imbalance",
                trading_reports.imbalance_report,
                (
                    _SITE,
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
                (_FROM, _TO, _F("--site", kw="site_code")),
                negative="partial",
            ),
            cf.report_command(
                "limits",
                "open volume against the capacity-hour limit",
                "limits",
                trading_reports.position_limits,
                (_SITE, _FROM, _TO),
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
                    _F("code"),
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
                    _F("--note", conv=cf.or_empty),
                ),
            ),
            _L(
                "list",
                "list PPA terms",
                "ppa_terms",
                _TERMS,
                ppa.list_terms,
                (
                    _F("--site", kw="site_code"),
                    _F("--contract", kw="contract_code"),
                    _F("--region"),
                    _F("--settlement-kind", choices=ppa.SETTLEMENT_KINDS),
                ),
            ),
            _R("show", "show one PPA terms record", "ppa", _TERMS, ppa.get_terms, (_F("code"),)),
            _E(
                "settle",
                "create a draft PPA settlement for a period",
                "ppa_settlement",
                _SETTLEMENT,
                ppa_settlements.settle_ppa,
                (
                    _F("code"),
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
                (_F("code"),),
            ),
            _E(
                "finalize",
                "finalize a draft PPA settlement (second person)",
                "ppa_settlement",
                _SETTLEMENT,
                ppa_settlements.finalize_settlement,
                (_F("code"), _F("--accept-partial", action="store_true")),
            ),
            _E(
                "void",
                "void a PPA settlement with a reason",
                "ppa_settlement",
                _SETTLEMENT,
                ppa_settlements.void_settlement,
                (_F("code"), _F("--reason", **cf.REQ)),
            ),
        ),
    )


def register(sub: cc.SubParsers) -> None:
    _market_group(sub)
    _trade_group(sub)
    _ppa_group(sub)
