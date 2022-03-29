"""Work order, permit, inspection, fault and outage commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import incidents, maintenance, safety
from solvara.cli_common import (
    all_keys,
    arg,
    command_group,
    entity_handler,
    list_handler,
    message_handler,
    showing,
    status_change,
)
from solvara.render import Payload, kv
from solvara.store import Store
from solvara.units import parse_percent_bp
from solvara.validate import require_actor

_WORK_KEYS = [
    ("code", "code"),
    ("asset", "asset"),
    ("title", "title"),
    ("kind", "kind"),
    ("priority", "priority"),
    ("status", "status"),
    ("requires_permit", "permit"),
    ("assigned_to", "assigned"),
]
_PERMIT_KEYS = [
    ("code", "code"),
    ("work_order", "work order"),
    ("asset", "asset"),
    ("status", "status"),
    ("requested_by", "requested by"),
    ("issued_by", "issued by"),
    ("lock_holder", "lock holder"),
    ("expires_at", "expires"),
]


_work_add = entity_handler(
    "work_order",
    _WORK_KEYS,
    lambda a, s, actor: maintenance.add_work_order(
        s,
        actor,
        code=a.code,
        asset_code=a.asset,
        title=a.title,
        kind=a.kind,
        priority=a.priority,
        requires_permit=a.requires_permit,
        scheduled_start=a.scheduled_start,
        scheduled_end=a.scheduled_end,
        assigned_to=a.assigned_to or "",
    ),
)
_work_list = list_handler(
    "work_orders",
    [
        ("code", "code"),
        ("asset", "asset"),
        ("title", "title"),
        ("priority", "priority"),
        ("status", "status"),
    ],
    lambda a, s: maintenance.list_work_orders(s, asset_code=a.asset, status=a.status),
)


def _work_show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return showing("work_order", maintenance.get_work_order(store, args.code), _WORK_KEYS)


def _work_status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return status_change(
        "work_order",
        args.actor,
        lambda actor: maintenance.set_work_status(
            store, actor, args.code, args.status, note=args.note or ""
        ),
    )


_permit_request = entity_handler(
    "permit",
    _PERMIT_KEYS,
    lambda a, s, actor: safety.request_permit(s, actor, code=a.code, work_order_code=a.work_order),
)
_permit_issue = entity_handler(
    "permit",
    _PERMIT_KEYS,
    lambda a, s, actor: safety.issue_permit(
        s, actor, a.code, lock_holder=a.lock_holder, expires_at=a.expires_at
    ),
)
_permit_activate = message_handler(
    "permit",
    lambda a, s, actor: safety.activate_permit(s, actor, a.code),
    lambda item: f"{item['code']} active (lock applied)",
)
_permit_release = message_handler(
    "permit",
    lambda a, s, actor: safety.release_permit(s, actor, a.code),
    lambda item: f"{item['code']} released",
)
_permit_cancel = message_handler(
    "permit",
    lambda a, s, actor: safety.cancel_permit(s, actor, a.code),
    lambda item: f"{item['code']} cancelled",
)
_permit_list = list_handler(
    "permits",
    [
        ("code", "code"),
        ("work_order", "work order"),
        ("asset", "asset"),
        ("status", "status"),
        ("lock_holder", "holder"),
    ],
    lambda a, s: safety.list_permits(s, asset_code=a.asset),
)


def _inspection_add(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    item = safety.add_inspection(
        store,
        require_actor(args.actor),
        code=args.code,
        asset_code=args.asset,
        at=args.at,
        inspector=args.inspector,
        result=args.result,
        score_bp=parse_percent_bp(args.score_percent, "score_percent")
        if args.score_percent
        else None,
        findings=args.findings or "",
    )
    return {"inspection": item}, kv(item, all_keys(item)), 0


_inspection_list = list_handler(
    "inspections",
    [
        ("code", "code"),
        ("asset_code", "asset"),
        ("at", "at"),
        ("result", "result"),
        ("score_bp", "score bp"),
    ],
    lambda a, s: safety.list_inspections(s, asset_code=a.asset),
)
_fault_add = entity_handler(
    "fault",
    [],
    lambda a, s, actor: incidents.add_fault(
        s,
        actor,
        code=a.code,
        asset_code=a.asset,
        detected_at=a.detected_at,
        severity=a.severity,
        description=a.description,
    ),
)
_fault_list = list_handler(
    "faults",
    [
        ("code", "code"),
        ("asset", "asset"),
        ("severity", "severity"),
        ("status", "status"),
        ("detected_at", "detected"),
    ],
    lambda a, s: incidents.list_faults(s, asset_code=a.asset, status=a.status),
)


def _fault_status(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    return status_change(
        "fault",
        args.actor,
        lambda actor: incidents.set_fault_status(
            store, actor, args.code, args.status, resolution=args.resolution or ""
        ),
    )


_outage_add = entity_handler(
    "outage",
    [],
    lambda a, s, actor: incidents.add_outage(
        s,
        actor,
        code=a.code,
        asset_code=a.asset,
        starts_at=a.starts_at,
        ends_at=a.ends_at,
        cause=a.cause,
        planned=a.planned,
        note=a.note or "",
    ),
)
_outage_close = message_handler(
    "outage",
    lambda a, s, actor: incidents.close_outage(s, actor, a.code, ends_at=a.ends_at),
    lambda item: f"{item['code']} closed at {item['ends_at']}",
)
_outage_list = list_handler(
    "outages",
    [
        ("code", "code"),
        ("asset", "asset"),
        ("starts_at", "starts"),
        ("ends_at", "ends"),
        ("cause", "cause"),
        ("planned", "planned"),
    ],
    lambda a, s: incidents.list_outages(s, asset_code=a.asset),
)


def register(sub: Any) -> None:
    command_group(
        sub,
        "work",
        "maintenance work orders",
        (
            (
                "add",
                "add a work order",
                _work_add,
                (
                    arg("code"),
                    arg("--asset", required=True),
                    arg("--title", required=True),
                    arg("--kind", choices=maintenance.WORK_KINDS, default="preventive"),
                    arg("--priority", choices=maintenance.PRIORITIES, default="normal"),
                    arg("--requires-permit", action="store_true"),
                    arg("--scheduled-start"),
                    arg("--scheduled-end"),
                    arg("--assigned-to"),
                ),
            ),
            (
                "list",
                "list work orders",
                _work_list,
                (
                    arg("--asset"),
                    arg("--status", choices=maintenance.WORK_STATUSES),
                ),
            ),
            ("show", "show one work order", _work_show, (arg("code"),)),
            (
                "status",
                "move a work order through its lifecycle",
                _work_status,
                (
                    arg("code"),
                    arg("status", choices=maintenance.WORK_STATUSES),
                    arg("--note"),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "permit",
        "safety permits (lockout/tagout)",
        (
            (
                "request",
                "request a permit",
                _permit_request,
                (
                    arg("code"),
                    arg("--work-order", required=True),
                ),
            ),
            (
                "issue",
                "issue a requested permit",
                _permit_issue,
                (
                    arg("code"),
                    arg("--lock-holder", required=True),
                    arg("--expires-at", required=True),
                ),
            ),
            ("activate", "apply the lock", _permit_activate, (arg("code"),)),
            ("release", "release the lock", _permit_release, (arg("code"),)),
            ("cancel", "cancel a permit", _permit_cancel, (arg("code"),)),
            ("list", "list permits", _permit_list, (arg("--asset"),)),
        ),
    )
    command_group(
        sub,
        "inspection",
        "asset inspections",
        (
            (
                "add",
                "record an inspection",
                _inspection_add,
                (
                    arg("code"),
                    arg("--asset", required=True),
                    arg("--at", required=True),
                    arg("--inspector", required=True),
                    arg("--result", required=True, choices=safety.INSPECTION_RESULTS),
                    arg("--score-percent"),
                    arg("--findings"),
                ),
            ),
            ("list", "list inspections", _inspection_list, (arg("--asset"),)),
        ),
    )
    command_group(
        sub,
        "fault",
        "asset faults",
        (
            (
                "add",
                "record a fault",
                _fault_add,
                (
                    arg("code"),
                    arg("--asset", required=True),
                    arg("--detected-at", required=True),
                    arg("--severity", required=True, choices=incidents.SEVERITIES),
                    arg("--description", required=True),
                ),
            ),
            (
                "list",
                "list faults",
                _fault_list,
                (
                    arg("--asset"),
                    arg("--status", choices=incidents.FAULT_STATUSES),
                ),
            ),
            (
                "status",
                "acknowledge or resolve a fault",
                _fault_status,
                (
                    arg("code"),
                    arg("status", choices=incidents.FAULT_STATUSES),
                    arg("--resolution"),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "outage",
        "asset outages",
        (
            (
                "add",
                "record an outage",
                _outage_add,
                (
                    arg("code"),
                    arg("--asset", required=True),
                    arg("--starts-at", required=True),
                    arg("--ends-at"),
                    arg("--cause", choices=incidents.OUTAGE_CAUSES, default="fault"),
                    arg("--planned", action="store_true"),
                    arg("--note"),
                ),
            ),
            (
                "close",
                "close an open outage",
                _outage_close,
                (
                    arg("code"),
                    arg("--ends-at", required=True),
                ),
            ),
            ("list", "list outages", _outage_list, (arg("--asset"),)),
        ),
    )
