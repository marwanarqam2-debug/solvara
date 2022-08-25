"""CLI for site permits: consents and operating compliance."""

from __future__ import annotations

from solvara import cli_common as cc
from solvara import site_permits

_PERMIT: cc.Columns = [
    "code",
    "site",
    "kind",
    "authority",
    "reference",
    "issued_on",
    "expires_on",
    "status",
    "in_force",
    "days_to_expiry",
]
_REQ = {"required": True}
_E, _L, _A, _C = cc.entity_handler, cc.list_handler, cc.arg, cc.CODE_ARG
_AS_OF = _A("--as-of", **_REQ)
_WITHIN = _A("--within-days", type=int, default=90)


def _permit_group(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "sitepermit",
        "site consents and operating permits",
        (
            (
                "add",
                "record a site permit (applied, or granted with --issued-on)",
                _E(
                    "site_permit",
                    _PERMIT,
                    lambda a, s, u: site_permits.add_permit(
                        s,
                        u,
                        code=a.code,
                        site_code=a.site,
                        kind=a.kind,
                        authority=a.authority,
                        reference=a.reference,
                        issued_on=a.issued_on,
                        expires_on=a.expires_on,
                        conditions=a.conditions or "",
                    ),
                ),
                (
                    _C,
                    cc.SITE_ARG,
                    _A("--kind", choices=site_permits.PERMIT_KINDS, **_REQ),
                    _A("--authority", **_REQ),
                    _A("--reference", **_REQ),
                    _A("--issued-on"),
                    _A("--expires-on"),
                    _A("--conditions"),
                ),
            ),
            (
                "list",
                "list site permits",
                _L(
                    "site_permits",
                    _PERMIT,
                    lambda a, s: site_permits.list_permits(
                        s,
                        as_of=a.as_of,
                        site_code=a.site,
                        kind=a.kind,
                        status=a.status,
                    ),
                ),
                (
                    _AS_OF,
                    _A("--site"),
                    _A("--kind", choices=site_permits.PERMIT_KINDS),
                    _A("--status", choices=site_permits.PERMIT_STATUSES),
                ),
            ),
            (
                "show",
                "show one site permit",
                cc.read_handler(
                    "site_permit",
                    _PERMIT,
                    lambda a, s: site_permits.get_permit(s, a.code, as_of=a.as_of),
                ),
                (_C, _AS_OF),
            ),
            (
                "status",
                "grant, refuse, expire or revoke a site permit",
                _E(
                    "site_permit",
                    _PERMIT,
                    lambda a, s, u: site_permits.set_permit_status(
                        s,
                        u,
                        a.code,
                        a.status,
                        issued_on=a.issued_on,
                        expires_on=a.expires_on,
                        conditions=a.conditions,
                        on=a.on,
                    ),
                ),
                (
                    _C,
                    _A("status", choices=site_permits.PERMIT_STATUSES),
                    _A("--issued-on"),
                    _A("--expires-on"),
                    _A("--conditions"),
                    _A("--on"),
                ),
            ),
            (
                "expiring",
                "granted permits lapsing soon or already lapsed",
                cc.report_handler(
                    "expiring",
                    lambda a, s: site_permits.expiring_permits(
                        s, as_of=a.as_of, within_days=a.within_days
                    ),
                    lambda r: r["lapsed_count"] > 0,
                ),
                (_AS_OF, _WITHIN),
            ),
            (
                "compliance",
                "operating sites without a live operating permit",
                cc.report_handler(
                    "compliance",
                    lambda a, s: site_permits.compliance_report(s, as_of=a.as_of),
                    lambda r: r["violation_count"] > 0,
                ),
                (_AS_OF,),
            ),
        ),
    )


def register(sub: cc.SubParsers) -> None:
    _permit_group(sub)
