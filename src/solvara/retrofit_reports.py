"""Retrofit portfolio, savings, EPC and comfort reporting.

Reports read the same derived figures the registers present, so a
report can never disagree with ``show``. Bad news exits 1: an
active building with no verified audit, a building whose verified
saving is negative, severe comfort complaints left open past two
weeks, M&V realisation below 80% of the package estimate, an EPC
guarantee running behind its prorated promise, and comfort
complaints stale past thirty days.
"""

from __future__ import annotations

from solvara import entity, sites, validate
from solvara.render import Payload
from solvara.retrofit_buildings import building_row, list_buildings
from solvara.retrofit_comfort import list_complaints
from solvara.retrofit_mv import epc_row, list_epc, list_mv, verified_saving_between
from solvara.store import Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import half_up_div, mean_int, ratio_bp

SEVERE_COMPLAINT_DAYS = 14
STALE_COMPLAINT_DAYS = 30
REALISATION_CONCERN_BP = 8000


def portfolio_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Whole-portfolio position: baseline, committed and verified
    saving, money invested net of incentives, open comfort load."""
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    buildings = list_buildings(store, site_code=site_code)
    rows: list[Payload] = []
    unaudited: list[str] = []
    negative: list[str] = []
    for building in buildings:
        if building["status"] == "retired":
            continue
        if building["status"] == "active" and building["verified_audits"] == 0:
            unaudited.append(str(building["code"]))
        if int(building["verified_saving_wh"]) < 0:
            negative.append(str(building["code"]))
        rows.append(
            {
                "building": building["code"],
                "site": building["site"],
                "kind": building["kind"],
                "status": building["status"],
                "floor_area_m2": building["floor_area_m2"],
                "baseline_energy_wh": building["baseline_energy_wh"],
                "baseline_intensity_wh_per_m2": building["baseline_intensity_wh_per_m2"],
                "verified_audits": building["verified_audits"],
                "installed_measures": building["installed_measures"],
                "committed_saving_bp": building["committed_saving_bp"],
                "verified_saving_wh": building["verified_saving_wh"],
                "verified_saving_bp": building["verified_saving_bp"],
                "net_invested_cents": building["net_invested_cents"],
                "open_complaints": building["open_complaints"],
            }
        )
    complaints = [
        c
        for c in list_complaints(store)
        if c["is_open"]
        and c["is_severe"]
        and (site_code is None or _building_site(store, str(c["building"])) == site_code)
    ]
    severe_stale = [
        str(c["code"])
        for c in complaints
        if (day - parse_day(str(c["reported_on"]), "reported_on")).days > SEVERE_COMPLAINT_DAYS
    ]
    baseline = sum(int(r["baseline_energy_wh"]) for r in rows)
    verified = sum(int(r["verified_saving_wh"]) for r in rows)
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "building_count": len(rows),
        "floor_area_m2": sum(int(r["floor_area_m2"]) for r in rows),
        "baseline_energy_wh": baseline,
        "verified_saving_wh": verified,
        "verified_saving_bp": ratio_bp(verified, baseline),
        "invested_cents": sum(int(b["invested_cents"]) for b in buildings),
        "incentives_paid_cents": sum(int(b["incentives_paid_cents"]) for b in buildings),
        "net_invested_cents": sum(int(r["net_invested_cents"]) for r in rows),
        "open_complaints": sum(int(r["open_complaints"]) for r in rows),
        "unaudited_active_buildings": unaudited,
        "negative_saving_buildings": negative,
        "severe_stale_complaints": severe_stale,
        "has_portfolio_concern": bool(unaudited or negative or severe_stale),
        "buildings": rows,
    }


def _building_site(store: Store, code: str) -> str:
    return str(building_row(store, code)["site_code"])


def savings_report(
    store: Store, *, building_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Verified M&V saving and realisation against package estimates."""
    if building_code is not None:
        building_row(store, validate.require_code(building_code, "building"))
    day = date_or_today(as_of, "as_of").isoformat()
    records = [r for r in list_mv(store, building_code=building_code) if r["status"] == "verified"]
    rows: list[Payload] = []
    negative: list[str] = []
    weak: list[str] = []
    for record in records:
        if record["negative_saving"]:
            negative.append(str(record["code"]))
        if (
            record["realisation_bp"] is not None
            and int(record["realisation_bp"]) < REALISATION_CONCERN_BP
        ):
            weak.append(str(record["code"]))
        rows.append(
            {
                "mv_record": record["code"],
                "building": record["building"],
                "package": record["package"],
                "method": record["method"],
                "period_start": record["period_start"],
                "period_end": record["period_end"],
                "baseline_wh": record["baseline_wh"],
                "actual_wh": record["actual_wh"],
                "saving_wh": record["saving_wh"],
                "saving_bp": record["saving_bp"],
                "expected_saving_wh": record["expected_saving_wh"],
                "realisation_bp": record["realisation_bp"],
            }
        )
    baseline = sum(int(r["baseline_wh"]) for r in rows)
    saving = sum(int(r["saving_wh"]) for r in rows)
    expected = sum(
        int(r["expected_saving_wh"]) for r in rows if r["expected_saving_wh"] is not None
    )
    measured_against = sum(int(r["saving_wh"]) for r in rows if r["expected_saving_wh"] is not None)
    return {
        "as_of": day,
        "building": building_code,
        "record_count": len(rows),
        "baseline_wh": baseline,
        "actual_wh": sum(int(r["actual_wh"]) for r in rows),
        "saving_wh": saving,
        "saving_bp": ratio_bp(saving, baseline),
        "expected_saving_wh": expected,
        "realisation_bp": ratio_bp(measured_against, expected),
        "negative_records": negative,
        "weak_realisation_records": weak,
        "has_savings_concern": bool(negative or weak),
        "records": rows,
    }


def epc_report(store: Store, *, as_of: str | None = None) -> Payload:
    """Active EPC guarantees against prorated verified saving."""
    day = date_or_today(as_of, "as_of")
    rows: list[Payload] = []
    shortfall: list[str] = []
    for contract in list_epc(store):
        if contract["status"] not in ("active", "suspended"):
            continue
        starts = parse_day(str(contract["starts_on"]), "starts_on")
        ends = parse_day(str(contract["ends_on"]), "ends_on")
        elapsed = min(max((day - starts).days, 0), (ends - starts).days)
        guaranteed_to_date = half_up_div(
            int(contract["guaranteed_annual_saving_wh"]) * elapsed, 365
        )
        row = epc_row(store, str(contract["code"]))
        verified = verified_saving_between(
            store,
            int(row["building_id"]),
            str(contract["starts_on"]),
            min(day, ends).isoformat(),
        )
        behind = verified < guaranteed_to_date
        if behind and elapsed > 0:
            shortfall.append(str(contract["code"]))
        rows.append(
            {
                "epc": contract["code"],
                "building": contract["building"],
                "contractor": contract["contractor"],
                "status": contract["status"],
                "starts_on": contract["starts_on"],
                "ends_on": contract["ends_on"],
                "elapsed_days": elapsed,
                "guaranteed_annual_saving_wh": contract["guaranteed_annual_saving_wh"],
                "guaranteed_to_date_wh": guaranteed_to_date,
                "verified_saving_wh": verified,
                "shortfall_wh": guaranteed_to_date - verified,
                "behind_guarantee": behind,
            }
        )
    return {
        "as_of": day.isoformat(),
        "contract_count": len(rows),
        "guaranteed_to_date_wh": sum(int(r["guaranteed_to_date_wh"]) for r in rows),
        "verified_saving_wh": sum(int(r["verified_saving_wh"]) for r in rows),
        "shortfall_contracts": shortfall,
        "has_epc_concern": bool(shortfall),
        "contracts": rows,
    }


def comfort_report(
    store: Store, *, building_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Open comfort complaints by category/severity, ageing, stale."""
    if building_code is not None:
        building_row(store, validate.require_code(building_code, "building"))
    day = date_or_today(as_of, "as_of")
    complaints = list_complaints(store, building_code=building_code)
    open_rows = [c for c in complaints if c["is_open"]]
    rows: list[Payload] = []
    stale: list[str] = []
    ages: list[int] = []
    for complaint in open_rows:
        age = (day - parse_day(str(complaint["reported_on"]), "reported_on")).days
        ages.append(age)
        if age > STALE_COMPLAINT_DAYS:
            stale.append(str(complaint["code"]))
        rows.append(
            {
                "complaint": complaint["code"],
                "building": complaint["building"],
                "category": complaint["category"],
                "severity": complaint["severity"],
                "status": complaint["status"],
                "reported_on": complaint["reported_on"],
                "age_days": age,
            }
        )
    by_category = entity.grouped_rows(
        open_rows,
        "category",
        lambda group: {
            "complaints": len(group),
            "severe": sum(1 for c in group if c["is_severe"]),
        },
    )
    by_severity = entity.grouped_rows(
        open_rows, "severity", lambda group: {"complaints": len(group)}
    )
    resolved = [c for c in complaints if c["resolution_days"] is not None]
    return {
        "as_of": day.isoformat(),
        "building": building_code,
        "complaint_count": len(complaints),
        "open_count": len(open_rows),
        "severe_open_count": sum(1 for c in open_rows if c["is_severe"]),
        "mean_open_age_days": mean_int(ages),
        "max_open_age_days": max(ages) if ages else None,
        "mean_resolution_days": mean_int([int(c["resolution_days"]) for c in resolved]),
        "stale_complaints": stale,
        "has_comfort_concern": bool(stale),
        "by_category": by_category,
        "by_severity": by_severity,
        "complaints": rows,
    }
