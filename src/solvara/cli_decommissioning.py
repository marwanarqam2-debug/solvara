"""Asset decommissioning commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import decommissioning
from solvara.cli_common import CODE_ARG, Columns, cmd, command_group
from solvara.cli_fields import REQ, entity_command, field, list_command, or_empty
from solvara.render import Payload, kv, table
from solvara.store import Store

_KEYS: Columns = [
    "code",
    "asset",
    "status",
    "reason",
    ("started_by", "started by"),
    ("approved_by", "approved by"),
    ("steps_completed", "steps completed"),
    ("steps_total", "steps total"),
]
_COLUMNS: Columns = [
    "code",
    "asset",
    "status",
    ("started_by", "started by"),
    ("created_at", "created"),
]
_E, _L, _F = entity_command, list_command, field
_PLAN = ("decommission_plan", _KEYS)


def _show(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    plan = decommissioning.get_plan(store, args.code)
    lines = kv(plan, _KEYS)
    lines += table(
        list(plan["steps"]),
        [("position", "#"), "step", "status", ("completed_by", "completed by"), "note"],
    )
    return {"decommission_plan": plan}, lines, 0


def register(sub: Any) -> None:
    command_group(
        sub,
        "decommission",
        "asset decommissioning plans",
        (
            _E(
                "start",
                "start decommissioning an asset",
                *_PLAN,
                decommissioning.start_plan,
                (_F("code"), _F("--asset", kw="asset_code", **REQ), _F("--reason", **REQ)),
            ),
            _E(
                "step",
                "complete the next decommissioning step",
                *_PLAN,
                decommissioning.complete_step,
                (
                    _F("code"),
                    _F("step", choices=decommissioning.STEPS),
                    _F("--note", conv=or_empty),
                ),
            ),
            _E(
                "approve",
                "approve completion (not the person who started it)",
                *_PLAN,
                decommissioning.approve_plan,
                (_F("code"),),
            ),
            _E(
                "cancel",
                "cancel an in-progress plan",
                *_PLAN,
                decommissioning.cancel_plan,
                (_F("code"),),
            ),
            cmd("show", "show one plan with its steps", _show, CODE_ARG),
            _L(
                "list",
                "list decommissioning plans",
                "decommission_plans",
                _COLUMNS,
                decommissioning.list_plans,
                (
                    _F("--asset", kw="asset_code"),
                    _F("--status", choices=decommissioning.PLAN_STATUSES),
                ),
            ),
        ),
    )
