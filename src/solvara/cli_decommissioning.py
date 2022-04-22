"""Asset decommissioning commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import decommissioning
from solvara.cli_common import CODE_ARG, NOTE_ARG, arg, command_group, entity_handler, list_handler
from solvara.render import Payload, kv, table
from solvara.store import Store

_KEYS = [
    ("code", "code"),
    ("asset", "asset"),
    ("status", "status"),
    ("reason", "reason"),
    ("started_by", "started by"),
    ("approved_by", "approved by"),
    ("steps_completed", "steps completed"),
    ("steps_total", "steps total"),
]
_COLUMNS = [
    ("code", "code"),
    ("asset", "asset"),
    ("status", "status"),
    ("started_by", "started by"),
    ("created_at", "created"),
]


def _start(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return decommissioning.start_plan(
        store, actor, code=args.code, asset_code=args.asset, reason=args.reason
    )


def _step(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return decommissioning.complete_step(
        store, actor, args.code, step=args.step, note=args.note or ""
    )


def _approve(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return decommissioning.approve_plan(store, actor, args.code)


def _cancel(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return decommissioning.cancel_plan(store, actor, args.code)


def _show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    plan = decommissioning.get_plan(store, args.code)
    lines = kv(plan, _KEYS)
    lines += table(
        list(plan["steps"]),
        [
            ("position", "#"),
            ("step", "step"),
            ("status", "status"),
            ("completed_by", "completed by"),
            ("note", "note"),
        ],
    )
    return {"decommission_plan": plan}, lines, 0


def register(sub: Any) -> None:
    command_group(
        sub,
        "decommission",
        "asset decommissioning plans",
        (
            (
                "start",
                "start decommissioning an asset",
                entity_handler("decommission_plan", _KEYS, _start),
                (CODE_ARG, arg("--asset", required=True), arg("--reason", required=True)),
            ),
            (
                "step",
                "complete the next decommissioning step",
                entity_handler("decommission_plan", _KEYS, _step),
                (
                    CODE_ARG,
                    arg("step", choices=decommissioning.STEPS),
                    NOTE_ARG,
                ),
            ),
            (
                "approve",
                "approve completion (not the person who started it)",
                entity_handler("decommission_plan", _KEYS, _approve),
                (CODE_ARG,),
            ),
            (
                "cancel",
                "cancel an in-progress plan",
                entity_handler("decommission_plan", _KEYS, _cancel),
                (CODE_ARG,),
            ),
            ("show", "show one plan with its steps", _show, (CODE_ARG,)),
            (
                "list",
                "list decommissioning plans",
                list_handler(
                    "decommission_plans",
                    _COLUMNS,
                    lambda args, store: decommissioning.list_plans(
                        store, asset_code=args.asset, status=args.status
                    ),
                ),
                (
                    arg("--asset"),
                    arg("--status", choices=decommissioning.PLAN_STATUSES),
                ),
            ),
        ),
    )
