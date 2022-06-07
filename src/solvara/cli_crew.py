"""Crew, certification and shift commands."""

from __future__ import annotations

import argparse
from typing import Any

from solvara import crew as c
from solvara import rostering
from solvara.cli_common import (
    CODE_ARG,
    ENDS_ARG,
    FROM_ARG,
    SITE_ARG,
    STARTS_ARG,
    TO_ARG,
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
        "code",
        "name",
        "role",
        "status",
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
        "code",
        "crew",
        "kind",
        ("issued_on", "issued"),
        ("expires_on", "expires"),
    ],
    lambda a, s: c.list_certifications(s, crew_code=a.crew),
)
_cert_expiring = list_handler(
    "certifications",
    ["code", "crew", "kind", ("expires_on", "expires")],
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
        "code",
        "crew",
        "site",
        "duty",
        ("starts_at", "starts"),
        ("ends_at", "ends"),
        "status",
    ],
    lambda a, s: c.list_shifts(s, crew_code=a.crew, site_code=a.site),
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
                    CODE_ARG,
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
                    CODE_ARG,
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
                    CODE_ARG,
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
                    CODE_ARG,
                    arg("--crew", required=True),
                    SITE_ARG,
                    arg("--duty", required=True, choices=c.DUTIES),
                    STARTS_ARG,
                    ENDS_ARG,
                ),
            ),
            ("cancel", "cancel a shift", _shift_cancel, (CODE_ARG,)),
            ("list", "list shifts", _shift_list, (arg("--crew"), arg("--site"))),
            (
                "eligible",
                "crew eligible for a proposed shift",
                _shift_eligible,
                (
                    SITE_ARG,
                    arg("--duty", required=True, choices=c.DUTIES),
                    STARTS_ARG,
                    ENDS_ARG,
                ),
            ),
            (
                "roster",
                "scheduled hours report",
                _shift_roster,
                (
                    FROM_ARG,
                    TO_ARG,
                    arg("--site"),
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
