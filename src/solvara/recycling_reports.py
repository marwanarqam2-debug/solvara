"""Circularity reports: recovery, mass balance, custody, hazard.

Every figure is derived from the same presenters the registers use,
so a report can never disagree with ``show``. Recovery rate counts
verified reused/recycled mass over input; diversion counts verified
mass kept out of landfill; accounted share counts recorded plus
verified mass. Reports that surface bad news (below-target recovery,
incomplete mass balance on processed batches, stale custody,
overdue hazardous storage) carry a boolean the CLI turns into
exit 1, like the other report groups.
"""

from __future__ import annotations

from typing import cast

from solvara import (
    recycling,
    recycling_batches,
    recycling_certs,
    recycling_custody,
    recycling_haz,
    recycling_ops,
    sites,
)
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import day_window, parse_day
from solvara.units import format_cents, format_kg, mass_value_cents, ratio_bp
from solvara.validate import require_choice


def _batch_totals(batches: list[Payload]) -> dict[str, object]:
    input_grams = sum(int(row["input_mass_grams"]) for row in batches)
    recovered = sum(int(row["recovered_grams"]) for row in batches)
    accounted = sum(int(row["accounted_grams"]) for row in batches)
    landfill = sum(int(row["landfill_grams"]) for row in batches)
    verified = sum(int(row["verified_grams"]) for row in batches)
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
        "verified_value_cents": sum(int(row["verified_value_cents"]) for row in batches),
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
        mass = sum(int(row["mass_grams"]) for row in rows)
        recovered = sum(int(row["mass_grams"]) for row in rows if row["counts_as_recovered"])
        return {
            "records": len(rows),
            "mass_grams": mass,
            "mass_kg": format_kg(mass),
            "recovered_grams": recovered,
            "recovered_bp": ratio_bp(recovered, mass),
            "value_cents": sum(int(row["value_cents"]) for row in rows),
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


def custody_aging(
    store: Store,
    *,
    as_of: str,
    max_days: int = 30,
    site_code: str | None = None,
) -> Payload:
    """Open custody transfers by age; exit 1 past the allowance."""
    day = parse_day(as_of, "as_of")
    if max_days < 0:
        raise ValidationError("max_days must not be negative", code="negative_value")
    sites.require_site_filter(store, site_code)
    rows: list[Payload] = []
    overdue = 0
    for transfer in recycling_custody.list_custody(store, site_code=site_code):
        if transfer["status"] not in ("prepared", "dispatched"):
            continue
        anchor = transfer["dispatched_on"]
        age = (day - parse_day(str(anchor))).days if anchor else None
        stale = age is not None and age > max_days
        overdue += int(stale)
        rows.append(
            {
                "transfer": transfer["code"],
                "batch": transfer["batch"],
                "site": transfer["site"],
                "contract": transfer["contract"],
                "status": transfer["status"],
                "from_party": transfer["from_party"],
                "to_party": transfer["to_party"],
                "dispatched_on": anchor,
                "dispatched_mass_kg": transfer["dispatched_mass_kg"],
                "age_days": age,
                "overdue": stale,
            }
        )
    received = [
        row
        for row in recycling_custody.list_custody(store, site_code=site_code)
        if row["status"] == "received"
    ]
    return {
        "as_of": day.isoformat(),
        "max_days": max_days,
        "site": site_code,
        "open_count": len(rows),
        "overdue_count": overdue,
        "overdue_found": overdue > 0,
        "received_count": len(received),
        "discrepancy_accepted_count": sum(1 for row in received if row["discrepancy_accepted"]),
        "transfers": rows,
    }


def hazardous_summary(
    store: Store,
    *,
    as_of: str,
    max_storage_days: int = 180,
    site_code: str | None = None,
) -> Payload:
    """Open hazardous lots by class; exit 1 on overdue storage."""
    day = parse_day(as_of, "as_of")
    if max_storage_days <= 0:
        raise ValidationError("max_storage_days must be positive", code="non_positive_value")
    sites.require_site_filter(store, site_code)
    lots = recycling_haz.list_hazards(store, site_code=site_code)
    rows: list[Payload] = []
    overdue = 0
    for lot in lots:
        if not lot["open"]:
            continue
        age = (day - parse_day(str(lot["identified_on"]))).days
        stale = age > max_storage_days
        overdue += int(stale)
        rows.append(
            {
                "lot": lot["code"],
                "batch": lot["batch"],
                "site": lot["site"],
                "hazard_class": lot["hazard_class"],
                "mass_kg": lot["mass_kg"],
                "containment": lot["containment"],
                "storage_location": lot["storage_location"],
                "identified_on": lot["identified_on"],
                "status": lot["status"],
                "age_days": age,
                "overdue": stale,
            }
        )
    open_lots = [lot for lot in lots if lot["open"]]

    def class_totals(group: list[Payload]) -> dict[str, object]:
        mass = sum(int(row["mass_grams"]) for row in group)
        return {"lots": len(group), "mass_grams": mass, "mass_kg": format_kg(mass)}

    return {
        "as_of": day.isoformat(),
        "max_storage_days": max_storage_days,
        "site": site_code,
        "open_count": len(rows),
        "overdue_count": overdue,
        "overdue_found": overdue > 0,
        "open_mass_grams": sum(int(row["mass_grams"]) for row in open_lots),
        "closed_count": len(lots) - len(open_lots),
        "by_class": [
            {"hazard_class": name, **class_totals(group)}
            for name, group in _group(open_lots, "hazard_class")
        ],
        "lots": rows,
    }


def contract_performance(store: Store, *, contract_code: str | None = None) -> Payload:
    """Per-contract recovery against its own target, fees and value."""
    if contract_code is not None:
        recycling.contract_row(store, contract_code)
    rows: list[Payload] = []
    below = 0
    for contract in recycling.list_contracts(store):
        if contract_code is not None and contract["code"] != contract_code:
            continue
        batches = [
            row
            for row in recycling_batches.list_batches(store, contract_code=str(contract["code"]))
            if row["status"] != "cancelled"
        ]
        totals = _batch_totals(batches)
        judged = [row for row in batches if row["status"] in ("processing", "processed", "closed")]
        judged_rate = _batch_totals(judged)["recovery_rate_bp"]
        target = int(contract["target_recovery_bp"])
        meets = judged_rate is not None and cast(int, judged_rate) >= target
        if judged and not meets:
            below += 1
        gate_fees = mass_value_cents(
            cast(int, totals["input_grams"]), int(contract["gate_fee_cents_per_tonne"])
        )
        certs = recycling_certs.list_certs(store, contract_code=str(contract["code"]))
        rows.append(
            {
                "contract": contract["code"],
                "recycler": contract["recycler"],
                "scope": contract["scope"],
                "status": contract["status"],
                "target_recovery_bp": target,
                **totals,
                "judged_batch_count": len(judged),
                "judged_recovery_rate_bp": judged_rate,
                "meets_target": meets if judged else None,
                "gate_fees_cents": gate_fees,
                "gate_fees": format_cents(gate_fees),
                "net_cents": cast(int, totals["verified_value_cents"]) - gate_fees,
                "certificate_count": sum(1 for cert in certs if cert["status"] != "revoked"),
                "verified_certificate_count": sum(
                    1 for cert in certs if cert["status"] == "verified"
                ),
            }
        )
    return {
        "contract": contract_code,
        "contract_count": len(rows),
        "below_target_count": below,
        "below_target": below > 0,
        "contracts": rows,
    }


def circularity_summary(
    store: Store,
    *,
    site_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Fleet circularity: batches, mass, recovery, value, certificates."""
    start, end = day_window(from_on, to_on)
    batches = [
        row
        for row in _live_batches(store, site_code=site_code, contract_code=None)
        if (start is None or str(row["retired_on"]) >= start)
        and (end is None or str(row["retired_on"]) <= end)
    ]
    totals = _batch_totals(batches)
    certs = recycling_certs.list_certs(store, site_code=site_code)
    hazards = recycling_haz.list_hazards(store, site_code=site_code)
    custody = recycling_custody.list_custody(store, site_code=site_code)
    return {
        "site": site_code,
        "from": start,
        "to": end,
        **totals,
        "unit_count": sum(int(row["unit_count"]) for row in batches),
        "by_status": [
            {"status": name, "batch_count": len(group)} for name, group in _group(batches, "status")
        ],
        "by_source_kind": [
            {"source_kind": name, **_batch_totals(group)}
            for name, group in _group(batches, "source_kind")
        ],
        "open_custody": sum(1 for row in custody if row["status"] in ("prepared", "dispatched")),
        "open_hazardous_lots": sum(1 for row in hazards if row["open"]),
        "open_hazardous_grams": sum(int(row["mass_grams"]) for row in hazards if row["open"]),
        "certificates": sum(1 for row in certs if row["status"] != "revoked"),
        "verified_certificates": sum(1 for row in certs if row["status"] == "verified"),
        "certified_recovered_grams": sum(
            int(row["recovered_mass_grams"]) for row in certs if row["status"] == "verified"
        ),
    }
