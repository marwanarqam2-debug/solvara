"""Unit report: one batched heat-pump fleet scan.

The report is one scan as of a date over every unit (optionally
one source kind): active source/sink loops, performance runs
with verified heat and the energy-weighted seasonal COP and
its efficiency grade, refrigerant checks with the latest
health, and the age of the latest record of each kind. An
active unit is a concern (exit 1 through the CLI) when a run
or refrigerant check has failed, any record sits unverified,
either loop is missing from service, no run is on record or
the last one is older than the run cadence, refrigerant
evidence is missing or stale, seasonal COP is below the
unit's promised minimum once enough runs are verified to
judge, or the latest refrigerant sample grades watch or
repair. Draft, suspended and retired units report without
concerns: they are not delivering heat, so their state is
information, not an alarm. Child rows are fetched in three
grouped scans keyed by unit, not a query per unit.
"""

from __future__ import annotations

from datetime import date

from solvara import errors, validate
from solvara import ihp_units as units
from solvara.ihp_runs import efficiency_grade, seasonal_cop_milli
from solvara.render import Payload
from solvara.store import Row, Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import ratio_bp

RUN_CADENCE_DAYS = 30
CHECK_CADENCE_DAYS = 90
MIN_RUNS_TO_JUDGE = 3


def _by_unit(rows: list[Row]) -> dict[int, list[Row]]:
    grouped: dict[int, list[Row]] = {}
    for row in rows:
        grouped.setdefault(int(row["unit_id"]), []).append(row)
    return grouped


def _age_days(day: date, latest: object) -> int | None:
    if not latest:
        return None
    return (day - parse_day(str(latest), "checked_on")).days


def unit_report(
    store: Store,
    *,
    source_kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(source_kind, units.SOURCE_KINDS, "source_kind")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT ihp_units.*, sites.code AS site_code"
        " FROM ihp_units"
        " JOIN sites ON sites.id = ihp_units.site_id"
        " WHERE (? IS NULL OR ihp_units.source_kind = ?)"
        " ORDER BY ihp_units.code",
        (chosen, chosen),
    )
    loops = _by_unit(
        store.fetch_all("SELECT * FROM ihp_loops WHERE status = 'active' ORDER BY loop_kind, code")
    )
    runs = _by_unit(
        store.fetch_all("SELECT * FROM ihp_runs WHERE status <> 'void' ORDER BY run_on, code")
    )
    checks = _by_unit(
        store.fetch_all(
            "SELECT * FROM ihp_refrigerant_checks WHERE status <> 'void'"
            " ORDER BY checked_on, code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        unit_id = int(row["id"])
        own_loops = loops.get(unit_id, [])
        own_runs = runs.get(unit_id, [])
        own_checks = checks.get(unit_id, [])
        active_kinds = {str(loop["loop_kind"]) for loop in own_loops}
        verified = [run for run in own_runs if run["status"] == "verified"]
        heat = sum(int(run["heat_kwh_milli"]) for run in verified)
        drawn = sum(
            int(run["electricity_kwh_milli"]) + int(run["aux_kwh_milli"]) for run in verified
        )
        seasonal = seasonal_cop_milli(heat, drawn)
        unverified = sum(1 for child in (*own_runs, *own_checks) if child["status"] == "recorded")
        failed_runs = sum(1 for run in own_runs if run["result"] == "fail")
        failed_checks = sum(1 for check in own_checks if check["result"] == "fail")
        last_run = own_runs[-1]["run_on"] if own_runs else None
        last_check = own_checks[-1] if own_checks else None
        run_age = _age_days(day, last_run)
        check_age = _age_days(day, last_check["checked_on"] if last_check else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_runs:
                reasons.append("run_failed")
            if failed_checks:
                reasons.append("refrigerant_failed")
            if unverified:
                reasons.append("unverified_record")
            if "source" not in active_kinds:
                reasons.append("no_source_loop")
            if "sink" not in active_kinds:
                reasons.append("no_sink_loop")
            if last_run is None:
                reasons.append("no_run")
            elif run_age is not None and run_age > RUN_CADENCE_DAYS:
                reasons.append("run_stale")
            if last_check is None:
                reasons.append("no_refrigerant_check")
            elif check_age is not None and check_age > CHECK_CADENCE_DAYS:
                reasons.append("refrigerant_stale")
            if (
                len(verified) >= MIN_RUNS_TO_JUDGE
                and heat * 1_000 < int(row["min_cop_milli"]) * drawn
            ):
                reasons.append("seasonal_cop_low")
            if last_check is not None and last_check["health"] != "tight":
                reasons.append(f"refrigerant_{last_check['health']}")
        presented.append(
            {
                "unit": row["code"],
                "site": row["site_code"],
                "plant_ref": row["plant_ref"],
                "unit_ref": row["unit_ref"],
                "source_kind": row["source_kind"],
                "refrigerant": row["refrigerant"],
                "status": row["status"],
                "active_loops": len(own_loops),
                "runs": len(own_runs),
                "verified_runs": len(verified),
                "failed_runs": failed_runs,
                "verified_heat_kwh_milli": heat,
                "seasonal_cop_milli": seasonal,
                "seasonal_grade": efficiency_grade(seasonal) if seasonal is not None else None,
                "min_cop_milli": int(row["min_cop_milli"]),
                "last_run_on": last_run,
                "run_age_days": run_age,
                "refrigerant_checks": len(own_checks),
                "failed_checks": failed_checks,
                "latest_health": last_check["health"] if last_check else None,
                "latest_leak_bp": int(last_check["leak_bp"]) if last_check else None,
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
        "source_kind": chosen,
        "unit_count": len(presented),
        "active_count": len(active),
        "active_bp": ratio_bp(len(active), len(presented)),
        "concern_count": len(concerns),
        "has_ihp_concern": bool(concerns),
        "run_count": sum(int(row["runs"]) for row in presented),
        "verified_heat_kwh_milli": sum(int(row["verified_heat_kwh_milli"]) for row in presented),
        "failed_run_count": sum(int(row["failed_runs"]) for row in presented),
        "failed_check_count": sum(int(row["failed_checks"]) for row in presented),
        "unverified_count": sum(int(row["unverified_count"]) for row in presented),
        "units": presented,
    }


def require_report_source_kind(source_kind: str | None) -> str | None:
    """Validate a report source filter outside a store scan."""
    chosen = validate.optional_choice(source_kind, units.SOURCE_KINDS, "source_kind")
    if source_kind is not None and chosen is None:  # pragma: no cover
        raise errors.ValidationError("source_kind is invalid", code="ihp_source_kind_invalid")
    return chosen
