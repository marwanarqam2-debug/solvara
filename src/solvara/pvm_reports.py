"""PV manufacturing quality, warranty and supplier reporting.

Reports read the same derived figures the registers present, so a
report can never disagree with ``show``. Bad news exits 1: a line
yielding below its target, a batch with open critical defects or
scrap above 5% of plan, certifications expired or expiring within
the horizon, warranty claims left undecided past 30 days or
degradation breaches still open, and suppliers graded C or D on
their latest confirmed scorecard.
"""

from __future__ import annotations

from solvara import (
    batchfetch,
    entity,
    pvm_batches,
    pvm_claims,
    pvm_lines,
    pvm_scorecards,
    pvm_shipments,
    sites,
    validate,
)
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import date_or_today, parse_day
from solvara.units import mean_int, ratio_bp
from solvara.validity import require_within_days

SCRAP_CONCERN_BP = 500
CLAIM_AGE_CONCERN_DAYS = 30


def quality_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Line yield against target and batch quality position."""
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of").isoformat()
    lines = pvm_lines.list_lines(store, site_code=site_code)
    line_rows: list[Payload] = []
    below_target: list[str] = []
    for line in lines:
        concern = bool(line["status"] == "active" and line["yield_below_target"])
        if concern:
            below_target.append(str(line["code"]))
        line_rows.append(
            {
                "line": line["code"],
                "site": line["site"],
                "technology": line["technology"],
                "status": line["status"],
                "tested_modules": line["tested_modules"],
                "passed_modules": line["passed_modules"],
                "yield_bp": line["yield_bp"],
                "target_yield_bp": line["target_yield_bp"],
                "open_batches": line["open_batches"],
                "yield_concern": concern,
            }
        )
    batches = pvm_batches.list_batches(store)
    if site_code is not None:
        batches = [b for b in batches if b["site"] == site_code]
    # One grouped count for every batch, not a count per batch.
    critical_by_batch = batchfetch.totals(
        store,
        "SELECT pvm_batches.code AS batch_code, COUNT(*) AS n FROM pvm_defects"
        " JOIN pvm_batches ON pvm_batches.id = pvm_defects.batch_id",
        "pvm_batches.code",
        [batch["code"] for batch in batches],
        key="batch_code",
        tail=" AND severity = 'critical'"
        " AND pvm_defects.status IN ('open','contained')"
        " GROUP BY pvm_batches.code",
    )
    batch_rows: list[Payload] = []
    critical_batches: list[str] = []
    scrap_concern: list[str] = []
    for batch in batches:
        if batch["status"] in ("cancelled",):
            continue
        critical = critical_by_batch.get(batch["code"], {"n": 0})["n"]
        if critical:
            critical_batches.append(str(batch["code"]))
        if batch["scrap_bp"] is not None and int(batch["scrap_bp"]) > SCRAP_CONCERN_BP:
            scrap_concern.append(str(batch["code"]))
        batch_rows.append(
            {
                "batch": batch["code"],
                "line": batch["line"],
                "model": batch["model"],
                "status": batch["status"],
                "planned_modules": batch["planned_modules"],
                "tested_modules": batch["tested_modules"],
                "passed_modules": batch["passed_modules"],
                "yield_bp": batch["yield_bp"],
                "reworked_modules": batch["reworked_modules"],
                "scrapped_modules": batch["scrapped_modules"],
                "scrap_bp": batch["scrap_bp"],
                "open_defect_modules": batch["open_defect_modules"],
                "open_critical_defects": int(critical),
                "shipped_modules": batch["shipped_modules"],
                "available_modules": batch["available_modules"],
            }
        )
    defect_rows = store.fetch_all(
        "SELECT defect_class, severity, status, quantity FROM pvm_defects"
    )
    by_class = entity.grouped_rows(
        [dict(r) for r in defect_rows if r["status"] in ("open", "contained")],
        "defect_class",
        lambda group: {
            "defects": len(group),
            "modules": sum(int(r["quantity"]) for r in group),
            "critical": sum(1 for r in group if r["severity"] == "critical"),
        },
    )
    tested = sum(int(r["tested_modules"]) for r in line_rows)
    passed = sum(int(r["passed_modules"]) for r in line_rows)
    return {
        "as_of": day,
        "site": site_code,
        "line_count": len(line_rows),
        "batch_count": len(batch_rows),
        "tested_modules": tested,
        "passed_modules": passed,
        "yield_bp": ratio_bp(passed, tested),
        "below_target_lines": below_target,
        "critical_batches": critical_batches,
        "scrap_concern_batches": scrap_concern,
        "has_quality_concern": bool(below_target or critical_batches or scrap_concern),
        "lines": line_rows,
        "batches": batch_rows,
        "open_defects_by_class": by_class,
    }


def certification_report(
    store: Store, *, as_of: str | None = None, within_days: int = 90
) -> Payload:
    """Active certifications expired or expiring within the horizon."""
    require_within_days(within_days, 3650)
    day = date_or_today(as_of, "as_of")
    certs = pvm_shipments.list_certs(store)
    rows: list[Payload] = []
    expired: list[str] = []
    expiring: list[str] = []
    for cert in certs:
        if cert["status"] not in ("active", "suspended"):
            continue
        expires = parse_day(str(cert["expires_on"]), "expires_on")
        days = (expires - day).days
        if days < 0:
            expired.append(str(cert["code"]))
        elif days <= within_days:
            expiring.append(str(cert["code"]))
        rows.append(
            {
                "certification": cert["code"],
                "batch": cert["batch"],
                "model": cert["model"],
                "standard": cert["standard"],
                "cert_body": cert["cert_body"],
                "status": cert["status"],
                "expires_on": cert["expires_on"],
                "days_to_expiry": days,
            }
        )
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "certification_count": len(rows),
        "expired": expired,
        "expiring": expiring,
        "has_expiry_concern": bool(expired or expiring),
        "certifications": rows,
    }


def warranty_report(
    store: Store, *, site_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Claim mix, ageing, approval money and degradation breaches."""
    sites.require_site_filter(store, site_code)
    day = date_or_today(as_of, "as_of")
    claims = pvm_claims.list_claims(store, site_code=site_code)
    by_status = entity.grouped_rows(
        claims,
        "status",
        lambda group: {
            "claims": len(group),
            "modules_affected": sum(int(r["modules_affected"]) for r in group),
            "claim_amount_cents": sum(int(r["claim_amount_cents"]) for r in group),
        },
    )
    by_type = entity.grouped_rows(
        claims,
        "claim_type",
        lambda group: {
            "claims": len(group),
            "modules_affected": sum(int(r["modules_affected"]) for r in group),
            "open": sum(1 for r in group if r["is_open"]),
        },
    )
    open_claims = [c for c in claims if c["is_open"]]
    undecided = [c for c in claims if c["status"] in ("submitted", "under_review")]
    ages = [(day - parse_day(str(c["reported_on"]), "reported_on")).days for c in undecided]
    stale = [
        str(c["code"])
        for c, age in zip(undecided, ages, strict=True)
        if age > CLAIM_AGE_CONCERN_DAYS
    ]
    breaches = [str(c["code"]) for c in open_claims if c["degradation_breach"]]
    approved = [
        c
        for c in claims
        if c["status"] in ("approved", "rma_issued", "replaced", "closed")
        and c["approved_amount_cents"] is not None
    ]
    return {
        "as_of": day.isoformat(),
        "site": site_code,
        "claim_count": len(claims),
        "open_count": len(open_claims),
        "undecided_count": len(undecided),
        "mean_undecided_age_days": mean_int(ages),
        "max_undecided_age_days": max(ages) if ages else None,
        "stale_claims": stale,
        "degradation_breaches": breaches,
        "modules_affected": sum(int(c["modules_affected"]) for c in claims),
        "claim_amount_cents": sum(int(c["claim_amount_cents"]) for c in claims),
        "approved_amount_cents": sum(int(c["approved_amount_cents"]) for c in approved),
        "has_warranty_concern": bool(stale or breaches),
        "by_status": by_status,
        "by_type": by_type,
    }


def supplier_report(
    store: Store, *, supplier_code: str | None = None, as_of: str | None = None
) -> Payload:
    """Latest confirmed scorecard grade per supplier."""
    if supplier_code is not None:
        validate.require_code(supplier_code, "supplier")
        from solvara import suppliers

        suppliers.supplier_row(store, supplier_code)
    day = date_or_today(as_of, "as_of").isoformat()
    cards = pvm_scorecards.list_scorecards(store, supplier_code=supplier_code)
    latest: dict[str, Payload] = {}
    for card in cards:
        if card["status"] not in ("confirmed", "locked"):
            continue
        current = latest.get(str(card["supplier"]))
        if current is None or str(card["period"]) > str(current["period"]):
            latest[str(card["supplier"])] = card
    rows: list[Payload] = []
    below: list[str] = []
    for supplier in sorted(latest):
        card = latest[supplier]
        if card["below_standard"]:
            below.append(supplier)
        rows.append(
            {
                "supplier": supplier,
                "scorecard": card["code"],
                "period": card["period"],
                "grade": card["grade"],
                "reject_bp": card["reject_bp"],
                "defect_ppm": card["defect_ppm"],
                "on_time_bp": card["on_time_bp"],
                "below_standard": card["below_standard"],
            }
        )
    by_grade = entity.grouped_rows(rows, "grade", lambda group: {"suppliers": len(group)})
    return {
        "as_of": day,
        "supplier": supplier_code,
        "supplier_count": len(rows),
        "below_standard_suppliers": below,
        "has_supplier_concern": bool(below),
        "by_grade": by_grade,
        "suppliers": rows,
    }
