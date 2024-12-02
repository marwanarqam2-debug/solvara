"""Read-only warranty exposure report over all three registers.

``warranty exposure --as-of DATE [--site CODE] [--supplier NAME]
[--family asset|second_life|blade] [--within-days N]
[--stale-days N]`` answers, at a date: what cover is in force,
expired, not yet started, draft, suspended or closed; what is
expiring inside the horizon with how much limit left; how claims
split by stage, native status and age; how much money has been
claimed, approved, committed and actually recovered; and how all of
that rolls up by family, supplier and site. The command exits 1
when any lodged claim has been open longer than ``--stale-days``
(default 30), so it can gate a supplier-review checklist. It never
writes: two batched queries plus the site-filter existence check.
"""

from __future__ import annotations

from datetime import date

from solvara import sites, validate
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import ratio_bp
from solvara.validity import horizon_day, require_within_days
from solvara.warranty_exposure import (
    DEFAULT_STALE_DAYS,
    DEFAULT_WITHIN_DAYS,
    FAMILIES,
    MAX_DAYS,
    classify_warranty,
    fetch_claims,
    fetch_warranties,
    present_claim,
)
from solvara.warranty_exposure_rollups import (
    aggregate,
    by_age_bucket,
    by_stage,
    by_status,
    grouped,
)


def _present_warranty(
    row: Payload,
    claims: list[Payload],
    as_of: date,
    horizon: date,
) -> Payload:
    classification = classify_warranty(row, as_of)
    ends = parse_day(str(row["ends_on"]), "ends_on")
    committed = sum(int(c["committed_cents"]) for c in claims)
    limit = row["limit_cents"]
    open_claims = [c for c in claims if c["is_open"]]
    expiring_soon = classification == "in_force" and ends <= horizon
    flags: list[str] = []
    if expiring_soon:
        flags.append("expiring_soon")
    if classification == "expired" and open_claims:
        flags.append("expired_with_open_claims")
    if any(c["stale"] for c in claims):
        flags.append("stale_open_claims")
    if limit is None and classification == "in_force":
        flags.append("unlimited")
    if limit is not None and committed > int(limit):
        flags.append("over_committed")
    return {
        **row,
        "classification": classification,
        "days_remaining": (ends - as_of).days,
        "expiring_soon": expiring_soon,
        "claims": len(claims),
        "open_claims": len(open_claims),
        "stale_claims": sum(1 for c in claims if c["stale"]),
        "claimed_cents": sum(int(c["claimed_cents"]) for c in claims),
        "open_claimed_cents": sum(int(c["claimed_cents"]) for c in open_claims),
        "committed_cents": committed,
        "recovered_cents": sum(int(c["recovered_cents"]) for c in claims),
        "pending_recovery_cents": sum(int(c["pending_cents"]) for c in claims),
        "remaining_cents": int(limit) - committed if limit is not None else None,
        "limit_used_bp": ratio_bp(committed, int(limit)) if limit is not None else None,
        "flags": flags,
    }


def _matches(
    row: Payload,
    site_code: str | None,
    supplier: str | None,
    family: str | None,
) -> bool:
    return (
        (site_code is None or row["site"] == site_code)
        and (supplier is None or row["supplier"] == supplier)
        and (family is None or row["family"] == family)
    )


def exposure_report(
    store: Store,
    *,
    as_of: str,
    site_code: str | None = None,
    supplier: str | None = None,
    family: str | None = None,
    within_days: int = DEFAULT_WITHIN_DAYS,
    stale_days: int = DEFAULT_STALE_DAYS,
) -> Payload:
    """The full exposure payload; see the module docstring."""
    day = parse_day(as_of, "as_of")
    require_within_days(within_days, MAX_DAYS)
    if stale_days < 0 or stale_days > MAX_DAYS:
        raise ValidationError(f"stale_days must be 0..{MAX_DAYS}", code="days_out_of_range")
    sites.require_site_filter(store, site_code)
    if supplier is not None:
        supplier = validate.require_name(supplier, "supplier", max_len=120)
    if family is not None:
        family = validate.require_choice(family, FAMILIES, "family")
    horizon = horizon_day(day, within_days)
    claims = [
        present_claim(row, day, stale_days)
        for row in fetch_claims(store)
        if _matches(row, site_code, supplier, family)
    ]
    by_warranty: dict[tuple[str, str], list[Payload]] = {}
    for claim in claims:
        by_warranty.setdefault((str(claim["family"]), str(claim["warranty"])), []).append(claim)
    warranties = [
        _present_warranty(
            row,
            by_warranty.get((str(row["family"]), str(row["code"])), []),
            day,
            horizon,
        )
        for row in fetch_warranties(store)
        if _matches(row, site_code, supplier, family)
    ]
    totals = aggregate(warranties, claims)
    stale = [c for c in claims if c["stale"]]
    open_ages = [int(c["age_days"]) for c in claims if c["is_open"] and int(c["age_days"]) >= 0]
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "supplier": supplier,
        "family": family,
        "within_days": within_days,
        "stale_days": stale_days,
        "warranty_count": len(warranties),
        "claim_count": len(claims),
        "open_claim_count": totals["open_claims"],
        "stale_claim_count": len(stale),
        "has_stale_claims": bool(stale),
        "has_exposure_concern": bool(stale),
        "mean_open_age_days": (sum(open_ages) // len(open_ages) if open_ages else None),
        "max_open_age_days": max(open_ages) if open_ages else None,
        "future_dated_open_claims": sum(
            1 for c in claims if c["is_open"] and int(c["age_days"]) < 0
        ),
        "totals": totals,
        "by_family": grouped(warranties, claims, "family", "family"),
        "by_supplier": grouped(warranties, claims, "supplier", "supplier"),
        "by_site": grouped(warranties, claims, "site", "site"),
        "by_stage": by_stage(claims),
        "by_status": by_status(claims),
        "by_age_bucket": by_age_bucket(claims),
        "expiring_soon": [
            {
                "family": w["family"],
                "warranty": w["code"],
                "subject": w["subject"],
                "site": w["site"],
                "supplier": w["supplier"],
                "ends_on": w["ends_on"],
                "days_remaining": w["days_remaining"],
                "remaining_cents": w["remaining_cents"],
                "open_claims": w["open_claims"],
            }
            for w in warranties
            if w["expiring_soon"]
        ],
        "stale_claims": [
            {
                "family": c["family"],
                "claim": c["code"],
                "warranty": c["warranty"],
                "site": c["site"],
                "supplier": c["supplier"],
                "status": c["status"],
                "stage": c["stage"],
                "opened_on": c["opened_on"],
                "age_days": c["age_days"],
                "claimed_cents": c["claimed_cents"],
                "pending_cents": c["pending_cents"],
            }
            for c in stale
        ],
        "warranties": warranties,
        "claims": claims,
    }
