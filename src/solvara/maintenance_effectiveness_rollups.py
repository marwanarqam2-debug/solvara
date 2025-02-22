"""Per-kind/fleet rollup block for maintenance effectiveness.

Split from ``maintenance_effectiveness`` at the aggregation seam:
the report module fetches and classifies rows; the arithmetic that
turns one scope's cohort into MTBF/MTTR, repeat rate and planned
share lives here, shared verbatim by each asset kind and the fleet
so the two can never drift apart.
"""

from __future__ import annotations

from solvara.incidents import SEVERITIES
from solvara.maintenance import WORK_KINDS
from solvara.render import Payload
from solvara.units import format_bp, mean_int, median_int, ratio_bp


def over_threshold(repeats: int, faults: int, max_bp: int) -> bool:
    """Exact-fraction ceiling test; no faults means not judged."""
    return faults > 0 and repeats * 10_000 > max_bp * faults


def inconsistent_row(source: str, row: Payload, reason: str) -> Payload:
    """One flagged row whose stamps contradict its status."""
    return {
        "source": source,
        "code": row["code"],
        "asset": row["asset_code"],
        "site": row["site_code"],
        "asset_kind": row["asset_kind"],
        "reason": reason,
    }


def summarize(
    kind: str,
    assets: int,
    window_seconds: int,
    cohort: list[Payload],
    repeats: list[Payload],
    work: list[Payload],
    downtime: tuple[int, int],
    max_bp: int,
) -> Payload:
    """MTBF/MTTR, repeat rate and planned share for one scope.

    ``downtime`` is (unplanned, planned) union seconds; only the
    unplanned half is charged against exposure for MTBF.
    """
    exposure = assets * window_seconds
    operating = exposure - downtime[0]
    repairs = [int(f["repair_seconds"]) for f in cohort if f["repair_seconds"] is not None]
    by_work_kind = {name: sum(1 for row in work if row["kind"] == name) for name in WORK_KINDS}
    repeat_bp = ratio_bp(len(repeats), len(cohort))
    planned_bp = ratio_bp(by_work_kind["preventive"], len(work))
    unplanned_bp = ratio_bp(by_work_kind["corrective"], len(work))
    return {
        "kind": kind,
        "assets": assets,
        "exposure_seconds": exposure,
        "unplanned_downtime_seconds": downtime[0],
        "planned_downtime_seconds": downtime[1],
        "operating_seconds": operating,
        "faults": len(cohort),
        "faults_by_severity": {
            severity: sum(1 for f in cohort if f["severity"] == severity) for severity in SEVERITIES
        },
        "faults_resolved": len(repairs),
        "faults_unresolved": len(cohort) - len(repairs),
        "mtbf_seconds": operating // len(cohort) if cohort else None,
        "mttr_seconds": mean_int(repairs),
        "mttr_median_seconds": median_int(repairs),
        "repair_seconds_total": sum(repairs),
        "repeat_faults": len(repeats),
        "repeats_after_fault_repair": sum(1 for r in repeats if r["prior_repair_kind"] == "fault"),
        "repeats_after_corrective_work": sum(
            1 for r in repeats if r["prior_repair_kind"] == "work_order"
        ),
        "repeat_rate_bp": repeat_bp,
        "repeat_rate": format_bp(repeat_bp),
        "over_repeat_threshold": over_threshold(len(repeats), len(cohort), max_bp),
        "work_completed": len(work),
        "work_by_kind": by_work_kind,
        "planned_work": by_work_kind["preventive"],
        "unplanned_work": by_work_kind["corrective"],
        "upgrade_work": by_work_kind["upgrade"],
        "planned_share_bp": planned_bp,
        "planned_share": format_bp(planned_bp),
        "unplanned_share_bp": unplanned_bp,
        "unplanned_share": format_bp(unplanned_bp),
        "upgrade_share_bp": ratio_bp(by_work_kind["upgrade"], len(work)),
    }
