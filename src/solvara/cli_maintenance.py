"""Work order, permit, inspection, fault and outage commands."""

from __future__ import annotations  # noqa: I001

from typing import Any

from solvara import (
    fault_aging,
    incidents,
    inspection_aging,
    maintenance,
    maintenance_effectiveness,
    outage_reliability,
    permit_aging,
    safety,
    work_backlog,
)
from solvara.cli_common import (
    CODE_ARG,
    ENDS_ARG,
    NOTE_ARG,
    STARTS_ARG,
    WORK_ORDER_ARG,
    arg,
    command_group,
    entity_handler,
    list_handler,
    message_handler,
    status_note_handler,
)

from solvara.cli_maintenance_fields import (
    _WORK_KEYS as _WORK_KEYS,
    _PERMIT_KEYS as _PERMIT_KEYS,
    _work_add as _work_add,
    _work_list as _work_list,
    _work_show as _work_show,
    _work_status as _work_status,
    _work_backlog as _work_backlog,
    _permit_request as _permit_request,
    _permit_issue as _permit_issue,
    _permit_activate as _permit_activate,
    _permit_release as _permit_release,
    _permit_cancel as _permit_cancel,
    _permit_list as _permit_list,
    _permit_aging as _permit_aging,
    _inspection_add as _inspection_add,
    _inspection_list as _inspection_list,
    _inspection_aging as _inspection_aging,
    _fault_add as _fault_add,
    _fault_list as _fault_list,
    _fault_aging as _fault_aging,
    _outage_reliability as _outage_reliability,
    _availability_loss as _availability_loss,
    _maintenance_effectiveness as _maintenance_effectiveness,
)


_fault_status = status_note_handler("fault", incidents.set_fault_status, "resolution", "resolution")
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
        "code",
        "asset",
        ("starts_at", "starts"),
        ("ends_at", "ends"),
        "cause",
        "planned",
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
                    CODE_ARG,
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
            ("show", "show one work order", _work_show, (CODE_ARG,)),
            (
                "status",
                "move a work order through its lifecycle",
                _work_status,
                (
                    CODE_ARG,
                    arg("status", choices=maintenance.WORK_STATUSES),
                    NOTE_ARG,
                ),
            ),
            (
                "backlog",
                "open work-order backlog aging by band/status/priority"
                " (exit 1 beyond --max-age-days)",
                _work_backlog,
                (
                    arg("--as-of", required=True, help="aging date DATE"),
                    arg("--site"),
                    arg(
                        "--max-age-days",
                        type=int,
                        default=work_backlog.DEFAULT_MAX_AGE_DAYS,
                        help="alert when open work is older than this (default 90)",
                    ),
                    arg(
                        "--oldest",
                        type=int,
                        default=work_backlog.DEFAULT_OLDEST_LIMIT,
                        help="oldest items to list (default 10)",
                    ),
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
                    CODE_ARG,
                    WORK_ORDER_ARG,
                ),
            ),
            (
                "issue",
                "issue a requested permit",
                _permit_issue,
                (
                    CODE_ARG,
                    arg("--lock-holder", required=True),
                    arg("--expires-at", required=True),
                ),
            ),
            ("activate", "apply the lock", _permit_activate, (CODE_ARG,)),
            ("release", "release the lock", _permit_release, (CODE_ARG,)),
            ("cancel", "cancel a permit", _permit_cancel, (CODE_ARG,)),
            ("list", "list permits", _permit_list, (arg("--asset"),)),
            (
                "aging",
                "permit aging/compliance by status and site (exit 1 on overdue active)",
                _permit_aging,
                (
                    arg("--as-of", required=True, help="as-of DATE (end of day, UTC)"),
                    arg("--site"),
                    arg(
                        "--stale-days",
                        type=int,
                        default=permit_aging.DEFAULT_STALE_DAYS,
                        help="requested-but-unissued stale threshold in days (default 7)",
                    ),
                ),
            ),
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
                    CODE_ARG,
                    arg("--asset", required=True),
                    arg("--at", required=True),
                    arg("--inspector", required=True),
                    arg("--result", required=True, choices=safety.INSPECTION_RESULTS),
                    arg("--score-percent"),
                    arg("--findings"),
                ),
            ),
            ("list", "list inspections", _inspection_list, (arg("--asset"),)),
            (
                "aging",
                "inspection aging/compliance by band and site"
                " (exit 1 on overdue beyond --grace-days)",
                _inspection_aging,
                (
                    arg("--as-of", required=True, help="as-of DATE (end of day, UTC)"),
                    arg("--site"),
                    arg(
                        "--interval-days",
                        type=int,
                        default=inspection_aging.DEFAULT_INTERVAL_DAYS,
                        help="inspection interval in days; none is stored (default 365)",
                    ),
                    arg(
                        "--grace-days",
                        type=int,
                        default=inspection_aging.DEFAULT_GRACE_DAYS,
                        help="overdue days tolerated before exit 1 (default 0)",
                    ),
                    arg(
                        "--due-within-days",
                        type=int,
                        default=inspection_aging.DEFAULT_DUE_WITHIN_DAYS,
                        help="due-soon window in days (default 30)",
                    ),
                ),
            ),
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
                    CODE_ARG,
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
                    CODE_ARG,
                    arg("status", choices=incidents.FAULT_STATUSES),
                    arg("--resolution"),
                ),
            ),
            (
                "aging",
                "fleet fault aging by severity/band/site, repeat assets and"
                " time to close (exit 1 on critical beyond --max-age-days)",
                _fault_aging,
                (
                    arg("--as-of", required=True, help="as-of DATE (end of day, UTC)"),
                    arg("--site"),
                    arg(
                        "--max-age-days",
                        type=int,
                        default=fault_aging.DEFAULT_MAX_AGE_DAYS,
                        help="alert when a critical fault is older (default 30)",
                    ),
                    arg(
                        "--window-days",
                        type=int,
                        default=fault_aging.DEFAULT_WINDOW_DAYS,
                        help="trailing close/repeat window in days (default 90)",
                    ),
                    arg(
                        "--repeat-min",
                        type=int,
                        default=fault_aging.DEFAULT_REPEAT_MIN,
                        help="faults in window for a repeat asset (default 2)",
                    ),
                    arg(
                        "--oldest",
                        type=int,
                        default=fault_aging.DEFAULT_OLDEST_LIMIT,
                        help="oldest open faults to list (default 10)",
                    ),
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
                    CODE_ARG,
                    arg("--asset", required=True),
                    STARTS_ARG,
                    arg("--ends-at"),
                    arg("--cause", choices=incidents.OUTAGE_CAUSES, default="fault"),
                    arg("--planned", action="store_true"),
                    NOTE_ARG,
                ),
            ),
            (
                "close",
                "close an open outage",
                _outage_close,
                (
                    CODE_ARG,
                    ENDS_ARG,
                ),
            ),
            ("list", "list outages", _outage_list, (arg("--asset"),)),
            (
                "reliability",
                "outage reliability indices per site and fleet (exit 1 below availability floor)",
                _outage_reliability,
                (
                    arg(
                        "--from",
                        dest="from_at",
                        required=True,
                        help="window start DATE or TIMESTAMP (inclusive)",
                    ),
                    arg(
                        "--to",
                        dest="to_at",
                        required=True,
                        help="window end DATE or TIMESTAMP (exclusive)",
                    ),
                    arg("--site"),
                    arg(
                        "--min-availability-bp",
                        type=int,
                        default=outage_reliability.DEFAULT_MIN_AVAILABILITY_BP,
                        help="availability floor in basis points (default 9900 = 99.00%)",
                    ),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "availability",
        "availability loss attribution",
        (
            (
                "loss",
                "lost Wh by cause, overlap-safe (exit 1 above --max-loss-bp)",
                _availability_loss,
                (
                    arg(
                        "--from",
                        dest="from_at",
                        required=True,
                        help="window start DATE or TIMESTAMP (inclusive)",
                    ),
                    arg(
                        "--to",
                        dest="to_at",
                        required=True,
                        help="window end DATE or TIMESTAMP (exclusive)",
                    ),
                    arg("--site"),
                    arg(
                        "--max-loss-bp",
                        type=int,
                        help="loss-share ceiling in basis points (exit 1 above it)",
                    ),
                    arg(
                        "--top",
                        type=int,
                        default=10,
                        help="largest attributed events to list (default 10)",
                    ),
                ),
            ),
        ),
    )
    command_group(
        sub,
        "maintenance",
        "maintenance effectiveness",
        (
            (
                "effectiveness",
                "MTBF/MTTR by asset kind, repeat failures after repair and"
                " planned vs unplanned completed work (exit 1 above repeat rate)",
                _maintenance_effectiveness,
                (
                    arg(
                        "--from",
                        dest="from_at",
                        required=True,
                        help="window start DATE or TIMESTAMP (inclusive)",
                    ),
                    arg(
                        "--to",
                        dest="to_at",
                        required=True,
                        help="window end DATE or TIMESTAMP (exclusive)",
                    ),
                    arg("--site"),
                    arg(
                        "--max-repeat-rate-bp",
                        type=int,
                        default=maintenance_effectiveness.DEFAULT_MAX_REPEAT_RATE_BP,
                        help="repeat-failure rate ceiling in basis points"
                        " (default 2000 = 20.00%)",
                    ),
                    arg(
                        "--repeat-window-days",
                        type=int,
                        default=maintenance_effectiveness.DEFAULT_REPEAT_WINDOW_DAYS,
                        help="days after a repair for a fault to count as repeat (default 30)",
                    ),
                    arg(
                        "--top",
                        type=int,
                        default=maintenance_effectiveness.DEFAULT_TOP,
                        help="repeat faults to list (default 10)",
                    ),
                ),
            ),
        ),
    )
