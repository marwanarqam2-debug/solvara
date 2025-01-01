"""CLI for safety incidents, corrective actions, site access."""

from __future__ import annotations

from solvara import access_permits as ap
from solvara import cli_common as cc
from solvara import safety_incidents as si
from solvara import safety_trend as st
from solvara.render import Payload

_INCIDENT: cc.Columns = [
    "code",
    "site",
    "asset",
    "kind",
    "severity",
    "occurred_at",
    "status",
    "reported_by",
    "investigator",
]
_ACTION: cc.Columns = ["code", "incident", "title", "owner", "due_on", "status"]
_ACCESS: cc.Columns = [
    "code",
    "site",
    "visitor_name",
    "company",
    "kind",
    "host",
    "status",
    "valid_from",
    "valid_to",
]
_REQ = {"required": True}
_E, _L, _S, _A, _C = (cc.entity_handler, cc.list_handler, cc.show_handler, cc.arg, cc.CODE_ARG)


def _trend_lines(report: Payload) -> list[str]:
    scope = report["site"] or "all sites"
    rate = report["rate_per_100k_hours"]
    lines = [
        f"safety trend {report['from']}..{report['to']} ({scope}):"
        f" {report['total']} incidents ({report['near_miss']} near misses,"
        f" {report['injury']} injuries), {report['open']} open,"
        f" {report['worked_hours']} worked hours,"
        f" rate {rate if rate is not None else 'n/a'} per 100k hours"
    ]
    for month in report["by_month"]:
        lines.append(
            f"  {month['month']}: {month['total']} incidents"
            f" ({month['near_miss']} near misses),"
            f" rate {month['rate_per_100k_hours'] or 'n/a'}"
        )
    for site in report["by_site"]:
        lines.append(
            f"  {site['site']}: {site['total']} incidents,"
            f" {site['worked_hours']} worked hours,"
            f" rate {site['rate_per_100k_hours'] or 'n/a'}"
        )
    ageing = report["open_action_ageing"]
    lines.append(
        f"open actions {ageing['open']}, overdue {ageing['overdue']}" f" as of {ageing['as_of']}"
    )
    for action in ageing["overdue_actions"]:
        lines.append(
            f"  overdue {action['code']} on {action['incident']}"
            f" ({action['site']}, owner {action['owner']})"
            f" due {action['due_on']}, {action['days_overdue']}d overdue"
        )
    return lines


_trend = cc.lines_handler(
    "trend",
    lambda a, s: st.trend_report(s, from_date=a.from_date, to_date=a.to_date, site_code=a.site),
    _trend_lines,
    "has_overdue_actions",
)


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "incident",
        "safety incident investigations",
        (
            (
                "report",
                "report a safety incident",
                _E(
                    "incident",
                    _INCIDENT,
                    lambda a, s, u: si.report_incident(
                        s,
                        u,
                        code=a.code,
                        site_code=a.site,
                        kind=a.kind,
                        severity=a.severity,
                        occurred_at=a.occurred_at,
                        description=a.description,
                        asset_code=a.asset,
                        fault_code=a.fault,
                    ),
                ),
                (
                    _C,
                    _A("--site", **_REQ),
                    _A("--kind", choices=si.INCIDENT_KINDS, **_REQ),
                    _A("--severity", choices=si.INCIDENT_SEVERITIES, **_REQ),
                    _A("--occurred-at", **_REQ),
                    _A("--description", **_REQ),
                    _A("--asset"),
                    _A("--fault"),
                ),
            ),
            (
                "list",
                "list safety incidents",
                _L(
                    "incidents",
                    _INCIDENT,
                    lambda a, s: si.list_incidents(
                        s, site_code=a.site, kind=a.kind, severity=a.severity, status=a.status
                    ),
                ),
                (
                    _A("--site"),
                    _A("--kind", choices=si.INCIDENT_KINDS),
                    _A("--severity", choices=si.INCIDENT_SEVERITIES),
                    _A("--status", choices=si.INCIDENT_STATUSES),
                ),
            ),
            (
                "show",
                "show one incident with its actions",
                _S("incident", _INCIDENT, si.get_incident),
                (_C,),
            ),
            (
                "investigate",
                "start investigation",
                _E("incident", _INCIDENT, lambda a, s, u: si.investigate_incident(s, u, a.code)),
                (_C,),
            ),
            (
                "root-cause",
                "record root cause",
                _E(
                    "incident",
                    _INCIDENT,
                    lambda a, s, u: si.record_root_cause(s, u, a.code, root_cause=a.root_cause),
                ),
                (_C, _A("--root-cause", **_REQ)),
            ),
            (
                "close",
                "close when actions are done",
                _E("incident", _INCIDENT, lambda a, s, u: si.close_incident(s, u, a.code)),
                (_C,),
            ),
            (
                "summary",
                "open incident load by severity",
                _E("summary", [], lambda a, s, u: si.incident_summary(s, site_code=a.site)),
                (_A("--site"),),
            ),
            (
                "trend",
                "incident trend by month/site with action ageing"
                " (exit 1 on overdue open actions)",
                _trend,
                (
                    _A("--from", dest="from_date", **_REQ),
                    _A("--to", dest="to_date", **_REQ),
                    _A("--site"),
                ),
            ),
        ),
    )
    cc.command_group(
        sub,
        "action",
        "corrective actions",
        (
            (
                "add",
                "add a corrective action",
                _E(
                    "action",
                    _ACTION,
                    lambda a, s, u: si.add_action(
                        s,
                        u,
                        code=a.code,
                        incident_code=a.incident,
                        title=a.title,
                        owner=a.owner,
                        due_on=a.due_on,
                    ),
                ),
                (
                    _C,
                    _A("--incident", **_REQ),
                    _A("--title", **_REQ),
                    _A("--owner", **_REQ),
                    _A("--due-on", **_REQ),
                ),
            ),
            (
                "list",
                "list corrective actions",
                _L(
                    "actions",
                    _ACTION,
                    lambda a, s: si.list_actions(
                        s, incident_code=a.incident, status=a.status, owner=a.owner
                    ),
                ),
                (_A("--incident"), _A("--status", choices=si.ACTION_STATUSES), _A("--owner")),
            ),
            (
                "complete",
                "mark an action done",
                _E("action", _ACTION, lambda a, s, u: si.complete_action(s, u, a.code)),
                (_C,),
            ),
            (
                "verify",
                "verify a done action (second person)",
                _E("action", _ACTION, lambda a, s, u: si.verify_action(s, u, a.code)),
                (_C,),
            ),
            (
                "cancel",
                "cancel an open action",
                _E("action", _ACTION, lambda a, s, u: si.cancel_action(s, u, a.code)),
                (_C,),
            ),
            (
                "overdue",
                "open actions past due",
                _E("overdue", [], lambda a, s, u: si.overdue_actions(s, as_of=a.as_of)),
                (_A("--as-of", **_REQ),),
            ),
        ),
    )
    cc.command_group(
        sub,
        "access",
        "site access permits",
        (
            (
                "request",
                "request site access",
                _E(
                    "access_permit",
                    _ACCESS,
                    lambda a, s, u: ap.request_access(
                        s,
                        u,
                        code=a.code,
                        site_code=a.site,
                        visitor_name=a.visitor,
                        kind=a.kind,
                        host=a.host,
                        valid_from=a.valid_from,
                        valid_to=a.valid_to,
                        company=a.company or "",
                        escort_name=a.escort or "",
                        induction_completed=a.induction_completed,
                    ),
                ),
                (
                    _C,
                    _A("--site", **_REQ),
                    _A("--visitor", **_REQ),
                    _A("--kind", choices=ap.ACCESS_KINDS, **_REQ),
                    _A("--host", **_REQ),
                    _A("--valid-from", **_REQ),
                    _A("--valid-to", **_REQ),
                    _A("--company"),
                    _A("--escort"),
                    _A("--induction-completed", action="store_true"),
                ),
            ),
            (
                "list",
                "list access permits",
                _L(
                    "access_permits",
                    _ACCESS,
                    lambda a, s: ap.list_access(s, site_code=a.site, kind=a.kind, status=a.status),
                ),
                (
                    _A("--site"),
                    _A("--kind", choices=ap.ACCESS_KINDS),
                    _A("--status", choices=ap.ACCESS_STATUSES),
                ),
            ),
            ("show", "show one access permit", _S("access_permit", _ACCESS, ap.get_access), (_C,)),
            (
                "approve",
                "approve access (induction/escort rules)",
                _E("access_permit", _ACCESS, lambda a, s, u: ap.approve_access(s, u, a.code)),
                (_C,),
            ),
            (
                "deny",
                "deny a requested permit",
                _E("access_permit", _ACCESS, lambda a, s, u: ap.deny_access(s, u, a.code)),
                (_C,),
            ),
            (
                "cancel",
                "cancel a requested/approved permit",
                _E("access_permit", _ACCESS, lambda a, s, u: ap.cancel_access(s, u, a.code)),
                (_C,),
            ),
            (
                "check-in",
                "check in inside the validity window",
                _E("access_permit", _ACCESS, lambda a, s, u: ap.check_in(s, u, a.code, at=a.at)),
                (_C, _A("--at", **_REQ)),
            ),
            (
                "check-out",
                "check out",
                _E("access_permit", _ACCESS, lambda a, s, u: ap.check_out(s, u, a.code, at=a.at)),
                (_C, _A("--at", **_REQ)),
            ),
            (
                "on-site",
                "muster list of checked-in people",
                _E("on_site", [], lambda a, s, u: ap.on_site_report(s, site_code=a.site)),
                (_A("--site"),),
            ),
            (
                "unused",
                "approved permits never used",
                _E("unused", [], lambda a, s, u: ap.unused_permits(s, as_of=a.as_of)),
                (_A("--as-of", **_REQ),),
            ),
        ),
    )
