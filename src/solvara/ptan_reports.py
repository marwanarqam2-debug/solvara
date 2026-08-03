"""Line report: one batched perovskite tandem pilot scan.

The report is one scan as of a date over every pilot line
(optionally one bottom cell): coating runs with the latest
grade, tandem batches with the best approved efficiency and
the latest grade, stability checks with the latest health,
and the age of the latest record of each kind. An active line
is a concern (exit 1 through the CLI) when a run, batch or
check has failed, any record sits unverified, no batch is
approved, no coating run is on record or the last one is
older than the coating cadence, stability evidence is missing
or stale, or the latest check grades watch or stop. Draft,
suspended and retired lines report without concerns: they are
not coating, so their state is information, not an alarm.
Child rows are fetched in three grouped scans keyed by line,
not a query per line.
"""

from __future__ import annotations

from datetime import date

from solvara import errors, validate
from solvara import ptan_lines as lines
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

RUN_CADENCE_DAYS = 30
CHECK_CADENCE_DAYS = 90


def _by_line(rows: list[Row]) -> dict[int, list[Row]]:
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        grouped.setdefault(int(row["line_id"]), []).append(row)
    return grouped


def _age_days(day: date, latest: object) -> int | None:
    if not latest:
        return None
    return (day - parse_day(str(latest), "checked_on")).days


def line_report(
    store: Store,
    *,
    bottom_cell: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(bottom_cell, lines.BOTTOM_CELLS, "bottom_cell")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT ptan_lines.*, sites.code AS site_code"
        " FROM ptan_lines"
        " JOIN sites ON sites.id = ptan_lines.site_id"
        " WHERE (? IS NULL OR ptan_lines.bottom_cell = ?)"
        " ORDER BY ptan_lines.code",
        (chosen, chosen),
    )
    runs = _by_line(
        store.fetch_all(
            "SELECT * FROM ptan_coating_runs WHERE status <> 'void' ORDER BY coated_on, code"
        )
    )
    batches = _by_line(
        store.fetch_all(
            "SELECT * FROM ptan_batches WHERE status <> 'rejected' ORDER BY measured_on, code"
        )
    )
    checks = _by_line(
        store.fetch_all(
            "SELECT * FROM ptan_stability_checks WHERE status <> 'void'"
            " ORDER BY checked_on, code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        line_id = int(row["id"])
        own_runs = runs.get(line_id, [])
        own_batches = batches.get(line_id, [])
        own_checks = checks.get(line_id, [])
        approved = [batch for batch in own_batches if batch["status"] == "approved"]
        best = max((int(batch["efficiency_bp"]) for batch in approved), default=None)
        unverified = sum(
            1 for child in (*own_runs, *own_checks) if child["status"] == "recorded"
        )
        failed_runs = sum(1 for run in own_runs if run["result"] == "fail")
        failed_batches = sum(1 for batch in own_batches if batch["result"] == "fail")
        failed_checks = sum(1 for check in own_checks if check["result"] == "fail")
        last_run = own_runs[-1] if own_runs else None
        last_batch = own_batches[-1] if own_batches else None
        last_check = own_checks[-1] if own_checks else None
        run_age = _age_days(day, last_run["coated_on"] if last_run else None)
        check_age = _age_days(day, last_check["checked_on"] if last_check else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_runs:
                reasons.append("run_failed")
            if failed_batches:
                reasons.append("batch_failed")
            if failed_checks:
                reasons.append("check_failed")
            if unverified:
                reasons.append("unverified_record")
            if not approved:
                reasons.append("no_approved_batch")
            if last_run is None:
                reasons.append("no_run")
            elif run_age is not None and run_age > RUN_CADENCE_DAYS:
                reasons.append("run_stale")
            if last_check is None:
                reasons.append("no_check")
            elif check_age is not None and check_age > CHECK_CADENCE_DAYS:
                reasons.append("check_stale")
            if last_check is not None and last_check["health"] != "sound":
                reasons.append(f"check_{last_check['health']}")
        presented.append(
            {
                "line": row["code"],
                "site": row["site_code"],
                "programme_ref": row["programme_ref"],
                "line_ref": row["line_ref"],
                "bottom_cell": row["bottom_cell"],
                "coating_method": row["coating_method"],
                "status": row["status"],
                "runs": len(own_runs),
                "failed_runs": failed_runs,
                "latest_run_grade": last_run["grade"] if last_run else None,
                "last_run_on": last_run["coated_on"] if last_run else None,
                "run_age_days": run_age,
                "batches": len(own_batches),
                "approved_batches": len(approved),
                "failed_batches": failed_batches,
                "best_efficiency_bp": best,
                "latest_batch_grade": last_batch["grade"] if last_batch else None,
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
        "bottom_cell": chosen,
        "line_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_ptan_concern": bool(concerns),
        "run_count": sum(int(row["runs"]) for row in presented),
        "batch_count": sum(int(row["batches"]) for row in presented),
        "failed_run_count": sum(int(row["failed_runs"]) for row in presented),
        "failed_batch_count": sum(int(row["failed_batches"]) for row in presented),
        "failed_check_count": sum(int(row["failed_checks"]) for row in presented),
        "unverified_count": sum(int(row["unverified_count"]) for row in presented),
        "lines": presented,
    }


def require_report_bottom_cell(bottom_cell: str | None) -> str | None:
    """Validate a report bottom-cell filter outside a store scan."""
    chosen = validate.optional_choice(bottom_cell, lines.BOTTOM_CELLS, "bottom_cell")
    if bottom_cell is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError(
            "bottom_cell is invalid", code="ptan_bottom_cell_invalid"
        )
    return chosen
