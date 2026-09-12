"""CLI for market prices, trade positions and PPA settlement.

Split from ``cli_market`` at the head seam: field specs and report-line declarations
live here; mutations stay in ``cli_market``, which
import surface.
"""

from __future__ import annotations

from solvara import cli_common as cc
from solvara import cli_fields as cf
from solvara import market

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
_PRICE_FIELD = _F(
    "--price-usd-per-kwh",
    kw="price_micro_cents_per_kwh",
    conv=cf.price("price"),
    **cf.REQ,
)
_KIND = _F("--kind", choices=market.PRICE_KINDS, **cf.REQ)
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
                    cf.CODE_FIELD,
                    _REGION,
                    _KIND,
                    _F("--period-start", **cf.REQ),
                    _F("--period-end", **cf.REQ),
                    _PRICE_FIELD,
                    _F("--source", **cf.REQ),
                    cf.NOTE_FIELD,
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
                (cf.CODE_FIELD,),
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
