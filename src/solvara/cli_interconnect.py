"""CLI for grid interconnection queue operations."""

from __future__ import annotations

from solvara import cli_fields as _cf
from solvara import interconnect_agreements as agreements
from solvara import interconnect_milestones as milestones
from solvara import interconnect_reports as reports
from solvara import interconnect_requests as requests
from solvara import interconnect_studies as studies
from solvara.cli_common import SubParsers

_F = _cf.field
REQ = _cf.REQ
money, opt_money, percent, power, tenths = (
    _cf.money,
    _cf.opt_money,
    _cf.percent,
    _cf.power,
    _cf.tenths,
)
lines_report_command = _cf.lines_report_command

_NOTE = _cf.NOTE_FIELD
_ON = _cf.ON_FIELD
_SITE_FILTER = _cf.SITE_FILTER_FIELD
_REQUEST_REQ, _REQUEST_FILTER = _cf.ref_fields("request")

_queue_lines = _cf.report_lines(
    "{request_count} queued requests in {cluster_count} clusters as of {as_of}: "
    "{queued_export_w} W queued, {overdue_deposit_count} overdue deposits, "
    "{overdue_milestone_count} overdue milestones, {stale_study_count} stale studies",
    (
        "requests",
        [
            "request",
            "cluster",
            "queue_position",
            "status",
            "export_w",
            "export_ahead_w",
            "target_cod_on",
        ],
    ),
)


def register(sub: SubParsers) -> None:
    _cf.register_group(
        sub,
        "ixrequest",
        "interconnection request",
        "ix_request",
        [
            "code",
            "site",
            "cluster",
            "queue_position",
            "technology",
            "export_kw",
            "status",
            "target_cod_on",
        ],
        add=(
            requests.add_request,
            (
                _F("code"),
                _cf.SITE_FIELD,
                _F("--applicant", **REQ),
                _F("--technology", choices=requests.TECHNOLOGIES, **REQ),
                _F("--capacity-kw", kw="capacity_w", conv=power("capacity"), **REQ),
                _F("--export-kw", kw="export_w", conv=power("export"), **REQ),
                _F("--voltage-kv", kw="voltage_tenths_kv", conv=tenths("voltage"), **REQ),
                _F("--poi", dest="poi_name", kw="poi_name", **REQ),
                _F("--cluster", **REQ),
                _F("--submitted-on", **REQ),
                _F("--target-cod-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _SITE_FILTER,
            _F("--cluster"),
            _F("--status", choices=requests.REQUEST_STATUSES),
            _F("--technology", choices=requests.TECHNOLOGIES),
        ),
        get_one=requests.get_request,
        list_fn=requests.list_requests,
        status=(requests.set_request_status, requests.REQUEST_STATUSES, ()),
        extra=(
            lines_report_command(
                "report",
                "queue positions, overdue items and stale studies",
                "ix_queue_report",
                reports.queue_report,
                (_SITE_FILTER, _F("--cluster"), _F("--as-of")),
                _queue_lines,
                negative="has_queue_concern",
            ),
        ),
    )
    _cf.register_group(
        sub,
        "ixstudy",
        "interconnection study",
        "ix_study",
        ["code", "request", "kind", "status", "due_on", "cost_usd"],
        add=(
            studies.add_study,
            (
                _F("code"),
                _REQUEST_REQ,
                _F("--kind", choices=studies.STUDY_KINDS, **REQ),
                _F("--started-on", **REQ),
                _F("--due-on", **REQ),
                _F("--cost-usd", kw="cost_cents", conv=money("cost"), **REQ),
                _F(
                    "--estimated-upgrade-usd",
                    kw="estimated_upgrade_cents",
                    conv=opt_money("estimated_upgrade"),
                ),
                _F(
                    "--max-export-kw",
                    kw="max_export_w",
                    conv=_cf.opt(power("max_export"), None),
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _REQUEST_FILTER,
            _F("--kind", choices=studies.STUDY_KINDS),
            _F("--status", choices=studies.STUDY_STATUSES),
        ),
        get_one=studies.get_study,
        list_fn=studies.list_studies,
        status=(studies.set_study_status, studies.STUDY_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ixdeposit",
        "interconnection deposit",
        "ix_deposit",
        ["code", "request", "kind", "amount_usd", "due_on", "status"],
        add=(
            studies.add_deposit,
            (
                _F("code"),
                _REQUEST_REQ,
                _F("--kind", choices=studies.DEPOSIT_KINDS, **REQ),
                _F("--amount-usd", kw="amount_cents", conv=money("amount"), **REQ),
                _F("--due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _REQUEST_FILTER,
            _F("--kind", choices=studies.DEPOSIT_KINDS),
            _F("--status", choices=studies.DEPOSIT_STATUSES),
        ),
        get_one=studies.get_deposit,
        list_fn=studies.list_deposits,
        status=(studies.set_deposit_status, studies.DEPOSIT_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ixupgrade",
        "network upgrade",
        "ix_upgrade",
        ["code", "request", "kind", "name", "estimated_usd", "share_percent", "status"],
        add=(
            agreements.add_upgrade,
            (
                _F("code"),
                _REQUEST_REQ,
                _F("--kind", choices=agreements.UPGRADE_KINDS, **REQ),
                _F("--name", **REQ),
                _F("--estimated-usd", kw="estimated_cents", conv=money("estimated"), **REQ),
                _F("--share-percent", kw="share_bp", conv=percent("share"), **REQ),
                _F("--responsible", choices=agreements.RESPONSIBLE_PARTIES, **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _REQUEST_FILTER,
            _F("--kind", choices=agreements.UPGRADE_KINDS),
            _F("--status", choices=agreements.UPGRADE_STATUSES),
        ),
        get_one=agreements.get_upgrade,
        list_fn=agreements.list_upgrades,
        status=(
            agreements.set_upgrade_status,
            agreements.UPGRADE_STATUSES,
            (_ON, _F("--actual-usd", kw="actual_cents", conv=opt_money("actual"))),
        ),
    )
    _cf.register_group(
        sub,
        "ixagreement",
        "interconnection agreement",
        "ix_agreement",
        ["code", "request", "kind", "export_limit_kw", "effective_on", "expires_on", "status"],
        add=(
            agreements.add_agreement,
            (
                _F("code"),
                _REQUEST_REQ,
                _F("--kind", choices=agreements.AGREEMENT_KINDS, **REQ),
                _F("--signed-on", **REQ),
                _F("--effective-on", **REQ),
                _F("--expires-on", **REQ),
                _F(
                    "--export-limit-kw",
                    kw="export_limit_w",
                    conv=power("export_limit"),
                    **REQ,
                ),
                _NOTE,
            ),
        ),
        list_filters=(
            _REQUEST_FILTER,
            _F("--kind", choices=agreements.AGREEMENT_KINDS),
            _F("--status", choices=agreements.AGREEMENT_STATUSES),
        ),
        get_one=agreements.get_agreement,
        list_fn=agreements.list_agreements,
        status=(agreements.set_agreement_status, agreements.AGREEMENT_STATUSES, ()),
    )
    _cf.register_group(
        sub,
        "ixmilestone",
        "interconnection milestone",
        "ix_milestone",
        ["code", "request", "kind", "due_on", "status"],
        add=(
            milestones.add_milestone,
            (
                _F("code"),
                _REQUEST_REQ,
                _F("--kind", choices=milestones.MILESTONE_KINDS, **REQ),
                _F("--due-on", **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _REQUEST_FILTER,
            _F("--kind", choices=milestones.MILESTONE_KINDS),
            _F("--status", choices=milestones.MILESTONE_STATUSES),
        ),
        get_one=milestones.get_milestone,
        list_fn=milestones.list_milestones,
        status=(milestones.set_milestone_status, milestones.MILESTONE_STATUSES, (_ON,)),
    )
    _cf.register_group(
        sub,
        "ixwithdrawal",
        "interconnection withdrawal",
        "ix_withdrawal",
        ["code", "request", "requested_on", "refund_usd", "status"],
        add=(
            milestones.add_withdrawal,
            (
                _F("code"),
                _REQUEST_REQ,
                _F("--requested-on", **REQ),
                _F("--reason", **REQ),
                _F("--refund-usd", kw="refund_cents", conv=money("refund"), **REQ),
                _NOTE,
            ),
        ),
        list_filters=(
            _REQUEST_FILTER,
            _F("--status", choices=milestones.WITHDRAWAL_STATUSES),
        ),
        get_one=milestones.get_withdrawal,
        list_fn=milestones.list_withdrawals,
        status=(milestones.set_withdrawal_status, milestones.WITHDRAWAL_STATUSES, (_ON,)),
    )
