"""Grid agreement, schedule, instruction, curtailment and queue commands."""

from __future__ import annotations  # noqa: I001

from typing import Any

from solvara import cli_common as cc
from solvara import grid, grid_limits, grid_ops, grid_queue
from solvara.cli_grid_queue_views import grid_queue_lines
from solvara.units import parse_power_w

from solvara.cli_grid_fields import (
    _AGREEMENT_KEYS as _AGREEMENT_KEYS,
    _SCHEDULE_COLUMNS as _SCHEDULE_COLUMNS,
    _INSTRUCTION_KEYS as _INSTRUCTION_KEYS,
    _CURTAILMENT_COLUMNS as _CURTAILMENT_COLUMNS,
    _add_agreement as _add_agreement,
    _issue as _issue,
    _verify as _verify,
    _curtailment_estimate as _curtailment_estimate,
    _curtailment_loss as _curtailment_loss,
    _limit as _limit,
    _headroom as _headroom,
    _compliance as _compliance,
    _outlook as _outlook,
    _agreement_status as _agreement_status,
    _agreement_show as _agreement_show,
    _instruction_compliance as _instruction_compliance,
    _instruction_show as _instruction_show,
)


def register(sub: Any) -> None:
    cc.command_group(
        sub,
        "agreement",
        "grid connection agreements",
        (
            (
                "add",
                "add a draft connection agreement",
                cc.entity_handler("grid_agreement", _AGREEMENT_KEYS, _add_agreement),
                (
                    cc.CODE_ARG,
                    cc.SITE_ARG,
                    cc.arg("--operator", required=True),
                    cc.arg("--export-limit-kw", required=True),
                    cc.arg("--starts-on", required=True),
                    cc.arg("--ends-on", required=True),
                    cc.arg("--import-limit-kw", default="0"),
                    cc.arg("--ramp-kw-per-min", default="0"),
                    cc.arg("--voltage-v", type=int, default=0),
                    cc.NOTE_ARG,
                ),
            ),
            (
                "list",
                "list connection agreements",
                cc.list_handler(
                    "grid_agreements",
                    _AGREEMENT_KEYS,
                    lambda a, s: grid.list_agreements(s, site_code=a.site, status=a.status),
                ),
                (cc.arg("--site"), cc.arg("--status", choices=grid.AGREEMENT_STATUSES)),
            ),
            ("show", "show one agreement", _agreement_show, (cc.CODE_ARG,)),
            (
                "outlook",
                "agreements expiring within a horizon",
                _outlook,
                (cc.arg("--as-of", required=True), cc.arg("--within-days", type=int, default=90)),
            ),
            (
                "status",
                "move an agreement through its lifecycle",
                _agreement_status,
                (cc.CODE_ARG, cc.arg("status", choices=grid.AGREEMENT_STATUSES)),
            ),
        ),
    )
    cc.command_group(
        sub,
        "schedule",
        "agreement limit schedules",
        (
            (
                "add",
                "tighten an agreement ceiling for a window",
                cc.entity_handler(
                    "grid_schedule",
                    _SCHEDULE_COLUMNS,
                    lambda a, s, actor: grid.add_schedule(
                        s,
                        actor,
                        code=a.code,
                        agreement_code=a.agreement,
                        starts_at=a.starts_at,
                        ends_at=a.ends_at,
                        export_limit_w=parse_power_w(a.limit_kw, "limit_kw"),
                        label=a.label or "",
                    ),
                ),
                (
                    cc.CODE_ARG,
                    cc.arg("--agreement", required=True),
                    cc.STARTS_ARG,
                    cc.ENDS_ARG,
                    cc.arg("--limit-kw", required=True),
                    cc.arg("--label"),
                ),
            ),
            (
                "list",
                "list limit schedules",
                cc.list_handler(
                    "grid_schedules",
                    _SCHEDULE_COLUMNS,
                    lambda a, s: grid.list_schedules(
                        s, agreement_code=a.agreement, site_code=a.site
                    ),
                ),
                (cc.arg("--agreement"), cc.arg("--site")),
            ),
        ),
    )
    cc.command_group(
        sub,
        "instruction",
        "grid operator instructions",
        (
            (
                "issue",
                "record an operator instruction",
                cc.entity_handler("grid_instruction", _INSTRUCTION_KEYS, _issue),
                (
                    cc.CODE_ARG,
                    cc.SITE_ARG,
                    cc.arg("--kind", required=True, choices=grid.INSTRUCTION_KINDS),
                    cc.arg("--issued-at", required=True),
                    cc.STARTS_ARG,
                    cc.ENDS_ARG,
                    cc.arg("--limit-kw"),
                    cc.arg("--reason"),
                ),
            ),
            (
                "list",
                "list operator instructions",
                cc.list_handler(
                    "grid_instructions",
                    _INSTRUCTION_KEYS,
                    lambda a, s: grid_ops.list_instructions(
                        s, site_code=a.site, status=a.status, kind=a.kind
                    ),
                ),
                (
                    cc.arg("--site"),
                    cc.arg("--status", choices=grid.INSTRUCTION_STATUSES),
                    cc.arg("--kind", choices=grid.INSTRUCTION_KINDS),
                ),
            ),
            ("show", "show one instruction", _instruction_show, (cc.CODE_ARG,)),
            (
                "ack",
                "acknowledge an instruction",
                cc.entity_handler(
                    "grid_instruction",
                    _INSTRUCTION_KEYS,
                    lambda a, s, actor: grid_ops.acknowledge_instruction(s, actor, a.code, at=a.at),
                ),
                (cc.CODE_ARG, cc.arg("--at", required=True)),
            ),
            (
                "comply",
                "comply, creating the enforcing curtailment",
                cc.entity_handler(
                    "grid_instruction",
                    _INSTRUCTION_KEYS,
                    lambda a, s, actor: grid_ops.comply_instruction(s, actor, a.code, at=a.at),
                ),
                (cc.CODE_ARG, cc.arg("--at", required=True)),
            ),
            (
                "verify",
                "verify with the measured peak export",
                cc.entity_handler("grid_instruction", _INSTRUCTION_KEYS, _verify),
                (
                    cc.CODE_ARG,
                    cc.arg("--at", required=True),
                    cc.arg("--measured-peak-kw", required=True),
                ),
            ),
            (
                "reject",
                "reject an instruction with a reason",
                cc.entity_handler(
                    "grid_instruction",
                    _INSTRUCTION_KEYS,
                    lambda a, s, actor: grid_ops.reject_instruction(
                        s, actor, a.code, reason=a.reason
                    ),
                ),
                (cc.CODE_ARG, cc.arg("--reason", required=True)),
            ),
            (
                "cancel",
                "cancel an unanswered instruction",
                cc.message_handler(
                    "grid_instruction",
                    lambda a, s, actor: grid_ops.cancel_instruction(s, actor, a.code),
                    lambda item: f"{item['code']} cancelled",
                ),
                (cc.CODE_ARG,),
            ),
            (
                "compliance",
                "operator instructions against metered export",
                _instruction_compliance,
                (
                    cc.FROM_ARG,
                    cc.TO_ARG,
                    cc.arg("--site"),
                    cc.arg("--top", type=int, default=10),
                ),
            ),
        ),
    )
    cc.command_group(
        sub,
        "curtailment",
        "grid curtailment windows",
        (
            (
                "add",
                "add a curtailment window",
                cc.entity_handler(
                    "curtailment",
                    [],
                    lambda a, s, actor: grid_limits.add_curtailment(
                        s,
                        actor,
                        code=a.code,
                        site_code=a.site,
                        starts_at=a.starts_at,
                        ends_at=a.ends_at,
                        limit_w=parse_power_w(a.limit_kw, "limit_kw"),
                        reason=a.reason or "",
                    ),
                ),
                (
                    cc.CODE_ARG,
                    cc.SITE_ARG,
                    cc.STARTS_ARG,
                    cc.ENDS_ARG,
                    cc.arg("--limit-kw", required=True),
                    cc.arg("--reason"),
                ),
            ),
            (
                "list",
                "list curtailments",
                cc.list_handler(
                    "curtailments",
                    _CURTAILMENT_COLUMNS,
                    lambda a, s: grid_limits.list_curtailments(s, site_code=a.site),
                ),
                (cc.arg("--site"),),
            ),
            (
                "cancel",
                "cancel a curtailment",
                cc.message_handler(
                    "curtailment",
                    lambda a, s, actor: grid_limits.cancel_curtailment(s, actor, a.code),
                    lambda item: f"{item['code']} cancelled",
                ),
                (cc.CODE_ARG,),
            ),
            ("estimate", "upper-bound curtailed energy", _curtailment_estimate, (cc.CODE_ARG,)),
            (
                "loss",
                "curtailed energy and estimated value over a window",
                _curtailment_loss,
                (
                    cc.FROM_ARG,
                    cc.TO_ARG,
                    cc.arg("--site"),
                    cc.arg("--max-loss-bp", type=int),
                    cc.arg("--top", type=int, default=10),
                ),
            ),
        ),
    )
    cc.single_command(
        sub,
        "limit",
        "effective grid limit at an instant",
        _limit,
        (cc.SITE_ARG, cc.arg("--at", required=True)),
    )
    cc.single_command(
        sub,
        "headroom",
        "operating rated power against the effective ceiling",
        _headroom,
        (cc.SITE_ARG, cc.arg("--at", required=True)),
    )
    cc.single_command(
        sub,
        "compliance",
        "export intervals against the effective limit",
        _compliance,
        (cc.SITE_ARG, cc.FROM_ARG, cc.TO_ARG),
    )
    cc.command_group(
        sub,
        "grid",
        "grid connection queue",
        (
            (
                "queue",
                "connection applications by stage and age against headroom",
                cc.lines_handler(
                    "grid_queue",
                    lambda a, s: grid_queue.queue_report(
                        s,
                        as_of=a.as_of,
                        site_code=a.site,
                        stale_days=a.stale_days,
                        top=a.top,
                    ),
                    grid_queue_lines,
                    negative="attention_required",
                ),
                (
                    cc.arg("--as-of", required=True),
                    cc.arg("--site"),
                    cc.arg("--stale-days", type=int, default=grid_queue.DEFAULT_STALE_DAYS),
                    cc.arg("--top", type=int, default=grid_queue.DEFAULT_TOP),
                ),
            ),
        ),
    )
