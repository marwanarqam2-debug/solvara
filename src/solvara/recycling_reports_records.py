"""Circularity reports: recovery, mass balance, custody, hazard.

Split from ``recycling_reports`` at the head seam: register constants, spec and read helpers
live here; mutations stay in ``recycling_reports``, which
import surface.
"""

from __future__ import annotations

from typing import cast

from solvara import (
    entity,
    recycling,
    recycling_batches,
    recycling_ops,
    sites,
)
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.units import format_kg, ratio_bp
from solvara.validate import require_choice


def _batch_totals(batches: list[Payload]) -> dict[str, object]:
    input_grams = entity.total_of(batches, "input_mass_grams")
    recovered = entity.total_of(batches, "recovered_grams")
    accounted = entity.total_of(batches, "accounted_grams")
    landfill = entity.total_of(batches, "landfill_grams")
    verified = entity.total_of(batches, "verified_grams")
    return {
        "batch_count": len(batches),
        "input_grams": input_grams,
        "input_kg": format_kg(input_grams),
        "accounted_grams": accounted,
        "accounted_bp": ratio_bp(accounted, input_grams),
        "recovered_grams": recovered,
        "recovered_kg": format_kg(recovered),
        "recovery_rate_bp": ratio_bp(recovered, input_grams),
        "landfill_grams": landfill,
        "diversion_bp": ratio_bp(verified - landfill, input_grams),
        "verified_value_cents": entity.total_of(batches, "verified_value_cents"),
    }


def _live_batches(
    store: Store, *, site_code: str | None, contract_code: str | None
) -> list[Payload]:
    sites.require_site_filter(store, site_code)
    if contract_code is not None:
        recycling.contract_row(store, contract_code)
    return [
        row
        for row in recycling_batches.list_batches(
            store, site_code=site_code, contract_code=contract_code
        )
        if row["status"] != "cancelled"
    ]


def recovery_rate(
    store: Store,
    *,
    site_code: str | None = None,
    contract_code: str | None = None,
    source_kind: str | None = None,
    target_bp: int = 8_500,
) -> Payload:
    """Recovery rate overall, per site, per source kind and per material."""
    if not 0 < target_bp <= 10_000:
        raise ValidationError("target must be 1..10000 bp", code="bad_threshold")
    if source_kind is not None:
        require_choice(source_kind, recycling.SOURCE_KINDS, "source_kind")
    batches = [
        row
        for row in _live_batches(store, site_code=site_code, contract_code=contract_code)
        if source_kind is None or row["source_kind"] == source_kind
    ]
    recoveries = [
        row
        for row in recycling_ops.list_recoveries(
            store, site_code=site_code, contract_code=contract_code, status="verified"
        )
        if source_kind is None or row["source_kind"] == source_kind
    ]

    def material_totals(rows: list[Payload]) -> dict[str, object]:
        mass = entity.total_of(rows, "mass_grams")
        recovered = sum(int(row["mass_grams"]) for row in rows if row["counts_as_recovered"])
        return {
            "records": len(rows),
            "mass_grams": mass,
            "mass_kg": format_kg(mass),
            "recovered_grams": recovered,
            "recovered_bp": ratio_bp(recovered, mass),
            "value_cents": entity.total_of(rows, "value_cents"),
        }

    overall = _batch_totals(batches)
    rate = overall["recovery_rate_bp"]
    # Only batches that reached processing can be judged; a freshly
    # collected batch at 0% is pipeline, not failure.
    judged = [row for row in batches if row["status"] in ("processing", "processed", "closed")]
    judged_totals = _batch_totals(judged)
    judged_rate = judged_totals["recovery_rate_bp"]
    below = bool(judged and judged_rate is not None and cast(int, judged_rate) < target_bp)
    return {
        "site": site_code,
        "contract": contract_code,
        "source_kind": source_kind,
        "target_bp": target_bp,
        **overall,
        "judged_batch_count": len(judged),
        "judged_recovery_rate_bp": judged_rate,
        "below_target": below,
        "meets_target": rate is not None and cast(int, rate) >= target_bp,
        "by_site": [
            {"site": name, **_batch_totals(rows)} for name, rows in _group(batches, "site")
        ],
        "by_source_kind": [
            {"source_kind": name, **_batch_totals(rows)}
            for name, rows in _group(batches, "source_kind")
        ],
        "by_material": [
            {"material": name, **material_totals(rows)}
            for name, rows in _group(recoveries, "material")
        ],
        "by_disposition": [
            {"disposition": name, **material_totals(rows)}
            for name, rows in _group(recoveries, "disposition")
        ],
    }


def _group(rows: list[Payload], key: str) -> list[tuple[str, list[Payload]]]:
    buckets: dict[str, list[Payload]] = {}
    for row in rows:
        buckets.setdefault(str(row[key]), []).append(row)
    return [(name, buckets[name]) for name in sorted(buckets)]


def mass_balance_report(
    store: Store,
    *,
    site_code: str | None = None,
    contract_code: str | None = None,
) -> Payload:
    """Per-batch accounted share; processed batches must be complete."""
    batches = _live_batches(store, site_code=site_code, contract_code=contract_code)
    rows: list[Payload] = []
    incomplete = 0
    for batch in batches:
        accounted_bp = batch["accounted_bp"]
        complete = (
            accounted_bp is not None and int(accounted_bp) >= 10_000 - recycling.CLOSE_TOLERANCE_BP
        )
        judged = batch["status"] in ("processed", "closed")
        if judged and not complete:
            incomplete += 1
        rows.append(
            {
                "batch": batch["code"],
                "site": batch["site"],
                "contract": batch["contract"],
                "source_kind": batch["source_kind"],
                "status": batch["status"],
                "input_kg": batch["input_mass_kg"],
                "accounted_bp": accounted_bp,
                "unaccounted_grams": batch["unaccounted_grams"],
                "recovery_rate_bp": batch["recovery_rate_bp"],
                "composition_bp": batch["composition_bp"],
                "complete": complete,
            }
        )
    return {
        "site": site_code,
        "contract": contract_code,
        "batch_count": len(rows),
        "incomplete_count": incomplete,
        "incomplete_found": incomplete > 0,
        "tolerance_bp": recycling.CLOSE_TOLERANCE_BP,
        "batches": rows,
    }
