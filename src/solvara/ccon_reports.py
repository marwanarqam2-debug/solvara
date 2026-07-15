"""Chamber report: one batched CO2-cured concrete scan.

The report is one scan as of a date over every chamber
(optionally one product): approved CO2 lots allocated, batches
with verified mineralised uptake and concrete volume and the
latest strength grade, chamber checks with the latest health,
and the age of the latest record of each kind. An active
chamber is a concern (exit 1 through the CLI) when a batch or
check has failed, any record sits unverified, no approved lot
is allocated, no batch is on record or the last one is older
than the batch cadence, check evidence is missing or stale, or
the latest check grades watch or stop. Draft, suspended and
retired chambers report without concerns: they are not curing,
so their state is information, not an alarm. Child rows are
fetched in three grouped scans keyed by chamber, not a query
per chamber.
"""

from __future__ import annotations

from datetime import date

from solvara import ccon_chambers as chambers
from solvara import errors, validate
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

BATCH_CADENCE_DAYS = 30
CHECK_CADENCE_DAYS = 90


def _by_chamber(rows: list[Row]) -> dict[int, list[Row]]:
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        grouped.setdefault(int(row["chamber_id"]), []).append(row)
    return grouped


def _age_days(day: date, latest: object) -> int | None:
    if not latest:
        return None
    return (day - parse_day(str(latest), "checked_on")).days


def chamber_report(
    store: Store,
    *,
    product_kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(product_kind, chambers.PRODUCT_KINDS, "product_kind")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT ccon_chambers.*, sites.code AS site_code"
        " FROM ccon_chambers"
        " JOIN sites ON sites.id = ccon_chambers.site_id"
        " WHERE (? IS NULL OR ccon_chambers.product_kind = ?)"
        " ORDER BY ccon_chambers.code",
        (chosen, chosen),
    )
    lots = _by_chamber(
        store.fetch_all(
            "SELECT * FROM ccon_co2_lots WHERE status = 'approved' ORDER BY received_on, code"
        )
    )
    batches = _by_chamber(
        store.fetch_all("SELECT * FROM ccon_batches WHERE status <> 'void' ORDER BY cured_on, code")
    )
    checks = _by_chamber(
        store.fetch_all(
            "SELECT * FROM ccon_checks WHERE status <> 'void' ORDER BY checked_on, code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        chamber_id = int(row["id"])
        own_lots = lots.get(chamber_id, [])
        own_batches = batches.get(chamber_id, [])
        own_checks = checks.get(chamber_id, [])
        verified = [batch for batch in own_batches if batch["status"] == "verified"]
        uptake = sum(int(batch["uptake_kg_milli"]) for batch in verified)
        concrete = sum(int(batch["concrete_m3_milli"]) for batch in verified)
        unverified = sum(
            1 for child in (*own_batches, *own_checks) if child["status"] == "recorded"
        )
        failed_batches = sum(1 for batch in own_batches if batch["result"] == "fail")
        failed_checks = sum(1 for check in own_checks if check["result"] == "fail")
        last_batch = own_batches[-1] if own_batches else None
        last_check = own_checks[-1] if own_checks else None
        batch_age = _age_days(day, last_batch["cured_on"] if last_batch else None)
        check_age = _age_days(day, last_check["checked_on"] if last_check else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_batches:
                reasons.append("batch_failed")
            if failed_checks:
                reasons.append("check_failed")
            if unverified:
                reasons.append("unverified_record")
            if not own_lots:
                reasons.append("no_approved_lot")
            if last_batch is None:
                reasons.append("no_batch")
            elif batch_age is not None and batch_age > BATCH_CADENCE_DAYS:
                reasons.append("batch_stale")
            if last_check is None:
                reasons.append("no_check")
            elif check_age is not None and check_age > CHECK_CADENCE_DAYS:
                reasons.append("check_stale")
            if last_check is not None and last_check["health"] != "sound":
                reasons.append(f"check_{last_check['health']}")
        presented.append(
            {
                "chamber": row["code"],
                "site": row["site_code"],
                "plant_ref": row["plant_ref"],
                "chamber_ref": row["chamber_ref"],
                "product_kind": row["product_kind"],
                "chamber_mode": row["chamber_mode"],
                "status": row["status"],
                "approved_lots": len(own_lots),
                "batches": len(own_batches),
                "verified_batches": len(verified),
                "failed_batches": failed_batches,
                "verified_uptake_kg_milli": uptake,
                "verified_concrete_m3_milli": concrete,
                "latest_strength_grade": (last_batch["strength_grade"] if last_batch else None),
                "last_batch_on": last_batch["cured_on"] if last_batch else None,
                "batch_age_days": batch_age,
                "checks": len(own_checks),
                "failed_checks": failed_checks,
                "latest_health": last_check["health"] if last_check else None,
                "check_age_days": check_age,
                "unverified_count": unverified,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    return {
        "as_of": day.isoformat(),
        "product_kind": chosen,
        "chamber_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_ccon_concern": bool(concerns),
        "batch_count": sum(int(row["batches"]) for row in presented),
        "verified_uptake_kg_milli": sum(int(row["verified_uptake_kg_milli"]) for row in presented),
        "verified_concrete_m3_milli": sum(
            int(row["verified_concrete_m3_milli"]) for row in presented
        ),
        "failed_batch_count": sum(int(row["failed_batches"]) for row in presented),
        "failed_check_count": sum(int(row["failed_checks"]) for row in presented),
        "unverified_count": sum(int(row["unverified_count"]) for row in presented),
        "chambers": presented,
    }


def require_report_product_kind(product_kind: str | None) -> str | None:
    """Validate a report product filter outside a store scan."""
    chosen = validate.optional_choice(product_kind, chambers.PRODUCT_KINDS, "product_kind")
    if product_kind is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError("product_kind is invalid", code="ccon_product_kind_invalid")
    return chosen
