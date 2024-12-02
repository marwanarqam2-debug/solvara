"""CLI for warranties, claims, environmental reporting, bulk import."""

from __future__ import annotations

import argparse
from typing import cast

from solvara import bulk, warranty_exposure, warranty_exposure_report
from solvara import cli_common as cc
from solvara import environment as env
from solvara import warranties as wa
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_instant
from solvara.units import parse_milliunits, parse_money_cents, parse_optional_money_cents
from solvara.validate import require_actor

_WARRANTY: cc.Columns = [
    "code",
    "asset",
    "site",
    "provider",
    "kind",
    "starts_on",
    "ends_on",
    "remaining_cents",
    "in_force",
    "status",
]
_CLAIM: cc.Columns = [
    "code",
    "warranty",
    "asset",
    "title",
    "status",
    "claimed_usd",
    "approved_cents",
    "submitted_by",
    "decided_by",
]
_FACTOR: cc.Columns = ["code", "region", "kg_co2e_per_mwh", "valid_from", "source"]
_REQ = cc.REQUIRED
_E, _L, _S, _A, _C = (cc.entity_handler, cc.list_handler, cc.show_handler, cc.arg, cc.CODE_ARG)
_AS_OF = cc.AS_OF_ARG
_WINDOW = (_A("--region", **_REQ), cc.FROM_ARG, cc.TO_ARG, _A("--kind", default="export"))


def _bulk_import(args: argparse.Namespace, store: Store) -> tuple[Payload, list[str], int]:
    result = bulk.import_file(store, require_actor(str(args.actor)), kind=args.kind, path=args.path)
    lines = [f"imported {result['imported']}/{result['rows']} rows," f" {result['failed']} failed"]
    failures = cast("list[Payload]", result["failures"])
    lines += [f"line {failure['line']}: {failure['error']}" for failure in failures]
    return {"bulk_import": result}, lines, 1 if result["partial"] else 0


def _exposure_lines(report: Payload) -> list[str]:
    totals = cast("Payload", report["totals"])
    lines = [
        f"warranty exposure as of {report['as_of']}: {report['warranty_count']} warranties"
        f" ({totals['in_force']} in force, {totals['expired']} expired,"
        f" {totals['expiring_soon']} expiring within {report['within_days']}d),"
        f" {report['claim_count']} claims ({report['open_claim_count']} open,"
        f" {report['stale_claim_count']} stale over {report['stale_days']}d),"
        f" limit {totals['in_force_limit_cents']} cents in force,"
        f" remaining {totals['remaining_cents']} cents,"
        f" recovered {totals['recovered_cents']} cents,"
        f" pending {totals['pending_recovery_cents']} cents"
        + ("; STALE CLAIMS" if report["has_stale_claims"] else "")
    ]
    for row in cast("list[Payload]", report["by_supplier"]):
        lines.append(
            f"supplier {row['supplier']}: {row['in_force']}/{row['warranties']} in force,"
            f" remaining {row['remaining_cents']} cents,"
            f" open claims {row['open_claims']} ({row['stale_claims']} stale),"
            f" recovered {row['recovered_cents']} cents"
        )
    for row in cast("list[Payload]", report["by_site"]):
        lines.append(
            f"site {row['site']}: {row['in_force']}/{row['warranties']} in force,"
            f" expiring {row['expiring_soon']}, open claims {row['open_claims']}"
            f" ({row['stale_claims']} stale)"
        )
    for row in cast("list[Payload]", report["expiring_soon"]):
        lines.append(
            f"expiring {row['family']} {row['warranty']} ({row['supplier']},"
            f" {row['site']}) ends {row['ends_on']} in {row['days_remaining']}d,"
            f" remaining {row['remaining_cents']} cents,"
            f" open claims {row['open_claims']}"
        )
    for row in cast("list[Payload]", report["stale_claims"]):
        lines.append(
            f"stale {row['family']} claim {row['claim']} on {row['warranty']}"
            f" ({row['supplier']}, {row['site']}, {row['status']})"
            f" opened {row['opened_on']}, age {row['age_days']}d,"
            f" claimed {row['claimed_cents']} cents"
        )
    return lines


_exposure = cc.lines_handler(
    "warranty_exposure",
    lambda a, s: warranty_exposure_report.exposure_report(
        s,
        as_of=a.as_of,
        site_code=a.site,
        supplier=a.supplier,
        family=a.family,
        within_days=a.within_days,
        stale_days=a.stale_days,
    ),
    _exposure_lines,
    "has_stale_claims",
)


def _claim_action(name: str, help_text: str, action) -> cc.CommandSpec:  # type: ignore[no-untyped-def]
    return name, help_text, _E("claim", _CLAIM, lambda a, s, u: action(s, u, a.code)), (_C,)


def _env_handler(site: bool) -> cc.HandlerFn:
    def build(a, s, u):  # type: ignore[no-untyped-def]
        window = {
            "region": a.region,
            "start": parse_instant(a.from_at, "from"),
            "end": parse_instant(a.to_at, "to"),
            "kind": a.kind,
        }
        if site:
            return env.avoided_emissions(s, site_code=a.site, **window)
        return env.fleet_emissions(s, **window)

    return _E("environment", [], build)


def register(sub: cc.SubParsers) -> None:
    cc.command_group(
        sub,
        "warranty",
        "asset warranties",
        (
            cc.cmd(
                "add",
                "add a warranty",
                _E(
                    "warranty",
                    _WARRANTY,
                    lambda a, s, u: wa.add_warranty(
                        s,
                        u,
                        code=a.code,
                        asset_code=a.asset,
                        provider=a.provider,
                        kind=a.kind,
                        starts_on=a.starts_on,
                        ends_on=a.ends_on,
                        claim_limit_cents=parse_optional_money_cents(
                            a.claim_limit_usd, "claim_limit"
                        ),
                    ),
                ),
                _C,
                _A("--asset", **_REQ),
                _A("--provider", **_REQ),
                _A("--kind", choices=wa.WARRANTY_KINDS, **_REQ),
                _A("--starts-on", **_REQ),
                _A("--ends-on", **_REQ),
                _A("--claim-limit-usd"),
            ),
            cc.cmd(
                "list",
                "list warranties with remaining cover",
                _L(
                    "warranties",
                    _WARRANTY,
                    lambda a, s: wa.list_warranties(
                        s, as_of=a.as_of, asset_code=a.asset, site_code=a.site
                    ),
                ),
                _AS_OF,
                _A("--asset"),
                _A("--site"),
            ),
            cc.cmd(
                "show",
                "show one warranty",
                _E(
                    "warranty", _WARRANTY, lambda a, s, u: wa.get_warranty(s, a.code, as_of=a.as_of)
                ),
                _C,
                _AS_OF,
            ),
            cc.cmd(
                "void",
                "void a warranty",
                _E("warranty", _WARRANTY, lambda a, s, u: wa.void_warranty(s, u, a.code)),
                _C,
            ),
            cc.cmd(
                "expiring",
                "cover ending soon with unused limit",
                _E(
                    "expiring",
                    [],
                    lambda a, s, u: wa.expiring_warranties(
                        s, as_of=a.as_of, within_days=a.within_days
                    ),
                ),
                _AS_OF,
                cc.WITHIN_DAYS_ARG,
            ),
            cc.cmd(
                "exposure",
                "unified warranty exposure across all registers",
                _exposure,
                _AS_OF,
                _A("--site"),
                _A("--supplier"),
                _A("--family", choices=warranty_exposure.FAMILIES),
                cc.WITHIN_DAYS_ARG,
                _A(
                    "--stale-days",
                    type=int,
                    default=warranty_exposure.DEFAULT_STALE_DAYS,
                ),
            ),
        ),
    )
    cc.command_group(
        sub,
        "claim",
        "warranty claims",
        (
            cc.cmd(
                "add",
                "draft a warranty claim",
                _E(
                    "claim",
                    _CLAIM,
                    lambda a, s, u: wa.add_claim(
                        s,
                        u,
                        code=a.code,
                        warranty_code=a.warranty,
                        title=a.title,
                        claimed_cents=parse_money_cents(a.claimed_usd, "claimed"),
                        fault_code=a.fault,
                    ),
                ),
                _C,
                _A("--warranty", **_REQ),
                _A("--title", **_REQ),
                _A("--claimed-usd", **_REQ),
                _A("--fault"),
            ),
            cc.cmd(
                "list",
                "list warranty claims",
                _L(
                    "claims",
                    _CLAIM,
                    lambda a, s: wa.list_claims(
                        s, warranty_code=a.warranty, asset_code=a.asset, status=a.status
                    ),
                ),
                _A("--warranty"),
                _A("--asset"),
                _A("--status", choices=wa.CLAIM_STATUSES),
            ),
            cc.cmd("show", "show one claim", _S("claim", _CLAIM, wa.get_claim), _C),
            cc.cmd(
                "submit",
                "submit inside the cover window",
                _E("claim", _CLAIM, lambda a, s, u: wa.submit_claim(s, u, a.code, on=a.on)),
                _C,
                _A("--on", **_REQ),
            ),
            cc.cmd(
                "approve",
                "approve a submitted claim",
                _E(
                    "claim",
                    _CLAIM,
                    lambda a, s, u: wa.decide_claim(
                        s,
                        u,
                        a.code,
                        approve=True,
                        approved_cents=parse_optional_money_cents(a.approved_usd, "approved"),
                        note=a.note or "",
                    ),
                ),
                _C,
                _A("--approved-usd"),
                _A("--note"),
            ),
            cc.cmd(
                "reject",
                "reject a submitted claim",
                _E(
                    "claim",
                    _CLAIM,
                    lambda a, s, u: wa.decide_claim(s, u, a.code, approve=False, note=a.note or ""),
                ),
                _C,
                _A("--note"),
            ),
            _claim_action("settle", "settle an approved claim", wa.settle_claim),
            _claim_action("withdraw", "withdraw a draft/submitted claim", wa.withdraw_claim),
        ),
    )
    cc.command_group(
        sub,
        "environment",
        "emissions and certificates",
        (
            cc.cmd(
                "factor-add",
                "add a regional emission factor",
                _E(
                    "emission_factor",
                    _FACTOR,
                    lambda a, s, u: env.add_factor(
                        s,
                        u,
                        code=a.code,
                        region=a.region,
                        kg_per_mwh_milli=parse_milliunits(a.kg_per_mwh, "kg_per_mwh"),
                        valid_from=a.valid_from,
                        source=a.source or "",
                    ),
                ),
                _C,
                _A("--region", **_REQ),
                _A("--kg-per-mwh", **_REQ),
                _A("--valid-from", **_REQ),
                _A("--source"),
            ),
            cc.cmd(
                "factor-list",
                "list emission factors",
                _L("emission_factors", _FACTOR, lambda a, s: env.list_factors(s, region=a.region)),
                _A("--region"),
            ),
            cc.cmd(
                "avoided",
                "avoided emissions for one site",
                _env_handler(site=True),
                _A("--site", **_REQ),
                *_WINDOW,
            ),
            cc.cmd(
                "fleet", "avoided emissions across all sites", _env_handler(site=False), *_WINDOW
            ),
        ),
    )
    cc.single_command(
        sub,
        "bulk-import",
        "bulk CSV import with per-row failures",
        _bulk_import,
        (_A("kind", choices=bulk.BULK_KINDS), _A("path")),
    )
