"""Carbon reports: summary, net position, batch aging, ledger.

Summary aggregates issued/available/transferred/retired per project
and per vintage from the same movement totals the batch presenter
uses, so report and register can never disagree. Net position
compares one month's verified/locked emissions against retirements
recorded in that month (draft emissions make it partial, exit 1 via
the CLI's bad-news flag). Aging buckets live batches by vintage age
so old credits surface before they strand. The ledger merges
transfers and retirements into one chronological export.
"""

from __future__ import annotations

from solvara import carbon, carbon_ops, emissions, entity
from solvara.errors import ValidationError
from solvara.render import Payload
from solvara.sites import check_site_filter, require_site_filter
from solvara.store import Store
from solvara.timeutil import parse_day, parse_month
from solvara.units import format_milliunits, ratio_bp


def _batch_rows(store: Store, project_code: str | None, site_code: str | None) -> list[Payload]:
    return carbon.list_batches(store, project_code=project_code, site_code=site_code)


def _totals(rows: list[Payload]) -> dict[str, int]:
    keys = ("quantity_tco2e", "available_tco2e", "transferred_tco2e", "retired_tco2e")
    return {key: sum(int(row[key]) for row in rows) for key in keys}


def carbon_summary(
    store: Store, *, project_code: str | None = None, site_code: str | None = None
) -> Payload:
    """Issued/available/transferred/retired per project and vintage."""
    if project_code is not None:
        carbon.project_row(store, project_code)
    require_site_filter(store, site_code)
    check_site_filter(store, site_code)
    batches = _batch_rows(store, project_code, site_code)
    projects: dict[str, list[Payload]] = {}
    vintages: dict[int, list[Payload]] = {}
    for batch in batches:
        projects.setdefault(str(batch["project"]), []).append(batch)
        vintages.setdefault(int(batch["vintage_year"]), []).append(batch)
    project_rows: list[Payload] = []
    for code in sorted(projects):
        rows = projects[code]
        totals = _totals(rows)
        project = carbon.get_project(store, code)
        expected = int(project["expected_annual_tco2e"])
        project_rows.append(
            {
                "project": code,
                "site": project["site"],
                "standard": project["standard"],
                "status": project["status"],
                "batch_count": len(rows),
                "issued_tco2e": totals["quantity_tco2e"],
                "available_tco2e": totals["available_tco2e"],
                "transferred_tco2e": totals["transferred_tco2e"],
                "retired_tco2e": totals["retired_tco2e"],
                "retired_bp": ratio_bp(totals["retired_tco2e"], totals["quantity_tco2e"]),
                "expected_annual_tco2e": expected,
                "over_expected_vintages": sorted(
                    year
                    for year in {int(row["vintage_year"]) for row in rows}
                    if sum(
                        int(row["quantity_tco2e"])
                        for row in rows
                        if int(row["vintage_year"]) == year
                    )
                    > expected
                ),
            }
        )
    vintage_rows: list[Payload] = []
    for year in sorted(vintages):
        totals = _totals(vintages[year])
        vintage_rows.append(
            {
                "vintage_year": year,
                "batch_count": len(vintages[year]),
                "issued_tco2e": totals["quantity_tco2e"],
                "available_tco2e": totals["available_tco2e"],
                "transferred_tco2e": totals["transferred_tco2e"],
                "retired_tco2e": totals["retired_tco2e"],
            }
        )
    overall = _totals(batches)
    return {
        "project": project_code,
        "site": site_code,
        "batch_count": len(batches),
        "issued_tco2e": overall["quantity_tco2e"],
        "available_tco2e": overall["available_tco2e"],
        "transferred_tco2e": overall["transferred_tco2e"],
        "retired_tco2e": overall["retired_tco2e"],
        "retired_bp": ratio_bp(overall["retired_tco2e"], overall["quantity_tco2e"]),
        "projects": project_rows,
        "vintages": vintage_rows,
    }


def net_position(store: Store, *, period: str, site_code: str | None = None) -> Payload:
    """One month's emissions against retirements recorded that month.

    Retirements are whole tCO2e, emissions milli-tCO2e; the net is
    stated in milli-tCO2e (positive = uncovered emissions). Draft
    emissions are excluded from the net and flagged partial.
    """
    parse_month(period, "period")
    period = period.strip()
    totals = emissions.site_period_totals(store, site_code, period)
    retired_row = store.fetch_one(
        "SELECT COALESCE(SUM(credit_retirements.quantity_tco2e), 0) AS retired,"
        " COUNT(*) AS entries FROM credit_retirements"
        " JOIN credit_batches ON credit_batches.id = credit_retirements.batch_id"
        " JOIN carbon_projects ON carbon_projects.id = credit_batches.project_id"
        " JOIN sites ON sites.id = carbon_projects.site_id"
        " WHERE credit_retirements.status = 'recorded'"
        " AND substr(credit_retirements.retired_on, 1, 7) = ?"
        " AND (? IS NULL OR sites.code = ?)",
        (period, site_code, site_code),
    )
    retired = int(retired_row["retired"]) if retired_row else 0
    entries = int(retired_row["entries"]) if retired_row else 0
    net_milli = totals["counted"] - retired * 1000
    return {
        "period": period,
        "site": site_code,
        "emissions_tco2e_milli": totals["counted"],
        "emissions_tco2e": format_milliunits(totals["counted"]),
        "scope_1_tco2e_milli": totals["scope_1"],
        "scope_2_tco2e_milli": totals["scope_2"],
        "scope_3_tco2e_milli": totals["scope_3"],
        "draft_emissions_tco2e_milli": totals["draft"],
        "retired_tco2e": retired,
        "retirement_count": entries,
        "net_tco2e_milli": net_milli,
        "net_tco2e": format_milliunits(net_milli),
        "covered_bp": ratio_bp(retired * 1000, totals["counted"]),
        "partial": totals["draft"] > 0,
        "uncovered": net_milli > 0,
    }


def aging_report(store: Store, *, as_of: str, min_age_years: int = 0) -> Payload:
    """Live batches by vintage age at ``as_of``; old stock is flagged."""
    day = parse_day(as_of, "as_of")
    if min_age_years < 0:
        raise ValidationError("min_age_years must not be negative", code="negative_value")
    rows: list[Payload] = []
    for batch in carbon.list_batches(store):
        if batch["status"] not in carbon.LIVE_BATCH_STATUSES:
            continue
        age = day.year - int(batch["vintage_year"])
        if age < min_age_years:
            continue
        rows.append(
            {
                "batch": batch["code"],
                "project": batch["project"],
                "site": batch["site"],
                "vintage_year": batch["vintage_year"],
                "age_years": age,
                "status": batch["status"],
                "available_tco2e": batch["available_tco2e"],
                "issued_on": batch["issued_on"],
            }
        )
    rows.sort(key=lambda row: (-int(row["age_years"]), str(row["batch"])))
    buckets = {
        "current": sum(int(row["available_tco2e"]) for row in rows if int(row["age_years"]) <= 1),
        "two_to_three_years": sum(
            int(row["available_tco2e"]) for row in rows if 2 <= int(row["age_years"]) <= 3
        ),
        "over_three_years": sum(
            int(row["available_tco2e"]) for row in rows if int(row["age_years"]) > 3
        ),
    }
    return {
        "as_of": day.isoformat(),
        "min_age_years": min_age_years,
        "batch_count": len(rows),
        "available_tco2e": entity.total_of(rows, "available_tco2e"),
        "buckets": buckets,
        "stale": buckets["over_three_years"] > 0,
        "batches": rows,
    }


def ledger_export(
    store: Store,
    *,
    project_code: str | None = None,
    from_on: str | None = None,
    to_on: str | None = None,
) -> Payload:
    """Chronological transfer/retirement ledger for export/audit."""
    if project_code is not None:
        carbon.project_row(store, project_code)
    start = parse_day(from_on, "from").isoformat() if from_on else None
    end = parse_day(to_on, "to").isoformat() if to_on else None
    if start and end and end < start:
        raise ValidationError("to must not precede from", code="bad_period")
    entries: list[Payload] = []
    for transfer in carbon_ops.list_transfers(store, project_code=project_code):
        entries.append(
            {
                "date": transfer["transfer_on"],
                "kind": "transfer",
                "code": transfer["code"],
                "batch": transfer["batch"],
                "project": transfer["project"],
                "site": transfer["site"],
                "vintage_year": transfer["vintage_year"],
                "quantity_tco2e": transfer["quantity_tco2e"],
                "counterparty": transfer["counterparty"],
                "status": transfer["status"],
                "actor": transfer["requested_by"],
                "approved_by": transfer["approved_by"],
            }
        )
    for retirement in carbon_ops.list_retirements(store, project_code=project_code):
        entries.append(
            {
                "date": retirement["retired_on"],
                "kind": "retirement",
                "code": retirement["code"],
                "batch": retirement["batch"],
                "project": retirement["project"],
                "site": retirement["site"],
                "vintage_year": retirement["vintage_year"],
                "quantity_tco2e": retirement["quantity_tco2e"],
                "counterparty": retirement["beneficiary"],
                "status": retirement["status"],
                "actor": retirement["recorded_by"],
                "approved_by": retirement["cancelled_by"],
                "purpose": retirement["purpose"],
                "certificate_ref": retirement["certificate_ref"],
            }
        )
    entries = [
        entry
        for entry in entries
        if (start is None or str(entry["date"]) >= start)
        and (end is None or str(entry["date"]) <= end)
    ]
    entries.sort(key=lambda entry: (str(entry["date"]), str(entry["kind"]), str(entry["code"])))
    completed = sum(
        int(entry["quantity_tco2e"])
        for entry in entries
        if entry["kind"] == "transfer" and entry["status"] == "completed"
    )
    retired = sum(
        int(entry["quantity_tco2e"])
        for entry in entries
        if entry["kind"] == "retirement" and entry["status"] == "recorded"
    )
    return {
        "project": project_code,
        "from": start,
        "to": end,
        "count": len(entries),
        "completed_transfer_tco2e": completed,
        "recorded_retirement_tco2e": retired,
        "entries": entries,
    }
