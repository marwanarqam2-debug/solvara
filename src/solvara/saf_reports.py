"""Train report: one batched SAF e-kerosene plant scan.

The report is one scan as of a date over every synthesis train
(optionally one route): batches and verified fuel output with
mean yield and specific energy, quality assays with the latest
grade and blend eligibility, and the age of the latest record
of each kind. An active train is a concern (exit 1 through the
CLI) when a batch or assay has failed, any record sits
unverified, no batch is on record or the last one is older
than the production cadence, assay evidence is missing or
stale, mean yield is below the train's own floor once enough
batches are verified to judge, or the latest assay grades
off-spec. Draft, suspended and retired trains report without
concerns: they are not synthesising, so their state is
information, not an alarm. Child rows are fetched in two
grouped scans keyed by train, not a query per train.
"""

from __future__ import annotations

from datetime import date

from solvara import errors, validate
from solvara import saf_trains as trains
from solvara.render import Payload
from solvara.saf_batches import specific_energy_milli_kwh_kg
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import half_up_div, ratio_bp

BATCH_CADENCE_DAYS = 14
ASSAY_CADENCE_DAYS = 30
MIN_BATCHES_TO_JUDGE = 3


def _by_train(rows: list[Row]) -> dict[int, list[Row]]:
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        grouped.setdefault(int(row["train_id"]), []).append(row)
    return grouped


def _age_days(day: date, latest: object) -> int | None:
    if not latest:
        return None
    return (day - parse_day(str(latest), "sampled_on")).days


def train_report(
    store: Store,
    *,
    route: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(route, trains.ROUTES, "route")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT saf_trains.*, sites.code AS site_code"
        " FROM saf_trains"
        " JOIN sites ON sites.id = saf_trains.site_id"
        " WHERE (? IS NULL OR saf_trains.route = ?)"
        " ORDER BY saf_trains.code",
        (chosen, chosen),
    )
    batches = _by_train(
        store.fetch_all(
            "SELECT * FROM saf_batches WHERE status <> 'void' ORDER BY produced_on, code"
        )
    )
    assays = _by_train(
        store.fetch_all(
            "SELECT saf_assays.*, saf_batches.train_id AS train_id"
            " FROM saf_assays"
            " JOIN saf_batches ON saf_batches.id = saf_assays.batch_id"
            " WHERE saf_assays.status <> 'void'"
            " ORDER BY saf_assays.sampled_on, saf_assays.code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        train_id = int(row["id"])
        own_batches = batches.get(train_id, [])
        own_assays = assays.get(train_id, [])
        verified = [b for b in own_batches if b["status"] == "verified"]
        output = sum(int(b["output_kg_milli"]) for b in verified)
        drawn = sum(int(b["input_kg_milli"]) for b in verified)
        energy = sum(int(b["energy_kwh_milli"]) for b in verified)
        mean_yield = ratio_bp(output, drawn)
        unverified = sum(
            1 for child in (*own_batches, *own_assays) if child["status"] == "recorded"
        )
        failed_batches = sum(1 for b in own_batches if b["result"] == "fail")
        failed_assays = sum(1 for a in own_assays if a["result"] == "fail")
        last_batch = own_batches[-1]["produced_on"] if own_batches else None
        last_assay = own_assays[-1] if own_assays else None
        batch_age = _age_days(day, last_batch)
        assay_age = _age_days(day, last_assay["sampled_on"] if last_assay else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_batches:
                reasons.append("batch_failed")
            if failed_assays:
                reasons.append("assay_failed")
            if unverified:
                reasons.append("unverified_record")
            if last_batch is None:
                reasons.append("no_batch")
            elif batch_age is not None and batch_age > BATCH_CADENCE_DAYS:
                reasons.append("batch_stale")
            if last_assay is None:
                reasons.append("no_assay")
            elif assay_age is not None and assay_age > ASSAY_CADENCE_DAYS:
                reasons.append("assay_stale")
            if (
                len(verified) >= MIN_BATCHES_TO_JUDGE
                and mean_yield is not None
                and mean_yield < int(row["min_yield_bp"])
            ):
                reasons.append("yield_low")
            if last_assay is not None and last_assay["grade"] == "off_spec":
                reasons.append("latest_assay_off_spec")
        presented.append(
            {
                "train": row["code"],
                "site": row["site_code"],
                "train_ref": row["train_ref"],
                "route": row["route"],
                "catalyst_kind": row["catalyst_kind"],
                "status": row["status"],
                "batches": len(own_batches),
                "verified_batches": len(verified),
                "failed_batches": failed_batches,
                "verified_output_kg_milli": output,
                "mean_yield_bp": mean_yield,
                "min_yield_bp": int(row["min_yield_bp"]),
                "specific_energy_milli_kwh_kg": specific_energy_milli_kwh_kg(energy, output),
                "last_produced_on": last_batch,
                "batch_age_days": batch_age,
                "assays": len(own_assays),
                "failed_assays": failed_assays,
                "latest_grade": last_assay["grade"] if last_assay else None,
                "latest_blend_bp": int(last_assay["blend_bp"]) if last_assay else None,
                "assay_age_days": assay_age,
                "unverified_count": unverified,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    active = [row for row in presented if row["status"] == "active"]
    concerns = [row for row in presented if row["concern"]]
    total_output = sum(int(row["verified_output_kg_milli"]) for row in presented)
    return {
        "as_of": day.isoformat(),
        "route": chosen,
        "train_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_saf_concern": bool(concerns),
        "batch_count": sum(int(row["batches"]) for row in presented),
        "verified_output_kg_milli": total_output,
        "verified_output_kg": half_up_div(total_output, 1_000),
        "failed_batch_count": sum(int(row["failed_batches"]) for row in presented),
        "failed_assay_count": sum(int(row["failed_assays"]) for row in presented),
        "unverified_count": sum(int(row["unverified_count"]) for row in presented),
        "trains": presented,
    }


def require_report_route(route: str | None) -> str | None:
    """Validate a report route filter outside a store scan."""
    chosen = validate.optional_choice(route, trains.ROUTES, "route")
    if route is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError("route is invalid", code="saf_route_invalid")
    return chosen
