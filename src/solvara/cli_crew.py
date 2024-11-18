"""Crew, certification and shift commands."""

from __future__ import annotations

from typing import Any

from solvara import crew as c
from solvara import crew_compliance, crew_utilisation, crew_utilisation_report, rostering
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
    lines_handler,
    list_handler,
    message_handler,
    status_handler,
)
from solvara.render import Payload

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


# Shift add/eligible share the site/duty/window argument shape.
_SHIFT_WINDOW_ARGS = (
    SITE_ARG,
    arg("--duty", required=True, choices=c.DUTIES),
    STARTS_ARG,
    ENDS_ARG,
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
                "compliance",
                "certification, load and rest compliance report",
                _crew_compliance,
                (
                    arg("--as-of", required=True),
                    arg("--warn-days", type=int, default=crew_compliance.DEFAULT_WARN_DAYS),
                    arg("--crew"),
                    arg("--include-inactive", action="store_true"),
                ),
            ),
            (
                "utilisation",
                "rostered vs worked utilisation report",
                _crew_utilisation,
                (
                    FROM_ARG,
                    TO_ARG,
                    arg("--site"),
                    arg("--crew"),
                    arg("--include-inactive", action="store_true"),
                    arg(
                        "--standard-hours-per-week",
                        type=float,
                        default=crew_utilisation.DEFAULT_STANDARD_HOURS,
                    ),
                    arg(
                        "--min-utilisation-pct",
                        type=float,
                        default=crew_utilisation.DEFAULT_MIN_PCT,
                    ),
                    arg(
                        "--max-utilisation-pct",
                        type=float,
                        default=crew_utilisation.DEFAULT_MAX_PCT,
                    ),
                ),
            ),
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
                (CODE_ARG, arg("--crew", required=True), *_SHIFT_WINDOW_ARGS),
            ),
            ("cancel", "cancel a shift", _shift_cancel, (CODE_ARG,)),
            ("list", "list shifts", _shift_list, (arg("--crew"), arg("--site"))),
            (
                "eligible",
                "crew eligible for a proposed shift",
                _shift_eligible,
                _SHIFT_WINDOW_ARGS,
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


def _eligible_lines(report: Payload) -> list[str]:
    return [
        f"{item['crew']} {'eligible' if item['eligible'] else 'not eligible'}"
        + ("" if item["eligible"] else f" ({', '.join(item['reasons'])})")
        for item in report["crew"]
    ]


_shift_eligible = lines_handler(
    "eligibility",
    lambda a, s: rostering.eligible_crew(
        s, site_code=a.site, duty=a.duty, starts_at=a.starts_at, ends_at=a.ends_at
    ),
    _eligible_lines,
    lambda report: not report["eligible_count"],
)


def _roster_lines(report: Payload) -> list[str]:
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
    return lines


_shift_roster = lines_handler(
    "roster",
    lambda a, s: rostering.roster_report(s, start=a.from_at, end=a.to_at, site_code=a.site),
    _roster_lines,
    "certification_risks",
)


def _compliance_lines(report: Payload) -> list[str]:
    rollup = report["rollup"]
    lines = [
        f"crew compliance as of {report['as_of']} (warn {report['warn_days']}d):"
        f" {rollup['crew_count']} crew, {rollup['expired_certifications']} expired,"
        f" {rollup['expiring_certifications']} expiring,"
        f" {rollup['violation_count']} rest violations,"
        f" {'compliant' if report['compliant'] else 'NOT compliant'}"
    ]
    for member in report["crew"]:
        lines.append(
            f"{member['crew']} {member['name']} ({member['role']}, {member['status']}):"
            f" certs {member['cert_status']},"
            f" {member['hours_7d']}h/7d, {member['hours_28d']}h/28d"
            + (f" [{', '.join(member['flags'])}]" if member["flags"] else "")
        )
        for cell in member["certifications"]:
            if cell["status"] in ("expired", "expiring"):
                lines.append(
                    f"  {cell['status']}: {member['crew']} {cell['kind']}"
                    f" {cell['certification']} expires {cell['expires_on']}"
                    f" ({cell['days_to_expiry']}d)"
                )
        for violation in member["violations"]:
            lines.append(
                f"  {violation['kind']}: {member['crew']} {violation['previous_shift']}"
                f" -> {violation['shift']}, {violation['rest_hours']}h rest"
                f" (min {violation['min_rest_hours']}h)"
            )
    return lines


_crew_compliance = lines_handler(
    "compliance",
    lambda a, s: crew_compliance.compliance_report(
        s,
        as_of=a.as_of,
        warn_days=a.warn_days,
        crew_code=a.crew,
        include_inactive=bool(a.include_inactive),
    ),
    _compliance_lines,
    lambda report: not report["compliant"],
)


def _utilisation_lines(report: Payload) -> list[str]:
    rollup = report["rollup"]
    lines = [
        f"crew utilisation {report['from']}..{report['to']}"
        f" ({report['window_days']}d, band {report['band']['min_pct']}"
        f"-{report['band']['max_pct']}%): {rollup['crew_count']} crew,"
        f" {rollup['rostered_hours']}h rostered, {rollup['worked_hours']}h worked,"
        f" {rollup['utilisation_pct']}% utilised,"
        f" {'within band' if report['within_band'] else 'OUTSIDE band'}"
    ]
    for member in report["crew"]:
        lines.append(
            f"{member['crew']} {member['name']} ({member['role']}, {member['status']}):"
            f" {member['rostered_hours']}h rostered, {member['worked_hours']}h worked,"
            f" {member['utilisation_pct']}% ({member['band']}),"
            f" overtime {member['overtime_hours']}h,"
            f" travel {member['travel_share_pct']}%,"
            f" idle gaps {member['idle_gap_hours']}h"
            + (f" [{', '.join(member['flags'])}]" if member["flags"] else "")
        )
    lines += [
        f"site {site['site']}: {site['crew_count']} crew, {site['shifts']} shifts,"
        f" {site['rostered_hours']}h rostered, {site['worked_hours']}h worked,"
        f" travel {site['travel_share_pct']}%"
        for site in report["sites"]
    ]
    if rollup["outside_band_crew"]:
        lines.append(f"outside band: {', '.join(rollup['outside_band_crew'])}")
    return lines


_crew_utilisation = lines_handler(
    "utilisation",
    lambda a, s: crew_utilisation_report.utilisation_report(
        s,
        from_date=a.from_at,
        to_date=a.to_at,
        site_code=a.site,
        crew_code=a.crew,
        include_inactive=bool(a.include_inactive),
        standard_hours_per_week=a.standard_hours_per_week,
        min_utilisation_pct=a.min_utilisation_pct,
        max_utilisation_pct=a.max_utilisation_pct,
    ),
    _utilisation_lines,
    lambda report: not report["within_band"],
)
