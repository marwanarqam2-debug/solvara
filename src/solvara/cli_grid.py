"""Grid agreement, schedule, instruction and curtailment commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import grid, grid_ops
from solvara.cli_common import (
    CODE_ARG,
    ENDS_ARG,
    FROM_ARG,
    NOTE_ARG,
    SITE_ARG,
    STARTS_ARG,
    TO_ARG,
    arg,
    command_group,
    entity_handler,
    list_handler,
    message_handler,
    show_handler,
    single_command,
    status_handler,
)
from solvara.render import Payload, kv, table
from solvara.store import Store
from solvara.timeutil import parse_instant
from solvara.units import parse_power_w

_AGREEMENT_KEYS = [
    ("code", "code"),
    ("site", "site"),
    ("operator", "operator"),
    ("status", "status"),
    ("export_limit_kw", "export limit kW"),
    ("import_limit_w", "import limit W"),
    ("ramp_limit_w_per_min", "ramp W/min"),
    ("voltage_v", "voltage V"),
    ("starts_on", "starts"),
    ("ends_on", "ends"),
]
_SCHEDULE_COLUMNS = [
    ("code", "code"),
    ("agreement", "agreement"),
    ("site", "site"),
    ("starts_at", "starts"),
    ("ends_at", "ends"),
    ("export_limit_kw", "limit kW"),
    ("label", "label"),
]
_INSTRUCTION_KEYS = [
    ("code", "code"),
    ("site", "site"),
    ("agreement", "agreement"),
    ("kind", "kind"),
    ("status", "status"),
    ("starts_at", "starts"),
    ("ends_at", "ends"),
    ("limit_kw", "limit kW"),
    ("curtailment", "curtailment"),
    ("measured_peak_w", "measured peak W"),
    ("compliant", "compliant"),
]
_CURTAILMENT_COLUMNS = [
    ("code", "code"),
    ("site", "site"),
    ("starts_at", "starts"),
    ("ends_at", "ends"),
    ("limit_kw", "limit kW"),
    ("status", "status"),
]


def _add_agreement(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return grid.add_agreement(
        store,
        actor,
        code=args.code,
        site_code=args.site,
        operator=args.operator,
        export_limit_w=parse_power_w(args.export_limit_kw, "export_limit_kw"),
        starts_on=args.starts_on,
        ends_on=args.ends_on,
        import_limit_w=parse_power_w(args.import_limit_kw, "import_limit_kw"),
        ramp_limit_w_per_min=parse_power_w(args.ramp_kw_per_min, "ramp_kw_per_min"),
        voltage_v=args.voltage_v,
        note=args.note or "",
    )


def _issue(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return grid_ops.issue_instruction(
        store,
        actor,
        code=args.code,
        site_code=args.site,
        kind=args.kind,
        issued_at=args.issued_at,
        starts_at=args.starts_at,
        ends_at=args.ends_at,
        limit_w=parse_power_w(args.limit_kw, "limit_kw") if args.limit_kw else None,
        reason=args.reason or "",
    )


def _verify(args: argparse.Namespace, store: Store, actor: str) -> Payload:
    return grid_ops.verify_instruction(
        store,
        actor,
        args.code,
        at=args.at,
        measured_peak_w=parse_power_w(args.measured_peak_kw, "measured_peak_kw"),
    )


def _curtailment_estimate(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = grid.curtailment_estimate(store, args.code)
    lines = [
        f"{report['curtailment']} at {report['site']}: estimated curtailed"
        f" {report['estimated_curtailed_kwh']} kWh (upper bound)"
    ]
    return {"estimate": report}, lines, 0


def _limit(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = grid.effective_limit_w(store, args.site, args.at)
    lines = [
        f"{report['site']} at {report['at']}: effective limit"
        f" {report['effective_limit_w']} W (binding {report['binding_source']},"
        f" agreement {report['agreement']}, curtailments {report['curtailments']})"
    ]
    lines += table(
        list(report["sources"]), [("source", "source"), ("code", "code"), ("limit_w", "W")]
    )
    return {"limit": report}, lines, 0


def _headroom(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = grid_ops.headroom_report(store, site_code=args.site, at=args.at)
    lines = kv(report, [(k, k) for k in report if k != "sources"])
    lines += table(
        list(report["sources"]), [("source", "source"), ("code", "code"), ("limit_w", "W")]
    )
    return {"headroom": report}, lines, 1 if report["over_limit"] else 0


def _compliance(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    report = grid_ops.compliance_report(
        store,
        site_code=args.site,
        start=parse_instant(args.from_at, "from"),
        end=parse_instant(args.to_at, "to"),
    )
    lines = [
        f"{report['site']}: {report['breach_count']} breaches in"
        f" {report['assessed_intervals']} assessed intervals,"
        f" excess {report['excess_kwh']} kWh, partial={report['partial']}"
    ]
    lines += table(
        list(report["breaches"]),
        [
            ("meter", "meter"),
            ("ends_at", "ends"),
            ("average_w", "avg W"),
            ("ceiling_w", "ceiling W"),
            ("excess_wh", "excess Wh"),
        ],
    )
    negative = bool(report["breach_count"]) or bool(report["partial"])
    return {"compliance": report}, lines, 1 if negative else 0


_agreement_status = status_handler("grid_agreement", grid.set_agreement_status)
_agreement_show = show_handler("grid_agreement", _AGREEMENT_KEYS, grid.get_agreement)
_instruction_show = show_handler("grid_instruction", _INSTRUCTION_KEYS, grid_ops.get_instruction)


def register(sub: Any) -> None:
    command_group(
        sub,
        "agreement",
        "grid connection agreements",
        (
            (
                "add",
                "add a draft connection agreement",
                entity_handler("grid_agreement", _AGREEMENT_KEYS, _add_agreement),
                (
                    CODE_ARG,
                    SITE_ARG,
                    arg("--operator", required=True),
                    arg("--export-limit-kw", required=True),
                    arg("--starts-on", required=True),
                    arg("--ends-on", required=True),
                    arg("--import-limit-kw", default="0"),
                    arg("--ramp-kw-per-min", default="0"),
                    arg("--voltage-v", type=int, default=0),
                    NOTE_ARG,
                ),
            ),
            (
                "list",
                "list connection agreements",
                list_handler(
                    "grid_agreements",
                    _AGREEMENT_KEYS,
                    lambda a, s: grid.list_agreements(s, site_code=a.site, status=a.status),
                ),
                (arg("--site"), arg("--status", choices=grid.AGREEMENT_STATUSES)),
            ),
            ("show", "show one agreement", _agreement_show, (CODE_ARG,)),
            (
                "status",
                "move an agreement through its lifecycle",
                _agreement_status,
                (CODE_ARG, arg("status", choices=grid.AGREEMENT_STATUSES)),
            ),
        ),
    )
    command_group(
        sub,
        "schedule",
        "agreement limit schedules",
        (
            (
                "add",
                "tighten an agreement ceiling for a window",
                entity_handler(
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
                    CODE_ARG,
                    arg("--agreement", required=True),
                    STARTS_ARG,
                    ENDS_ARG,
                    arg("--limit-kw", required=True),
                    arg("--label"),
                ),
            ),
            (
                "list",
                "list limit schedules",
                list_handler(
                    "grid_schedules",
                    _SCHEDULE_COLUMNS,
                    lambda a, s: grid.list_schedules(
                        s, agreement_code=a.agreement, site_code=a.site
                    ),
                ),
                (arg("--agreement"), arg("--site")),
            ),
        ),
    )
    command_group(
        sub,
        "instruction",
        "grid operator instructions",
        (
            (
                "issue",
                "record an operator instruction",
                entity_handler("grid_instruction", _INSTRUCTION_KEYS, _issue),
                (
                    CODE_ARG,
                    SITE_ARG,
                    arg("--kind", required=True, choices=grid.INSTRUCTION_KINDS),
                    arg("--issued-at", required=True),
                    STARTS_ARG,
                    ENDS_ARG,
                    arg("--limit-kw"),
                    arg("--reason"),
                ),
            ),
            (
                "list",
                "list operator instructions",
                list_handler(
                    "grid_instructions",
                    _INSTRUCTION_KEYS,
                    lambda a, s: grid_ops.list_instructions(
                        s, site_code=a.site, status=a.status, kind=a.kind
                    ),
                ),
                (
                    arg("--site"),
                    arg("--status", choices=grid.INSTRUCTION_STATUSES),
                    arg("--kind", choices=grid.INSTRUCTION_KINDS),
                ),
            ),
            ("show", "show one instruction", _instruction_show, (CODE_ARG,)),
            (
                "ack",
                "acknowledge an instruction",
                entity_handler(
                    "grid_instruction",
                    _INSTRUCTION_KEYS,
                    lambda a, s, actor: grid_ops.acknowledge_instruction(s, actor, a.code, at=a.at),
                ),
                (CODE_ARG, arg("--at", required=True)),
            ),
            (
                "comply",
                "comply, creating the enforcing curtailment",
                entity_handler(
                    "grid_instruction",
                    _INSTRUCTION_KEYS,
                    lambda a, s, actor: grid_ops.comply_instruction(s, actor, a.code, at=a.at),
                ),
                (CODE_ARG, arg("--at", required=True)),
            ),
            (
                "verify",
                "verify with the measured peak export",
                entity_handler("grid_instruction", _INSTRUCTION_KEYS, _verify),
                (CODE_ARG, arg("--at", required=True), arg("--measured-peak-kw", required=True)),
            ),
            (
                "reject",
                "reject an instruction with a reason",
                entity_handler(
                    "grid_instruction",
                    _INSTRUCTION_KEYS,
                    lambda a, s, actor: grid_ops.reject_instruction(
                        s, actor, a.code, reason=a.reason
                    ),
                ),
                (CODE_ARG, arg("--reason", required=True)),
            ),
            (
                "cancel",
                "cancel an unanswered instruction",
                message_handler(
                    "grid_instruction",
                    lambda a, s, actor: grid_ops.cancel_instruction(s, actor, a.code),
                    lambda item: f"{item['code']} cancelled",
                ),
                (CODE_ARG,),
            ),
        ),
    )
    command_group(
        sub,
        "curtailment",
        "grid curtailment windows",
        (
            (
                "add",
                "add a curtailment window",
                entity_handler(
                    "curtailment",
                    [],
                    lambda a, s, actor: grid.add_curtailment(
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
                    CODE_ARG,
                    SITE_ARG,
                    STARTS_ARG,
                    ENDS_ARG,
                    arg("--limit-kw", required=True),
                    arg("--reason"),
                ),
            ),
            (
                "list",
                "list curtailments",
                list_handler(
                    "curtailments",
                    _CURTAILMENT_COLUMNS,
                    lambda a, s: grid.list_curtailments(s, site_code=a.site),
                ),
                (arg("--site"),),
            ),
            (
                "cancel",
                "cancel a curtailment",
                message_handler(
                    "curtailment",
                    lambda a, s, actor: grid.cancel_curtailment(s, actor, a.code),
                    lambda item: f"{item['code']} cancelled",
                ),
                (CODE_ARG,),
            ),
            ("estimate", "upper-bound curtailed energy", _curtailment_estimate, (CODE_ARG,)),
        ),
    )
    single_command(
        sub,
        "limit",
        "effective grid limit at an instant",
        _limit,
        (SITE_ARG, arg("--at", required=True)),
    )
    single_command(
        sub,
        "headroom",
        "operating rated power against the effective ceiling",
        _headroom,
        (SITE_ARG, arg("--at", required=True)),
    )
    single_command(
        sub,
        "compliance",
        "export intervals against the effective limit",
        _compliance,
        (SITE_ARG, FROM_ARG, TO_ARG),
    )
