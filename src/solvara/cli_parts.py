"""Spare-part and site-stock commands."""

from __future__ import annotations

from typing import Any

from solvara import parts as c
from solvara import stock, stock_health_report
from solvara.cli_common import (
    AS_OF_ARG,
    CODE_ARG,
    NOTE_ARG,
    PART_ARG,
    QUANTITY_ARG,
    SITE_ARG,
    WORK_ORDER_ARG,
    arg,
    command_group,
    entity_handler,
    list_handler,
    report_handler,
)

# Consume and return share one work-order/part/quantity shape.
_WORK_PART_ARGS = (WORK_ORDER_ARG, PART_ARG, QUANTITY_ARG, NOTE_ARG)


def _work_part_kwargs(a: Any) -> dict[str, Any]:
    return {
        "work_order_code": a.work_order,
        "part_code": a.part,
        "quantity": a.quantity,
        "note": a.note or "",
    }


_part_add = entity_handler(
    "part",
    [],
    lambda a, s, actor: c.add_part(
        s, actor, code=a.code, name=a.name, unit=a.unit, reorder_point=a.reorder_point
    ),
)
_part_list = list_handler(
    "parts",
    ["code", "name", "unit", ("reorder_point", "reorder at")],
    lambda a, s: c.list_parts(s),
)
_part_receive = entity_handler(
    "movement",
    [],
    lambda a, s, actor: stock.receive_part(
        s,
        actor,
        code=a.code,
        part_code=a.part,
        site_code=a.site,
        quantity=a.quantity,
        note=a.note or "",
    ),
)
_part_return = entity_handler(
    "movement",
    [],
    lambda a, s, actor: stock.return_part(s, actor, code=a.code, **_work_part_kwargs(a)),
)
_part_adjust = entity_handler(
    "movement",
    [],
    lambda a, s, actor: stock.adjust_stock(
        s,
        actor,
        code=a.code,
        part_code=a.part,
        site_code=a.site,
        quantity_delta=a.quantity_delta,
        reason=a.reason,
    ),
)
_part_reorder = entity_handler(
    "part",
    [],
    lambda a, s, actor: stock.set_reorder_point(
        s, actor, part_code=a.part, reorder_point=a.reorder_point
    ),
)
_part_stock = list_handler(
    "stock",
    [
        "part",
        "site",
        "balance",
        "unit",
        ("reorder_point", "reorder at"),
        "low",
    ],
    lambda a, s: stock.stock_levels(s, site_code=a.site, part_code=a.part, low_only=bool(a.low)),
)
_part_movements = list_handler(
    "movements",
    [
        "code",
        "part",
        "site",
        "kind",
        ("quantity_delta", "delta"),
        ("work_order", "work order"),
    ],
    lambda a, s: stock.list_movements(s, site_code=a.site, part_code=a.part, kind=a.kind),
)
_part_consume = entity_handler(
    "consumption",
    [],
    lambda a, s, actor: c.consume_part(s, actor, **_work_part_kwargs(a)),
)
_part_stock_health = report_handler(
    "stock_health",
    lambda a, s: stock_health_report.stock_health(
        s, as_of=a.as_of, site_code=a.site, dead_days=a.dead_days, window_days=a.window_days
    ),
    negative="critical_count",
)
_part_report = list_handler(
    "consumption",
    [
        ("work_order", "work order"),
        "asset",
        "part",
        ("quantity", "qty"),
        "unit",
    ],
    lambda a, s: c.consumption_report(s, work_order_code=a.work_order),
)


def register(sub: Any) -> None:
    command_group(
        sub,
        "part",
        "spare parts and site stock",
        (
            (
                "add",
                "add a spare part",
                _part_add,
                (
                    CODE_ARG,
                    arg("--name", required=True),
                    arg("--unit", default="each"),
                    arg("--reorder-point", type=int, default=0),
                ),
            ),
            ("list", "list spare parts", _part_list, ()),
            (
                "consume",
                "record consumption on a work order",
                _part_consume,
                _WORK_PART_ARGS,
            ),
            ("report", "net consumption by work order", _part_report, (arg("--work-order"),)),
            (
                "receive",
                "receive stock at a site",
                _part_receive,
                (
                    CODE_ARG,
                    PART_ARG,
                    SITE_ARG,
                    QUANTITY_ARG,
                    NOTE_ARG,
                ),
            ),
            (
                "return",
                "return unused parts from a work order",
                _part_return,
                (CODE_ARG, *_WORK_PART_ARGS),
            ),
            (
                "adjust",
                "signed stock correction with reason",
                _part_adjust,
                (
                    CODE_ARG,
                    PART_ARG,
                    SITE_ARG,
                    arg("--quantity-delta", type=int, required=True),
                    arg("--reason", required=True),
                ),
            ),
            (
                "reorder",
                "set a part reorder point",
                _part_reorder,
                (PART_ARG, arg("--reorder-point", type=int, required=True)),
            ),
            (
                "stock",
                "stock balances by part and site",
                _part_stock,
                (arg("--site"), arg("--part"), arg("--low", action="store_true")),
            ),
            (
                "stock-health",
                "stock health by part and site; exits 1 when any line is critical",
                _part_stock_health,
                (
                    AS_OF_ARG,
                    arg("--site"),
                    arg("--dead-days", type=int, default=180),
                    arg("--window-days", type=int, default=90),
                ),
            ),
            (
                "movements",
                "stock movement ledger",
                _part_movements,
                (
                    arg("--site"),
                    arg("--part"),
                    arg("--kind", choices=stock.MOVEMENT_KINDS),
                ),
            ),
        ),
    )
