"""Formation channel report: one batched hall scan.

The report is one scan as of a date over every formation channel
(optionally one chemistry): batches formed and verified, cells
graded prime or reject with the derived yields, safety checks
and failures, the last check day and its age, and how many
active ageing racks cover the channel's site. An active channel
is a concern (exit 1 through the CLI) when a safety check has
failed, any grade or check sits unverified, no safety check is
on record or the last one is older than the check cadence, the
reject share of verified cells is above the hall limit, prime
yield is below the hall floor once enough cells are verified to
judge, or batches have graded with no active ageing rack
covering the site. Draft, suspended and retired channels report
without concerns: they are not forming cells, so their state is
information, not an alarm. Aggregates are grouped queries keyed
by channel, not a query per channel.
"""

from __future__ import annotations

from solvara import errors, validate
from solvara import giga_channels as channels
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

CHECK_CADENCE_DAYS = 30
MAX_REJECT_BP = 1_000
MIN_PRIME_YIELD_BP = 8_000
MIN_CELLS_TO_JUDGE = 100


def _grouped(store: Store, sql: str, params: tuple[object, ...] = ()) -> dict[int, Row]:
    rows = store.fetch_all(sql, params)
    return {int(row["channel_id"]): row for row in rows}


def channel_report(
    store: Store,
    *,
    chemistry: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(chemistry, channels.CHEMISTRIES, "chemistry")
    day = date_or_today(as_of, "as_of")
    day_iso = day.isoformat()
    rows = store.fetch_all(
        "SELECT giga_channels.*, sites.code AS site_code"
        " FROM giga_channels"
        " JOIN sites ON sites.id = giga_channels.site_id"
        " WHERE (? IS NULL OR giga_channels.chemistry = ?)"
        " ORDER BY giga_channels.code",
        (chosen, chosen),
    )
    grades = _grouped(
        store,
        "SELECT channel_id,"
        " SUM(status <> 'void') AS batches,"
        " SUM(status = 'verified') AS verified,"
        " SUM(status = 'recorded') AS unverified,"
        " COALESCE(SUM(CASE WHEN status = 'verified'"
        "   THEN cells_count END), 0) AS verified_cells,"
        " COALESCE(SUM(CASE WHEN status = 'verified'"
        "   AND grade IN ('A', 'B') THEN cells_count END), 0)"
        "   AS prime_cells,"
        " COALESCE(SUM(CASE WHEN status = 'verified'"
        "   AND grade = 'reject' THEN cells_count END), 0)"
        "   AS reject_cells,"
        " SUM(status = 'verified' AND grade = 'A') AS grade_a,"
        " SUM(status = 'verified' AND grade = 'B') AS grade_b,"
        " SUM(status = 'verified' AND grade = 'C') AS grade_c,"
        " SUM(status = 'verified' AND grade = 'reject')"
        "   AS grade_reject"
        " FROM giga_grades GROUP BY channel_id",
    )
    checks = _grouped(
        store,
        "SELECT channel_id,"
        " SUM(status <> 'void') AS checks,"
        " SUM(status = 'recorded') AS unverified,"
        " SUM(status <> 'void' AND result = 'fail') AS failed,"
        " SUM(status = 'recorded' AND result = 'fail')"
        "   AS unverified_failed,"
        " MAX(CASE WHEN status <> 'void' THEN checked_on END)"
        "   AS last_checked_on"
        " FROM giga_safety_checks GROUP BY channel_id",
    )
    racks = {
        int(row["site_id"]): int(row["active_racks"])
        for row in store.fetch_all(
            "SELECT site_id, COUNT(*) AS active_racks"
            " FROM giga_racks WHERE status = 'active'"
            " GROUP BY site_id"
        )
    }
    presented: list[Payload] = []
    for row in rows:
        channel_id = int(row["id"])
        grade = grades.get(channel_id, {})
        check = checks.get(channel_id, {})
        verified_cells = int(grade.get("verified_cells") or 0)
        prime_cells = int(grade.get("prime_cells") or 0)
        reject_cells = int(grade.get("reject_cells") or 0)
        prime_yield = ratio_bp(prime_cells, verified_cells)
        reject_bp = ratio_bp(reject_cells, verified_cells)
        last_checked = check.get("last_checked_on")
        check_age_days = None
        if last_checked:
            check_age_days = (day - parse_day(str(last_checked), "checked_on")).days
        active_racks = racks.get(int(row["site_id"]), 0)
        batches = int(grade.get("batches") or 0)
        reasons: list[str] = []
        if row["status"] == "active":
            if int(check.get("failed") or 0):
                reasons.append("safety_check_failed")
            if int(grade.get("unverified") or 0):
                reasons.append("unverified_grade")
            if int(check.get("unverified") or 0):
                reasons.append("unverified_safety_check")
            if last_checked is None:
                reasons.append("no_safety_check")
            elif check_age_days is not None and check_age_days > CHECK_CADENCE_DAYS:
                reasons.append("safety_check_stale")
            if reject_bp is not None and reject_bp > MAX_REJECT_BP:
                reasons.append("reject_share_high")
            if (
                verified_cells >= MIN_CELLS_TO_JUDGE
                and prime_yield is not None
                and prime_yield < MIN_PRIME_YIELD_BP
            ):
                reasons.append("prime_yield_low")
            if batches and active_racks == 0:
                reasons.append("no_active_rack")
        presented.append(
            {
                "channel": row["code"],
                "site": row["site_code"],
                "line_ref": row["line_ref"],
                "channel_ref": row["channel_ref"],
                "chemistry": row["chemistry"],
                "status": row["status"],
                "batches": batches,
                "verified_batches": int(grade.get("verified") or 0),
                "unverified_batches": int(grade.get("unverified") or 0),
                "verified_cells": verified_cells,
                "prime_cells": prime_cells,
                "reject_cells": reject_cells,
                "prime_yield_bp": prime_yield,
                "reject_bp": reject_bp,
                "grade_a": int(grade.get("grade_a") or 0),
                "grade_b": int(grade.get("grade_b") or 0),
                "grade_c": int(grade.get("grade_c") or 0),
                "grade_reject": int(grade.get("grade_reject") or 0),
                "safety_checks": int(check.get("checks") or 0),
                "failed_checks": int(check.get("failed") or 0),
                "unverified_checks": int(check.get("unverified") or 0),
                "last_checked_on": last_checked,
                "check_age_days": check_age_days,
                "active_racks": active_racks,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    return {
        "as_of": day_iso,
        "chemistry": chosen,
        "channel_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_giga_concern": bool(concerns),
        "batch_count": sum(int(row["batches"]) for row in presented),
        "verified_cell_count": sum(int(row["verified_cells"]) for row in presented),
        "prime_cell_count": sum(int(row["prime_cells"]) for row in presented),
        "reject_cell_count": sum(int(row["reject_cells"]) for row in presented),
        "failed_check_count": sum(int(row["failed_checks"]) for row in presented),
        "unverified_count": sum(
            int(row["unverified_batches"]) + int(row["unverified_checks"])
            for row in presented
        ),
        "channels": presented,
    }


def require_report_chemistry(chemistry: str | None) -> str | None:
    """Validate a report chemistry filter outside a store scan."""
    chosen = validate.optional_choice(chemistry, channels.CHEMISTRIES, "chemistry")
    if chemistry is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError(
            "chemistry is invalid", code="giga_chemistry_invalid"
        )
    return chosen
