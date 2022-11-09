"""Document reports: reviews falling due and manual coverage."""

from __future__ import annotations

from datetime import timedelta

from solvara import documents
from solvara.render import Payload
from solvara.store import Store
from solvara.timeutil import parse_day
from solvara.units import require_non_negative


def review_report(store: Store, *, as_of: str, within_days: int = 90) -> Payload:
    """Approved documents past review, and those falling due soon."""
    require_non_negative(within_days, "within_days")
    day = parse_day(as_of, "as_of")
    horizon = day + timedelta(days=within_days)
    approved = documents.list_documents(store, status="approved")
    overdue: list[Payload] = []
    due_soon: list[Payload] = []
    for document in approved:
        due = parse_day(str(document["review_due_on"]))
        if due < day:
            document["days_overdue"] = (day - due).days
            overdue.append(document)
        elif due <= horizon:
            document["days_until_due"] = (due - day).days
            due_soon.append(document)
    overdue.sort(key=lambda item: (-int(item["days_overdue"]), str(item["code"])))  # type: ignore[arg-type]
    due_soon.sort(key=lambda item: (str(item["review_due_on"]), str(item["code"])))
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "overdue": overdue,
        "overdue_count": len(overdue),
        "due_soon": due_soon,
        "due_soon_count": len(due_soon),
        "approved_count": len(approved),
    }


def coverage_report(store: Store, *, as_of: str) -> Payload:
    """Operating assets without an approved manual.

    An asset is covered by an approved manual linked to the asset
    itself, to its site, or fleet-wide (neither site nor asset).
    Draft, superseded and withdrawn manuals cover nothing.
    """
    day = parse_day(as_of, "as_of")
    assets = store.fetch_all(
        "SELECT assets.code AS asset, assets.kind, sites.code AS site"
        " FROM assets JOIN sites ON sites.id = assets.site_id"
        " WHERE assets.status = 'operating' ORDER BY sites.code, assets.code"
    )
    manuals = documents.list_documents(store, status="approved", kind="manual")
    covered: list[Payload] = []
    uncovered: list[Payload] = []
    for asset in assets:
        covering = [
            manual
            for manual in manuals
            if manual["asset"] == asset["asset"]
            or (manual["asset"] is None and manual["site"] == asset["site"])
            or (manual["asset"] is None and manual["site"] is None)
        ]
        entry: Payload = {
            "asset": asset["asset"],
            "kind": asset["kind"],
            "site": asset["site"],
            "manuals": [str(manual["reference"]) for manual in covering],
        }
        (covered if covering else uncovered).append(entry)
    return {
        "as_of": day.isoformat(),
        "operating_assets": len(assets),
        "covered": covered,
        "covered_count": len(covered),
        "uncovered": uncovered,
        "uncovered_count": len(uncovered),
    }
