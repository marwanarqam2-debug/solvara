"""Line report: one batched kiln fleet scan.

The report is one scan as of a date over every kiln line
(optionally one heating kind): active alternative-fuel lots,
clinker batches with verified output and the output-weighted
mean carbon intensity and its grade, the output-weighted
electric share, emissions checks with the latest health, and
the age of the latest record of each kind. An active line is
a concern (exit 1 through the CLI) when a batch or emissions
check has failed, any record sits unverified, no fuel lot is
in service, no batch is on record or the last one is older
than the batch cadence, emissions evidence is missing or
stale, mean intensity is above the line's promised maximum or
electric share below its promised minimum once enough batches
are verified to judge, or the latest stack sample grades watch
or breach. Draft, suspended and retired lines report without
concerns: they are not making clinker, so their state is
information, not an alarm. Child rows are fetched in three
grouped scans keyed by line, not a query per line.
"""

from __future__ import annotations

from solvara import errors, validate
from solvara import gck_lines as lines
from solvara.gck_batches import carbon_intensity_milli_kg_t, derive_grade
from solvara.render import Payload
from solvara.report_rows import grouper
from solvara.store import Store
from solvara.timeutil import age_checker, date_or_today
from solvara.units import ratio_bp

BATCH_CADENCE_DAYS = 14
CHECK_CADENCE_DAYS = 30
MIN_BATCHES_TO_JUDGE = 3

_by_line = grouper("line_id")
_age_days = age_checker("checked_on")


def line_report(
    store: Store,
    *,
    heating_kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(heating_kind, lines.HEATING_KINDS, "heating_kind")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT gck_kiln_lines.*, sites.code AS site_code"
        " FROM gck_kiln_lines"
        " JOIN sites ON sites.id = gck_kiln_lines.site_id"
        " WHERE (? IS NULL OR gck_kiln_lines.heating_kind = ?)"
        " ORDER BY gck_kiln_lines.code",
        (chosen, chosen),
    )
    lots = _by_line(
        store.fetch_all("SELECT * FROM gck_fuel_lots WHERE status = 'active' ORDER BY code")
    )
    batches = _by_line(
        store.fetch_all(
            "SELECT * FROM gck_clinker_batches WHERE status <> 'void'" " ORDER BY produced_on, code"
        )
    )
    checks = _by_line(
        store.fetch_all(
            "SELECT * FROM gck_emissions_checks WHERE status <> 'void'" " ORDER BY checked_on, code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        line_id = int(row["id"])
        own_lots = lots.get(line_id, [])
        own_batches = batches.get(line_id, [])
        own_checks = checks.get(line_id, [])
        verified = [batch for batch in own_batches if batch["status"] == "verified"]
        clinker = sum(int(batch["clinker_kg_milli"]) for batch in verified)
        co2 = sum(int(batch["total_co2_kg_milli"]) for batch in verified)
        electricity = sum(int(batch["electricity_kwh_milli"]) for batch in verified)
        thermal = sum(int(batch["thermal_kwh_milli"]) for batch in verified)
        mean_intensity = carbon_intensity_milli_kg_t(co2, clinker) if clinker else None
        unverified = sum(
            1 for child in (*own_batches, *own_checks) if child["status"] == "recorded"
        )
        failed_batches = sum(1 for batch in own_batches if batch["result"] == "fail")
        failed_checks = sum(1 for check in own_checks if check["result"] == "fail")
        last_batch = own_batches[-1] if own_batches else None
        last_check = own_checks[-1] if own_checks else None
        batch_age = _age_days(day, last_batch["produced_on"] if last_batch else None)
        check_age = _age_days(day, last_check["checked_on"] if last_check else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_batches:
                reasons.append("batch_failed")
            if failed_checks:
                reasons.append("emissions_failed")
            if unverified:
                reasons.append("unverified_record")
            if not own_lots:
                reasons.append("no_active_fuel_lot")
            if last_batch is None:
                reasons.append("no_batch")
            elif batch_age is not None and batch_age > BATCH_CADENCE_DAYS:
                reasons.append("batch_stale")
            if last_check is None:
                reasons.append("no_emissions_check")
            elif check_age is not None and check_age > CHECK_CADENCE_DAYS:
                reasons.append("emissions_stale")
            if len(verified) >= MIN_BATCHES_TO_JUDGE:
                if co2 * 1_000_000 > int(row["max_carbon_milli_kg_t"]) * clinker:
                    reasons.append("carbon_intensity_high")
                if electricity * 10_000 < int(row["min_electric_share_bp"]) * (
                    electricity + thermal
                ):
                    reasons.append("electric_share_low")
            if last_check is not None and last_check["health"] != "clean":
                reasons.append(f"emissions_{last_check['health']}")
            if last_batch is not None and last_batch["grade"] == "off_spec":
                reasons.append("latest_batch_off_spec")
        presented.append(
            {
                "line": row["code"],
                "site": row["site_code"],
                "plant_ref": row["plant_ref"],
                "line_ref": row["line_ref"],
                "kiln_kind": row["kiln_kind"],
                "heating_kind": row["heating_kind"],
                "status": row["status"],
                "active_fuel_lots": len(own_lots),
                "batches": len(own_batches),
                "verified_batches": len(verified),
                "failed_batches": failed_batches,
                "verified_clinker_kg_milli": clinker,
                "mean_carbon_milli_kg_t": mean_intensity,
                "mean_grade": (
                    derive_grade(mean_intensity, 0, 6_000) if mean_intensity is not None else None
                ),
                "max_carbon_milli_kg_t": int(row["max_carbon_milli_kg_t"]),
                "electric_share_bp": ratio_bp(electricity, electricity + thermal),
                "min_electric_share_bp": int(row["min_electric_share_bp"]),
                "last_batch_on": last_batch["produced_on"] if last_batch else None,
                "batch_age_days": batch_age,
                "latest_grade": last_batch["grade"] if last_batch else None,
                "emissions_checks": len(own_checks),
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
        "heating_kind": chosen,
        "line_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_gck_concern": bool(concerns),
        "batch_count": sum(int(row["batches"]) for row in presented),
        "verified_clinker_kg_milli": sum(
            int(row["verified_clinker_kg_milli"]) for row in presented
        ),
        "failed_batch_count": sum(int(row["failed_batches"]) for row in presented),
        "failed_check_count": sum(int(row["failed_checks"]) for row in presented),
        "unverified_count": sum(int(row["unverified_count"]) for row in presented),
        "lines": presented,
    }


def require_report_heating_kind(heating_kind: str | None) -> str | None:
    """Validate a report heating filter outside a store scan."""
    chosen = validate.optional_choice(heating_kind, lines.HEATING_KINDS, "heating_kind")
    if heating_kind is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError("heating_kind is invalid", code="gck_heating_kind_invalid")
    return chosen
