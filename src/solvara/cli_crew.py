"""Crew, certification, shift and spare-part commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import crew as c
from solvara import rostering, stock
from solvara.cli_common import (
    arg,
    command_group,
    entity_handler,
    list_handler,
    message_handler,
    status_handler,
)
from solvara.render import Payload
from solvara.store import Store

_crew_add = entity_handler(
    "crew",
    [],
    lambda a, s, actor: c.add_crew(
        s, actor, code=a.code, name=a.name, role=a.role, home_site_code=a.home_site
    ),
)
_crew_list = list_handler(
    "crew",
    [
        ("code", "code"),
        ("name", "name"),
        ("role", "role"),
        ("status", "status"),
        ("home_site", "home site"),
    ],
    lambda a, s: c.list_crew(s, status=a.status),
)


_crew_status = status_handler("crew", c.set_crew_status)


_cert_add = entity_handler(
    "certification",
    [],
    lambda a, s, actor: c.add_certification(
        s,
        actor,
        code=a.code,
        crew_code=a.crew,
        kind=a.kind,
        issued_on=a.issued_on,
        expires_on=a.expires_on,
    ),
)
_cert_list = list_handler(
    "certifications",
    [
        ("code", "code"),
        ("crew", "crew"),
        ("kind", "kind"),
        ("issued_on", "issued"),
        ("expires_on", "expires"),
    ],
    lambda a, s: c.list_certifications(s, crew_code=a.crew),
)
_cert_expiring = list_handler(
    "certifications",
    [("code", "code"), ("crew", "crew"), ("kind", "kind"), ("expires_on", "expires")],
    lambda a, s: c.expiring_certifications(s, within_days=a.within_days, as_of=a.as_of),
)
_shift_add = entity_handler(
    "shift",
    [],
    lambda a, s, actor: c.add_shift(
        s,
        actor,
        code=a.code,
        crew_code=a.crew,
        site_code=a.site,
        duty=a.duty,
        starts_at=a.starts_at,
        ends_at=a.ends_at,
    ),
)
_shift_cancel = message_handler(
    "shift",
    lambda a, s, actor: c.cancel_shift(s, actor, a.code),
    lambda item: f"{item['code']} cancelled",
)
_shift_list = list_handler(
    "shifts",
    [
        ("code", "code"),
        ("crew", "crew"),
        ("site", "site"),
        ("duty", "duty"),
        ("starts_at", "starts"),
        ("ends_at", "ends"),
        ("status", "status"),
    ],
    lambda a, s: c.list_shifts(s, crew_code=a.crew, site_code=a.site),
)
_part_add = entity_handler(
    "part",
    [],
    lambda a, s, actor: c.add_part(
        s, actor, code=a.code, name=a.name, unit=a.unit, reorder_point=a.reorder_point
    ),
)
_part_list = list_handler(
    "parts",
    [("code", "code"), ("name", "name"), ("unit", "unit"), ("reorder_point", "reorder at")],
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
    lambda a, s, actor: stock.return_part(
        s,
        actor,
        code=a.code,
        work_order_code=a.work_order,
        part_code=a.part,
        quantity=a.quantity,
        note=a.note or "",
    ),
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
        ("part", "part"),
        ("site", "site"),
        ("balance", "balance"),
        ("unit", "unit"),
        ("reorder_point", "reorder at"),
        ("low", "low"),
    ],
    lambda a, s: stock.stock_levels(s, site_code=a.site, part_code=a.part, low_only=bool(a.low)),
)
_part_movements = list_handler(
    "movements",
    [
        ("code", "code"),
        ("part", "part"),
        ("site", "site"),
        ("kind", "kind"),
        ("quantity_delta", "delta"),
        ("work_order", "work order"),
    ],
    lambda a, s: stock.list_movements(s, site_code=a.site, part_code=a.part, kind=a.kind),
)
_part_consume = entity_handler(
    "consumption",
    [],
    lambda a, s, actor: c.consume_part(
        s,
        actor,
        work_order_code=a.work_order,
        part_code=a.part,
        quantity=a.quantity,
        note=a.note or "",
    ),
)
_part_report = list_handler(
    "consumption",
    [
        ("work_order", "work order"),
        ("asset", "asset"),
        ("part", "part"),
        ("quantity", "qty"),
        ("unit", "unit"),
    ],
    lambda a, s: c.consumption_report(s, work_order_code=a.work_order),
)


def register(sub: Any) -> None:
    command_group(
        sub,
        "crew",
        "crew members",
        (
            (
                "add",
                "add a crew member",
                _crew_add,
                (
                    arg("code"),
                    arg("--name", required=True),
                    arg("--role", required=True, choices=c.CREW_ROLES),
                    arg("--home-site"),
                ),
            ),
            ("list", "list crew", _crew_list, (arg("--status", choices=("active", "inactive")),)),
            (
                "status",
                "activate or deactivate",
                _crew_status,
                (
                    arg("code"),
                    arg("status", choices=("active", "inactive")),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "cert",
        "crew certifications",
        (
            (
                "add",
                "add a certification",
                _cert_add,
                (
                    arg("code"),
                    arg("--crew", required=True),
                    arg("--kind", required=True, choices=c.CERT_KINDS),
                    arg("--issued-on", required=True),
                    arg("--expires-on", required=True),
                ),
            ),
            ("list", "list certifications", _cert_list, (arg("--crew"),)),
            (
                "expiring",
                "certifications expiring soon",
                _cert_expiring,
                (
                    arg("--within-days", type=int, required=True),
                    arg("--as-of", required=True),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "shift",
        "crew shifts",
        (
            (
                "add",
                "schedule a shift",
                _shift_add,
                (
                    arg("code"),
                    arg("--crew", required=True),
                    arg("--site", required=True),
                    arg("--duty", required=True, choices=c.DUTIES),
                    arg("--starts-at", required=True),
                    arg("--ends-at", required=True),
                ),
            ),
            ("cancel", "cancel a shift", _shift_cancel, (arg("code"),)),
            ("list", "list shifts", _shift_list, (arg("--crew"), arg("--site"))),
            (
                "eligible",
                "crew eligible for a proposed shift",
                _shift_eligible,
                (
                    arg("--site", required=True),
                    arg("--duty", required=True, choices=c.DUTIES),
                    arg("--starts-at", required=True),
                    arg("--ends-at", required=True),
                ),
            ),
            (
                "roster",
                "scheduled hours report",
                _shift_roster,
                (
                    arg("--from", dest="from_at", required=True),
                    arg("--to", dest="to_at", required=True),
                    arg("--site"),
                ),
            ),
        ),
    )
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
                    arg("code"),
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
                (
                    arg("--work-order", required=True),
                    arg("--part", required=True),
                    arg("--quantity", type=int, required=True),
                    arg("--note"),
                ),
            ),
            ("report", "net consumption by work order", _part_report, (arg("--work-order"),)),
            (
                "receive",
                "receive stock at a site",
                _part_receive,
                (
                    arg("code"),
                    arg("--part", required=True),
                    arg("--site", required=True),
                    arg("--quantity", type=int, required=True),
                    arg("--note"),
                ),
            ),
            (
                "return",
                "return unused parts from a work order",
                _part_return,
                (
                    arg("code"),
                    arg("--work-order", required=True),
                    arg("--part", required=True),
                    arg("--quantity", type=int, required=True),
                    arg("--note"),
                ),
            ),
            (
                "adjust",
                "signed stock correction with reason",
                _part_adjust,
                (
                    arg("code"),
                    arg("--part", required=True),
                    arg("--site", required=True),
                    arg("--quantity-delta", type=int, required=True),
                    arg("--reason", required=True),
                ),
            ),
            (
                "reorder",
                "set a part reorder point",
                _part_reorder,
                (arg("--part", required=True), arg("--reorder-point", type=int, required=True)),
            ),
            (
                "stock",
                "stock balances by part and site",
                _part_stock,
                (arg("--site"), arg("--part"), arg("--low", action="store_true")),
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


def _shift_eligible(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = rostering.eligible_crew(
        store,
        site_code=args.site,
        duty=args.duty,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
    )
    lines = [
        f"{item['crew']} {'eligible' if item['eligible'] else 'not eligible'}"
        + ("" if item["eligible"] else f" ({', '.join(item['reasons'])})")
        for item in report["crew"]
    ]
    return {"eligibility": report}, lines, 0 if report["eligible_count"] else 1


def _shift_roster(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = rostering.roster_report(store, start=args.from_at, end=args.to_at, site_code=args.site)
    lines = [f"{report['shift_count']} shifts, {report['scheduled_hours']} scheduled hours"]
    lines += [
        f"{entry['crew']}: {entry['shifts']} shifts, {entry['scheduled_hours']} hours"
        for entry in report["crew"]
    ]
    lines += [
        f"certification risk: {risk['crew']} {risk['certification']}"
        f" expires {risk['expires_on']} during {risk['shift']}"
        for risk in report["certification_risks"]
    ]
    return {"roster": report}, lines, 1 if report["certification_risks"] else 0
