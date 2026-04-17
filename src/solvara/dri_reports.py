"""Reduction shaft report: one batched plant scan.

The report is one scan as of a date over every reduction shaft
(optionally one feed kind): lots produced and verified, output
graded prime or reject with the derived shares, specific
hydrogen consumption over verified lots, safety checks and
failures, the last check day and its age, and how many active
hydrogen supply trains cover the shaft's site. An active shaft
is a concern (exit 1 through the CLI) when a safety check has
failed, any lot or check sits unverified, no safety check is
on record or the last one is older than the check cadence, the
reject share of verified output is above the plant limit, the
prime share is below the plant floor once enough output is
verified to judge, specific hydrogen consumption is above the
plant ceiling once enough output is verified to judge, or lots
have produced with no active supply train covering the site.
Draft, suspended and retired shafts report without concerns:
they are not reducing burden, so their state is information,
not an alarm. Aggregates are grouped queries keyed by shaft,
not a query per shaft.
"""

from __future__ import annotations

from solvara import dri_shafts as shafts
from solvara import errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

CHECK_CADENCE_DAYS = 30
MAX_REJECT_BP = 1_000
MIN_PRIME_SHARE_BP = 8_000
MIN_OUTPUT_KG_TO_JUDGE = 10_000
MAX_SPECIFIC_H2_MILLI = 800


def _grouped(store: Store, sql: str, params: tuple[object, ...] = ()) -> dict[int, Row]:
    rows = store.fetch_all(sql, params)
    return {int(row["shaft_id"]): row for row in rows}


def shaft_report(
    store: Store,
    *,
    feed_kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(feed_kind, shafts.FEED_KINDS, "feed_kind")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT dri_shafts.*, sites.code AS site_code"
        " FROM dri_shafts"
        " JOIN sites ON sites.id = dri_shafts.site_id"
        " WHERE (? IS NULL OR dri_shafts.feed_kind = ?)"
        " ORDER BY dri_shafts.code",
        (chosen, chosen),
    )
    lots = _grouped(
        store,
        "SELECT shaft_id,"
        " SUM(status <> 'void') AS lots,"
        " SUM(status = 'verified') AS verified,"
        " SUM(status = 'recorded') AS unverified,"
        " COALESCE(SUM(CASE WHEN status = 'verified'"
        "   THEN output_kg END), 0) AS verified_output_kg,"
        " COALESCE(SUM(CASE WHEN status = 'verified'"
        "   AND grade IN ('prime', 'standard')"
        "   THEN output_kg END), 0) AS prime_output_kg,"
        " COALESCE(SUM(CASE WHEN status = 'verified'"
        "   AND grade = 'reject' THEN output_kg END), 0)"
        "   AS reject_output_kg,"
        " COALESCE(SUM(CASE WHEN status = 'verified'"
        "   THEN h2_consumed_nm3 END), 0) AS verified_h2_nm3,"
        " SUM(status = 'verified' AND grade = 'prime')"
        "   AS grade_prime,"
        " SUM(status = 'verified' AND grade = 'standard')"
        "   AS grade_standard,"
        " SUM(status = 'verified' AND grade = 'offspec')"
        "   AS grade_offspec,"
        " SUM(status = 'verified' AND grade = 'reject')"
        "   AS grade_reject"
        " FROM dri_lots GROUP BY shaft_id",
    )
    checks = _grouped(
        store,
        "SELECT shaft_id,"
        " SUM(status <> 'void') AS checks,"
        " SUM(status = 'recorded') AS unverified,"
        " SUM(status <> 'void' AND result = 'fail') AS failed,"
        " SUM(status = 'recorded' AND result = 'fail')"
        "   AS unverified_failed,"
        " MAX(CASE WHEN status <> 'void' THEN checked_on END)"
        "   AS last_checked_on"
        " FROM dri_safety_checks GROUP BY shaft_id",
    )
    supplies = {
        int(row["site_id"]): int(row["active_supplies"])
        for row in store.fetch_all(
            "SELECT site_id, COUNT(*) AS active_supplies"
            " FROM dri_supplies WHERE status = 'active'"
            " GROUP BY site_id"
        )
    }
    presented: list[Payload] = []
    for row in rows:
        shaft_id = int(row["id"])
        lot = lots.get(shaft_id, {})
        check = checks.get(shaft_id, {})
        verified_output = int(lot.get("verified_output_kg") or 0)
        prime_output = int(lot.get("prime_output_kg") or 0)
        reject_output = int(lot.get("reject_output_kg") or 0)
        verified_h2 = int(lot.get("verified_h2_nm3") or 0)
        prime_share = ratio_bp(prime_output, verified_output)
        reject_bp = ratio_bp(reject_output, verified_output)
        specific_h2 = verified_h2 * 1_000 // verified_output if verified_output else None
        last_checked = check.get("last_checked_on")
        check_age_days = None
        if last_checked:
            check_age_days = (day - parse_day(str(last_checked), "checked_on")).days
        active_supplies = supplies.get(int(row["site_id"]), 0)
        lot_count = int(lot.get("lots") or 0)
        reasons: list[str] = []
        if row["status"] == "active":
            if int(check.get("failed") or 0):
                reasons.append("safety_check_failed")
            if int(lot.get("unverified") or 0):
                reasons.append("unverified_lot")
            if int(check.get("unverified") or 0):
                reasons.append("unverified_safety_check")
            if last_checked is None:
                reasons.append("no_safety_check")
            elif check_age_days is not None and check_age_days > CHECK_CADENCE_DAYS:
                reasons.append("safety_check_stale")
            if reject_bp is not None and reject_bp > MAX_REJECT_BP:
                reasons.append("reject_share_high")
            if (
                verified_output >= MIN_OUTPUT_KG_TO_JUDGE
                and prime_share is not None
                and prime_share < MIN_PRIME_SHARE_BP
            ):
                reasons.append("prime_share_low")
            if (
                verified_output >= MIN_OUTPUT_KG_TO_JUDGE
                and specific_h2 is not None
                and specific_h2 > MAX_SPECIFIC_H2_MILLI
            ):
                reasons.append("specific_h2_high")
            if lot_count and active_supplies == 0:
                reasons.append("no_active_supply")
        presented.append(
            {
                "shaft": row["code"],
                "site": row["site_code"],
                "line_ref": row["line_ref"],
                "shaft_ref": row["shaft_ref"],
                "feed_kind": row["feed_kind"],
                "status": row["status"],
                "lots": lot_count,
                "verified_lots": int(lot.get("verified") or 0),
                "unverified_lots": int(lot.get("unverified") or 0),
                "verified_output_kg": verified_output,
                "prime_output_kg": prime_output,
                "reject_output_kg": reject_output,
                "verified_h2_nm3": verified_h2,
                "prime_share_bp": prime_share,
                "reject_bp": reject_bp,
                "specific_h2_milli_nm3_per_kg": specific_h2,
                "grade_prime": int(lot.get("grade_prime") or 0),
                "grade_standard": int(lot.get("grade_standard") or 0),
                "grade_offspec": int(lot.get("grade_offspec") or 0),
                "grade_reject": int(lot.get("grade_reject") or 0),
                "safety_checks": int(check.get("checks") or 0),
                "failed_checks": int(check.get("failed") or 0),
                "unverified_checks": int(check.get("unverified") or 0),
                "last_checked_on": last_checked,
                "check_age_days": check_age_days,
                "active_supplies": active_supplies,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    return {
        "as_of": day.isoformat(),
        "feed_kind": chosen,
        "shaft_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_dri_concern": bool(concerns),
        "lot_count": sum(int(row["lots"]) for row in presented),
        "verified_output_kg": sum(int(row["verified_output_kg"]) for row in presented),
        "prime_output_kg": sum(int(row["prime_output_kg"]) for row in presented),
        "reject_output_kg": sum(int(row["reject_output_kg"]) for row in presented),
        "verified_h2_nm3": sum(int(row["verified_h2_nm3"]) for row in presented),
        "failed_check_count": sum(int(row["failed_checks"]) for row in presented),
        "unverified_count": sum(
            int(row["unverified_lots"]) + int(row["unverified_checks"]) for row in presented
        ),
        "shafts": presented,
    }


def require_report_feed_kind(feed_kind: str | None) -> str | None:
    """Validate a report feed-kind filter outside a store scan."""
    chosen = validate.optional_choice(feed_kind, shafts.FEED_KINDS, "feed_kind")
    if feed_kind is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError("feed_kind is invalid", code="dri_feed_kind_invalid")
    return chosen
