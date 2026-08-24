"""Plant report: one batched waste-heat recovery scan.

The report is one scan as of a date over every recovery plant
(optionally one source kind): approved exchangers in service,
delivery runs with verified recovered energy and the latest
efficiency grade, water checks with the latest health, and
the age of the latest record of each kind. An active plant is
a concern (exit 1 through the CLI) when a run or water check
has failed, any record sits unverified, no approved exchanger
is in service, no run is on record or the last one is older
than the run cadence, water evidence is missing or stale, or
the latest water sample grades watch or stop. Draft,
suspended and retired plants report without concerns: they
are not delivering, so their state is information, not an
alarm. Child rows are fetched in three grouped scans keyed by
plant, not a query per plant.
"""

from __future__ import annotations

from solvara import dcw_plants as plants
from solvara import validate
from solvara.render import Payload
from solvara.report_rows import (
    age_days,
    count_flag,
    count_where,
    grouper,
    share_bp,
    total_of,
)
from solvara.store import Store
from solvara.timeutil import date_or_today

RUN_CADENCE_DAYS = 30
CHECK_CADENCE_DAYS = 30


_by_plant = grouper("plant_id")


def plant_report(
    store: Store,
    *,
    source_kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(source_kind, plants.SOURCE_KINDS, "source_kind")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT dcw_plants.*, sites.code AS site_code"
        " FROM dcw_plants"
        " JOIN sites ON sites.id = dcw_plants.site_id"
        " WHERE (? IS NULL OR dcw_plants.source_kind = ?)"
        " ORDER BY dcw_plants.code",
        (chosen, chosen),
    )
    exchangers = _by_plant(
        store.fetch_all(
            "SELECT * FROM dcw_exchangers WHERE status = 'approved'" " ORDER BY installed_on, code"
        )
    )
    runs = _by_plant(
        store.fetch_all("SELECT * FROM dcw_runs WHERE status <> 'void' ORDER BY ran_on, code")
    )
    checks = _by_plant(
        store.fetch_all(
            "SELECT * FROM dcw_water_checks WHERE status <> 'void'" " ORDER BY checked_on, code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        plant_id = int(row["id"])
        own_exchangers = exchangers.get(plant_id, [])
        own_runs = runs.get(plant_id, [])
        own_checks = checks.get(plant_id, [])
        verified = [run for run in own_runs if run["status"] == "verified"]
        energy = sum(int(run["recovered_energy_kwh_milli"]) for run in verified)
        unverified = sum(1 for child in (*own_runs, *own_checks) if child["status"] == "recorded")
        failed_runs = sum(1 for run in own_runs if run["result"] == "fail")
        failed_checks = sum(1 for check in own_checks if check["result"] == "fail")
        last_run = own_runs[-1] if own_runs else None
        last_check = own_checks[-1] if own_checks else None
        run_age = age_days(day, last_run["ran_on"] if last_run else None, "ran_on")
        check_age = age_days(day, last_check["checked_on"] if last_check else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_runs:
                reasons.append("run_failed")
            if failed_checks:
                reasons.append("water_failed")
            if unverified:
                reasons.append("unverified_record")
            if not own_exchangers:
                reasons.append("no_approved_exchanger")
            if last_run is None:
                reasons.append("no_run")
            elif run_age is not None and run_age > RUN_CADENCE_DAYS:
                reasons.append("run_stale")
            if last_check is None:
                reasons.append("no_water_check")
            elif check_age is not None and check_age > CHECK_CADENCE_DAYS:
                reasons.append("water_stale")
            if last_check is not None and last_check["health"] != "sound":
                reasons.append(f"water_{last_check['health']}")
        presented.append(
            {
                "plant": row["code"],
                "site": row["site_code"],
                "hall_ref": row["hall_ref"],
                "plant_ref": row["plant_ref"],
                "source_kind": row["source_kind"],
                "sink_kind": row["sink_kind"],
                "status": row["status"],
                "approved_exchangers": len(own_exchangers),
                "runs": len(own_runs),
                "verified_runs": len(verified),
                "failed_runs": failed_runs,
                "verified_recovered_kwh_milli": energy,
                "latest_efficiency_grade": (last_run["efficiency_grade"] if last_run else None),
                "latest_efficiency_bp": last_run["efficiency_bp"] if last_run else None,
                "last_run_on": last_run["ran_on"] if last_run else None,
                "run_age_days": run_age,
                "water_checks": len(own_checks),
                "failed_checks": failed_checks,
                "latest_health": last_check["health"] if last_check else None,
                "check_age_days": check_age,
                "unverified_count": unverified,
                "concern": bool(reasons),
                "concerns": reasons,
            }
        )
    concerns = count_flag(presented, "concern")
    return {
        "as_of": day.isoformat(),
        "source_kind": chosen,
        "plant_count": len(presented),
        "active_count": count_where(presented, "status", "active"),
        "active_bp": share_bp(presented, "status", "active"),
        "concern_count": concerns,
        "has_dcw_concern": bool(concerns),
        "run_count": total_of(presented, "runs"),
        "verified_recovered_kwh_milli": total_of(presented, "verified_recovered_kwh_milli"),
        "failed_run_count": total_of(presented, "failed_runs"),
        "failed_check_count": total_of(presented, "failed_checks"),
        "unverified_count": total_of(presented, "unverified_count"),
        "plants": presented,
    }


require_report_source_kind = validate.choice_filter(plants.SOURCE_KINDS, "source_kind")
