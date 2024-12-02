"""Rollups for the unified warranty exposure report.

Every rollup -- by family, by supplier, by site, and the portfolio
total -- is the same aggregation over a subset of the normalised
warranty and claim rows, so the three views always reconcile with
each other and with the headline totals. Money is integer cents
throughout; shares are basis points via :func:`solvara.units.ratio_bp`
(half-up, ``None`` on a zero denominator) rather than floats.
"""

from __future__ import annotations

from collections.abc import Callable

from solvara.render import Payload
from solvara.units import ratio_bp
from solvara.warranty_exposure import AGE_BUCKETS, STAGES


def _sum(rows: list[Payload], key: str) -> int:
    return sum(int(row[key] or 0) for row in rows)


def _count(rows: list[Payload], key: str, value: object) -> int:
    return sum(1 for row in rows if row[key] == value)


def aggregate(warranties: list[Payload], claims: list[Payload]) -> Payload:
    """Exposure totals for one subset of warranties and their claims.

    Limit money is stated for in-force cover only -- an expired or
    draft limit is not exposure the supplier still stands behind --
    while committed/recovered/pending money covers every claim in
    the subset, whenever the warranty ran. ``remaining_cents`` is
    the in-force known limit less the committed money against those
    same in-force limited warranties, and may go negative when
    approved claims over-commit a limit (possible where a register
    only deducts paid claims from its own remaining limit).
    """
    in_force = [w for w in warranties if w["classification"] == "in_force"]
    limited = [w for w in in_force if w["limit_cents"] is not None]
    open_claims = [c for c in claims if c["is_open"]]
    limit = _sum(limited, "limit_cents")
    limited_committed = _sum(limited, "committed_cents")
    claimed = _sum(claims, "claimed_cents")
    recovered = _sum(claims, "recovered_cents")
    approved = _sum(claims, "approved_cents")
    return {
        "warranties": len(warranties),
        "in_force": len(in_force),
        "expired": _count(warranties, "classification", "expired"),
        "not_started": _count(warranties, "classification", "not_started"),
        "draft": _count(warranties, "classification", "draft"),
        "suspended": _count(warranties, "classification", "suspended"),
        "closed": _count(warranties, "classification", "closed"),
        "expiring_soon": sum(1 for w in warranties if w["expiring_soon"]),
        "in_force_limit_cents": limit,
        "unlimited_in_force": len(in_force) - len(limited),
        "in_force_committed_cents": _sum(in_force, "committed_cents"),
        "remaining_cents": limit - limited_committed,
        "limit_used_bp": ratio_bp(limited_committed, limit),
        "claims": len(claims),
        "open_claims": len(open_claims),
        "stale_claims": sum(1 for c in claims if c["stale"]),
        "claimed_cents": claimed,
        "open_claimed_cents": _sum(open_claims, "claimed_cents"),
        "approved_cents": approved,
        "committed_cents": _sum(claims, "committed_cents"),
        "recovered_cents": recovered,
        "pending_recovery_cents": _sum(claims, "pending_cents"),
        "approval_share_bp": ratio_bp(approved, claimed),
        "recovery_share_bp": ratio_bp(recovered, claimed),
    }


def grouped(
    warranties: list[Payload],
    claims: list[Payload],
    key: str,
    label: str,
) -> list[Payload]:
    """One :func:`aggregate` row per distinct ``key`` value, sorted.

    Claims join their warranty's group through the same key (family,
    supplier and site are carried on both normalised shapes), so a
    claim is never dropped or double-counted between views.
    """
    values = sorted({str(w[key]) for w in warranties} | {str(c[key]) for c in claims})
    return [
        {
            label: value,
            **aggregate(
                [w for w in warranties if str(w[key]) == value],
                [c for c in claims if str(c[key]) == value],
            ),
        }
        for value in values
    ]


def _claim_group(
    claims: list[Payload],
    values: tuple[str, ...],
    pick: Callable[[Payload], str | None],
    label: str,
) -> list[Payload]:
    rows: list[Payload] = []
    for value in values:
        group = [c for c in claims if pick(c) == value]
        rows.append(
            {
                label: value,
                "claims": len(group),
                "claimed_cents": _sum(group, "claimed_cents"),
                "approved_cents": _sum(group, "approved_cents"),
                "recovered_cents": _sum(group, "recovered_cents"),
                "open_claims": sum(1 for c in group if c["is_open"]),
                "stale_claims": sum(1 for c in group if c["stale"]),
            }
        )
    return rows


def by_stage(claims: list[Payload]) -> list[Payload]:
    """Claim mix by normalised stage, every stage stated even at zero."""
    return _claim_group(claims, STAGES, lambda c: str(c["stage"]), "stage")


def by_age_bucket(claims: list[Payload]) -> list[Payload]:
    """Open claims by fixed age bucket, every bucket stated."""
    open_claims = [c for c in claims if c["is_open"]]
    return _claim_group(
        open_claims,
        AGE_BUCKETS,
        lambda c: str(c["age_bucket"]) if c["age_bucket"] is not None else None,
        "bucket",
    )


def by_status(claims: list[Payload]) -> list[Payload]:
    """Claim mix by register-native status within each family."""
    pairs = sorted({(str(c["family"]), str(c["status"])) for c in claims})
    rows: list[Payload] = []
    for family, status in pairs:
        group = [c for c in claims if c["family"] == family and c["status"] == status]
        rows.append(
            {
                "family": family,
                "status": status,
                "claims": len(group),
                "claimed_cents": _sum(group, "claimed_cents"),
                "recovered_cents": _sum(group, "recovered_cents"),
                "open_claims": sum(1 for c in group if c["is_open"]),
                "stale_claims": sum(1 for c in group if c["stale"]),
            }
        )
    return rows
