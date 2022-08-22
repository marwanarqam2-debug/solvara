"""Insurance policies over sites and assets, and cover reporting.

A policy is cover bought from an insurer for a whole site, for one
asset, or for one asset named alongside its site. The cover limit
caps what the insurer pays out — net of the per-claim deductible —
so remaining cover is the limit less the net payable already
committed to approved and settled claims (see ``insurance_claims``).
The coverage report names operating assets with no live property
cover and operating sites with no live liability cover.
"""

from __future__ import annotations

from datetime import date

from solvara import assets, entity, validate, validity
from solvara.errors import ConflictError, ValidationError
from solvara.render import Payload
from solvara.sites import get_site_row
from solvara.store import Row, Store
from solvara.timeutil import format_instant, now_utc, parse_day
from solvara.units import format_cents, require_non_negative, require_positive

POLICY_KINDS = ("property", "business_interruption", "liability", "cyber")
POLICY_STATUSES = ("active", "void", "expired")

_SELECT = (
    "SELECT insurance_policies.*, assets.code AS asset_code,"
    " COALESCE(sites.code, asset_sites.code) AS site_code"
    " FROM insurance_policies"
    " LEFT JOIN assets ON assets.id = insurance_policies.asset_id"
    " LEFT JOIN sites ON sites.id = insurance_policies.site_id"
    " LEFT JOIN sites AS asset_sites ON asset_sites.id = assets.site_id"
)
_SPEC: entity.Spec = (
    "code",
    ("site", "site_code"),
    ("asset", "asset_code"),
    "insurer",
    "kind",
    "starts_on",
    "ends_on",
    "premium_cents",
    ("premium_usd", lambda r: format_cents(int(r["premium_cents"]))),
    "deductible_cents",
    "cover_limit_cents",
    ("cover_limit_usd", lambda r: format_cents(int(r["cover_limit_cents"]))),
    "status",
    "created_by",
)
policy_row = entity.row_lookup(_SELECT, "insurance_policies", "insurance policy")


def net_committed_cents(store: Store, policy_id: int) -> int:
    """Net payable already committed against a policy's limit."""
    row = store.fetch_one(
        "SELECT COALESCE(SUM(net_payable_cents), 0) AS cents FROM insurance_claims"
        " WHERE policy_id = ? AND status IN ('approved', 'settled')",
        (policy_id,),
    )
    return int(row["cents"] or 0) if row else 0


def _present(store: Store, row: Row, as_of: date) -> Payload:
    result = entity.present(row, _SPEC)
    committed = net_committed_cents(store, int(row["id"]))
    start = parse_day(str(row["starts_on"]))
    end = parse_day(str(row["ends_on"]))
    result["committed_cents"] = committed
    result["remaining_cents"] = int(row["cover_limit_cents"]) - committed
    result["in_force"] = row["status"] == "active" and validity.in_window(start, end, as_of)
    result["days_remaining"] = validity.days_until(end, as_of)
    result["scope"] = "asset" if row["asset_id"] is not None else "site"
    return result


def add_policy(
    store: Store,
    actor: str,
    *,
    code: str,
    insurer: str,
    kind: str,
    starts_on: str,
    ends_on: str,
    premium_cents: int,
    deductible_cents: int,
    cover_limit_cents: int,
    site_code: str | None = None,
    asset_code: str | None = None,
) -> Payload:
    code = validate.require_code(code)
    insurer = validate.require_name(insurer, "insurer", max_len=120)
    kind = validate.require_choice(kind, POLICY_KINDS, "kind")
    if site_code is None and asset_code is None:
        raise ValidationError(
            "a policy needs a --site, an --asset, or both", code="cover_scope_required"
        )
    start = parse_day(starts_on, "starts_on")
    end = parse_day(ends_on, "ends_on")
    validity.require_window(start, end, "policy")
    require_non_negative(premium_cents, "premium")
    require_non_negative(deductible_cents, "deductible")
    require_positive(cover_limit_cents, "cover_limit")
    if deductible_cents > cover_limit_cents:
        raise ValidationError(
            "deductible cannot exceed the cover limit", code="deductible_exceeds_limit"
        )
    stamp = format_instant(now_utc())
    with store.transaction():
        site = get_site_row(store, site_code) if site_code else None
        asset = assets.get_asset_row(store, asset_code) if asset_code else None
        if site is not None and site["status"] == "decommissioned":
            raise ConflictError(f"site {site_code} is decommissioned", code="site_closed")
        if asset is not None and asset["status"] == "decommissioned":
            raise ConflictError(f"asset {asset_code} is decommissioned", code="asset_closed")
        if site is not None and asset is not None and asset["site_id"] != site["id"]:
            raise ValidationError(
                f"asset {asset_code} is not at site {site_code}", code="asset_site_mismatch"
            )
        entity.require_unique_code(store, "insurance_policies", code, "insurance policy")
        store.execute(
            "INSERT INTO insurance_policies(code, site_id, asset_id, insurer, kind,"
            " starts_on, ends_on, premium_cents, deductible_cents,"
            " cover_limit_cents, status, created_by, created_at, updated_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?, ?)",
            (
                code,
                site["id"] if site else None,
                asset["id"] if asset else None,
                insurer,
                kind,
                start.isoformat(),
                end.isoformat(),
                premium_cents,
                deductible_cents,
                cover_limit_cents,
                actor,
                stamp,
                stamp,
            ),
        )
        scope = asset_code or site_code
        store.audit(actor, "policy.add", "insurance_policy", code, f"{kind} on {scope}")
        return _present(store, policy_row(store, code), start)


def set_policy_status(
    store: Store, actor: str, code: str, status: str, *, on: str | None = None
) -> Payload:
    status = validate.require_choice(status, POLICY_STATUSES, "status")
    effective = parse_day(on, "on") if on else None
    with store.transaction():
        row = policy_row(store, code)

        def guard() -> None:
            if status == "void":
                open_claim = store.fetch_one(
                    "SELECT code FROM insurance_claims WHERE policy_id = ?"
                    " AND status IN ('submitted', 'approved') LIMIT 1",
                    (row["id"],),
                )
                if open_claim is not None:
                    raise ConflictError(
                        f"policy {code} has open claim {open_claim['code']};"
                        " decide or withdraw it before voiding",
                        code="open_claims",
                    )
            if status == "expired" and (
                effective is None or effective < parse_day(str(row["ends_on"]))
            ):
                raise ConflictError(
                    f"policy {code} runs until {row['ends_on']}; pass --on"
                    " on or after that date to expire it",
                    code="not_ended",
                )

        entity.require_status_change("insurance policy", code, str(row["status"]), status)
        if row["status"] != "active":
            raise ConflictError(
                f"insurance policy {code} cannot move from {row['status']} to {status}",
                code="bad_transition",
            )
        guard()
        store.execute(
            "UPDATE insurance_policies SET status = ?, updated_at = ? WHERE id = ?",
            (status, format_instant(now_utc()), row["id"]),
        )
        store.audit(actor, "policy.status", "insurance_policy", code, f"{row['status']}->{status}")
        return _present(
            store, policy_row(store, code), effective or parse_day(str(row["starts_on"]))
        )


def get_policy(store: Store, code: str, *, as_of: str) -> Payload:
    return _present(store, policy_row(store, code), parse_day(as_of, "as_of"))


def list_policies(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    asset_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[Payload]:
    day = parse_day(as_of, "as_of")
    filters = (
        validate.optional_code(site_code, "site"),
        validate.optional_code(asset_code, "asset"),
        validate.optional_choice(kind, POLICY_KINDS, "kind"),
        validate.optional_choice(status, POLICY_STATUSES, "status"),
    )
    rows = store.fetch_all(
        f"{_SELECT} WHERE (? IS NULL OR COALESCE(sites.code, asset_sites.code) = ?)"
        " AND (? IS NULL OR assets.code = ?)"
        " AND (? IS NULL OR insurance_policies.kind = ?)"
        " AND (? IS NULL OR insurance_policies.status = ?)"
        " ORDER BY insurance_policies.ends_on, insurance_policies.code",
        tuple(value for item in filters for value in (item, item)),
    )
    return [_present(store, row, day) for row in rows]


def expiring_policies(store: Store, *, as_of: str, within_days: int = 90) -> Payload:
    """Active policies ending in the horizon, lapsed ones flagged."""
    validity.require_within_days(within_days)
    day = parse_day(as_of, "as_of")
    items = []
    for policy in list_policies(store, as_of=as_of, status="active"):
        classification = validity.expiry_class(parse_day(str(policy["ends_on"])), day, within_days)
        if classification in ("lapsed", "expiring"):
            items.append({**policy, "expiry": classification})
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "count": len(items),
        "lapsed_count": sum(1 for item in items if item["expiry"] == "lapsed"),
        "premium_at_risk_cents": sum(int(item["premium_cents"]) for item in items),
        "policies": items,
    }


def _live_policies(store: Store, kind: str, day: date) -> list[Row]:
    rows = store.fetch_all(
        "SELECT * FROM insurance_policies WHERE status = 'active' AND kind = ?"
        " AND starts_on <= ? AND ends_on > ?",
        (kind, day.isoformat(), day.isoformat()),
    )
    return rows


def coverage_report(store: Store, *, as_of: str) -> Payload:
    """Operating assets without property cover; sites without liability.

    An asset is covered by a live property policy naming the asset
    itself, or a live site-wide property policy (no asset named) at
    its site. Liability cover is checked site-wide for operating
    sites. Both gaps are reported; either makes the answer negative.
    """
    day = parse_day(as_of, "as_of")
    property_policies = _live_policies(store, "property", day)
    operating_assets = store.fetch_all(
        "SELECT assets.*, sites.code AS site_code FROM assets"
        " JOIN sites ON sites.id = assets.site_id"
        " WHERE assets.status = 'operating' ORDER BY assets.code"
    )
    uninsured: list[Payload] = []
    for asset in operating_assets:
        covered = any(
            policy["asset_id"] == asset["id"]
            or (policy["asset_id"] is None and policy["site_id"] == asset["site_id"])
            for policy in property_policies
        )
        if not covered:
            uninsured.append(
                {"asset": asset["code"], "site": asset["site_code"], "kind": asset["kind"]}
            )
    liability_sites = {
        int(policy["site_id"])
        for policy in _live_policies(store, "liability", day)
        if policy["site_id"] is not None and policy["asset_id"] is None
    }
    operating_sites = store.fetch_all(
        "SELECT * FROM sites WHERE status = 'operating' ORDER BY code"
    )
    without_liability = [
        str(site["code"]) for site in operating_sites if site["id"] not in liability_sites
    ]
    return {
        "as_of": day.isoformat(),
        "operating_assets": len(operating_assets),
        "insured_assets": len(operating_assets) - len(uninsured),
        "uninsured_assets": uninsured,
        "uninsured_count": len(uninsured),
        "operating_sites": len(operating_sites),
        "sites_without_liability": without_liability,
    }
