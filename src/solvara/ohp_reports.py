"""Platform report: one batched offshore hydrogen scan.

The report is one scan as of a date over every platform
(optionally one kind): approved electrolyser stacks installed,
production runs with verified hydrogen produced and exported and
the latest efficiency grade, marine safety checks with the
latest health, and the age of the latest record of each kind. An
active platform is a concern (exit 1 through the CLI) when a run
or marine check has failed, any record sits unverified, no
approved stack is installed, no run is on record or the last one
is older than the run cadence, marine evidence is missing or
stale, or the latest check grades watch or stop. Draft,
suspended and retired platforms report without concerns: they
are not producing, so their state is information, not an alarm.
Child rows are fetched in three grouped scans keyed by platform,
not a query per platform.
"""

from __future__ import annotations

from solvara import ohp_platforms as platforms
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
CHECK_CADENCE_DAYS = 90


_by_platform = grouper("platform_id")


def platform_report(
    store: Store,
    *,
    platform_kind: str | None = None,
    as_of: str | None = None,
) -> Payload:
    chosen = validate.optional_choice(platform_kind, platforms.PLATFORM_KINDS, "platform_kind")
    day = date_or_today(as_of, "as_of")
    rows = store.fetch_all(
        "SELECT ohp_platforms.*, sites.code AS site_code"
        " FROM ohp_platforms"
        " JOIN sites ON sites.id = ohp_platforms.site_id"
        " WHERE (? IS NULL OR ohp_platforms.platform_kind = ?)"
        " ORDER BY ohp_platforms.code",
        (chosen, chosen),
    )
    stacks = _by_platform(
        store.fetch_all(
            "SELECT * FROM ohp_stacks WHERE status = 'approved' ORDER BY installed_on, code"
        )
    )
    runs = _by_platform(
        store.fetch_all("SELECT * FROM ohp_runs WHERE status <> 'void' ORDER BY produced_on, code")
    )
    checks = _by_platform(
        store.fetch_all(
            "SELECT * FROM ohp_marine_checks WHERE status <> 'void' ORDER BY checked_on, code"
        )
    )
    presented: list[Payload] = []
    for row in rows:
        platform_id = int(row["id"])
        own_stacks = stacks.get(platform_id, [])
        own_runs = runs.get(platform_id, [])
        own_checks = checks.get(platform_id, [])
        verified = [run for run in own_runs if run["status"] == "verified"]
        produced = sum(int(run["h2_produced_kg_milli"]) for run in verified)
        exported = sum(int(run["h2_exported_kg_milli"]) for run in verified)
        unverified = sum(1 for child in (*own_runs, *own_checks) if child["status"] == "recorded")
        failed_runs = sum(1 for run in own_runs if run["result"] == "fail")
        failed_checks = sum(1 for check in own_checks if check["result"] == "fail")
        last_run = own_runs[-1] if own_runs else None
        last_check = own_checks[-1] if own_checks else None
        run_age = age_days(day, last_run["produced_on"] if last_run else None, "produced_on")
        check_age = age_days(day, last_check["checked_on"] if last_check else None)
        reasons: list[str] = []
        if row["status"] == "active":
            if failed_runs:
                reasons.append("run_failed")
            if failed_checks:
                reasons.append("check_failed")
            if unverified:
                reasons.append("unverified_record")
            if not own_stacks:
                reasons.append("no_approved_stack")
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
                "platform": row["code"],
                "site": row["site_code"],
                "field_ref": row["field_ref"],
                "platform_ref": row["platform_ref"],
                "platform_kind": row["platform_kind"],
                "power_source": row["power_source"],
                "status": row["status"],
                "approved_stacks": len(own_stacks),
                "runs": len(own_runs),
                "verified_runs": len(verified),
                "failed_runs": failed_runs,
                "verified_h2_kg_milli": produced,
                "verified_exported_kg_milli": exported,
                "latest_efficiency_grade": (last_run["efficiency_grade"] if last_run else None),
                "last_run_on": last_run["produced_on"] if last_run else None,
                "run_age_days": run_age,
                "marine_checks": len(own_checks),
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
        "platform_kind": chosen,
        "platform_count": len(presented),
        "active_count": count_where(presented, "status", "active"),
        "active_bp": share_bp(presented, "status", "active"),
        "concern_count": concerns,
        "has_ohp_concern": bool(concerns),
        "run_count": total_of(presented, "runs"),
        "verified_h2_kg_milli": total_of(presented, "verified_h2_kg_milli"),
        "verified_exported_kg_milli": total_of(presented, "verified_exported_kg_milli"),
        "failed_run_count": total_of(presented, "failed_runs"),
        "failed_check_count": total_of(presented, "failed_checks"),
        "unverified_count": total_of(presented, "unverified_count"),
        "platforms": presented,
    }


require_report_platform_kind = validate.choice_filter(platforms.PLATFORM_KINDS, "platform_kind")
